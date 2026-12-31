<div align="center">

# new-api-cockpit

**New API 的用量统计与扩展管理后台**

[![CI](https://github.com/ilove323/new-api-cockpit/actions/workflows/ci.yml/badge.svg)](https://github.com/ilove323/new-api-cockpit/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-blue)](pyproject.toml)
[![Requires New API](https://img.shields.io/badge/requires-New%20API-green)](https://github.com/QuantumNous/new-api)

[功能](#功能) · [部署](#部署) · [界面预览](#界面预览) · [文档](#文档)

</div>

给 [New API](https://github.com/QuantumNous/new-api) 补一套统计和管理页面：查用量、对账、设余额告警，
批量管理用户、令牌和额度，比较渠道质量，也可以测试模型生成动画，或用自己的生图模型 KEY 生成和编辑图片。
页面放在现有站点的 `/cockpit/` 下，登录沿用 New API 账号；管理功能仅对管理员开放，
普通用户也能使用智力测试、模型使用教程和生图工作站；显式启用 AI 助手后，还可用本人 KEY 聊天、整理私有文件和管理自己的 Skill/Memory。
在同站点登录过 New API，可以直接进入。

[VS Code 账户与 KEY 插件](vsix/README.md) 随镜像提供，可从“文档 → 辅助工具”直接下载：使用本人用户 API PAT 查看状态栏余额，在余额下方独立分区申请、复制、删除 KEY 和切换分组；选择 KEY 后可生成 Claude Code / Codex 配置草稿，自行编辑、手动保存才覆盖生效。KEY 按需加载并缓存，手动查询无时间间隔限制，每次修改前后各查一次，不需要另装 MCP 客户端，不调用模型。

支持已有 New API 接入和全新安装，数据库使用 PostgreSQL。全量站有五个容器：New API、PostgreSQL、New API 的 Redis、Cockpit 和 Nginx。Cockpit 在一个容器内分别处理网页、图片和聊天。

## 功能

> 新安装默认开启 AI 助手，升级保留原开关；具体功能与制品以所选 [Release](https://github.com/ilove323/new-api-cockpit/releases) 为准。

页面通过侧边栏切换；“文档”下的模型使用、辅助工具、API 文档为三个平级入口：

| 页面 | 地址 | 可以做什么 |
| --- | --- | --- |
| 用量统计 | `/cockpit/statistics/` | 按用户、模型、令牌和分组筛选，查看 Token、消费排名、渠道用户消费占比和价格明细，按账本或筛选结果导出 Excel；从明细跳到相同时间段的 New API 日志 |
| 渠道质量 | `/cockpit/quality/` | 查看性能健康和高频模型，比较渠道成功率、失败码、首字与总耗时分位数、平均输出 token/s 和费用，跳到对应日志 |
| 智力测试 | `/cockpit/intelligence/` | 创建鹈鹕骑自行车的 HTML/SVG 2D 动画，可选协议与思考档位；看动画、源码、Token、耗时和本次费用 |
| 生图工作站 | `/cockpit/image-studio` | 使用本人 KEY 中可用的生图模型创作图片，选区、文字和箭头指导修改，编辑标注并放大比较候选 |
| AI 助手 | `/cockpit/chat/` | 本人 KEY 三协议聊天、附件读取与引用、文档和图片输出、按需联网、完整历史与自适应上下文、自动 Memory |
| 用户管理 | `/cockpit/users/` | 编辑资料、密码、用户组和状态；按组选择用户，预览后批量增减额度；设置每天、每周或每月执行的额度规则 |
| 令牌管理 | `/cockpit/keys/` | 按用户查看 KEY，搜索、查看和复制令牌，修改分组、限额及状态，批量把 KEY 切换到其他分组 |
| 操作记录 | `/cockpit/operations/` | 查看用户、KEY、配额和定时规则的操作，定位目标用户及逐条执行结果 |
| API 文档 | `/cockpit/docs/` | 按流程试调用接口，填写参数、查看响应、复制程序示例，查阅和下载 OpenAPI 描述 |
| 模型使用 | `/cockpit/manual` | 普通用户登录后选择自己的令牌和模型，查看客户端接入教程；页面隐藏完整 KEY，显式复制时才填入 |
| 辅助工具 | `/cockpit/tools` | 从镜像内下载 VS Code 插件，设置账户与 KEY 管理、生成 Claude / Codex 草稿，配置本人账户 MCP |

统计页按渠道标签区分上游账本，也有“全部”和“未分组”。每个账本单独设置预算、报警阈值和监控开关，
共用飞书、钉钉、企业微信和邮件通知配置，各通知渠道可以独立启停、同时发送。邮件支持 SMTP、STARTTLS、SMTPS，
可使用账号认证或匿名发信，配置方法见[通知渠道](docs/notifications.md)。费用按月、按渠道归档，查看时按渠道当前分组汇总。
每天北京时间 10:00 检查余额，也可以手动检查。

**金额以消费日志为准。** 同一模型按请求发生时的价格和分组倍率分行，匹配当前价格的行显示对应档位。
Token 按消费日志统计，倍率显示请求当时的值。
用量统计和渠道质量按站点币种显示金额，可在各区域切换 RMB / USD。小于 1 的金额最多显示四位小数，统计 Excel 只导出 RMB。右上角导出整个账本区间，明细标题旁导出所有匹配行（含其他页）。两种方式都按最近查询成功的时段重新读取，不含失败日志。具体见[统计口径](docs/calculation.md)。

[手动调额和定时发放](docs/quota.md)及 [KEY 限额](docs/users.md)可按 RMB 或 USD 输入。旧版手填预算、报警阈值和定时发放金额[按人民币升级](docs/upgrading.md#旧版人民币设置)。定时发放按执行时的站点配置换算。历史记录按当时的换算配置展示。
额度和 KEY 修改通过 New API 官方接口执行。定时调额每批最多 10 人，手动调额和 KEY 批量改组每批仍为 5 个并发请求。
用户、KEY 和额度的修改需要监控库保存操作记录，只记录已发起的操作。
后台统一按执行用户获取 PAT：用户管理/配额用执行管理员，KEY 管理用所属用户。启用托管后，缺失凭据自动补建为永久 PAT 并加密保存，管理员本人也无须手动绑定。权限、配置及安全边界见[用户与令牌](docs/users.md#使用所属用户-pat)。普通用户智力测试使用本人登录会话，不创建 PAT。

页面使用的业务接口（聊天模块除外）也可以供脚本调用，统一在 `/cockpit/api/` 下，使用已有 New API 管理员 PAT。
各模块的地址、参数及调用示例见 [API 参考](docs/api.md)。
余额查询为 `/cockpit/api/statistics/balance`，报警检查为 `/cockpit/api/statistics/alert`；后者会按配置发送通知。
登录后从侧边栏打开 API 文档即可在线调试，使用方法见[交互式文档](docs/interactive-api.md)。
请求发往当前站点，修改、通知和付费操作需要确认，不自动重试；图片生成/编辑不开放文档内试运行。

渠道质量默认查看近 24 小时，当前启用渠道的上游在同一列表比较，不跟随余额账本或计费分组筛选；识别重试、流式异常与客户端取消，缺失数据不填成零。
它只读取已有日志，不改变渠道或计费，口径与限制见[渠道质量](docs/quality.md)。

智力测试向所有已登录且启用的用户开放，使用当前用户名下的专用 KEY，没有才创建，按所选模型自动换组。
支持 Chat Completions、Responses 和 Messages，默认优先最高已知思考档。点击“停止生成”可中断本轮。
收到完整图画就能预览和重播，页面显示用量、停止原因及 New API 实际消费。刷新后清空，不保存测试历史。
调用正常计费，实际输出仍受 New API 和上游限制，详见[智力测试](docs/intelligence.md)。

模型使用教程覆盖 Claude Code、Codex、[GitHub Copilot（VS Code 内置聊天）](docs/manual.md#github-copilot)、WorkBuddy、Hermes、Claude App、Cursor（Grok Build）、CC Switch、TRAE、Qoder、Chatbox、OpenClaw、Pi Agent、DeepSeek Harness、CodeBuddy 和 curl。
选择客户端和系统后可逐步复制配置；GitHub Copilot、DeepSeek Harness、CC Switch 和 TRAE 的[操作截图](docs/manual.md#看图找入口)可点开查看原图。
地址取当前站点，按工具分别生成 Chat Completions、Responses 或 Anthropic Messages 配置；
模型在客户端会话中选择，配置不固定默认模型；需要转换协议的 CC Switch 接入会列出本地路由设置。
只查询本人令牌和模型，不改分组或额度，也不发起收费生成，详见[模型使用](docs/manual.md)。
Codex 使用 `config.toml + auth.json` 双文件配置，不再依赖模型 KEY 环境变量。
账户 MCP 的配置步骤和插件说明统一在[辅助工具](docs/tools.md)页面，另见[账户 MCP 协议](docs/mcp.md)：以用户 API 访问令牌（PAT，非模型 KEY）查询本人余额和用量、管理本人 KEY，普通用户和管理员均不能借此操作他人账户。用量查询仅在 MCP 提供，Claude/Codex 配置草稿仅在插件提供。

生图工作站向所有启用用户开放，使用本人有相应模型权限的 KEY，不限定分组名称，管理员也不例外；原始 KEY 不进入浏览器。
每次生成一张，同步等待、不排队，不保存图库或提示词；选区和标注分开，候选需明确采用，局部合成保留选区外原图。
改图有指导标注时，提示词可留空；有选区就做局部修改，只有标注时直接按标注编辑整图。
文字可在画布里直接编辑，标注支持移动、缩放和擦除；候选大图支持缩放、拖动和原图对比。
生成/编辑正常计费，超时或断网不自动重发；认证刷新不重放付费请求，详见[生图工作站](docs/image-studio.md)。

## 部署

从 GitHub Release 下载安装包和预构建镜像，运行目录只留 `docker-compose.yml`、`cockpit.yml`、`ctl`、`config/`、`data/`、`backups/`。聊天和图片模型优先读取 New API 目录，缺少的协议或参数可在页面「模型设置」里补充。

- **新服务器全量安装**：[发布镜像部署手册](docs/deployment.md)，下载同一 Release 的安装包和镜像，完成建库、账号、Nginx 与登录。
- **已有 New API，只安装 Cockpit**：[已有系统接入](docs/existing-installation.md)，使用对应 Release 的 Compose 和环境示例，不替换现有数据库。
- **开发提交或自行构建**：[源码构建部署](docs/deployment-source.md)，与发布镜像流程分开。
- **维护与回退**：[升级、备份与回退](docs/upgrading.md)。

安装文件、镜像、迁移和插件必须来自同一 Release；不要将当前模板与不包含对应能力的旧镜像混用。
New API 与 Cockpit 的浏览器入口须同协议、同主机、同端口，账号共用；应用端口只绑定回环地址，由 Nginx 统一反向代理。

## 界面预览

以下截图取自当前界面，使用离线演示数据，不含真实账号、KEY 或业务记录。

### 用量统计

![用量统计](docs/assets/statistics.png)

### 生图工作站

![生图工作站](docs/assets/image-studio.png)

## 文档

- 安装与维护：[部署](docs/deployment.md) · [兼容范围](docs/compatibility.md) · [升级与备份](docs/upgrading.md) · [发版与镜像](docs/releasing.md)
- 统计与告警：[统计口径](docs/calculation.md) · [渠道质量](docs/quality.md) · [余额监控](docs/monitoring.md) · [通知渠道](docs/notifications.md)
- 模型接入与创作：[模型使用教程](docs/manual.md) · [鹈鹕骑车测试](docs/intelligence.md) · [生图工作站](docs/image-studio.md)
- 管理功能：[用户与令牌](docs/users.md) · [手工与定时配额](docs/quota.md) · [登录与会话](docs/authentication.md)
- 程序接入：[交互式文档](docs/interactive-api.md) · [API 参考](docs/api.md)
- 开发：[架构](docs/architecture.md) · [性能机制](docs/performance.md) · [界面规范](docs/ui.md) · [工作站源码维护](docs/image-studio-sources.md) · [贡献指南](CONTRIBUTING.md)
- AI 助手：[使用、隔离与配置](docs/chat.md) · [开发说明](docs/chat-internals.md)（随 Cockpit 启动，可按站点关闭）

完整分类见[文档导航](docs/README.md)，版本差异见 [GitHub Releases](https://github.com/ilove323/new-api-cockpit/releases)。公共文档不记录具体服务器的部署状态。

问题和建议请提交到 [Issues](https://github.com/ilove323/new-api-cockpit/issues)，附上版本、复现步骤和脱敏日志。
安全问题见 [SECURITY.md](SECURITY.md)，请勿公开密码、令牌或客户数据。

## 许可证

维护者：[@ilove323](https://github.com/ilove323)。感谢 [QuantumNous/new-api](https://github.com/QuantumNous/new-api)。
本项目为第三方扩展，采用 [Apache-2.0](LICENSE) 许可证，允许商业使用。
New API 和其他依赖各自遵循其许可证；字体与图标归属见 [NOTICE](NOTICE)、
[Lucide 许可](src/new_api_cockpit/static/LUCIDE-LICENSE)、[Public Sans 许可](src/new_api_cockpit/static/fonts/OFL-LICENSE.txt) 和 [Scalar 许可](src/new_api_cockpit/static/SCALAR-LICENSE)。
工作站使用的 GPT Image Playground、InvokeAI 源码版本、许可证与改动见[源码说明](docs/image-studio-sources.md)。
