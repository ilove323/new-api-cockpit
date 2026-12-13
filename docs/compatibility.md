# New API 兼容范围

支持 PostgreSQL 后端，Python 要求 3.12+。CI 覆盖 PostgreSQL 15/16；
接入其他版本或自定义 fork 时，请核对下列字段、登录协议和计费单位。SQLite、MySQL 暂不支持。

模型使用页还需要本人令牌接口 `GET /api/token/`、`GET /api/token/:id`、`POST /api/token/:id/key` 和模型调用目录 `GET /v1/models`。
KEY 读取接口需按当前身份核对归属；本页不使用公开 `/api/pricing` 或管理员模型目录。协议选项按客户端配置方式启用，不用模型协议元数据隐藏选项，也不根据模型名称拒绝接入，详见[模型使用](manual.md)。

依赖字段：

| 表 | 字段 |
| --- | --- |
| logs | id, created_at, user_id, username, token_id, token_name, model_name, quota, prompt_tokens, completion_tokens, other, type, group, channel_id, channel_name |
| users | access_token, id, username, display_name, group, role, status, quota, used_quota, deleted_at |
| tokens | id, user_id, key, name, status, created_time, accessed_time, expired_time, remain_quota, used_quota, unlimited_quota, model_limits_enabled, model_limits, allow_ips, group, cross_group_retry, auto_groups, deleted_at |
| options | key, value |
| channels | id, name, status, tag；智力测试还读取 type, models, group, priority |
| abilities | 生图工作站读取 group, model, enabled, channel_id, priority, weight |

用户管理还读取 `users.remark`。旧 PAT 兼容补建按字段存在性填写 `access_token_created_at`；新版不向 `users.access_token` 写入 PAT。
管理 KEY 使用所属用户的 PAT，不能用管理员 PAT 冒充 owner。全量新装模板以已验证的 New API rc.47 为固定基线；托管模式需要上游支持 scoped `nap_` PAT，旧版缺少该结构时须先单独评估 New API 升级。托管模式需要：

- `user_access_tokens(token_hash,user_id,scopes,expires_at)` 四列读取权限，以及本文字段约定和 `nap_` 哈希格式。
- 监控库 013、014 迁移，稳定的源实例 UUID/PAT 加密密钥。
- 同版本源库 v2 函数、`cockpit_pat_issuances.issued_scopes` 回执结构及最小 EXECUTE 授权。

缺失凭据统一按所属用户补建，管理员本人也无须手动绑定；权限、加密保管、撤销和权限档兼容见[用户 PAT](users.md#使用所属用户-pat)。自定义 fork 改动上述字段或哈希算法时须单独适配。
仅两个 PAT 配置项均空且请求没有新版凭据时兼容 `users.access_token`；有效窗口由上游 `LegacyAccessTokenRetireAt` 决定，Cockpit 不更改退役时间或绕过上游拒绝。网页登录和账户 MCP 不依赖管理员 PAT 的附加表查询。
KEY 改组和配置编辑沿用官方 `PUT /api/token/`，不需要修改 New API 镜像。自动分组选项依赖其 `auto_groups` 支持。

消费日志为 `type=2`。统计页的美元金额为 `SUM(quota) / QuotaPerUnit`，人民币金额再乘 `USDExchangeRate`。两个参数从本站 `options` 读取，只有未配置时才分别采用 500000 和 7.3。
网页的默认币种跟随 `general_setting.quota_display_type`，统计 Excel 固定为人民币。不要把监控库的固定账本单位直接当作站点货币，详见[统计口径](calculation.md)。

明细表勾选“失败请求”时读取
`type=5`，从 `other.status_code` 读取错误码；元数据损坏或缺少可解析错误码时保留失败次数，显示“未知”。
消费日志元数据损坏时保留消费金额，无法确认的用量为 `null`，详见[异常日志](calculation.md#异常日志与展示详情)。
网页登录依赖 New API 的短期访问 JWT、`POST /api/user/auth/refresh`、
`POST /api/user/auth/logout` 与 `GET /api/user/self`；账号须为 status=1，管理功能要求 role >= 10，三个模型工具页向普通用户开放。
登录协议按 v1.0.0-rc.40 对应源码核对，接入版本须提供上述 JWT 会话接口。
会话验证通过官方 API 完成，无需读取 `user_sessions` 或 Redis，也无需额外数据库权限。

请求发生时的 Token 单价从消费日志 `other`
中的 `model_ratio`、`completion_ratio`、`cache_ratio`、`cache_creation_ratio_5m`
（或 `cache_creation_ratio`）还原；表达式计费依赖 `expr_b64` 和 `matched_tier`，分组倍率读取日志的 `group_ratio`。
当前价格及档位匹配读取 options 的 `billing_setting.billing_mode`、
`billing_setting.billing_expr`、`ModelRatio`、`CompletionRatio`、`CacheRatio`、
`CreateCacheRatio`。这些日志字段缺失、表达式不受支持或按次计费时，
Token 单价可能留空，但消费金额仍取日志，不能用当前单价冒充历史价格。
金额单位和 quota 换算必须与实际站点一致。

账户 MCP 由上游验证本人用户 API PAT、撤销状态、有效期和权限。`profile:read` 用于余额与身份，`usage:read` 用于本人用量；KEY 查询、修改及显式读取密钥分别检查 `api_key:read`、`api_key:write`、`api_key:reveal`。修改和读取密钥也需要查询权限。
不因本地源库仍保存旧 PAT 就绕过上游鉴权。使用不同认证方式的旧版本需先评估兼容性，详见[账户 MCP](mcp.md)。

缓存字段和模型语义见[统计口径](calculation.md)。自定义 fork 改动数据库、
配额单位或缓存语义时，须以虚构样本验证后接入。

渠道质量额外读取 `logs.request_id`、`is_stream`、`use_time`、`completion_tokens`；缺失时降级显示，不强制增加源库字段。
精确渠道尝试依赖 `other.admin_info.request_policy` 的 attempt/channel_id/elapsed_ms/decision；
首响应依赖 `other.frt`，异常流式状态依赖 `other.stream_status`。没有这些字段时不能还原相同质量口径，见[渠道质量](quality.md)。

智力测试向启用的登录用户开放。管理员模型目录使用 `/api/models/`（含渠道模型），普通用户使用 `/api/user/models` 读取本人可用模型；两者都与当前启用渠道及所属用户可用分组核对。管理员通过本人 PAT 操作专用 KEY 并可指定渠道；普通用户使用本人登录会话操作专用 KEY，模型调用交给 New API 正常路由，不附加管理员专用的渠道 ID 后缀。
Anthropic 类型 14 使用 `/v1/messages`，其他渠道使用 `/v1/chat/completions`。
管理员目录按文本能力筛选；普通用户接口仅返回本人可用模型名，不提供文本能力声明。测试前以本人专用 KEY 再核对模型权限；对应渠道不接受上述协议时直接报错，不切换协议重试。
Claude 必需的 `max_tokens` 由 New API 常规转发按配置补齐，请求体透传模式需由上游提供默认值，见[智力测试](intelligence.md)。

生图工作站通过本人令牌接口获取本人 KEY，使用 `/v1/models` 核对模型授权；生成和编辑分别调用 `/v1/images/generations` 与 `/v1/images/edits`。
路由契约额外读取 `channels.type/model_mapping/base_url/setting/settings/param_override/header_override`，只投影必要字段与摘要，不读取渠道 KEY。
`options` 中仅核对全局透传开关、渠道亲和启用状态及是否存在影响图片的覆盖规则。源列存在却无读取权限时停止派发，不将缺权限当作默认值。
当前协议编译器按 rc.40 OpenAI adaptor 的重构/透传行为实现，不以 `type=1` 推断图片编辑能力。
具体输入、响应格式和局部编辑路径由版本化协议档声明；接入其他网关版本前需核对字段转换，见[工作站部署](existing-installation.md#生图工作站请求池)。
