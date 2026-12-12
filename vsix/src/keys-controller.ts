import { BalanceError, Connection } from './client';
import { CreateKey, GroupOption, KeyPage, KeysClient, KeyWriteError, ModelKey } from './keys-client';

export interface KeysState {
  connected: boolean; loading: boolean; busy: boolean; page?: KeyPage; updatedAt?: number;
  error?: string;
}
export interface OperationResult {
  outcome: 'applied' | 'acknowledged' | 'unknown' | 'not_applied' | 'rejected';
  acknowledged: boolean; verified?: boolean; applied: boolean; message: string; retryAt?: number;
}
const rejected = (message: string, retryAt?: number): OperationResult =>
  ({outcome: 'rejected', applied: false, acknowledged: false, message, retryAt: retryAt || undefined});

export class KeysController {
  state: KeysState = {connected: false, loading: false, busy: false};
  private client?: KeysClient;
  private generation = 0;
  private abort = new AbortController();
  private pending?: Promise<void>;
  private pages = new Map<number, {page: KeyPage; at: number}>();
  private groupCache?: GroupOption[];
  private groupPending?: Promise<GroupOption[]>;
  private groupVersion = 0;
  // Full keys are retained only in this connection's memory, never in view state or files.
  private secrets = new Map<number, string>();
  constructor(private readonly changed: () => void,
    private readonly makeClient = (connection: Connection) => new KeysClient(connection), private readonly now = Date.now) {}

  setConnection(connection?: Connection): void {
    this.generation++; this.abort.abort(); this.abort = new AbortController();
    this.client = connection ? this.makeClient(connection) : undefined; this.pending = undefined; this.pages.clear(); this.clearPrivateCache();
    this.state = {connected: !!connection, loading: false, busy: false}; this.changed();
  }
  ticket(): number {return this.generation;}
  current(ticket: number): boolean {return this.state.connected && ticket === this.generation;}
  private clearPrivateCache(): void {this.groupVersion++; this.groupCache = undefined; this.groupPending = undefined; this.secrets.clear();}
  private clearPages(): void {
    this.pages.clear(); this.state.page = undefined; this.state.updatedAt = undefined;
  }
  syncIdentity(id?: number, revoked = false): void {
    if (!this.client) return;
    if (!revoked && (!id || this.client.acceptsOwner(id))) return;
    this.setConnection();
    this.state.error = '账户或权限已变化，请重新配置账户连接。'; this.changed();
  }
  private describe(error: BalanceError): string {
    const wait = Math.ceil((error.retryAt - this.now()) / 1000);
    return error.message + (wait > 0 ? '请等待 ' + wait + ' 秒。' : '');
  }
  private report(error: unknown, generation: number): void {
    if (!this.current(generation)) return;
    this.state.error = error instanceof BalanceError ? this.describe(error) : 'KEY 查询暂不可用，请稍后再试。';
    if (error instanceof BalanceError && (error.status === 401 || error.status === 403 && error.requiredScope === 'api_key:read')) {
      this.clearPages(); this.clearPrivateCache();
    }
    if (error instanceof BalanceError && error.status === 403) this.secrets.clear();
    this.changed();
  }
  private async readPage(page: number, query = false, resetPrivateCache = false): Promise<KeyPage | undefined> {
    if (!this.client) return;
    const generation = this.generation, client = this.client, signal = this.abort.signal, cached = this.pages.get(page);
    if (!query && cached) {
      this.state.page = cached.page; this.state.updatedAt = cached.at; this.state.error = undefined; return cached.page;
    }
    const value = await client.list(page, signal); if (!this.current(generation)) return;
    // Explicit queries replace the snapshot, whereas first visits to another page
    // keep already cached pages available for local navigation.
    if (query) this.pages.clear();
    if (resetPrivateCache) this.clearPrivateCache();
    this.pages.set(page, {page: value, at: this.now()}); this.state.page = value; this.state.updatedAt = this.now();
    this.state.error = undefined; this.changed(); return value;
  }
  load(page = this.state.page?.page || 1, query = false): Promise<void> {
    if (!this.client || this.state.busy) return Promise.resolve();
    if (this.pending) return this.pending;
    const generation = this.generation; this.state.loading = true; this.changed();
    const pending = this.readPage(page, query, query).then(() => undefined).catch(error => this.report(error, generation)).finally(() => {
      if (this.current(generation)) {this.state.loading = false; this.changed();}
      if (this.pending === pending) this.pending = undefined;
    });
    this.pending = pending; return pending;
  }
  refresh(): Promise<void> {return this.load(this.state.page?.page || 1, true);}
  groups(): Promise<GroupOption[]> {
    if (!this.client) return Promise.reject(new BalanceError('请先配置账户连接。'));
    if (this.groupCache) return Promise.resolve(this.groupCache);
    if (this.groupPending) return this.groupPending;
    const generation = this.generation, version = this.groupVersion, client = this.client, signal = this.abort.signal;
    const pending = client.groups(signal).then(groups => {
      if (!this.current(generation) || version !== this.groupVersion) throw new BalanceError('账户或分组缓存已更新，请重新操作。');
      this.groupCache = groups; return groups;
    }).catch(error => {this.report(error, generation); throw error;})
      .finally(() => {if (this.groupPending === pending) this.groupPending = undefined;});
    this.groupPending = pending; return pending;
  }
  private selected(page: KeyPage, key: ModelKey): ModelKey {
    const latest = page.items.find(item => item.id === key.id);
    if (!latest) throw new BalanceError('本次查询中没有找到这个 KEY，请在插件内刷新列表。');
    return latest;
  }
  private async verifyDeletion(client: KeysClient, signal: AbortSignal, first: KeyPage, id: number): Promise<boolean | undefined> {
    // One page is usually sufficient. Absence on a partial/unstable list
    // is not evidence of deletion. Cap follow-up reads even on success.
    if (first.items.some(item => item.id === id)) return false;
    const seen = new Set(first.items.map(item => item.id));
    const pages = Math.ceil(first.total / 50);
    if (first.page !== 1 || pages > 4 || seen.size !== Math.min(50, first.total)) return;
    for (let number = 2; number <= pages; number++) {
      if (signal.aborted) return;
      const page = await client.list(number, signal);
      if (page.total !== first.total || page.page !== number) return;
      for (const item of page.items) {
        if (item.id === id) return false;
        if (seen.has(item.id)) return;
        seen.add(item.id);
      }
    }
    return seen.size === first.total ? true : undefined;
  }
  private async write(action: 'create' | 'group' | 'delete', message: string,
    task: (client: KeysClient, signal: AbortSignal, page: KeyPage) => Promise<void>,
    verify: (client: KeysClient, signal: AbortSignal, before: KeyPage, after: KeyPage) => Promise<boolean | undefined>): Promise<OperationResult> {
    if (!this.client) return rejected('请先配置账户连接。');
    if (this.state.busy || this.state.loading) return rejected('正在处理，请勿重复操作。');
    const generation = this.generation, client = this.client, signal = this.abort.signal;
    const changed = () => rejected('账户连接已变化；请在原连接查询结果，不要重复提交。');
    this.state.busy = true; this.changed();
    try {
      const before = await this.readPage(action === 'create' ? 1 : this.state.page?.page || 1, true);
      if (!before || !this.current(generation)) return changed();
      let failure: KeyWriteError | undefined;
      try {await task(client, signal, before);}
      catch (error) {
        // A precondition failure (including group lookup) never sent a write.
        if (!(error instanceof KeyWriteError) || [401,403].includes(error.status)) throw error;
        failure = error;
      }
      if (!this.current(generation)) return changed();
      let verified: boolean | undefined, readFailure: BalanceError | undefined;
      const refused = failure && !failure.uncertain;
      try {
        // Group changes keep the selected page; only a moved ID requires
        // the targeted own-key GET. Deletion may make the last page vanish.
        const after = await this.readPage(action === 'group' ? before.page : 1, true);
        if (!after || !this.current(generation)) return changed();
        if (!refused) verified = await verify(client, signal, before, after);
      } catch (error) {
        if (!this.current(generation)) return changed();
        this.clearPages();
        if (error instanceof BalanceError && [401,403].includes(error.status)) {
          this.clearPrivateCache();
          this.state.error = this.describe(error) + '无法核实结果，请勿重发修改。';
          return {applied:false, acknowledged:!failure, outcome:'unknown', message:this.state.error};
        }
        readFailure = error instanceof BalanceError ? error : new BalanceError('结果查询失败。');
      }
      if (!this.current(generation)) return changed();
      if (failure && refused) throw failure;
      if (verified === true) return {outcome: 'applied', applied: true, acknowledged: !failure, verified, message};
      const retryAt = readFailure?.retryAt || undefined;
      const reason = readFailure ? '列表未能更新：' + this.describe(readFailure) : '';
      const outcome = failure ? 'unknown' : verified === false ? 'not_applied' : 'acknowledged';
      const feedback = outcome === 'unknown' ? '未收到修改回执，结果暂未核实。'
        : outcome === 'not_applied' ? 'New API 返回成功，但查询结果未显示修改生效。'
        : '请求已成功，结果暂未核实。';
      this.state.error = feedback + reason + '请在插件中刷新列表，不要重复提交。';
      return {outcome, applied: outcome === 'acknowledged', acknowledged: !failure, verified, retryAt, message: this.state.error};
    } catch (error) {
      this.report(error, generation);
      if (!this.current(generation)) return changed();
      return rejected(this.state.error || '修改未完成。', error instanceof BalanceError ? error.retryAt : undefined);
    } finally {if (this.current(generation)) {this.state.busy = false; this.changed();}}
  }
  create(input: CreateKey): Promise<OperationResult> {
    const ticket = this.ticket();
    return this.write('create', 'KEY 已申请', async (client, signal) => {
      const groups = await this.groups(); if (!this.current(ticket)) throw new BalanceError('账户连接已变化。');
      await client.create(input, signal, groups);
    }, async (_client, _signal, before, after) => {
      const previous = new Set(before.items.map(key => key.id));
      const added = after.items.filter(key => !previous.has(key.id));
      if (before.total === after.total && !added.length && after.total === after.items.length) return false;
      if (before.page !== 1 || after.page !== 1 || after.total !== before.total + 1 ||
          previous.size !== Math.min(50, before.total) || after.items.length !== Math.min(50, after.total) ||
          added.length !== 1 || added[0].id <= Math.max(0, ...previous)) return;
      const key = added[0];
      return key.name === input.name.trim() && key.group === input.group && key.expired_time === input.expired_time &&
        key.unlimited_quota === input.unlimited_quota && (input.unlimited_quota || key.remain_quota === input.remain_quota)
        ? true : undefined;
    });
  }
  remove(key: ModelKey): Promise<OperationResult> {
    const ticket = this.ticket();
    return this.write('delete', 'KEY 已删除', async (client, signal, page) => {
      this.selected(page, key);
      this.secrets.delete(key.id);
      await client.remove(key.id, signal);
    }, (client, signal, _before, after) => this.verifyDeletion(client, signal, after, key.id))
      .then(result => {if (this.current(ticket)) this.secrets.delete(key.id); return result;});
  }
  changeGroup(key: ModelKey, group: string): Promise<OperationResult> {
    const ticket = this.ticket();
    return this.write('group', 'KEY 分组已修改', async (client, signal, page) => {
      const groups = await this.groups(); if (!this.current(ticket)) throw new BalanceError('账户连接已变化。');
      await client.changeGroup(this.selected(page, key), group, signal, groups);
    }, async (client, signal, _before, after) => {
      const target = after.items.find(item => item.id === key.id) ?? await client.byId(key.id, signal);
      return target.group === group;
    });
  }
  async copy(key: ModelKey, consume: (key: string) => PromiseLike<unknown>): Promise<void> {
    if (!this.client || this.state.busy || this.state.loading) throw new BalanceError('请等待当前操作结束。');
    const generation = this.generation, client = this.client, signal = this.abort.signal;
    this.state.busy = true; this.changed();
    try {
      const cached = this.secrets.get(key.id);
      if (cached) {await consume(cached); if (this.current(generation)) this.state.error = undefined; return;}
      const secret = await client.reveal(key.id, signal);
      if (this.current(generation)) {this.secrets.set(key.id, secret); await consume(secret); this.state.error = undefined;}
    } catch (error) {this.report(error, generation); throw error;}
    finally {if (this.current(generation)) {this.state.busy = false; this.changed();}}
  }
  dispose(): void {this.generation++; this.abort.abort(); this.client = undefined; this.pages.clear(); this.clearPrivateCache();}
}
