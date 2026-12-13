# 余额监控与数据库初始化

以下命令均在项目根目录执行。

## 分组账本与余额监控

- 顶部提供“全部”、各渠道标签、以及“未分组”标签页。标签分组直接显示 New API `channels.tag`，与消费日志的用户/令牌分组不是同一概念。
- 当前账本决定区间统计、前三个排行榜、明细、筛选选项、两种 Excel 导出、余额、报警及月度归档的范围。“全部”汇总所有渠道，不把各分组账本重复叠加。第四项“渠道分流”仅跟随查询时间，列出全站所有启用渠道。
- 齿轮中的“余额设置”属于当前账本：独立的总额度、报警阈值、起始月份和“启用余额监控”复选框。新分组默认关闭监控，未配置时仍可查看用量和导出。总额度是独立预算，不修改 New API 用户配额；“全部”的额度也不自动累加其他账本的额度。
- 齿轮中的“报警渠道 · 全局”共用通知配置。先选择渠道，再设置其“启用渠道通知”；飞书、钉钉、企业微信、邮件的开关互不影响，可以同时启用。配置不随账本切换，通知包含站点和账本名称。邮件支持 SMTP、STARTTLS、SMTPS，以及认证或匿名发信，详见[通知渠道](notifications.md)。
- 渠道列表显示 ID、名称及启用/禁用/已删除状态，不需要逐个勾选；禁用渠道仍计入消费。
- 余额 = 总额度 − 起始月份以来已归档消费 − 本月消费。不按模型现价重新计费，也不受页面时间、用户等临时筛选影响。
- 余额与警报、预算设置和历史核对分别提供 RMB / USD 切换。默认跟随 New API 站点显示币种。切换不重新查日志、不保存设置、不发送通知。
- 按月、渠道 ID 汇总消费日志（`type=2`）的原始额度。美元 = 总额度数 ÷ 本站 `QuotaPerUnit`，人民币 = 美元 × 本站 `USDExchangeRate`。例如 500000 额度、每美元 500000 额度、汇率 6.8，显示为 $1.00 或 ¥6.80。历史归档与本月都按当前站点配置展示，不代表历史汇率。汇率无效时仅显示美元，不能以人民币提交。
- 总额度和阈值可按所选币种输入，最多两位小数。切换时显示等值金额，保存用最后一次实际输入的数值和币种。未编辑的金额保持原值。若换算配置已变，重新打开设置再保存。
- 监控库按“月份 + 渠道 ID”保留原始费用。历史月份与当月均按渠道**当前归属**汇总；渠道改标签后历史账本金额随之变化，不重读历史日志，也不改动原始费用。不要把“全部”与各分组金额再相加。
- 只显示 New API 当前渠道中存在的标签；已不存在的标签隐藏且不再独立检查告警，其历史数据、额度设置仍保留。同名标签重新出现后恢复展示。“全部”和“未分组”始终显示。
- 渠道删除后保留最后同步到的标签和名称。未曾保存的历史标签无法恢复：现存渠道历史按当前标签归类，无法确定标签的历史渠道归入“未分组”。不将未知标签猜测成某上游。
- 保存余额设置时补齐起始月份至上月所需归档，不覆盖已有月份。点「核对历史消费」可查看当前账本原归档、日志重算金额及差额，以及所有受影响账本和渠道。缺少归档或日志的月份显示「—」；缺失、金额减少或归属尚未同步时，不允许覆盖。核对本身只读。
- 例如当前只看研发账本，但同月销售账本也有补录，确认前须同时核对两边。确认只更新预览列出的历史渠道金额，不会保存尚未提交的预算设置，也不改 New API 的余额或扣费。更新后核对站内余额和报警，不触发外部通知。预览 15 分钟有效；即便合计没变，渠道分摊、所属账本或相关配置变化也要重新核对。
- 源库与监控库独立，确认采用当次重新读取的日志，不冻结之后新增的请求。监控库 `balance_history_revisions` 按记录编号保留操作人及修改前后明细。定期备份监控库，尤其是批量核算前；不要单独复制或公开审核签名材料。
- 主程序内置余额定时器每天北京时间 10:00 检查所有已启用的账本；月初补齐上月归档。没有每分钟轮询，不在进程启动时立即报警。各账本分别记录每日运行状态，某个账本失败不阻断其他账本。
- 如果保存设置正占用锁，按 5、15、60、180 秒间隔重试还没拿到锁的账本；超过次数记入日志，跨天或退出时停止。完成记录按账本 ID 和北京时间日期去重。已检查、停用和业务失败的账本不参加锁重试，发送结果不确定的消息也不会随之重发。
- 点击铃铛手动检查当前账本，不占用每日定时检查。关闭该账本余额监控后不进行余额告警检查或发送通知，用量统计和导出不受影响。
- 剩余额度严格小于阈值时报警，比较使用未按页面精度舍入的账本原值。每个账本最多保留一条当前报警，下次检查恢复至阈值以上或等于阈值则删除。外发通知使用站点币种，不跟随浏览器内临时选择。
- 查询失败保留旧结果并显示失败状态，不显示为零消费。月度归档取决于原日志保留情况，无法恢复已经删除且从未归档的数据。
- 余额设置、警报、月度归档不混入用量 Excel 导出。可导出整个账本区间或当前筛选的全部明细，均为 RMB，见[统计口径](calculation.md)。

### 表结构与初始化

程序启动入口通过 `schema_migrations` 自动顺序应用未执行的迁移；正常 API 请求不执行迁移。
监控库保存账本和渠道库存、各账本预算/审计/检查状态、逐渠道月度费用与修正记录、通知配置和投递结果、
定时配额规则与执行记录，以及限时展示快照。完整表职责见[架构说明](architecture.md#数据库职责)。
账本数值列为固定精度的额度单位（1 账本单位 = 500000 quota），不代表固定的人民币或美元价格。按原始额度汇总后再换算，避免逐渠道舍入误差。旧费用归档不变。旧版手填预算和阈值在升级时按人民币换算一次，之后按站点配置显示，详见[旧版人民币设置](upgrading.md#旧版人民币设置)。
余额与配额定时器独立调度，但同属一个应用容器；余额检查时间为每天 10:00。
首次同步渠道标签后建立账本；查询历史账本金额时使用保存的逐渠道费用与当前渠道归属。
无需清空数据库。上线前备份监控库，勿把迁移 SQL 执行到 New API 原库。

### 独立数据库

额度、月度归档、报警和通知渠道配置不能写入 New API 原库。首次部署时，用 PostgreSQL
管理员一次性创建独立数据库和专用账号。先进入 PostgreSQL 容器中的 `postgres` 管理库：

```bash
docker exec -it <PostgreSQL容器名> sh -lc 'psql -U "$POSTGRES_USER" -d postgres'
```

进入 `psql` 后执行以下 SQL。将 `<random-password>` 替换为强随机密码；不要使用示例占位符：

```sql
CREATE ROLE cockpit_monitor LOGIN PASSWORD '<random-password>' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE new_api_cockpit OWNER cockpit_monitor;
REVOKE CONNECT ON DATABASE new_api_cockpit FROM PUBLIC;
GRANT CONNECT ON DATABASE new_api_cockpit TO cockpit_monitor;
```

`CREATE DATABASE` 必须在 `postgres` 等其他数据库中执行，不能先连接尚未创建的
`new_api_cockpit`。上述 SQL 用于首次创建；如果角色或数据库已经存在，不要重复执行
`CREATE ROLE` 或 `CREATE DATABASE`，应核对现有 owner 和密码。

在 `.env` 添加监控库连接串。连接串中的密码含 `@`、`:`、`/`、`#` 等特殊字符时必须 URL 编码：

```ini
MONITOR_DATABASE_URL=postgresql://cockpit_monitor:<random-password>@postgres:5432/new_api_cockpit
```

生成一次通知凭据加密密钥，并把命令输出写入同一个 `.env`。不要把密钥提交到 Git：

```bash
docker run --rm python:3.12-slim \
  python -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())'
```

```ini
NOTIFICATION_ENCRYPTION_KEY=<上一步生成的值>
```

`PG*` 仍指向 New API 原库，查询使用只读事务。`MONITOR_DATABASE_URL` 必须指向新建的独立库；服务账号不需要建库权限。新库由容器启动入口自动建表，需可创建表及读写自己拥有的表。管理员登录复用 New API 官方会话，不读取密码、不建立另一套登录账号。

首次部署按[部署手册](deployment.md)启动全部组件。已有安装补配监控库时，先备份、确认当前 Compose 的发布镜像版本和服务名，并确保数据库等依赖已运行。以下命令只重建网页池和内置定时器：

```bash
chmod 600 .env
docker compose pull statistics
docker compose up -d --no-deps --no-build --pull never statistics
docker compose ps
docker compose logs --tail=50 statistics
```

首次启动后，应用会自动创建监控表。可使用 PostgreSQL 管理员验证，正常应能看到
`balance_*`、`notification_settings`、`notification_deliveries`、`notification_feishu_settings`、
`notification_dingtalk_webhook_settings`、`notification_wecom_webhook_settings`、`notification_email_settings`、`quota_schedule_*` 表，以及
`user_management_*`、`channel_catalog_sync_state`、`report_snapshots`、`report_snapshot_rows`：

```bash
docker exec <PostgreSQL容器名> sh -lc \
  'psql -U "$POSTGRES_USER" -d new_api_cockpit -c "\\dt"'
```

Nginx 统一转发 `/cockpit/`，监控不需要新端口。未配置连接串时原统计功能照常使用，监控不可用。请将独立库与 New API 库分别纳入数据库备份。
