# 升级、备份与回退

先看正在运行的服务名，**不要在旧目录运行 `install`，也不要先删旧 Redis**。

| 当前实例 | 操作 |
| --- | --- |
| `statistics`、`image-studio`、`chat` 等七个服务和系统 Nginx | [旧版全量实例](#旧版全量实例) |
| 同机两个项目（网关三服务 + 旧 Cockpit 四服务），要合为一个站点 | [双项目迁移](#同机两个旧项目合并) |
| 外部 New API，只有旧 Cockpit 容器 | [旧版独立接入实例](#旧版独立接入实例) |
| 已是 `cockpit` 单容器 | [日常版本更新](#全量安装实例的更新) |
| 自行编译 | 从[源码](deployment-source.md)生成同版本地包，沿用对应流程，不在原目录覆盖源码 |
| 原站缺少监控库、旧版挂载与模板不同、有额外服务或私有 SQL | 先在隔离副本核对。不要为了通过预检删除数据、临时生成密钥或替换底座镜像 |

v0.6.0 将三个应用容器合成一个，图片回执从专用 Redis 迁入监控库。New API 的 Redis 不变。标准旧全量栈以 v0.5.3 为演练基线；更早版本先核对对应 Release 的增量步骤，未满足 v0.5 的库表、三池及回执契约时先在隔离副本补齐。新旧站目录不同的，替换所有路径。不能跨库复用密钥或复制别站的实例标识。

## 旧版全量实例

### 1. 只读盘点

切换入口和底座的挂载、网络需要短暂停机，**版本不变不代表没有重启**。避开零点调额和北京时间 10:00 余额检查，以及模型长请求和通知投递。核对系统 Nginx 是否还代理其他网站、自动续证写到哪里、是否有人直连 3000、8091–8093。共享入口必须先拆分，不能直接停整个 Nginx。

按[下载并校验](deployment.md#2-下载并校验)执行到 `test -x "$KIT/ctl"`。不要执行首装。保持同一个 root Bash 终端，分段操作：

```bash
ROOT=/root/new-api
SAVE=$(mktemp -d /root/cockpit-migration.XXXXXXXX)
BATCH="$SAVE/handoff"
cd "$ROOT"
docker compose -f docker-compose.yml config -q
docker compose -f docker-compose.yml ps
docker compose -f docker-compose.yml images
test -s data/postgres/PG_VERSION
df -h "$ROOT" "$SAVE"
ss -lnt '( sport = :80 or sport = :443 or sport = :3000 )'
nginx -t
printf '回退目录：%s\n安装工具：%s\n' "$SAVE" "$KIT"
```

将 `ROOT`、`KIT`、`SAVE` 记在本次维护记录。断线后恢复这三个变量和 `BATCH="$SAVE/handoff"`，不要重新生成批次。对照 Compose 和实际容器，检查定制限流、Cookie 策略、备份空间、聊天属主和旧生图 Redis 的 AOF。不要把带环境值的完整配置粘贴到工单。

### 2. 准备与备份（旧站仍在线）

仅拉本次需要的镜像。官方发布包如下；源码构建跳过第一条拉取，使用已加载的本地镜像。**不要对整套旧项目执行 pull**。

```bash
docker pull "$(awk '$1=="image:" {print $2; exit}' "$KIT/cockpit.yml")"
docker pull "$(awk '/^  nginx:/{n=1} n && $1=="image:"{print $2;exit}' "$KIT/docker-compose.yml")"
"$KIT/ctl" package-check
"$KIT/migrate" prepare "$ROOT" "$BATCH" --mode redirect --host api.example.com \
  --cert /path/to/fullchain.pem --key /path/to/privkey.key --subnet 172.28.242.0/24
"$KIT/migrate" backup "$ROOT" "$SAVE/online"
"$KIT/verify-backup" "$SAVE/online"
tar -C /etc -czf "$SAVE/old-nginx.tar.gz" nginx
tar -tzf "$SAVE/old-nginx.tar.gz" >/dev/null
```

- 根据**当前**入口选 `--mode`，参数见[配置方式](deployment.md#3-选择一种入口并安装)。保持原 Cookie 策略；旧自签证书也应传原证书及私钥。示例网段必须换成实际空闲网段，旧网段在原项目退出前仍被占用。
- `prepare` 核对运行配置、版本、实际挂载和聊天标记。原 New API、PostgreSQL 和 Redis 使用实际在跑的镜像摘要，不信旧版本文件。临时目录 `$BATCH/site` 是待切换配置；`$BATCH/checkpoint` 是交接记录。新主密钥已生成，**先将新密钥单独加密托管**。预检不会修改旧站。
- 手动对照 `$BATCH/site/config/nginx/nginx.conf` 与原站有效配置，补齐本站证书链、域名、真实 IP 来源、特殊路由及监听需求。工具不解析任意系统 Nginx 配置。若需改变入口网段，请在旧站停写前重新准备，不能只改 IP 而不改可信代理。
- 备份包括 PostgreSQL 两个逻辑库、角色、文件、配置和两份 Redis 快照。`verify-backup` 使用原 PostgreSQL 镜像在**无网络、全新卷**中实际恢复两个库并输出统计，结束即删除演练实例；不启动网关、通知或调额。比较用户、令牌、消费、监控库迁移等结果。在线快照不保证跨库同一时刻，下一步需再备份一次。
- 原证书如果是链接，还要另备真实文件。备份和迁移批次包含敏感数据，目录 700、文件 600；不要提交、上传到公开仓库或打进镜像。

### 3. 停写、交接和切换

先在旧站阻止新请求，确认没有仍在生成、扣款或上传的任务。以下以**专属系统 Nginx**为例。每段遇错就停，入口仍未开放时按[回退](#回退)处理。

```bash
cd "$ROOT"
systemctl stop nginx
docker compose -f docker-compose.yml stop statistics image-studio chat
docker compose -f docker-compose.yml stop new-api
# PostgreSQL、两个 Redis 仍在运行
"$KIT/migrate" capture "$ROOT" "$BATCH"
"$KIT/migrate" backup "$ROOT" "$SAVE/final"
(cd "$SAVE/final" && sha256sum -c --quiet SHA256SUMS)
```

`capture` 校验暂存配置与现场是否一致；旧三池还在运行时拒绝封存。记录旧密钥、模型规则、回执摘要、状态与绝对到期时间，不重放请求。封存后不要继续向旧应用写入。若要恢复旧站接流量，下次切换必须重新生成批次。

```bash
# 完整保留旧配置和原始持久数据，不能使用 down -v。
docker compose -f docker-compose.yml down
mkdir "$SAVE/old"
mv .env docker-compose.yml config install "$SAVE/old/"
cp -a "$BATCH/site/." "$ROOT/"
mkdir -p backups
test -s data/postgres/PG_VERSION
./ctl compose config -q
./ctl compose run --no-deps --rm -T nginx -t </dev/null
./ctl compose up -d --no-build --pull never --wait postgres redis new-api
"$KIT/migrate" forward "$ROOT" "$BATCH"
./ctl compose up -d --no-build --pull never --wait cockpit
./ctl compose up -d --no-deps --no-build --pull never --wait nginx
./ctl check
```

`forward` 只连接监控库执行新版迁移和交接，核对数据库实例与暂存主密钥；读原凭据、按用途重加密、校验归属和回读结果，导入旧模型规则和未过期回执。不签发新凭据，不改 New API 余额、令牌、用户或定时规则。原业务目录继续使用。

**中断后续作：** 已封存就不要重跑 `capture`。如果容器已停止而配置还没移动，先核对新旧文件实际位置，仅完成缺少的一步。`forward` 中断或回执不确定时，保持新旧应用均停止，原批次、原主密钥再次执行 `forward`；已完成部分不重复转换。若提示身份、权限、密钥或回执冲突，停下核查，不要忽略错误或生成新密钥。没有成功交接前不能直接启动新版 Cockpit。

### 4. 验收与收尾

- 检查 HTTP、TLS 证书、登录、余额、明细、Excel、令牌列表、管理权限、会话附件、模型可见性与配置。核对用户和渠道累计用量、原日志及回执；流量恢复后要区分新增消费。不要通过重复发起计费请求验证。
- 只有一个 Cockpit 调度实例。聊天目录仍应为原实例，上传与下载正常。检查通知和调额既没有遗漏也未重复执行。确认 Nginx 的解析会跟随应用 IP 变化，再调整自动续证目标。
- 专属旧 Nginx 确认由容器接管后 `systemctl disable nginx`，防止重启抢占端口。原系统配置和证书先放入回退备份，不要卸载其他服务的依赖。
- 把 `$SAVE` 移入 `backups/` 的独立批次，或保存在受控的外部备份目录，记下新位置。回退期内保留原入口配置、旧数据、回执、镜像和工具。旧 Redis 数据目录只能在停止且核对备份后归档。封存历史配置、数据库转储、定制源码与日志；新站不再依赖 `source/`、`install/`、`releases/`、`rollouts/`、根目录 `.env` 和版本 JSON。
- 清旧镜像前对照 `docker ps -a --no-trunc`、`docker image ls --digests`、回退清单和其他项目。只用 `docker image rm 具体仓库:旧标签`，不使用 `-f` 或全机 prune。共享构建缓存无法归属时暂留。

## 同机两个旧项目合并

适用：同一台机器上，一个 Compose 项目是 New API、PostgreSQL、Redis，另一个是旧版 Cockpit 三池及回执 Redis。两个业务库在同一个 PostgreSQL 容器里，原网关用 `./data`，旧 Cockpit 用 `./data/chat`，PostgreSQL 挂载 `/var/lib/postgresql/data`。要保留独立运维、网关在另一台机器，或入口还服务其他网站，改用[独立接入](#旧版独立接入实例)。

**准备。** 按[下载并校验](deployment.md#2-下载并校验)拿到 `KIT`，遵循[只读盘点](#1-只读盘点)的停机和端口检查。需 Docker Compose 2.30+、`diff`、`find`，可用空间须能另外存下完整的 PostgreSQL 数据卷、文件副本和两次备份。以下用 root Bash，路径须在同一文件系统；`OLD` 可在 `ROOT` 内。网关使用 `docker-compose.yml`，Cockpit 自动合并该目录的标准 override。遇到任何错误先停下核对。

```bash
set -euo pipefail
umask 077
ROOT=/root/new-api
OLD=/root/new-api-cockpit  # 按现场改，也可能是 /root/new-api/cockpit
SAVE=$(mktemp -d /root/cockpit-migration.XXXXXXXX)
BATCH="$SAVE/handoff"
old_gateway() { (cd "$ROOT"; docker compose -f docker-compose.yml "$@"); }
old_app() { (cd "$OLD"; docker compose --profile chat "$@"); }
old_gateway ps
old_app ps
docker pull "$(awk '$1=="image:"{print $2;exit}' "$KIT/cockpit.yml")"
docker pull "$(awk '/^  nginx:/{n=1} n && $1=="image:"{print $2;exit}' "$KIT/docker-compose.yml")"
"$KIT/migrate" prepare-pair "$ROOT" "$BATCH" "$OLD" \
  --mode redirect --host api.example.com \
  --cert /path/to/fullchain.pem --key /path/to/privkey.key --subnet 172.28.242.0/24
"$KIT/migrate" backup "$ROOT" "$SAVE/online" --pair "$BATCH"
"$KIT/verify-backup" "$SAVE/online"
tar -C /etc -czf "$SAVE/old-nginx.tar.gz" nginx
tar -tzf "$SAVE/old-nginx.tar.gz" >/dev/null
```

- 核对三个底座镜像 ID、端口、网络、原站的限流和登录策略。示例仅由 Nginx 发布 80 和 443，不保留 3000 等直连入口。按原站证书填写域名和文件，提前处理续证。保管 `SAVE`、原两个路径和本批次生成的密钥。
- 原网关有固定 `SESSION_SECRET` 但未设置 `CRYPTO_SECRET` 时，按 rc.52 原来的有效值保留。若连会话密钥也未固定，先确认重启会使旧会话、临时签名链接等失效。仅在接受后，用**新批次**在 `"$OLD"` 和 `--mode` 之间加 `--accept-session-reset`。不要用这个参数替换遗失的固定密钥。
- 预检按实际库名、用户名、模型文件和运行容器准备配置，不会替换底座版本。检测到外部库、非默认 Redis 库、额外挂载或运行配置差异时，先核实是否符合迁移条件。若旧网关使用未持久化的 Redis，提前确认回退时能从快照还原。

**停写与冷复制。** 停止专属入口，排空长请求和定时写入，确认没有其他入口继续写库。先 `stop`，此时不要 `down`，脚本还需要原容器识别数据卷。

```bash
systemctl stop nginx
old_app stop statistics image-studio chat
old_gateway stop new-api
"$KIT/migrate" capture "$ROOT" "$BATCH"
"$KIT/migrate" backup "$ROOT" "$SAVE/final" --pair "$BATCH"
old_app stop
old_gateway stop
"$KIT/migrate" stage-data "$ROOT" "$BATCH" "$SAVE/final"
```

`stage-data` 拒绝在线快照及未正常关机的 PGDATA，只读挂载原卷，核对集群 ID 并逐文件比较副本。如果有外置表空间、链接或其他服务也写该卷，不要使用此流程。缓存快照在断网临时容器中转换为 AOF，移走 RDB 后再次加载校验。两套原目录和原卷此时仍未改动。

**启用。** 切换前可先完整恢复最终备份：`"$KIT/verify-backup" "$SAVE/final"`。保留回退目录，严禁 `down -v`。

```bash
cd /root
old_app down
old_gateway down
case "$OLD" in "$ROOT"/*) ;; *) mv "$OLD" "$SAVE/old-cockpit";; esac
mv "$ROOT" "$SAVE/old-gateway"
mv "$BATCH/site" "$ROOT"
cd "$ROOT"
./ctl compose config -q
./ctl compose run --no-deps --rm -T nginx -t </dev/null
./ctl compose up -d --no-build --pull never --wait postgres redis new-api
"$KIT/migrate" forward "$ROOT" "$BATCH"
./ctl compose up -d --no-build --pull never --wait cockpit
./ctl compose up -d --no-deps --no-build --pull never --wait nginx
./ctl check
```

按[验收与收尾](#4-验收与收尾)核对数据、入口和备份。原 Git 仓库、未提交修改和单独的旧日志随旧目录保留，不要在新目录重新克隆或直接删除原卷。

**双项目回退**：冷复制完成前原目录和原卷未变，可直接重新启动旧容器。已换目录但尚未接入任何新写入时，停新版入口、应用池与网关，保留新版数据和检查点，`./ctl compose down` 后移走新版目录，把 `old-gateway` 和独立的 `old-cockpit` 放回原路径。确认原命名卷仍在、旧缓存已恢复，启动原数据库和两个 Redis，核对集群及回执，再启动两套旧应用和原 Nginx。若已接入流量或产生定时写入，**不能直接启动旧卷**：先停写、备份和执行[逆向交接](#回退)，把当前数据库、缓存、聊天和上传数据一并迁回，核对新增消费及回执后再切入口。

## 旧版独立接入实例

旧网关、数据库、入口均由外部管理时，不需要停 New API。以下适用于旧目录中 `docker-compose.yml` 管理的 `statistics`、`image-studio`、可选 `chat` 和专用 `image-studio-receipts`。非标准 Redis 地址、定制挂载或旧监控库未配置的，先单独核对。

1. 按[已有系统接入](existing-installation.md#2-生成接入配置)在**另一个新目录**完成 `attach`，先不填两个空密码字段，不要启动。根据原网络、端口和代理选好新项目名。若旧站使用同一项目名，要更换新项目名，不能让两个 Compose 误认为同一项目。
2. 备份旧配置、源库、监控库、角色、回执数据和文件。按旧站方式停写，**保留停止的旧容器**。独立接入工具从原容器读取已生效连接参数，不从安装示例猜测。

```bash
OLD=/root/old-cockpit
NEW=/root/new-api-cockpit
SAVE=$(mktemp -d /root/cockpit-external.XXXXXXXX)
BATCH="$SAVE/handoff"
cd "$OLD"
docker compose --profile chat -f docker-compose.yml stop statistics image-studio chat
if test -d data/chat; then cp -a data/chat/. "$NEW/data/chat/"; fi
"$KIT/migrate" external "$OLD" "$BATCH" "$NEW"
"$KIT/migrate" forward "$NEW" "$BATCH"
cd "$NEW"
./ctl up
./ctl check
```

3. 校验原监控库、密钥与挂载、三个回环端口和入口路由。新旧服务不得同时接单。旧回执 Redis 可以先停用，保留原卷。回退时停新版，先 `migrate reverse "$NEW" "$BATCH"`，再用原项目启动旧回执服务，执行 `migrate return-receipts "$OLD" "$BATCH"`。交回最新聊天目录和删除标记，再启动旧应用。不要回放计费请求。

## 全量安装实例的更新

仅适用于已经使用单容器结构的实例。**不提供自动升级**。下载目标版本安装包并校验，先在隔离环境确认增量迁移和回退条件。以只更新 Cockpit 为例：

```bash
cd /root/new-api
./ctl backup
docker pull "$(awk '$1=="image:" {print $2;exit}' "$KIT/cockpit.yml")"
"$KIT/ctl" package-check
# 确认定制端口、网络、挂载和资源限制已带到新模板，再替换。
install -m 755 "$KIT/ctl" ./ctl
install -m 600 "$KIT/cockpit.yml" ./cockpit.yml
./ctl compose config -q
./ctl compose up -d --no-deps --no-build --pull never --wait cockpit
./ctl check
```

只更新 Cockpit 不会覆盖现有 Nginx 配置。升级时按[代理缓冲和响应压缩](deployment.md#7-nginx-入口与换证)核对：关闭响应缓冲，保留请求缓冲，全站开启 gzip（含 JSON 和 SSE）。旧站若有 `gzip off;`，在原处替换并核对下层路由的覆盖项，保留原端口、域名、证书和定制路由。改后执行 `./ctl nginx-test && ./ctl nginx-reload`。使用[外部 Nginx](existing-installation.md#4-配合-nginx) 时在原站检查和重载。

独立接入实例要保留 `cockpit.yml` 中的外部网络、项目名和端口，不能用全量模板直接覆盖。只更新官方 New API 时，另按其发行说明和兼容范围评估网关迁移；不要顺带更新 PostgreSQL 或 Redis，尤其不能直接切换 PostgreSQL 大版本。

## 备份与恢复

```bash
cd /root/new-api
./ctl backup
# 将批次名替换为上面的输出
"$KIT/verify-backup" /root/new-api/backups/批次名
```

`SHA256SUMS` 最后生成；缺失、校验失败的批次不得用于恢复。`databases` 按源库、监控库顺序记录实际库名，`database/` 是数据库逻辑转储，`private/` 内含角色和密钥，`site.tar.gz` 是部署文件，`files.tar.gz` 是聊天与网关本地数据，`redis.rdb` 是缓存快照。旧站还会有 `receipts.rdb`。双项目旧站的两套 Compose 和配置在 `private/`，聊天文件在 `chat.tar.gz`，没有单独的 `site.tar.gz`。备份后分开加密托管；验证时临时放回同一批次的完整文件。运行中直接复制 PGDATA 不是数据库备份。

灾难恢复必须先隔离入口，保留故障现场，使用同一 PostgreSQL 大版本的**全新空实例**，先还原角色，再按 `verify-backup` 的方式用 `pg_restore --create --exit-on-error` 还原库和所有者，恢复同一代密钥、聊天数据和删除标记。Redis 开启 AOF 时不能把旧 RDB 直接塞进现有 AOF 目录。先在空目录验证持久化，核对快照后的请求、计费和已执行的任务。校验通过再决定切换，不将旧缓存盖到仍在写入的站点。

## 回退

**仅配置改错、程序版本没变**：`./ctl rollback 批次名 nginx`（或 `cockpit`、`new-api`）。工具核对校验和、数据库集群、密钥与部署文件，只恢复指定服务的一份普通配置。证书和密钥不自动恢复。升级回退不是这个命令。

**七服务旧站回退**：以下假设 `SAVE`、`BATCH`、`KIT` 仍指向该批次，旧站的 `data/image-studio-receipts` 和当前业务数据均保留。若已把旧回执目录归档，须先恢复到原位置和属主。若旧版要用的 URL、渠道规则或聊天格式已变，先核对兼容性并保持对应功能停用。

```bash
cd "$ROOT"
./ctl compose stop nginx cockpit
# 仅在 forward 已提交时执行；若状态不明确，先停写并用同一批次重新核对 forward。
"$KIT/migrate" reverse "$ROOT" "$BATCH"
./ctl compose down
mkdir "$SAVE/retired"
mv cockpit.yml ctl docker-compose.yml config "$SAVE/retired/"
mv "$SAVE/old"/{.env,docker-compose.yml,config,install} .
docker compose -f docker-compose.yml up -d --wait --no-build --pull never new-api image-studio-receipts
"$KIT/migrate" return-receipts "$ROOT" "$BATCH"
docker compose -f docker-compose.yml up -d --wait --no-build --pull never
# 确认原系统入口配置和证书已恢复
nginx -t && systemctl enable --now nginx
```

`reverse` 在监控库内按原密钥反向转换当前凭据，并交出包括切换后新产生的有效图片回执。中断可用原批次重复执行；回执未确认返回前不能重启旧图片池。已经回退的批次不能再用来正向升级。新站上的新模型设置仍保留在库中，旧版不识别这些设置。若还未执行 `forward`，旧凭据和回执仍在，恢复原部署文件和容器即可，不要强行反向转换。

**正常切版不还原旧全库。** 不能覆盖新日志、余额、通知记录、已执行的调额或删除过的附件。旧版不认识新增字段、事件或回执时，先停相应功能，再查明兼容性。

## 数据库迁移

Web 身份在应用启动前按序执行 `migrations/*.sql`，仅写监控库；网页请求不做 DDL。启动失败不放行三池，先核对监控账号、权限和旧密钥。不要删除或手工重编号 `schema_migrations`。

| 迁移 | 用途 |
| --- | --- |
| 019 | 实例 UUID、密钥版本和校验值。原 `COCKPIT_PAT_SOURCE_INSTANCE_ID` 入库；原 `NOTIFICATION_ENCRYPTION_KEY` 和 `COCKPIT_PAT_ENCRYPTION_KEY` 只在离线交接中使用，由一把主密钥分用途派生 |
| 020 | 图片派发回执；仅保存摘要、归属、状态和起止/到期时间。不会保存提示词、图片或 KEY |
| 021 | 原模型配置和用户/站点参数。原有渠道绑定、映射及安全限制保留；运行不再读取能力 JSON |

原 `SESSION_SECRET` 和 `CRYPTO_SECRET` 归 New API 独立使用，迁移保留实际值。`CHAT_INSTANCE_ID` 从原 `data/chat/实例目录/storage.json` 恢复；遇到多实例、标记缺失或不匹配就停止核对。账号、密钥、上下文、预算和消费记录不会因为删除旧配置文件而自行恢复，必须先完成交接。

## 旧版人民币设置

升级前备份监控库，记下各账本的总额度、报警阈值和定时调额规则。停止旧网页池及调度进程，再启动新版；不要同时运行两版调度。核对 New API 的每美元额度和美元兑人民币汇率。

- 网页池启动时先执行 015（增加规则币种字段），再执行 016。**用镜像自带的启动入口，不要单独执行 016 的 SQL 或手工登记迁移号**。预算换算需要由启动程序只读获取 New API 的站点配置。
- 原来手填的预算、阈值一律按人民币还原。例：旧预算 100，汇率 6.8，升级后显示 ¥100，切到 USD 约 $14.71。每个账本各自换算并写入设置审计，已有消费、月度归档和实际扣费不变。
- 旧版定时规则按最初填写的人民币金额保存，保留启用状态、周期、用户组和下次执行时间。从下一次执行起按当时站点配置折算；不会补发、重扣或改写已执行的批次。
- 已试升的站点以本库 `015_schedule_currency.sql` 的登记时间为界。之后编辑过的账本设置或规则整条保留，已有币种的规则不重新换算。重复启动不会再次迁移。
- 如果旧预算或阈值无法换算，启动事务回滚。检查源库只读连接、`QuotaPerUnit` 和 `USDExchangeRate` 后重启。升级后核对 `016_legacy_cny.sql` 已登记，并在页面切到 RMB 核对旧值。不需要改 New API 镜像、用户余额或 KEY 限额。

## 附件删除与数据恢复

上传附件删除后，`control/` 中的删除标记和原件删除状态必须保留；历史继续显示文件名及“已删除”，不能再下载或引用。上下文缓存也不能绕过删除标记重新读取附件。

一般代码回退只恢复镜像、源码及配套配置，不恢复聊天数据、删除标记、回执或账单。不要为了回退页面恢复整个旧 `data/chat`：这会丢失新聊天，并可能使已经删除的附件重新出现。确需灾难恢复时，先停写、另备当前数据，再核对备份后的删除记录与新增事件；旧版本不能识别删除标记时，保持聊天关闭，不能直接接流量。

## 文档与 VS Code 插件

镜像包含插件安装包，在“文档 → 辅助工具”下载，并从 VSIX 覆盖安装。页面显示的是当前镜像内的版本和校验值，不会自动安装到用户 VS Code。模型使用、辅助工具、API 文档为三个平级入口，旧 MCP 书签会转到辅助工具；API 文档仍限管理员。

插件直接连接 New API。0.4.4 区分写入回执与后续查询结果，列表刷新失败不等于修改失败。单独升级[插件](tools.md)无需数据库迁移或 Nginx 改动。

## 历史核对与归档更新（迁移 017）

网页池启动时在监控库增加审核签名表和修改记录表。无需修改源库、New API 镜像或部署密钥。确认所有网页副本升级完成后再打开历史核对；升级前的单账本预览不能用于更新。先备份监控库并在隔离库验证可恢复，再核对分渠道金额。相同金额不写入，缺失和调低需先线下对账。

回退旧镜像时保留新增的表，避免丢失审核记录。回退程序不会反向修改归档；需要恢复数据时按修改编号对照备份，先在隔离环境核对，不能借此重放额度请求或通知。

## 通知回执（迁移 018）

升级前等待正在投递的通知结束。网页池启动时保留原渠道配置和报警，给已有报警分配事件编号，不向外发送消息。监控库可用以下只读查询检查这两次迁移。应返回两行，三个表名均非空，不需要读取签名内容。

```sql
SELECT version, to_regclass('balance_history_seal') AS seal,
       to_regclass('balance_history_revisions') AS revisions,
       to_regclass('notification_deliveries') AS deliveries
FROM schema_migrations
WHERE version IN ('017_history_review.sql', '018_notification_receipts.sql')
ORDER BY version;
```

同一报警事件每个渠道只认领一次。发现 `unknown` 时，先核实接收端是否收到；不要删除回执、手动更新运行日期或点击铃铛来补发。点击铃铛会触发一次新的检查，余额仍低时可能再次通知。旧版本不识别投递回执，回退前停掉新版定时器并核对当天检查和[各渠道结果](notifications.md#发送时机)。
