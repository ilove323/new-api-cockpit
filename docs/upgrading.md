# 升级、备份与回退

首次升级到包含迁移 016 的版本，先核对[旧版人民币设置](#旧版人民币设置)，再启动新版。
从 016 升级时，新增的是[归档核对](#历史核对与归档更新迁移-017)和[通知回执](#通知回执迁移-018)。两项均只改监控库，不要求更换 New API、PostgreSQL 或 Redis。

升级同时更新 `statistics` 页面/调度池和 `image-studio` 图片请求池；启用聊天的实例还需更新 `chat` 池。所有 Cockpit 池使用同一版本镜像。
独立的 `image-studio-receipts` Redis 保留原容器和持久卷。本文适用于源码或配套发布镜像。
当前运行结构见[架构说明](architecture.md)，参数与探活见[部署](deployment.md)。

上述两池流程用于[接入已有 New API](existing-installation.md)的默认 Compose。
如果是 `/root/new-api` 的七服务全量实例，先按下一节处理；不要把源码目录的 Compose 或发布模板覆盖到实例根目录。

托管 PAT 需要监控迁移 013/014 和同版本源库函数/回执结构，见[用户 PAT 与源库授权](#用户-pat-与源库授权)。
版本差异查阅目标 [GitHub Release](https://github.com/ilove323/new-api-cockpit/releases)，本文只说明升级操作。

## 全量安装实例的更新

本节仅适用于[全量部署手册](deployment.md)创建的七服务实例。命令在 `/root/new-api` 执行，而不是 `source/`。
保留实例根目录的 Compose、项目名、`.env`、整个 `config/`、instance ID 和数据目录；不能再次运行 `init-config.py`、管理员初始化或首次建库脚本。

1. 记录当前 Release 标签及三个 Cockpit 池的镜像，给旧镜像保留单独回退标签。预先核对两个数据库、角色/权限、私有配置及聊天的备份计划。
2. 选择已正式发布的目标版本，下载同版本安装包及校验文件到 `releases/` 的独立目录，校验后先解包到暂存目录，不覆盖正在使用的 `install/`。核对 Compose、角色环境文件、能力文件和迁移差异；预先拉取同版本 GHCR 镜像，不修改基础组件版本。源码实例的获取和构建另见[源码实例更新](deployment-source.md#源码实例的更新)。
3. 在明确的维护窗口排空图片、聊天及管理操作，再停止 `statistics image-studio chat`；不停止或清理 New API、PostgreSQL、两套 Redis。停止写入后备份整个 `data/chat` 和私有配置，并完成数据库 dump；下方示例备份必须非空且能列出内容。
4. 按核对后的差异更新公开安装文件与运行 Compose，将 `.env` 中唯一的 `COCKPIT_IMAGE` 更新为新版本，保留其他参数与密钥并记录新标签。仅用 `--no-build --pull never --no-deps` 重建 `statistics image-studio chat`。先等网页池自动迁移并健康，再启动图片和聊天池。不要运行无服务名的 `down` 或 `up --force-recreate` 波及基础组件。
5. 按[最小验收](deployment.md#9-登录与验收)核对登录、迁移和数据保留。聊天回退受本文末尾的事件格式兼容限制；不能用恢复旧备份无提示覆盖升级后新增数据。

数据库备份示例（`STAMP` 和备份目录在同一片段中建立）：

```bash
cd /root/new-api
umask 077
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
install -d -m 700 "backups/$STAMP"
docker compose exec -T postgres pg_dump -U newapi_owner -Fc new_api > "backups/$STAMP/new-api.dump"
docker compose exec -T postgres pg_dump -U cockpit_monitor -Fc new_api_cockpit > "backups/$STAMP/cockpit.dump"
docker compose exec -T postgres pg_dumpall -U postgres --roles-only > "backups/$STAMP/roles.sql"
test -s "backups/$STAMP/new-api.dump" && test -s "backups/$STAMP/cockpit.dump"
docker compose exec -T postgres pg_restore -l < "backups/$STAMP/new-api.dump" > "backups/$STAMP/new-api.contents.txt"
docker compose exec -T postgres pg_restore -l < "backups/$STAMP/cockpit.dump" > "backups/$STAMP/cockpit.contents.txt"
```

角色备份含密码哈希，必须与配置备份同样保护，不写入公共日志或提交到 Git。上面没有备份聊天、配置和 Redis，不能把数据库 dump 当作完整实例备份。
恢复监控库只影响监控库，不自动撤销已经发生的 New API 配额/KEY 操作或模型费用；恢复源库也必须另行评估业务影响并取得授权。

## 升级前检查

- 记录当前版本或 Git 提交、所有已启用 Cockpit 池的镜像 ID/tag/digest、Compose 和私有 override；给旧镜像保留独立的回退标签，避免源码构建覆盖同名 tag。
- 备份独立监控库、源库签发回执、`.env`、通知与 PAT 加密密钥，保存在仓库外的受限目录。
- 核对 New API 查询账号能读取[兼容范围](compatibility.md)中的字段；配额操作需可访问管理 API。
- 确认 New API 支持当前登录协议，浏览器入口同源，后台内部地址可用，见[登录与会话](authentication.md)。
- 更新应用镜像时同时使用配套 Compose，不把当前源码模板与不包含该实现的发布镜像混用。
- 备份图片协议文件，确认回执 Redis 健康且持久卷仍在。缺少图片池时，先按[图片池部署](existing-installation.md#生图工作站请求池)准备配置、权限与回执服务。
- 本文只替换 Cockpit 应用服务，不对 New API、PostgreSQL 或 Redis 项目执行 `down`，不清理回执或业务数据。

备份监控库（示例库名为 `new_api_cockpit`，应按自己的配置核对）：

```bash
umask 077
docker exec <PostgreSQL容器名> sh -lc \
  'pg_dump -U "$POSTGRES_USER" -Fc new_api_cockpit' > /安全备份目录/monitor.dump

docker exec -i <PostgreSQL容器名> pg_restore -l \
  < /安全备份目录/monitor.dump > /安全备份目录/monitor.contents.txt
```

确认备份非空并能列出内容，再继续升级。New API 原库按其自身备份策略单独备份，
不要将监控库恢复操作用于原库。通知加密密钥与数据库备份缺一不可。

保留现有数据库、角色、`.env`、连接串与 Compose 项目名。
需要固定项目名时使用 `COMPOSE_PROJECT_NAME` 或 `docker compose -p <现有项目名>`。
保持 `statistics`、`image-studio`、已启用的 `chat` 和 `image-studio-receipts` 的服务名与项目名，避免产生另一组容器或新的回执卷。

## 准备与切换

核对目标镜像内的 VS Code 插件版本；插件独立连接 New API，按需从镜像内下载 VSIX 覆盖安装，既有连接和刷新等待时间保留。
宿主机的 Nginx 不会随镜像更新。旧版有智力测试生成和预览的独立 location 时，删除这两段，让它们走网页池的通用 `/cockpit/`。把共用的连接、发送、读取超时和流式代理参数放在该站点的 `server` 层，清除各 location 里的重复覆盖。保留原域名、端口、证书、上传限制和各池的转发地址，其他站点不变。先备份、执行 `nginx -t`，通过后平滑重载。参考[站点模板](../deploy/full-stack/nginx-http.conf)与[路由片段](../nginx.conf.example)。

先准备新镜像，再停止应用，避免停机期间等待构建或下载。保留 `.env`、端口、网络、协议文件和私有 override，
不要直接覆盖环境参数。下面两种方式选一种，所有命令都在同一个实际 Compose 项目中执行。

源码项目的构建和切换步骤已移至[源码构建部署](deployment-source.md#源码实例的更新)。以下是发布镜像流程。

### 发布镜像

下载目标版本的配套配置，将 `IMAGE_TAG` 改为该正式版本后拉取镜像：

```bash
docker compose -f compose.release.yml pull statistics image-studio
docker compose -f compose.release.yml stop statistics image-studio
docker compose -f compose.release.yml up -d --no-deps --pull never statistics image-studio
docker compose -f compose.release.yml ps
docker compose -f compose.release.yml logs --tail=100 statistics image-studio
```

私有 override 必须在构建、停止和启动命令中始终使用；固定了镜像的 override 也要同步更新所有已启用的 Cockpit 池。
已启用可选聊天池时，以上命令须使用原有 `--profile chat` 和私有 override，并把 `chat` 加入服务列表。切换时先启动 `statistics` 并确认健康，再启动 `image-studio chat`；聊天数据与 instance ID 保持不变。
`--no-deps` 保留已运行的回执 Redis，不用于尚未初始化回执服务的首次部署。

停止前确认同一监控库没有其他应用实例正在发起额度操作。Compose 按服务配置排空请求：
网页池默认 90 秒，图片池 360 秒；不要给图片池套用网页池的停止窗口。
已派发的模型请求不会在升级后续跑或重发；结果不明确时先核对 New API 日志。

## 回执 Redis 的非 root 权限变更

本段仅在目标模板将回执进程改为 `999:1000`、原数据或配置仍归 root 时使用；普通应用升级不要重启 Redis。
先核对镜像的 Redis UID/GID、实际 Compose 挂载和属主，不要把本文路径套到另一套实例。

1. 在维护窗口排空并停止图片池，再停止**回执**服务；保留原项目名、原卷及所有 AOF 文件。禁止 `down -v` 或清空目录。
2. 在停止写入后备份整个回执目录/卷以及配置，保留原属主与权限，确认备份可读；不要只备份 AOF 的某一个文件。
3. 全量实例的绑定目录为 `data/image-studio-receipts`，配置为 `config/image-studio-receipts.conf`。确认都不是软链接，目录及既有文件归 `999:1000`，顶层目录为 `0700`，配置归同一用户且为 `0400`。不要将配置改为所有用户可读，也不要改写原密码。
4. 命名卷实例应先确认原卷名，只在停止的原卷内修正属主；不要创建新卷替换旧回执。卷内旧 AOF 的可读写权限也必须匹配运行用户。
5. 按新模板只启动回执服务，确认健康且能读取旧数据，再重新创建图片池进程。回执 Redis 重启后，旧图片进程会因 epoch 改变停止派发，不能只重启 Redis 而继续使用旧进程。
6. 权限调整失败时保持图片池停止，按记录恢复配置、属主和旧模板；不删除回执来“恢复”。

全量实例的缓存 `redis` 属于 New API 基础组件；若它也需要修正权限，须单独安排 New API 维护，不能顺带用回执服务的重启步骤处理。

## 用户 PAT 与源库授权

1. 备份监控库、源库及签发回执，单独保管 PAT 加密密钥。保留网页池已有 `COCKPIT_PAT_SOURCE_INSTANCE_ID` 和 `COCKPIT_PAT_ENCRYPTION_KEY`；仅首次缺失时补齐，不生成替代值。
2. 核对 New API 已提供 `user_access_tokens` 和 scoped `nap_` PAT。新装模板使用已验证的 rc.47 基线；已有实例保留固定的 `NEW_API_IMAGE`，需升级 New API 时单独评估，不随 Cockpit 更新而替换。
3. 在停写并备份后，由源库表所有者安装目标镜像配套的 [source_pat_function.sql](../sql/source_pat_function.sql)。即使已有 v2，也须更新同版本函数及 `issued_scopes` 回执列；只换镜像或运行监控迁移不够。
4. 核对查询角色具有 PAT 四列 SELECT 和 v2 函数 EXECUTE，不授予 PAT/回执表直接写权限。按[最小授权](users.md#安装补建函数与最小权限)处理实际角色名。
5. 启动网页池，确认监控迁移 013、014 已完成。既有密文无需重新登记；管理员缺失 PAT 与其他 owner 一样自动补建，不要求手动绑定。

托管 PAT 的完整个人权限档可在原回执和令牌完整一致时，按当前管理员角色原位补齐 `user:read/write`，明文、哈希和代次不变。
已撤销、缩权或 blocked 凭据不修复；入站和显式登记 PAT 不自动扩权。完整策略与状态处理见[用户 PAT](users.md#使用所属用户-pat)。

回退前确认旧镜像能读取当前权限档和密文格式。应用回退不自动恢复数据库或删除签发回执，不能通过重置密钥、删除记录或恢复旧库来强制重签。

## 旧版人民币设置

升级前备份监控库，记下各账本的总额度、报警阈值和定时调额规则。停止旧网页池及调度进程，再启动新版；不要同时运行两版调度。核对 New API 的每美元额度和美元兑人民币汇率。

- 网页池启动时先执行 015（增加规则币种字段），再执行 016。**用镜像自带的启动入口，不要单独执行 016 的 SQL 或手工登记迁移号**。预算换算需要由启动程序只读获取 New API 的站点配置。
- 原来手填的预算、阈值一律按人民币还原。例：旧预算 100，汇率 6.8，升级后显示 ¥100，切到 USD 约 $14.71。每个账本各自换算并写入设置审计，已有消费、月度归档和实际扣费不变。
- 旧版定时规则按最初填写的人民币金额保存，保留启用状态、周期、用户组和下次执行时间。从下一次执行起按当时站点配置折算；不会补发、重扣或改写已执行的批次。
- 已试升的站点以本库 `015_schedule_currency.sql` 的登记时间为界。之后编辑过的账本设置或规则整条保留，已有币种的规则不重新换算。重复启动不会再次迁移。
- 如果旧预算或阈值无法换算，启动事务回滚。检查源库只读连接、`QuotaPerUnit` 和 `USDExchangeRate` 后重启。升级后核对 `016_legacy_cny.sql` 已登记，并在页面切到 RMB 核对旧值。不需要改 New API 镜像、用户余额或 KEY 限额。

## 数据库迁移

`MONITOR_DATABASE_URL` 必须指向独立监控库。
网页池入口在启动前应用 `migrations/` 中尚未执行的脚本，按编号顺序处理；图片池不执行迁移。
迁移 017 增加历史归档预览签名和修正记录；018 增加通知事件与投递回执。仅修改 Cockpit 监控库，沿用现有通知设置，不需要给 New API 增加权限。不要并行运行新旧两版定时器或用回滚镜像重放未确认的通知。

`schema_migrations` 保存文件名，已登记的脚本不会重复执行；本分支包含迁移 `001`～`018`，实际以目标安装包的 `install/migrations.txt` 为准。
迁移在事务和数据库锁内运行，失败回滚且不登记版本，也不启动网页进程。

正常页面/API 请求不执行 DDL，仅在必要时检查迁移版本。
不要为了应用迁移清空预算、归档、通知配置、规则或执行记录；不要把 SQL 执行到 New API 原库。
迁移文件不得删除、改号或修改已发布脚本；新增结构使用下一编号。
迁移只更新监控库，不改 New API 原库、费用归档或用户额度。已有预算、通知配置和规则应保留；回退前核对目标镜像与现有结构的兼容性，见[回退](#回退)。
当前表及用途见[数据库职责](architecture.md#数据库职责)。

非 Docker 部署使用统一入口，自动应用迁移和 Gunicorn 生命周期配置：

```bash
python -m new_api_cockpit.runtime gunicorn --bind 127.0.0.1:8000 new_api_cockpit.app:app
```

`python -m new_api_cockpit.runtime` 不带命令时仅执行迁移，不启动网页或定时器。
如使用自定义 Gunicorn 配置，须引入[定时器生命周期钩子](quota.md#部署与数据库)。

## 升级后验证

- 所有已启用 Cockpit 池使用同一目标镜像且均健康，回执 Redis 保持健康；没有重复项目或意外启动的调度实例。
- 网页池 `http://127.0.0.1:8091/healthz` 返回 `200`，两种定时器就绪；图片池 `http://127.0.0.1:8092/healthz` 返回 `200`，`receipts_ready` 为 `true`。已启用聊天池时，`http://127.0.0.1:8093/healthz` 也应返回 `200`，并验证聊天页可输入消息、附件可选、历史及输出下载可用。端口不同的安装按实际配置检查。
- 刷新页面并重新查询用量，确认日志倍率分行、Token 和消费金额。选取已结算的区间，分别下载整个账本和筛选明细，核对两份表的金额均为人民币，筛选结果包含其他页。临时报表详情有效期为 15 分钟，旧快照打不开时重新查询，无需清理数据库。
- 核对迁移版本、已归档月份、预算、通知配置和配额规则仍在；验证网页及 API 认证没有被放开。
- 配额执行结果在 `/cockpit/operations/` 核对；探活和普通页面访问不会发额度。
- 如需验证通知，管理员明确点击“发送测试消息”；不要用增减真实用户额度测试部署。
- 确认 Nginx 保留 `/cockpit/` 前缀、原域名和端口；图片生成/编辑两个精确路径走图片池，聊天 API（含 SSE、附件上传/下载）走聊天池，其他请求走网页池。管理页面与 API 文档要求管理员，三个模型工具页允许普通用户登录访问；聊天外的业务 API 也可通过管理员 PAT 调用。
  未登录时可加载登录页和静态资源，业务请求仍受保护。外部调用的路径与确认头按 [API 参考](api.md) 核对。

首次渠道同步会进行一次完整渠道发现，之后只同步当前目录；显式发现命令及快照清理机制
见[性能机制](performance.md)。展示快照不是历史账单，不能用它替代归档验证。

重启会暂时停止两种定时器。余额启动安排未来的 10:00，不立即报警；
配额按已有到期窗口处理，错过周期及中断/不明确请求不补发、不自动重试。

## 回退

回退到不认识币种规则的版本前，在监控库检查 `SELECT count(*) FROM quota_schedule_rules WHERE currency IS NOT NULL AND deleted_at IS NULL;`。非零时旧版无法读取这些规则，**仅停用不足以兼容**。先导出规则并核对已执行批次，保留新版本直至完成兼容处理；不要直接降级或用旧备份覆盖新审计。回退 Cockpit 不会撤销已发放的额度。

1. 按各自停止窗口排空并停止所有已启用 Cockpit 池，确认调度器不再领取任务；不停止或清理回执 Redis。
2. 恢复所有已启用 Cockpit 池的原镜像、配套 Compose 和图片协议文件，保留 `.env`、加密密钥与现有回执卷。
3. 核对该应用与现有监控结构是否兼容。回退镜像不会自动降级数据库，不能仅凭新增表就认定回退兼容；需要回退结构时恢复该版本的匹配备份。
4. 确需数据库恢复时，只恢复目标监控库，并先评估备份后新增数据的损失；不得自动覆盖业务记录或动 New API 原库。
5. 使用原项目启动所有已启用 Cockpit 池，重新验证健康、认证、归档、配置和任务状态。已经成功的额度操作不会撤销，结果未知的图片请求不会重放。

本项目没有自动降级 SQL，也不自动重放结果不明确的额度请求。
遇到迁移或外部请求不确定状态，先保留证据、备份并人工核对，不以清库或反复重发作为修复手段。

源库 PAT 补建函数单独安装与授权，见[用户管理](users.md#安装补建函数与最小权限)。
升级不批量补建 PAT，不修改已有用户和 KEY。


## 可选聊天功能的升级与回退

启用聊天前按[AI 助手配置](chat.md)准备数据目录；接入已有 New API 的聊天池需显式 `chat` profile，七服务全量实例不需要 profile。聊天数据独立于监控库迁移。

1. 升级前停止新提交，收尾在途轮次，停写后完整备份 `data/chat`（包括原生会话状态、工作窗口、个人设置及审计），保留原实例 ID。
2. 重建后核对本人聊天列表、失败和中断历史、附件及个人设置。进程内的列表缓存会自动重建，不需要清空聊天目录。
3. 回退也必须先停写。如果旧版本不识别新事件、字段或删除标记，保持聊天池停用并关闭 `CHAT_ENABLED`，不要让旧版本继续写入。断线或超时的模型请求可能已计费，回退不会撤销费用，不要自动续跑。

### 附件删除与数据恢复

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
