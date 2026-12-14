# 架构

## 运行拓扑

```text
浏览器 → Nginx（仅入口网络）
             ├─ / 及网关 API → New API → new_api 库、网关专用 Redis
             └─ /cockpit → 一个 Cockpit 容器
                        ├─ 8091 Web：页面、统计、管理、模型目录、智力测试、通知与调度
                        ├─ 8092 Image：同步生成与编辑
                        └─ 8093 Chat：聊天 API、会话、附件与个人上下文
```

全量实例由两份 Compose 组成。Nginx 只在入口网络；数据库使用单独内部网络，Redis 只和 New API 共享缓存网络。New API 与 Cockpit 独立启动，不会因为后者未就绪阻断网关。外接模式只部署 Cockpit，复用现有网络、数据库和入口。

| 进程 | 身份 | 访问范围 |
| --- | --- | --- |
| Web | 10002 | 源库查询、监控库读写、主密钥、官方管理和模型接口 |
| Image | 10003 | 必要的源库路由检查、监控库并发与回执、官方图片接口 |
| Chat | 10001 | 本人的 New API 请求，`data/chat`；不传数据库连接和主密钥 |

两个数据库可以位于同一 PostgreSQL 实例，但必须分库配置。
余额和配额调度由应用内线程运行，使用 PostgreSQL 领导锁协调多个进程。统计/调度时间边界使用北京时间；聊天事件时间为UTC。
`/cockpit/` 下包含用量统计、渠道质量、智力测试、生图工作站、用户管理、令牌管理、操作记录、模型使用、辅助工具和 API 文档，
共用顶栏与侧边栏；完整页面地址见 [README](../README.md#功能)。
业务接口统一为 `/cockpit/api/` 下的 `statistics`、`quality`、`intelligence`、`image-studio`、`chat`、`users`、`keys`、`operations`、`manual` 模块，
页面与外部程序调用同一套接口和权限，不另建一份外部管理逻辑。
部署参数见[部署](deployment.md)，视觉规范见[界面](ui.md)。

## 启动与调度

`pools.py` 在容器内管理三个 Gunicorn 主进程。只有启动器可以切换 UID、向子进程发信号。工作进程按白名单接收变量，聊天池不能读数据库、主密钥或其他角色的环境。三个池共享容器级 CPU、内存和网络，不能视为三个独立沙箱。某池主进程退出只重启该池；单次探活超时不会取消正在生成的图片。Web 定时器通过数据库领导锁协调。

模型目录来自 New API，按本人令牌授权、分组和可用路由校验。聊天池通过容器内回环接口向 Web 读取本轮目录需要的偏好，使用只在该容器生命周期内生成的内部口令。入口禁止代理此路径。图片回执用监控库短事务占位，模型请求在事务外执行。

- `runtime.py` 在启动网页前以事务和数据库锁应用监控迁移，失败则退出；正常 HTTP 请求不执行 DDL。
- 只有 Web 的 Gunicorn 子进程初始化后，`timers.py` 启动余额与配额线程；模块导入、HTTP 请求和 fork 前不启动调度连接。
- 两种定时器各自竞争 PostgreSQL 会话领导锁，同一监控库每种任务只有一个领导者。连接丢失后待命进程可接管。
- 余额启动只安排未来的 10:00，不立即报警；定时配额领取任务和取得行锁开始执行时各检查一次启动延迟，超过 5 分钟的周期不补发。已开始的任务不受此时限影响。
- 退出时停止领取任务和发起下一组请求，等待当前组保存结果；不自动续跑或重试结果不明确的请求。
- `/healthz` 核对线程与两种领导锁；配置监控库但未就绪返回 `503`。探活不计算费用、不发送报警、不修改额度。
- 全量安装和外接模板都配置监控库。仅手动运行的只读 Web 模式可以不配置监控库，此时不启动定时器，也不提供需审计的写入。
- `COCKPIT_PROCESS_ROLE=image` 不执行迁移或调度，仅处理图片生成和编辑；探活检查并发锁和持久回执，不发送模型请求。
- `COCKPIT_PROCESS_ROLE=chat` 不执行迁移或调度，仅处理显式聊天API及自身探活；网页仍由web提供。SIGTERM取消有界在途运行，不自动恢复收费请求；未知role启动失败。

## 模块与数据流

| 模块 | 职责 |
|---|---|
| `app.py`、`auth.py` | 页面及 API、输入边界、官方会话校验和默认管理员权限；普通用户入口显式列举 |
| `openapi.py`、`static/api-docs*.js` | 显式接口契约、请求示例、单次调试与操作确认；不替代后端授权 |
| `runtime.py`、`gunicorn_conf.py`、`timers.py`、`quota_timer.py` | 启动迁移、进程生命周期、两种内置调度与健康检查 |
| `quality.py`、`quality.sql`、`static/quality.js` | 只读渠道尝试去重、当前标签对比、结果分类、性能健康、耗时分位数和历史价格查询 |
| `intelligence*.py`、`platform/model_http.py`、`platform/resolver.py`、`static/intelligence.js`、`static/intelligence-preview.js` | 流式鹈鹕骑车 HTML 动画测试、本人专用 KEY 复用与自适应沙箱预览，不保存结果 |
| `manual.py`、`static/manual*.js` | 本人令牌和模型查询、十五类工具的详细接入教程、脱敏预览及显式含 KEY 复制，不生成内容或保存凭据 |
| `features/account_mcp/` | 无状态 MCP HTTP；校验本人 PAT 与权限，提供本人余额、用量和 KEY 管理。用量按已认证用户 ID 聚合，不读取其他账号的日志 |
| `integrations/new_api/`、`platform/` | 注入式本人令牌、模型限制/目录、源库只读连接和已验证身份契约；旧personal_tokens是兼容别名 |
| `features/image_studio/{service,contracts,source_routes,capacity,http}.py` | 生图独立业务目录与Blueprint、版本化路由契约、输入角色编译、权限复核及付费派发；旧模块兼容别名 |
| `features/image_studio/{transport,results,receipts}.py` | 单次有界请求、安全图片结果解析和 PostgreSQL 去重回执，原协议/锁号保持不变 |
| `features/chat/` | 用户隔离的JSONL/commit存储、三协议有限循环、受控文件/联网工具、公开 reasoning/候选、工作检查点、个人文档/Skill及自动 Memory 审计；不引用其他业务模块 |
| `features/chat/conversation_directory.py` | 每个进程按账号缓存已核验的聊天摘要；列表翻页只重读发生变化的聊天，缓存不替代归属和删除检查 |
| `composition.py` | 宿主组合入口，给平级功能目录注入本人KEY/源库/登录等窄服务，不把业务逻辑搬回宿主 |
| `static/studio-domain.js`、`studio-request.js`、`studio-results.js` | 编辑规则、冻结提交、候选/版本及 Blob 生命周期 |
| `static/studio.js`、`studio-canvas.js` | DOM 状态投影、Konva 工具、图层导出与局部像素合成 |
| `frontend/studio/`、`static/studio-upstream.js` | 固定版本的画板与视图源码、标注擦除和图层合成适配，构建为本地静态资源 |
| `static/studio-lightbox.js` | 候选大图缩放、拖动、双指操作与独立对比，不修改主图 |
| `usage_source.sql`、`usage_queries.py`、`usage_selection.py` | 网页和 MCP 统一 Token 口径；网页查询、筛选、失败明细和异常回退共用范围，MCP 另用本人条件 |
| `report.py`、`usage.sql`、`metadata_fallback.py` | 按历史价格和日志倍率拆行，聚合用量、处理异常、计算排名，按整个账本区间或筛选结果导出人民币 Excel |
| `channel_flow.py`、`static/channel-flow.js` | 第四个排名标签按用户拆分全部启用渠道的历史消费，只读聚合、按需查询，不读取 KEY |
| `historical_prices.py`、`expression_prices.py` | 还原请求价格、安全解析表达式、匹配当前档位 |
| `report_snapshots.py` | 按管理员与账本隔离、限时保留的不可变展示详情 |
| `balance.py`、`scopes.py`、`catalog_sync.py` | 账本、渠道库存、月度逐渠道费用、余额与报警 |
| `history_review.py` | 核对全部受影响账本及渠道，确认时重读并校验预览，在监控库同一事务更新归档和审计 |
| `quota.py`、`quota_schedule.py`、`quota_schedule_executor.py` | 手工额度增减、定时规则与逐用户执行 |
| `user_pat.py`、`user_management.py` | 统一按执行用户取用 PAT、受限数据库补建与密文保管、管理员用户/KEY 管理和批量改组；普通用户测试 KEY 的本人会话调用与审计 |
| `operation_records.py` | 请求发送前审计、规则审计、统一操作记录及游标分页 |
| `notifications.py`、`notification_channels/` | 全局分渠道开关、凭据加密、飞书/钉钉/企业微信/邮件发送与独立结果 |
| `static/`、`templates/` | 共享界面与各页面交互 |

用量报表的 Token 和金额均来自日志，分组倍率使用请求当时的记录；不同价格或倍率分别成行。
当前价格只用于档位匹配，不改变历史用量。公式详情读取查询时的快照，Excel 独立实时查询。
月度费用按“月份 + 渠道 ID”保存，查询时按渠道当前归属汇总；改标签不重拉历史日志，不重建分组费用副本。
已归档月份取监控库，本月每次实时计算。每日多账本检查只在本次调用中共享一份本月汇总，不跨调用缓存。
手动调额和 KEY 批量改组每批最多 5 个并发，定时调额每批最多 10 人。当前批次结果全部保存后才发下一批。定时调额复核时跳过不再符合条件的个人，管理员失效、请求失败或结果不明确则停止后续批次。
定时执行快照保存计划人数和因资格变化跳过的人数。结束或接管中断任务时，先核对计划、未处理名单及已发起结果，再清理待执行名单。未发起的用户不写入请求明细。

工作站的 GPT Image Playground 画板与视图工具直接编译，编辑器交互和 InvokeAI 图层合成通过本地适配层接入。
运行镜像不需要 Node 或 React；登录、本人 KEY 和请求派发不使用上游服务。固定版本和维护方式见[工作站源码](image-studio-sources.md)。
具体业务规则见[统计口径](calculation.md)、[余额监控](monitoring.md)、[用户与令牌](users.md)、[配额](quota.md)。

## 数据库职责

New API 查询字段见[兼容范围](compatibility.md)。普通查询使用只读事务；
唯一直接写入例外是源库受限 PAT 补建、完整旧版托管管理员权限档升级及其签发回执，由表所有者单独安装同版本源库 SQL；不是监控库迁移。
用户资料、密码、KEY、分组与额度均经官方管理 API 修改，不通过 SQL 更新。

监控库中的活动表：

| 表或表组 | 用途 |
|---|---|
| `schema_migrations` | 已应用的迁移文件名 |
| `cockpit_site_identity` | 与监控库绑定的源实例 UUID、主密钥校验值及迁移版本 |
| `image_generation_receipts` | 生图请求摘要、派发状态、绝对到期时间及防迟到回写代次 |
| `cockpit_model_preferences` | 迁入的模型规则及本人、站点的协议参数补充 |
| `balance_scopes`、`balance_channel_inventory`、`channel_catalog_sync_state` | 账本、渠道当前名称/归属与完整发现标记 |
| `balance_settings`、`balance_settings_audit` | 预算、阈值、起始月份、开关、版本与审计 |
| `balance_channel_archive_months`、`balance_month_channels`、`balance_months` | 归档月份、逐渠道原始费用与完整性校验总额 |
| `balance_history_seal`、`balance_history_revisions` | 归档预览的签名材料、已确认修正的操作人与前后明细 |
| `balance_state`、`balance_alerts`、`balance_daily_runs` | 最近检查结果、当前报警、每日运行记录 |
| `notification_settings`、`notification_feishu_settings`、`notification_dingtalk_webhook_settings`、`notification_wecom_webhook_settings`、`notification_email_settings` | 每个通知渠道的开关、版本、发送状态与独立加密凭据 |
| `notification_deliveries` | 记录每次投递，按报警事件和渠道防重；未确认的投递不自动重发 |
| `quota_schedule_rules`、`quota_schedule_rule_groups` | 定时规则与用户组 |
| `quota_schedule_runs`、`quota_schedule_run_items`、`quota_schedule_run_targets` | 周期快照、已发起结果与内部待执行名单 |
| `user_management_operations`、`user_management_operation_items`、`user_management_operation_targets` | 实际操作者、已发起请求审计、预览冻结名单 |
| `report_snapshots`、`report_snapshot_rows` | 展示公式快照，非账单或余额缓存 |
| `cockpit_admin_pats`（历史表名） | 按源实例和用户 ID 保存 PAT 密文、来源、权限档、签发代次及 pending/active/blocked 状态 |

迁移目录见[数据库初始化与迁移](existing-installation.md#3-数据库初始化与迁移)。迁移文件是升级链，不能删除或重编号。
应用只使用上表列出的活动结构；已有库的其他表和数据不因应用升级被自动清空。

## 认证与审计

网页登录复用 New API 会话；`/cockpit/login` 和静态资源公开，每次会话请求经官方 `/api/user/self` 验证身份和账号状态。管理路由默认要求管理员；普通用户允许模型使用、辅助工具、登录后的插件下载、智力测试、生图工作站、启用后的AI助手及其本人接口、会话桥接和入口重定向，后端使用显式端点白名单。
浏览器在官方路径刷新 HttpOnly Cookie，再将短期访问凭据交给 Cockpit 保存为 `/cockpit` 范围的 HttpOnly Cookie；会话由 New API 管理。
聊天外的业务 API 同时接受管理员 PAT Bearer，每次从源库读取其 ID、用户名及角色并验证启禁状态；
余额与报警接口仅接受 PAT。PAT 不能换取网页 Cookie，不能使用客户端指定的身份执行或记录操作。
敏感写请求检查同源 JSON 与对应请求头；前端不自动重发写请求，账号切换时阻止旧页面继续提交。详见[登录与会话](authentication.md)。
托管 PAT 统一由 `user_pat.get_user_pat` 按源实例和用户 ID 解析：用户管理/手工配额使用当前管理员，定时配额使用原执行用户，KEY 管理使用 owner。
缺失时通过受限源库函数补建永久 PAT；个人十项权限，管理员另加 `user:read/write`。同一用户的不同能力共用同一凭据。
监控库先提交 pending 密文，源库同事务签发并写回执，确认后 active；会话锁跨提交保持，中断只恢复同代次。
回执核对发现撤销、缩权或身份变化时 blocked，不重签或切换凭据；入站 PAT 不借宽权限存储补权。
具体配置、权限档兼容与恢复要求集中在[用户 PAT](users.md#使用所属用户-pat)。
文档调试可由管理员手动输入 PAT，仅留在页面内存；不会从数据库取出 PAT 展示给前端。

模型使用通过当前身份调用官方 `/api/token/` 和 `/api/token/:id/key`，上游及 Cockpit 都核对归属，不补建 PAT。模型查询用所选 KEY 调用 `/v1/models`，受令牌分组、模型和 IP 限制；不请求公开价格页。KEY 只短暂用于服务器查询和用户明确复制，不进入教程预览、URL、日志或存储，无新表和调度任务。
通知 Secret 用独立密钥加密，密钥与监控库均需备份。
完整 KEY 仅在明确查看后显示，窗口关闭后清除，不进入 URL 或持久缓存。
普通管理员仅查看自身操作，超级管理员可查看全部；统一记录和逐条详情采用同一权限边界。
操作记录不保存密码、PAT 明文、完整 KEY 或远端原始响应；PAT 仅在独立保管记录中加密保存。未曾保存的操作不补造记录。
记录显示目标用户的用户名与 ID；批量目标按用户去重，定时规则显示规则 ID 和目标用户组。
操作记录保留目标快照，缺少用户名时批量解析，不重写已保存记录，不为展示生成 PAT。

## 渠道质量分析

`/cockpit/quality/` 独立于用量和账本计算。正常查询在源库单个只读快照内聚合路由尝试、费用和分位数，
不加载账本切换控件或解析 `scope_id`，不按计费分组、档位或余额渠道排除名单限制结果。
默认查询只读取源库的当前启用渠道；接口选择全部历史渠道时，才读取监控库存补充已删除渠道的名称和标签。
当前渠道信息优先于库存。分析只用已有日志，不启动采样或调度任务，也不新增表。
性能健康复用相同只读快照：平均延迟从有效耗时合计和样本数计算，高频模型从完整渠道结果合并计数后排序，不平均各行比例或延迟。
HTTP 接口为 `/cockpit/api/quality/summary` 和 `/cockpit/api/quality/trends`。规则和边界见[渠道质量](quality.md)。

## 智力测试

`/cockpit/intelligence/` 只做一次模型提交。按目录与模型配置确定协议、预算和档位，重核本人权限与测试 KEY。普通生成 600 秒，深度或大预算 900 秒。
监控库会话锁限制单用户一轮、全站两轮。每轮在当前请求内启动一个可取消的上游读取线程，通过有界队列发送状态、文本与预览；等待期间独立发心跳，关停时先回收读取线程再释放锁。不创建持久任务。
Chat、Responses 和 Messages 共用时间、用量与错误处理。分别处理协议终点与 HTTP 收尾；先预览、后核账。只按本轮网关请求 ID 和归属信息读取源库消费记录。一次性 JSON 复用同一生成流程。
图片在浏览器内存预览，HTML 使用同源 POST 至独立沙箱，不放在 URL、文件或服务端缓存里。
尺寸测量脚本是随包分发的固定资源，每个应用进程加载一次；生成内容不参与缓存。
KEY 创建/配置沿用现有操作审计。新版模式下管理员的本人 KEY 也走统一 PAT 服务，已有凭据权限足够就复用，缺失凭据时按该用户角色经同一受限规则补建，之后用户管理和本人 KEY 复用同一 PAT；普通用户仍使用自己的已验证会话，不额外补建 PAT。源库 v2 函数和签发回执属于统一 PAT 能力，不是智力测试单独的写权限或存储。
接口在 `/cockpit/api/intelligence/` 下，细节见[智力测试](intelligence.md)。


## 私有聊天与个人上下文

聊天核心不引用统计、配额、教程、智力测试或生图业务；通过宿主注入已验证身份、本人KEY和会话复核。生图采用同等平级边界，仍保留源库路由检查、监控库并发锁和监控库内的短时回执。
聊天只支持单宿主机本地POSIX目录，owner从服务端用户ID导出，管理员没有跨用户入口；会话事件/文件按cid独立，个人设置显式在同一用户聊天间复用。
事件先fsync并发布commit高水位再显示；会话索引由本人目录对账，坏记录仍可见。跨进程flock、空间预留、幂等ID和黏性取消阻止并发重复派发；崩溃只能恢复记录为中断，不能重发模型。
个人文档与 Skill 采用版本 manifest，运行保存不可变快照；文件工具只作用于当前聊天，文件模式可启用受控公网工具。没有 shell 或代码执行；自动 Memory 仅由服务端受控提取与版本检查写入。
配置、限制及备份见[AI 助手](chat.md)，开发检查见[贡献指南](../CONTRIBUTING.md#ai-助手离线回归)。

## 文档与内置客户端安装包

文档分为模型使用、辅助工具、API 文档三个平级入口。辅助工具提供账户 MCP 说明与 VS Code 插件安装、账户、KEY 和配置草稿教程；API 文档仅限管理员。镜像单独用 Node 阶段打包 VSIX，运行层只保留安装包和校验清单；登录下载接口校验本地包，不在线拉取插件。详见[辅助工具](tools.md)。
