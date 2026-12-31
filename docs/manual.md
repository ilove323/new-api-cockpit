# 模型使用

入口：`/cockpit/manual`。登录后选择自己的模型 KEY 和模型，再按客户端教程配置。
账户 MCP、VS Code 余额插件放在[辅助工具](tools.md)，不与模型接入混用。

## 页面操作

1. 选本人令牌，读取模型，选择要用的模型 ID。
2. 从工具下拉框中选择客户端，查看适用范围和协议。
3. 选择 macOS、Windows 或 Linux / WSL。Claude Code、Codex、CodeBuddy 还可以选择 CLI、桌面或扩展等接入方式，只展示该方式的步骤。
4. 在对应步骤复制地址、KEY、配置文件或启动命令，保存后到客户端选择模型。

菜单路径从左往右读，最后一项是要点击的入口。步骤里的截图可点开看原图；地址、模型和 KEY 请复制本页生成的值。
令牌详情与“接入配置说明”默认收起，需要时展开。
选中有限令牌后，展开「令牌详情」即可查看这把 KEY 的剩余额度，默认按站点币种显示。切换 RMB / USD 不改变模型选择或复制内容。不限额的令牌显示「不限额」，不代表账户余额无限。
切换工具、系统、接入方式、协议只更新本地教程，不重新读取令牌、模型或 KEY。
模型列表不自动选择第一项，也不根据模型名称猜测支持的协议。

### 复制什么，填在哪里

- **图形界面**：按行展示字段名和值，每行可单独复制。地址只复制地址，模型只复制 ID，KEY 行明确标注“复制 KEY”；也可复制全部字段作核对，但字段清单不是可导入的文件。
- **配置文件**：示例放在修改该文件的步骤内，标题显示保存路径。JSON、TOML、YAML 分别复制，不混在一个按钮里。同名连接或模型项替换，其他已有设置保留。
- **终端命令**：放在执行该命令的步骤内，按钮显示“复制命令”。复制不会自动安装、启动或调用模型。
- **含 KEY 的片段**：只有明确点击对应复制按钮才读取本人 KEY。预览始终是 `API_KEY`；复制地址、Provider、模型 ID、安装或启动命令不会读取 KEY。

每项示例只出现一次，不需要到文末寻找。切换选择、账号或离开页面会取消尚未完成的复制；失败不显示明文 KEY，也不自动重发。

## 三种协议

本站地址从当前页面的 `location.origin` 取得，保留 HTTP/HTTPS、域名和端口，不带 `/cockpit`。

| 协议 | 请求接口 | 说明 |
| --- | --- | --- |
| OpenAI Chat Completions | `/v1/chat/completions` | 不是 Responses 的别名，不能只改 URL 而保留另一种请求体 |
| OpenAI Responses | `/v1/responses` | Codex 原生使用此接口；客户端还需要正确处理流式事件和工具调用 |
| Anthropic Messages | `/v1/messages` | Claude Code、Claude Desktop Gateway 使用此接口 |

协议下拉框始终列出三种格式，但只启用当前客户端和接入方式支持的选项。
有多个可用协议时，改变选择会同步改变地址、配置字段和请求结构。
`/v1/models` 只证明该 KEY 能看到某个模型，不证明其渠道支持所有协议、图片或工具调用。
客户端能配置一种协议，也不代表本站所有模型都能用这种协议。教程不以模型名做白名单限制，不会自动发送验证请求。

## 客户端和地址

下表按 **2027-01-01** 核对的官方文档和维护者源码整理。每个网页教程同时保留官方原文链接。
“根地址”例如 `https://gateway.example.com`；`/v1` 和完整接口路径已由页面按客户端要求生成，不要再补一次。

| 客户端 / 接入方式 | 支持的协议 | 地址与配置入口 | 官方资料 |
| --- | --- | --- | --- |
| Claude Code CLI | Messages | 在同一终端清除 `ANTHROPIC_API_KEY`，将 `ANTHROPIC_BASE_URL` 设为站点根地址、`ANTHROPIC_AUTH_TOKEN` 设为模型 KEY，再启动 Claude | [网关](https://code.claude.com/docs/en/llm-gateway-connect)、[安装](https://code.claude.com/docs/en/setup) |
| Claude Code VS Code 扩展 | Messages | 在 VS Code **用户设置 JSON** 的 `claudeCode.environmentVariables` 中配置根地址，`ANTHROPIC_AUTH_TOKEN` 填模型 KEY，`ANTHROPIC_API_KEY` 留空 | [扩展](https://code.claude.com/docs/en/vs-code) |
| [GitHub Copilot（VS Code 内置聊天）](#github-copilot) | Chat / Responses / Messages | Chat: Manage Language Models → Add Models → Custom Endpoint；完整接口地址放在 `chatLanguageModels.json` 的模型对象中 | [微软官方配置](https://code.visualstudio.com/docs/agent-customization/model-providers#add-a-custom-endpoint-model) |
| Codex CLI / 桌面 / IDE 扩展 | Responses | `/v1`；同一个 `CODEX_HOME` 中的 `config.toml` + `auth.json` | [提供商](https://learn.chatgpt.com/docs/config-file/config-advanced#custom-model-providers)、[认证](https://learn.chatgpt.com/docs/auth#credential-storage) |
| WorkBuddy 桌面端 | Chat | 头像 → 设置 → 模型 → 添加模型 → 自定义；在高级配置开启「自定义协议」，接口地址填完整 `/v1/chat/completions` | [模型设置](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model) |
| Hermes Agent | Chat / Responses / Messages | `config.yaml` 的 `providers.newapi`；OpenAI 用 `/v1`，Messages 用根地址；`transport` 分别为 `chat_completions` / `codex_responses` / `anthropic_messages` | [自定义提供商](https://hermesagent.com/docs/integrations/providers#named-custom-providers) |
| Claude App / Claude Desktop | Messages | Developer → Configure Third-Party Inference → Connection → Gateway；根地址、Static API key、Bearer | [Anthropic 官方 Gateway](https://claude.com/docs/third-party/claude-desktop/gateway) |
| Cursor（现名 Grok Build） | Chat | Settings → Models → API Keys；先覆盖 OpenAI Base URL（`/v1`），再启用 KEY，手动添加模型 | [更名公告](https://grok.com/news/cursor-is-now-grok-build)、[BYOK](https://docs.grok.com/build/agents-window/help/models-and-usage/api-keys)、[维护者说明](https://forum.cursor.com/t/cursor-cannot-connect-to-the-third-party-relay-station/164487/5) |
| CC Switch | 三种上游协议；非原生格式需本地转换 | 先选 Claude Code / Codex 目标；Messages 上游用根地址，OpenAI 用 `/v1`；非原生格式启用 Routing | [维护者手册](https://github.com/farion1231/cc-switch/blob/main/docs/user-manual/zh/2-providers/2.1-add.md) |
| TRAE 中文版 | Chat / Messages | 设置 → 模型 → 添加模型 → 自定义模型；打开“完整 URL”，按协议填完整接口 | [模型设置](https://docs.trae.cn/ide_custom-models) |
| 独立 Qoder 应用 | Chat / Responses / Messages | 设置 → 模型 → 添加模型 → 供应商 → 自定义；Base URL 用 `/v1`；OpenAI Compatible 内另选 Chat 或 Responses | [独立应用](https://docs.qoder.com/zh/qoder/custom-models) |
| Chatbox | Chat / Responses / Messages | 设置 → 模型提供方 → 添加 → 添加自定义提供商；API 主机用 `/v1`；OpenAI 另填 `/chat/completions` 或 `/responses`，Claude 类型自行补 `/messages` | [官方图解](https://chatboxai.app/zh/guide/byok/zenmux)、[Chat](https://github.com/chatboxai/chatbox/blob/main/src/shared/providers/definitions/models/custom-openai.ts)、[Responses](https://github.com/chatboxai/chatbox/blob/main/src/shared/providers/definitions/models/custom-openai-responses.ts)、[Messages](https://github.com/chatboxai/chatbox/blob/main/src/shared/providers/definitions/models/custom-claude.ts) |
| OpenClaw | Chat / Responses / Messages | `openclaw.json` 的 `models.providers.newapi`；OpenAI 用 `/v1`，Messages 用根地址 | [自定义提供商](https://docs.openclaw.ai/gateway/config-tools/custom-providers) |
| Pi Agent | Chat / Responses / Messages | `models.json` 的 `providers.newapi`；OpenAI 用 `/v1`，Messages 用根地址；显式设置 `api` | [模型连接](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md)、[配置字段](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models-configuration.md) |
| DeepSeek Harness | Chat / Responses / Messages | 本地 Web UI → 设置 → 模型 → 添加模型提供商 → 自定义模型 API；OpenAI 用 `/v1`，Messages 用根地址 | [DeepSeek 官方教程](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/providers.zh.md) |
| CodeBuddy IDE / VS Code 插件 | Chat | 用户级 `models.json`；`url` 用完整 `/v1/chat/completions` | [IDE 配置](https://www.codebuddy.cn/docs/ide/Features/models) |
| CodeBuddy Code CLI | Chat / Responses | 同一份 `models.json`。Chat 用完整 URL；Responses 设 `"api": "openai-responses"`，地址到 `/v1` | [模型配置](https://www.codebuddy.cn/docs/cli/models)、[环境变量](https://www.codebuddy.cn/docs/cli/env-vars) |
| curl | Chat / Responses / Messages | 完整请求 URL、对应认证头和请求体 | [OpenAI 两种接口](https://developers.openai.com/api/docs/guides/migrate-to-responses)、[Messages](https://platform.claude.com/docs/en/api/messages/create)、[curl](https://curl.se/docs/manpage.html) |

### 看图找入口

截图按**当前客户端和协议**显示。点图可在新标签页中看原图；图片随 Cockpit 安装，打开教程不会向第三方网站加载图片。

### GitHub Copilot

在桌面版 VS Code 的 **Copilot 聊天**中使用本站模型，无需安装 Cockpit 余额插件。此设置不替换 Tab 行内补全或语义搜索，也不配置 Claude Code、Codex 扩展。[微软说明](https://code.visualstudio.com/docs/setup/copilot)

1. **启用自带密钥（BYOK）。** 在 VS Code 设置中搜索并启用 `chat.agentHost.byokModels.enabled`（Copilot 会话的实验选项）。使用 Business 或 Enterprise 账号时，组织需允许 **Bring Your Own Language Model Key in VS Code**。[适用条件](https://code.visualstudio.com/docs/agent-customization/model-providers#bring-your-own-language-model-key)
2. **添加端点。** macOS 按 `⌘⇧P`，Windows、Linux 按 `Ctrl+Shift+P`，执行 `Chat: Manage Language Models`。点右上角 **Add Models → Custom Endpoint**，不要选厂商预设。也可从聊天框的模型选择器点齿轮进入。[管理模型](https://code.visualstudio.com/docs/agent-customization/language-models#manage-language-models)

   ![VS Code 的 Language Models 页面右上角有 Add Models 按钮](../src/new_api_cockpit/static/manual-images/copilot-models.png)

3. **输入密钥。** 在 Cockpit 选择本人令牌、模型和调用协议。为连接起一个容易识别的名称，把「复制 KEY」得到的值粘贴到 VS Code 的 API Key 输入框，不加 `Bearer`，不用 PAT。选择与本页一致的 API Type：

   | VS Code 的 API Type | 模型对象中的 `apiType` | `url`（示例域名，页面自动替换） |
   | --- | --- | --- |
   | Chat Completions | `chat-completions` | `https://gateway.example.com/v1/chat/completions` |
   | Responses | `responses` | `https://gateway.example.com/v1/responses` |
   | Messages | `messages` | `https://gateway.example.com/v1/messages` |

4. **复制模型 JSON。** 按所选模型和渠道规格填写总上下文窗口、最大输出、工具调用和图片输入。总窗口包含输入和输出，最大输出须小于总窗口。支持工具调用的模型才能在 Agent 中使用。页面不按名称猜测能力，也不把 KEY 写进模型配置。[字段说明](https://code.visualstudio.com/docs/agent-customization/model-providers#custom-endpoint-configuration-reference)

   在 VS Code 自动打开的 `chatLanguageModels.json` 中找到 `"vendor": "customendpoint"` 的对应分组。保留分组的 `apiKey` 密钥引用，将「复制模型 JSON」得到的**单个对象**粘贴到 `models` 数组中。已有同 ID 模型时替换它，其他模型保留。不要覆盖整个文件，不要把对象放到 `settings.json`。手动列出模型时不要在分组上另设 `url`，否则客户端会优先自动发现模型。

5. **验证连接。** 保存文件，新建 Copilot 会话，手动选择本站分组下的模型，不用 Auto。发送一条短消息并到本站使用日志核对，可能计费。如果列表没有更新，重启 VS Code，检查 BYOK 开关、组织策略和工具调用支持。
6. **更新密钥。** 在 Language Models 中点击本站分组右侧的齿轮，无需重新添加模型。下图是微软的其他供应商示例，只参考齿轮位置。[官方步骤](https://code.visualstudio.com/docs/agent-customization/model-providers#update-model-provider-details)

   ![模型提供商右侧的配置齿轮](../src/new_api_cockpit/static/manual-images/copilot-provider.png)

**常见问题**

- 首轮成功，续问提示找不到 `previous_response_id`：如果 Responses 服务不保存会话，在对应模型对象中设 `"statefulResponses": false`，后续请求将发送完整历史。[Responses 状态说明](https://code.visualstudio.com/docs/agent-customization/model-providers#stateful-responses-api-endpoints)
- SSH 或 WSL 远程 Agent Host 看不到模型：远程直连需要主机可访问的公开 HTTPS 地址。启用 `chat.agentHost.byokModels.directEndpoints.enabled` 会向 Agent Host 提供密钥，仅对可信主机考虑开启。[远程连接要求](https://code.visualstudio.com/docs/agent-customization/model-providers#bring-your-own-language-model-key)

### 其他客户端

<details>
<summary>DeepSeek Harness：自定义提供商入口与 API 地址</summary>

1. 运行 `npx @deepseek-ai/dsh web`，打开终端输出的完整链接。登录令牌来自启动链接。首次提示配置官方密钥时可选「稍后配置」。
2. 在「设置 → 模型」页面底部点「添加模型提供商」，而不是 DeepSeek 卡片里的「添加模型」。

![模型列表下方的添加模型提供商入口](../src/new_api_cockpit/static/manual-images/dsh-models.png)

3. 选「自定义模型 API」。**API 地址填网关地址**，不是本地 Web UI 的地址。Chat、Responses 用 `/v1`，Messages 用根地址。
4. 点「添加模型」输入完整 ID，或从「获取可用模型」里勾选，再点「创建提供商」。[官方图文](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/providers.zh.md)

![协议、API 地址和密钥填写位置](../src/new_api_cockpit/static/manual-images/dsh-custom.png)

</details>

<details>
<summary>CC Switch：Claude Code 接 Responses，或 Codex 接 Messages</summary>

先选**目标客户端**，再选**上游协议**。Claude Code 接 Messages、Codex 接 Responses 可直连。以下两种组合需转换协议，按图找位置，不照抄图里的地址或示例模型。

- **Claude Code → Responses**：添加供应商 → 自定义配置 → 高级选项，切换上游格式。若上游不识别 Claude 的角色模型名，请将「默认兜底模型」设为可用的模型 ID，保留已有角色映射。[官方步骤](https://github.com/farion1231/cc-switch/blob/main/docs/guides/claude-codex-routing-guide-zh.md)

![Claude Code 接入 OpenAI Responses 的供应商表单](../src/new_api_cockpit/static/manual-images/cc-claude-responses.png)

- **Codex → Messages**：高级选项里将上游格式改为 Anthropic Messages。模型列表的首行是默认模型，不要随意重排。Codex 端的 `wire_api` 仍为 `responses`。[官方步骤](https://github.com/farion1231/cc-switch/blob/main/docs/guides/codex-claude-routing-guide-zh.md)

![Codex 接入 Anthropic Messages 的供应商表单](../src/new_api_cockpit/static/manual-images/cc-codex-messages.png)

保存后点「路由 → 开始路由」，保持路由运行。此时目标客户端显示本机地址是正常的，实际网关地址在 CC Switch 中核对。

</details>

<details>
<summary>TRAE 中文版：完整 URL 和模型开关</summary>

在 IDE 或 Agent 窗口打开「设置 → 模型 → 添加模型 → 自定义模型」。本页提供完整接口路径，打开「完整 URL」再粘贴。

![TRAE 添加模型与完整 URL 选项](../src/new_api_cockpit/static/manual-images/trae-add.webp)

保存后关闭 [Auto Mode](https://docs.trae.cn/ide_trae-built-in-models#hcQgDy6X5)，在对话输入框右下角选择模型。若菜单里没有，检查[自定义模型](https://docs.trae.cn/ide_custom-models)列表中的开关。

![TRAE 自定义模型启用开关](../src/new_api_cockpit/static/manual-images/trae-manage.webp)

</details>

其他图文可直接对照：[Codex 网关设置](https://learn.chatgpt.com/docs/enterprise/connect-to-a-gateway) · [WorkBuddy 自定义模型](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model#自定义) · [Chatbox 自定义提供商](https://chatboxai.app/zh/guide/byok/zenmux)。只参考操作位置，配置值以本站页面为准。

## Windows、Linux 和 macOS

页面分开选择三个系统，不再把 macOS 与 Linux 合成一个选项。

| 客户端 | macOS | Windows 原生 | Linux / WSL |
| --- | --- | --- | --- |
| Claude Code | CLI / 扩展 | CLI / 扩展，命令用 PowerShell | CLI / 扩展 |
| GitHub Copilot | VS Code 桌面端 | VS Code 桌面端 | VS Code 桌面端；远程 Agent Host 另见[远程连接说明](#github-copilot) |
| Codex | CLI / 桌面 / IDE | CLI / 桌面 / IDE | CLI / IDE；[桌面版为预览](https://learn.chatgpt.com/docs/linux/linux-app) |
| WorkBuddy | 官方桌面版 | 官方桌面版 | 按官方[统信 UOS](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Installation-UOS-Guide) / 银河麒麟说明，不概括为任意发行版 |
| Hermes Agent | CLI | [原生安装](https://github.com/NousResearch/hermes-agent#quick-install)，不强制 WSL | CLI；WSL 使用 Linux 用户目录 |
| Claude Desktop | 桌面 Gateway | 桌面 Gateway | [Linux beta](https://code.claude.com/docs/en/desktop-linux)；先检查安装版是否提供 Gateway 入口 |
| Cursor（Grok Build） / TRAE / Qoder / Chatbox | 桌面版 | 桌面版 | 按官方下载页选择发行版和架构，不把桌面版等同于无图形服务器 |
| CC Switch | 原生桌面版 | 原生桌面版 | 当前要求 glibc 2.35+、WebKitGTK 4.1；RHEL / Rocky / Alma 8–9 不在[支持范围](https://github.com/farion1231/cc-switch#installation) |
| OpenClaw | CLI / Control UI | [原生 CLI](https://docs.openclaw.ai/platforms/windows)；也可选择 WSL | CLI / Control UI |
| Pi Agent | CLI | [原生运行需 Bash 环境](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/windows.md)，可用 Git for Windows；也可 WSL | CLI |
| DeepSeek Harness | 本地 Web UI | 本地 Web UI | 本地 Web UI；[官方 npm 启动方式](https://github.com/deepseek-ai/deepseek-harness#run) |
| CodeBuddy | IDE / 插件 / CLI | IDE / 插件 / CLI | 按官方安装要求选择包或 CLI |
| curl | Bash / Zsh | **PowerShell 7.3+ + curl.exe** | Bash |

WSL、SSH、容器或远程扩展的配置写在**客户端实际运行的环境**里。Windows 本机配置不会自动传到 WSL / Linux。
桌面图标启动的应用也不会自动继承另一个终端里的 `export` 或 `$env:`。

### 常见配置位置

下表是未自定义配置目录、普通用户安装的默认位置；网页会随系统切换显示。

| 内容 | macOS | Linux | Windows |
| --- | --- | --- | --- |
| Codex | `~/.codex/config.toml`、`auth.json` | 同左 | `%USERPROFILE%\.codex\config.toml`、`auth.json` |
| Hermes | `~/.hermes/config.yaml` | 同左 | `%USERPROFILE%\.hermes\config.yaml` |
| Pi | `~/.pi/agent/models.json` | 同左 | `%USERPROFILE%\.pi\agent\models.json` |
| CodeBuddy | `~/.codebuddy/models.json` | 同左 | `%USERPROFILE%\.codebuddy\models.json` |
| OpenClaw | `~/.openclaw/openclaw.json` | 同左 | `%USERPROFILE%\.openclaw\openclaw.json` |
| Claude Code 的 VS Code 扩展 | `~/Library/Application Support/Code/User/settings.json` | `~/.config/Code/User/settings.json` | `%APPDATA%\Code\User\settings.json` |

`CODEX_HOME`、`HERMES_HOME` / profile、`PI_CODING_AGENT_DIR` 等自定义目录优先；VS Code Profile、Remote SSH、WSL 以 **Preferences: Open User Settings (JSON)** 实际打开的位置为准。
修改前备份。文件不要多出 `.txt` 后缀；JSON 不加注释或尾随逗号，TOML 顶层字段放在表头之前。
macOS/Linux 将含 KEY 的文件设为 `600`；Windows 限本人访问，不放到项目仓库。

## 各步骤中的配置

| 客户端 / 方式 | 放置位置 |
| --- | --- |
| Claude Code CLI | 第 2 步：当前终端连接；第 3 步：本次启动命令 |
| Claude Code VS Code 扩展 | 第 3 步：用户 settings.json 只配置网关地址和认证信息，不写入模型 ID |
| GitHub Copilot | 第 3 步：VS Code 的密钥输入框和 API 类型；第 4 步：填写模型规格，复制单个模型对象到 `chatLanguageModels.json` 的 `models` 数组 |
| Codex CLI | 第 2 步：config.toml；第 3 步：auth.json；第 5 步：启动命令 |
| Codex 桌面 / IDE | 第 2、3 步：两个文件；第 5 步：相应界面的重启和选模说明，不显示 CLI 启动命令 |
| WorkBuddy | 第 2 步：供应商；第 3 步：完整 URL、KEY 和模型 |
| Hermes | 第 2 步：providers.newapi；第 4 步：指定提供商与模型的命令 |
| Claude Desktop | 第 2 步：Gateway；第 3 步：Models |
| Cursor | 第 1 步：网关地址；第 2 步：KEY；第 3 步：模型 |
| CC Switch | 第 2 步：连接字段；第 4 步：目标客户端启动命令 |
| TRAE / Qoder / Chatbox / OpenClaw | 保留各自配置、保存和选模步骤，文件或表单字段紧跟对应步骤 |
| Pi Agent | 第 1 步：安装命令；第 3 步：models.json；第 4 步：启动命令 |
| DeepSeek Harness | 第 1 步：本机 Web UI 启动；第 3 步：提供商字段；第 4 步：添加模型 |
| CodeBuddy IDE / 插件 | 第 3 步：models.json；第 4 步：会话模型 ID |
| CodeBuddy CLI | 第 3 步：Chat / Responses 的 models.json；第 4 步：启动命令 |
| curl | 第 3 步：对应终端和协议的完整请求 |

## 几个容易弄错的地方

### Claude Code 和 Claude 桌面应用用不同的配置入口

- CLI：在启动 Claude 的同一个终端设置 `ANTHROPIC_AUTH_TOKEN`，只填模型 KEY，不加 Bearer 前缀。输入 `/status` 核对网关和认证来源。
- [VS Code 扩展](https://code.claude.com/docs/en/llm-gateway-connect#vs-code-extension)：在用户设置 JSON 合并 `claudeCode.environmentVariables` 数组，保留其他项。模型在扩展中选择。
- [Claude Desktop](https://claude.com/docs/third-party/claude-desktop/in-app-configuration)：在登录页点 Help → Troubleshooting → Enable Developer Mode，再打开 Developer → Configure Third-Party Inference。Gateway 地址不要加 `/v1`。可用 [Test model discovery](https://claude.com/docs/third-party/claude-desktop/models) 发现模型，或手动添加。首个模型是默认项。应用配置后按 Save & Restart。

### Codex：先确认已有提供商，再决定是否改文件

CLI 在 `/config → Sessions → Model providers` 查看，桌面端在 Settings → Model Providers 查看，[IDE 扩展](https://learn.chatgpt.com/docs/ide/settings)从齿轮 → Codex Settings → Open config.toml 打开。已配置好本站网关就不用重复添加。官方界面的 **API key variable** 填环境变量名，不填密钥。本站的复制示例采用下面的双文件方式。

`config.toml` 设置 `model_provider = "newapi"`、`cli_auth_credentials_store = "file"`；Provider 内写 `/v1` 地址、`wire_api = "responses"` 和 `requires_openai_auth = true`。
`auth.json` 单独保存 `auth_mode: apikey` 和 `OPENAI_API_KEY`，使用本人模型 KEY，不是用户 PAT；字段结构见 [OpenAI 源码](https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/storage.rs)。
两个文件在同一个 `CODEX_HOME`。CLI 用 `--model` 选择当前会话；教程不写顶层 `model`，也不覆盖推理、上下文或搜索设置。
自定义模型别名若不在菜单中，需要匹配的模型目录元数据，不能承诺仅写入连接就一定会显示。
CLI 用 `/status` 核对当前提供商和模型，`codex login status` 只检查认证来源。若仍走旧地址，核对用户级配置、profile、启动参数和 `CODEX_HOME`。

### Pi Agent 不是旧包名

安装按[当前官方 README](https://github.com/earendil-works/pi/tree/main/packages/coding-agent#readme)，npm 包为 `@earendil-works/pi-coding-agent`，要求 Node.js 22.19+。
`models.json` 只合并 `providers.newapi`，按[官方命令行解析规则](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/cli/args.ts)用 `pi --provider newapi --model 模型ID` 启动；不设置默认模型、价格、上下文或推理能力。
保存后在 Pi 输入 `/model` 重新加载。若仍用旧 KEY，按顺序核对 `--api-key`、`auth.json`、`models.json`、环境变量。
Pi 的密钥字符串支持环境插值和命令解析，生成器按[官方转义规则](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md)转义字面 `$` 和开头的 `!`，避免 KEY 被当成变量或命令。

### 地址或模型已经改过，为什么还是旧的？

- **Hermes**：用 `hermes config edit` 编辑，`hermes config check` 检查。使用 [work 配置](https://hermesagent.com/docs/user-guide/profiles)时，这两条命令和启动命令都在 `hermes` 后加 `-p work`。
- **OpenClaw**：在同一 profile 下运行 `openclaw config file` 确认路径，修改后用 [`openclaw config validate`](https://docs.openclaw.ai/cli/config) 检查格式。用 `/model newapi/模型ID -s` 只切换当前会话，用 `/status` 确认。
- **DeepSeek Harness**：保存后新会话可用，无需重启。选模会改变新会话的默认值，已有会话可能仍用原模型。标题和翻译另看「辅助模型」。
- **Cursor / Grok Build**：Refresh Model List 不会扫描本站，请手动 Add Custom Model。先用标准聊天验证；Tab 补全不走自带 KEY。
- **Qoder**：用独立应用，完成「校验并添加模型」后在对话框里选择。[IDE 文档](https://docs.qoder.com/zh/user-guide/chat/custom-models)只列出指定供应商。独立应用官方示例地址带 `/v1`，未单列 Messages；若报 404，核对最终请求路径是否为 `/v1/messages`。
- **Chatbox**：检查该模型是否单独指定了 API 模式，覆盖了提供商的选择。

### CodeBuddy 的模型文件与协议

IDE / 插件用完整 Chat URL；CLI 选择 Responses 时，`models.json` 中设 `"api": "openai-responses"`，`url` 填到 `/v1`。
[`CODEBUDDY_BASE_URL`](https://www.codebuddy.cn/docs/cli/env-vars) 只修改内置 Chat 请求的地址，不能把请求切换为 Messages。
如配置未生效，检查项目级 `.codebuddy/models.json` 是否覆盖了同名模型。
同 id 模型替换，不重复追加；不生成 `availableModels`，已有白名单需用户明确加入所选模型。
为避免含 `${...}` 的真实 KEY 被文件解析器展开，生成器拒绝将这种 KEY 写入 CodeBuddy 文件，提示使用客户端安全凭据输入；错误不回显 KEY。

### 用 curl 对照结果

使用 curl 7.76.0+。Windows 选 PowerShell 7.3+ 并调用 `curl.exe`。手动执行会发出一次真实请求，可能计费。

| 协议 | 在响应 JSON 中找回复 |
| --- | --- |
| Chat | `choices[0].message.content` |
| Responses | 遍历 `output`，查找 `type: message` 的项，再从 `content` 中取 `output_text` 块的 `text` |
| Messages | 遍历 `content`，取 `type: text` 块的 `text` |

### 不自动修改默认模型

除客户端本身的行为提示外，教程不替用户改默认模型、角色映射、回退模型、允许列表、温度或上下文窗口。
CLI 用本次启动参数，GUI 保存连接后在模型菜单中明确选择。
工具调用、图片、思考等能力按模型和渠道的实际支持设置，不根据名称预填能力开关。

## 权限、KEY 与查询

- 模型客户端使用 `/keys` 中的模型 KEY（通常 `sk-` 开头）。账户 MCP 和余额插件使用 `/security` 中的用户 API PAT（新式通常 `nap_` 开头），两种凭据不能混用。
- 仅列出当前用户自己的令牌；管理员在本页也不能选择其他用户的 KEY。KEY 不进入页面明文、URL、日志或浏览器存储。
- 读取模型仍受令牌分组、模型权限、IP 白名单、额度、状态和有效期限制；不改为全站模型目录，不调整 `auto` 分组处理。
- 不创建 PAT 或令牌，不改额度，不发送模型生成或客户端验证请求。用户手动在客户端对话、测试连接、运行任务时，按实际调用计费。
- 保留现有 15 秒读取 / 复制期限、取消与会话失效处理。模型查询与 KEY 读取不自动重试，不新增轮询或凭据缓存。

| 方法 | 地址 | 用途 |
| --- | --- | --- |
| GET | `/cockpit/api/manual/tokens` | 本人令牌列表，只返回脱敏 KEY |
| POST | `/cockpit/api/manual/models` | 所选令牌的可用模型 |
| POST | `/cockpit/api/manual/key` | 用户明确点击含 KEY 复制后，读取完整 KEY |

POST 仍要求同源会话、`X-Cockpit-Manual: 1`、`X-Cockpit-Session` 和 `{"token_id": 123}`；脚本使用管理员 PAT 时仍限定本人。
不接受另一用户 ID、任意上游地址或模型 KEY 作为 Cockpit 认证凭据。令牌列表最多 2000 项，超出时报错，不静默遗漏。
API 调试器不允许执行这三个接口；无新增数据库表、权限、迁移或后台任务。

## 本地验证

- 纯配置生成与 DOM 用例覆盖三系统、所有接入方式及已启用协议，含 CC Switch 两个目标共 129 种组合；单独检查地址、文件路径、JSON/TOML/YAML、字面值转义和每一步的片段放置。
- 离线浏览器 `tests/browser/manual-regression.cjs` 使用真实模板和资源，覆盖桌面 / 手机布局、16 个工具下拉项、逐字段复制、KEY 不回显，以及切换时不增加上游请求。
- 上述验证不安装或启动真实客户端，不调用真实模型，不等同于逐客户端真实网关验收。

GitHub Copilot、TRAE、DeepSeek Harness、CC Switch 的八张官方截图均为同源静态资源，来源和许可见 [NOTICE](../NOTICE)。
