/*
 * /cockpit/manual: source-backed tutorials and a dependency-free text builder.
 * No requests, execution, DOM, storage, credential lookup, or clipboard access.
 * UI contract: preview with API_KEY (or omit key); pass an actual key ONLY in
 * the explicit copy handler. Render all returned strings as text, never HTML.
 * Protocols describe the documented client scope, NOT a live gateway test.
 */
(() => {
  'use strict';

  const guides = [
    {
      "id": "claude-code",
      "title": "Claude Code",
      "description": "选择 CLI 或 VS Code 扩展，按对应入口配置 Anthropic Messages。",
      "protocols": [
        "anthropic"
      ],
      "defaultProtocol": "anthropic",
      "steps": [
        {
          "title": "安装并打开终端",
          "body": "安装 Claude Code，运行 claude --version 确认安装成功。{terminalHint}"
        },
        {
          "title": "设置本站地址和模型 KEY",
          "body": "在启动 Claude 的终端执行下方命令。只在当前终端清除旧的 ANTHROPIC_API_KEY，使用 ANTHROPIC_AUTH_TOKEN 连接本站。根地址后不要加 /v1。",
          "snippets": [
            0
          ],
          "reference": {
            "title": "Claude Code：连接 LLM 网关",
            "url": "https://code.claude.com/docs/en/llm-gateway-connect"
          }
        },
        {
          "title": "启动所选模型",
          "body": "进入自己的项目目录后执行下方命令。--model 原样传入所选模型 ID，只对本次会话生效，不改默认模型。",
          "snippets": [
            1
          ]
        },
        {
          "title": "核对网关和认证来源",
          "body": "运行 /status。在 Status 页核对 Anthropic base URL 是否为本站根地址，Auth token 是否来自 ANTHROPIC_AUTH_TOKEN。没有地址行时，回到执行第 2 步的终端重新启动 Claude。",
          "reference": {
            "title": "官方排错步骤",
            "url": "https://code.claude.com/docs/en/llm-gateway-connect#check-for-an-existing-configuration"
          }
        },
        {
          "title": "验证一次对话",
          "body": "新建会话发送一条短消息，在本站使用日志查看实际模型。若模型不在菜单里，可用第 3 步的命令指定本次会话。"
        }
      ],
      "notes": [
        "ANTHROPIC_AUTH_TOKEN 只填模型 KEY，不加 Bearer 前缀。已有登录或其他认证变量时，先用 /status 确认当前来源。"
      ],
      "sources": [
        {
          "title": "Claude Code：连接 LLM 网关",
          "url": "https://code.claude.com/docs/en/llm-gateway-connect"
        },
        {
          "title": "Claude Code：启动参数与模型选择",
          "url": "https://code.claude.com/docs/en/model-config"
        },
        {
          "title": "Claude Code：VS Code 扩展",
          "url": "https://code.claude.com/docs/en/vs-code"
        },
        {
          "title": "安装与系统支持",
          "url": "https://code.claude.com/docs/en/setup"
        }
      ],
      "scope": "终端 / VS Code 扩展",
      "installURL": "https://code.claude.com/docs/en/setup",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01",
      "variants": [
        {
          "id": "cli",
          "title": "CLI 终端"
        },
        {
          "id": "vscode",
          "title": "VS Code 扩展"
        }
      ]
    },
    {
      "id": "codex",
      "title": "Codex",
      "description": "连接 OpenAI Responses：config.toml 保存网关，auth.json 保存模型 KEY。",
      "protocols": [
        "responses"
      ],
      "defaultProtocol": "responses",
      "steps": [
        {
          "title": "备份并找到配置目录",
          "body": "如果列表中已有本站网关，直接切换即可。使用下方文件配置时，先退出客户端，备份 {codexDir} 内的 config.toml 和 auth.json。设置过 CODEX_HOME 时以该目录为准。",
          "route": "/config → Sessions → Model providers",
          "reference": {
            "title": "查看官方连接图解",
            "url": "https://learn.chatgpt.com/docs/enterprise/connect-to-a-gateway"
          }
        },
        {
          "title": "合并配置",
          "body": "把 model_provider 和 cli_auth_credentials_store 放在第一个 [表头] 之前。已有 [model_providers.newapi] 时只替换该节；其他提供商和个人设置保留。base_url 到 /v1 为止。",
          "snippets": [
            0
          ]
        },
        {
          "title": "写入 auth.json",
          "body": "将本步 JSON 单独保存到同一目录的 auth.json。使用模型 KEY，先备份旧登录文件；不要把新旧凭据混在一起。",
          "snippets": [
            1
          ]
        },
        {
          "title": "设置文件权限并排除冲突",
          "body": "{permissionHint} requires_openai_auth 开启 Codex 认证，cli_auth_credentials_store = \"file\" 指定使用 auth.json。若仍读到旧密钥，请核对 OPENAI_API_KEY、CODEX_API_KEY 和 CODEX_HOME。"
        },
        {
          "title": "启动本次会话",
          "body": "在项目目录运行本步命令。--model 只选择本次会话，不写入默认模型。",
          "snippets": [
            2
          ]
        },
        {
          "title": "确认当前提供商",
          "body": "启动后输入 /status 检查提供商和模型。codex login status 只能检查认证方式。仍连到旧地址时，检查用户级文件、当前 profile 和启动参数。"
        }
      ],
      "notes": [
        "CLI 与 IDE 共用配置和认证缓存；切换账号或执行登出前，先确认当前 CODEX_HOME。",
        "若组织策略强制使用系统凭据库，文件设置可能无法生效，请联系管理员。",
        "下方配置使用文件认证。官方图解中如果出现 API key variable，那里填环境变量名，不能粘贴密钥本身。两种方式任选其一。"
      ],
      "sources": [
        {
          "title": "OpenAI：CLI 和桌面端连接网关（图文）",
          "url": "https://learn.chatgpt.com/docs/enterprise/connect-to-a-gateway"
        },
        {
          "title": "OpenAI：Codex 配置与自定义提供商",
          "url": "https://learn.chatgpt.com/docs/config-file/config-advanced#custom-model-providers"
        },
        {
          "title": "OpenAI：认证与 auth.json 文件存储",
          "url": "https://learn.chatgpt.com/docs/auth#credential-storage"
        },
        {
          "title": "OpenAI 官方：auth.json 文件结构",
          "url": "https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/storage.rs"
        },
        {
          "title": "OpenAI：用户设置与项目设置的优先级",
          "url": "https://learn.chatgpt.com/docs/config-file/config-basic"
        },
        {
          "title": "安装与系统支持",
          "url": "https://learn.chatgpt.com/docs/codex/cli"
        },
        {
          "title": "OpenAI：认证与其他提供商",
          "url": "https://learn.chatgpt.com/docs/auth#alternative-model-providers"
        }
      ],
      "scope": "终端 / 桌面 / IDE 扩展",
      "installURL": "https://learn.chatgpt.com/docs/codex/cli",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01",
      "variants": [
        {
          "id": "cli",
          "title": "CLI 终端"
        },
        {
          "id": "desktop",
          "title": "桌面应用"
        },
        {
          "id": "vscode",
          "title": "IDE 扩展"
        }
      ]
    },
    {
      "id": "github-copilot",
      "title": "GitHub Copilot",
      "scope": "VS Code 内置聊天 / 自定义端点",
      "description": "用本站 KEY 在 VS Code 的 Copilot 聊天中选用模型。此配置不接管 Tab 行内补全，无需安装 Cockpit 余额插件。",
      "protocols": ["chat", "responses", "anthropic"],
      "defaultProtocol": "chat",
      "platforms": ["macos", "windows", "linux"],
      "checkedAt": "2027-01-01",
      "installURL": "https://code.visualstudio.com/docs/setup/copilot",
      "steps": [
        {
          "title": "允许 Copilot 使用自己的模型",
          "route": "VS Code 设置 → 搜索 chat.agentHost.byokModels.enabled → 启用",
          "body": "在桌面版 VS Code 打开聊天，选择 Copilot。使用 Copilot 会话时开启上面的实验选项。若使用公司管理的 Business 或 Enterprise 账号，还需要组织允许自带模型密钥（BYOK）。",
          "reference": {
            "title": "查看自带密钥的要求",
            "url": "https://code.visualstudio.com/docs/agent-customization/model-providers#bring-your-own-language-model-key"
          }
        },
        {
          "title": "添加自定义端点",
          "route": "Chat: Manage Language Models → Add Models → Custom Endpoint",
          "body": "按 {commandPalette} 打开命令面板，运行上面的命令。也可从聊天框的模型菜单点齿轮进入。添加本站网关时请选 Custom Endpoint，不选 OpenAI 或 Anthropic 官方服务。",
          "image": {
            "src": "/cockpit/static/manual-images/copilot-models.png",
            "width": 2062,
            "height": 790,
            "alt": "VS Code 的 Language Models 页面，右上角有 Add Models 按钮",
            "caption": "点击右上角的 Add Models…，再选 Custom Endpoint。",
            "source": "https://code.visualstudio.com/docs/agent-customization/language-models#manage-language-models"
          }
        },
        {
          "title": "在 VS Code 的输入框里填 KEY",
          "body": "分组名和显示名可自定，方便在聊天时找到本站。用「复制 KEY」把模型 KEY 粘贴到 API Key 输入框，不加 Bearer 前缀。API Type 选下面这一项。已有同一连接时直接编辑，换 KEY 可看最后一步。",
          "snippets": [0],
          "reference": {
            "title": "官方自定义端点步骤",
            "url": "https://code.visualstudio.com/docs/agent-customization/model-providers#add-a-custom-endpoint-model"
          }
        },
        {
          "title": "配置所选模型",
          "route": "chatLanguageModels.json → vendor 为 customendpoint 的分组 → models 数组",
          "body": "填好下方四项规格后，点「复制模型 JSON」。在 VS Code 自动打开的文件里，将对象放进 models 数组；已有示例或同 ID 对象时替换它，保留其他模型和 apiKey 引用。不要覆盖整个文件，也不要粘贴到 settings.json。",
          "snippets": [1],
          "reference": {
            "title": "查看字段和上下文窗口说明",
            "url": "https://code.visualstudio.com/docs/agent-customization/model-providers#custom-endpoint-configuration-reference"
          }
        },
        {
          "title": "选择模型并验证",
          "route": "聊天 → 新建 Copilot 会话 → 模型选择器 → 本站分组",
          "body": "保存文件，在模型菜单中手动选中所加模型，不用 Auto。若未出现，重启 VS Code，检查 BYOK 开关和组织策略。Agent 需要模型和渠道都支持工具调用。发一条短消息后到本站使用日志核对，实际调用可能计费。"
        },
        {
          "title": "更换 KEY 或排查连接",
          "body": "重新运行 Chat: Manage Language Models，点击本站分组右侧的齿轮更换 KEY。401 检查密钥和有效期；404 检查 apiType 和完整地址，路径中只应有一个 /v1。",
          "image": {
            "src": "/cockpit/static/manual-images/copilot-provider.png",
            "width": 1713,
            "height": 489,
            "alt": "VS Code 模型提供商一行最右侧的齿轮",
            "caption": "微软示例图：在你创建的分组上找齿轮，图中供应商仅作示意。",
            "source": "https://code.visualstudio.com/docs/agent-customization/model-providers#update-model-provider-details"
          }
        }
      ],
      "notes": [
        "这里使用模型 KEY，不使用 GitHub 访问令牌或本站用户 PAT。VS Code 保存密钥，模型 JSON 不含 KEY。",
        "手动配置模型时只在模型对象内填写 url。如果分组也设置了 url，VS Code 会改用自动发现，忽略 models 列表。",
        "使用 SSH、WSL 等远程 Agent Host 时，只有受信任的主机才考虑开启 chat.agentHost.byokModels.directEndpoints.enabled。远程主机会收到密钥并直接调用网关，要求可访问的公开 HTTPS 地址。"
      ],
      "sources": [
        {"title": "VS Code：自带密钥与自定义端点", "url": "https://code.visualstudio.com/docs/agent-customization/model-providers"},
        {"title": "VS Code：选择和管理聊天模型（图文）", "url": "https://code.visualstudio.com/docs/agent-customization/language-models"},
        {"title": "VS Code：启用 GitHub Copilot", "url": "https://code.visualstudio.com/docs/setup/copilot"}
      ]
    },
    {
      "id": "workbuddy",
      "title": "WorkBuddy",
      "description": "WorkBuddy 桌面端：用可视化自定义模型连接 OpenAI Chat。",
      "protocols": [
        "chat"
      ],
      "defaultProtocol": "chat",
      "steps": [
        {
          "title": "打开模型设置",
          "body": "安装并登录 WorkBuddy 桌面端，点击左下角头像进入设置。",
          "route": "头像 → 设置 → 模型 → 添加模型",
          "reference": {
            "title": "查看官方入口截图",
            "url": "https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model#自定义模型管理"
          }
        },
        {
          "title": "选择自定义供应商",
          "body": "展开「提供商」，选择「自定义 / Custom」。不要选腾讯云套餐或其他厂商预设。",
          "snippets": [
            0
          ]
        },
        {
          "title": "填写完整地址，勾选自定义协议",
          "body": "在「接口地址」填完整 URL，复制模型名称和 API KEY。展开高级配置，勾选「自定义协议」后保存，避免客户端再次补全路径。",
          "snippets": [
            1
          ],
          "route": "高级配置 → 自定义协议",
          "reference": {
            "title": "对照官方表单截图",
            "url": "https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model#自定义"
          }
        },
        {
          "title": "在任务中选中模型",
          "body": "回到任务窗口，在模型选择器的「自定义模型」分组里选中刚保存的模型。灰色不可选时，点击「前往配置」，检查接口地址和 KEY 是否已保存。"
        },
        {
          "title": "检查请求路径",
          "body": "手动发送一条短消息。若报 404，检查接口地址是否只含一次 /v1/chat/completions。"
        }
      ],
      "notes": [
        "「自定义协议」只控制地址补全，不会把 Chat 请求转换成 Responses 或 Messages。",
        "使用本站模型时从本站余额扣费。"
      ],
      "sources": [
        {
          "title": "WorkBuddy 官方：模型配置、自定义模型与协议开关",
          "url": "https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model"
        },
        {
          "title": "银河麒麟 V10 安装说明",
          "url": "https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Installation-Kylin-Guide"
        }
      ],
      "scope": "桌面办公工具",
      "installURL": "https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "hermes",
      "title": "Hermes",
      "description": "Hermes Agent：在 config.yaml 声明独立提供商，明确选择 Chat、Responses 或 Messages。",
      "protocols": [
        "chat",
        "responses",
        "anthropic"
      ],
      "defaultProtocol": "chat",
      "steps": [
        {
          "title": "安装并找到当前配置",
          "body": "安装后运行 hermes config edit，默认文件是 {hermesFile}。设置过 HERMES_HOME 时，以命令打开的文件为准。使用 work 配置时，运行 hermes -p work config edit。",
          "reference": {
            "title": "Hermes：独立配置（Profile）",
            "url": "https://hermesagent.com/docs/user-guide/profiles"
          }
        },
        {
          "title": "合并提供商配置",
          "body": "找到 providers，在下面合并 newapi，保留其他连接。transport 指定调用协议；YAML 层级用空格缩进。",
          "snippets": [
            0
          ],
          "reference": {
            "title": "Hermes：命名提供商与协议",
            "url": "https://hermesagent.com/docs/integrations/providers#named-custom-providers"
          }
        },
        {
          "title": "检查当前配置",
          "body": "保存后执行 hermes config check；使用 work 配置时执行 hermes -p work config check。检查通过后再连接网关。"
        },
        {
          "title": "启动本次会话",
          "body": "在项目目录执行下方命令。使用 work 配置时，在 hermes 后加 -p work，再接 --provider 和 --model。",
          "snippets": [
            1
          ]
        },
        {
          "title": "核对并使用",
          "body": "在会话中输入 /model，核对提供商为 newapi、模型 ID 与本站一致。可手动发一条短消息验证。{permissionHint}"
        }
      ],
      "notes": [
        "示例不修改 model.default。标题、压缩或视觉任务如果仍走其他提供商，请核对 auxiliary 配置。"
      ],
      "sources": [
        {
          "title": "Hermes：命名提供商与协议",
          "url": "https://hermesagent.com/docs/integrations/providers#named-custom-providers"
        },
        {
          "title": "Hermes 官方：模型配置示例",
          "url": "https://github.com/NousResearch/hermes-agent/blob/main/cli-config.yaml.example"
        },
        {
          "title": "Hermes：配置目录与辅助模型",
          "url": "https://hermesagent.com/docs/user-guide/configuration"
        },
        {
          "title": "安装与系统支持",
          "url": "https://github.com/NousResearch/hermes-agent#quick-install"
        },
        {
          "title": "Hermes：独立配置（Profile）",
          "url": "https://hermesagent.com/docs/user-guide/profiles"
        }
      ],
      "scope": "终端 Agent",
      "installURL": "https://github.com/NousResearch/hermes-agent#quick-install",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "claude-app",
      "title": "Claude App",
      "description": "Claude 桌面应用：通过 Third-Party Inference 的 Gateway 接入 Messages。",
      "protocols": [
        "anthropic"
      ],
      "defaultProtocol": "anthropic",
      "steps": [
        {
          "title": "打开第三方推理设置",
          "body": "从登录页打开菜单。macOS 使用屏幕顶部菜单栏，Windows 和 Linux 使用左上角 ☰。启用开发者模式后，在 Developer 中打开 Configure Third-Party Inference…。若组织已禁用该菜单，请联系管理员。",
          "route": "Help → Troubleshooting → Enable Developer Mode",
          "reference": {
            "title": "Anthropic：打开第三方推理设置",
            "url": "https://claude.com/docs/third-party/claude-desktop/in-app-configuration"
          }
        },
        {
          "title": "填写 Gateway 连接",
          "body": "在 Connection 中将 Inference provider 设为 Gateway。地址不带 /v1，应用会补上 /v1/messages。若使用 Static API key，把模型 KEY 粘贴到 Gateway API key，选择 Bearer。",
          "snippets": [
            0
          ],
          "route": "Connection → Inference provider → Gateway"
        },
        {
          "title": "发现或手动添加模型",
          "body": "支持自动发现时，点击 Test model discovery，再从 Choose a model 选择。也可以手动添加下方 Model ID；Display name 只是显示名。首个模型会成为默认项，请保留原列表顺序。",
          "snippets": [
            1
          ],
          "reference": {
            "title": "Anthropic：发现模型与默认模型",
            "url": "https://claude.com/docs/third-party/claude-desktop/models"
          }
        },
        {
          "title": "应用配置并重启",
          "body": "可用 Test connection 检查连接，可能产生费用。应用配置并重启后，打开新会话选择模型。",
          "route": "Apply Changes → Save & Restart"
        },
        {
          "title": "检查实际调用",
          "body": "发送简短消息，再到本站使用日志确认模型和用量。若无请求，请核对当前客户端是否使用了刚保存的 Gateway。"
        }
      ],
      "notes": [
        "Claude App 不读取 Claude Code 的 ANTHROPIC_BASE_URL 或 ~/.claude/settings.json；必须在桌面应用的 Gateway 设置中配置。",
        "第三方推理的功能范围取决于桌面版本和组织策略；不承诺所有 Chat、Cowork、Code 或移动端入口都使用这套连接。"
      ],
      "sources": [
        {
          "title": "Anthropic：打开第三方推理设置",
          "url": "https://claude.com/docs/third-party/claude-desktop/in-app-configuration"
        },
        {
          "title": "Anthropic 官方：Claude Desktop Gateway",
          "url": "https://claude.com/docs/third-party/claude-desktop/gateway"
        },
        {
          "title": "Anthropic：发现模型与默认模型",
          "url": "https://claude.com/docs/third-party/claude-desktop/models"
        },
        {
          "title": "Anthropic 官方：Linux 桌面版 beta",
          "url": "https://code.claude.com/docs/en/desktop-linux"
        }
      ],
      "scope": "桌面应用",
      "installURL": "https://claude.com/docs/third-party/claude-desktop/installation",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "cursor",
      "title": "Cursor",
      "description": "新版 Cursor 已更名为 Grok Build。以下步骤用于桌面编辑器的 OpenAI 兼容对话。",
      "protocols": [
        "chat"
      ],
      "defaultProtocol": "chat",
      "steps": [
        {
          "title": "先设置网关地址",
          "body": "旧版从 Cursor Settings 进入。先开启 Override OpenAI Base URL，填入下方地址，末尾保留 /v1，不要追加 /chat/completions。",
          "snippets": [
            0
          ],
          "route": "Grok Build Settings → Models → API Keys",
          "reference": {
            "title": "Grok Build：自带 API Key 的适用范围",
            "url": "https://docs.grok.com/build/agents-window/help/models-and-usage/api-keys"
          }
        },
        {
          "title": "启用 OpenAI API Key",
          "body": "确认地址指向本站，再把模型 KEY 填到 OpenAI API Key，启用对应开关。",
          "snippets": [
            1
          ]
        },
        {
          "title": "添加并选择模型",
          "body": "搜索完整模型 ID，点击 Add Custom Model。Refresh Model List 只刷新内置目录，找不到本站模型时请手动添加。",
          "snippets": [
            2
          ],
          "reference": {
            "title": "Cursor 官方支持回复：第三方网关地址与手动添加模型",
            "url": "https://forum.cursor.com/t/cursor-cannot-connect-to-the-third-party-relay-station/164487/5"
          }
        },
        {
          "title": "验证普通对话",
          "body": "新建对话，手动选择该模型，用 Ask 发送一条短消息，再在本站日志核对。若普通对话可用而 Agent 失败，请检查模型的工具调用能力。"
        }
      ],
      "notes": [
        "OpenAI 自带密钥模式适用于标准非推理聊天模型。Tab 补全使用内置模型，不走 BYOK。",
        "请求会经过客户端厂商的服务器，只有内网能访问的网关可能无法连接。"
      ],
      "sources": [
        {
          "title": "Grok Build：自带 API Key 的适用范围",
          "url": "https://docs.grok.com/build/agents-window/help/models-and-usage/api-keys"
        },
        {
          "title": "Cursor 官方支持回复：第三方网关地址与手动添加模型",
          "url": "https://forum.cursor.com/t/cursor-cannot-connect-to-the-third-party-relay-station/164487/5"
        },
        {
          "title": "安装与系统支持",
          "url": "https://cursor.com/download"
        },
        {
          "title": "Cursor 更名说明",
          "url": "https://grok.com/news/cursor-is-now-grok-build"
        }
      ],
      "scope": "Grok Build / 桌面编辑器",
      "installURL": "https://cursor.com/download",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "cc-switch",
      "title": "CC Switch",
      "description": "CC Switch：选择目标客户端，直连或通过本地路由转换协议。",
      "protocols": [
        "chat",
        "responses",
        "anthropic"
      ],
      "defaultProtocol": "anthropic",
      "steps": [
        {
          "title": "选择目标客户端",
          "body": "先备份原配置。在本页选好目标客户端和上游协议，再到 CC Switch 对应应用中添加供应商。",
          "route": "目标应用 → 添加供应商 → 自定义配置",
          "reference": {
            "title": "CC Switch：添加供应商与模型列表",
            "url": "https://github.com/farion1231/cc-switch/blob/main/docs/user-manual/zh/2-providers/2.1-add.md"
          }
        },
        {
          "title": "填写连接",
          "body": "关闭「完整 URL」，填写地址和 KEY。在「高级选项」中确认上游格式。不要再拼接具体的请求路径。",
          "snippets": [
            0
          ],
          "routingImages": {
            "claude-code:responses": {
              "src": "/cockpit/static/manual-images/cc-claude-responses.png",
              "width": 1800,
              "height": 1880,
              "alt": "Claude Code 路由供应商的 OpenAI Responses 格式",
              "caption": "Claude Code 接 Responses。图中地址和模型仅作示例。",
              "source": "https://github.com/farion1231/cc-switch/blob/main/docs/guides/claude-codex-routing-guide-zh.md"
            },
            "codex:anthropic": {
              "src": "/cockpit/static/manual-images/cc-codex-messages.png",
              "width": 1800,
              "height": 1880,
              "alt": "Codex 路由供应商的 Anthropic Messages 格式",
              "caption": "Codex 接 Messages。请填本站地址，保留原模型顺序。",
              "source": "https://github.com/farion1231/cc-switch/blob/main/docs/guides/codex-claude-routing-guide-zh.md"
            }
          }
        },
        {
          "title": "核对模型",
          "body": "直连时保留原有模型设置，下一步用启动参数选择本次会话的模型。"
        },
        {
          "title": "启动目标客户端",
          "body": "启用该供应商，再用下方命令启动所选客户端。",
          "snippets": [
            1
          ]
        },
        {
          "title": "核对实际调用",
          "body": "新建会话，发送一条简短消息，在本站日志核对调用的模型。若模型名不一致，检查 CC Switch 中已有的模型映射。"
        }
      ],
      "notes": [
        "Codex 的 wire_api 保持 responses。接入其他上游协议时，由 CC Switch 的本地路由转换。"
      ],
      "sources": [
        {
          "title": "CC Switch 项目说明",
          "url": "https://github.com/farion1231/cc-switch#readme"
        },
        {
          "title": "CC Switch：添加供应商与模型列表",
          "url": "https://github.com/farion1231/cc-switch/blob/main/docs/user-manual/zh/2-providers/2.1-add.md"
        },
        {
          "title": "安装与系统支持",
          "url": "https://github.com/farion1231/cc-switch/releases"
        },
        {
          "title": "CC Switch：启动本地路由",
          "url": "https://github.com/farion1231/cc-switch/blob/main/docs/user-manual/zh/4-proxy/4.1-service.md"
        }
      ],
      "scope": "连接配置管理器",
      "installURL": "https://github.com/farion1231/cc-switch/releases",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "trae",
      "title": "TRAE",
      "description": "TRAE 中文版 IDE：按完整请求地址添加自定义模型。",
      "protocols": [
        "chat",
        "anthropic"
      ],
      "defaultProtocol": "chat",
      "steps": [
        {
          "title": "添加自定义模型",
          "body": "在 IDE 或 Agent 窗口中打开模型设置，在添加窗口选择「自定义模型」。",
          "image": {
            "src": "/cockpit/static/manual-images/trae-add.webp",
            "alt": "TRAE 官方添加模型窗口，顶部是自定义模型入口",
            "caption": "TRAE：选择自定义模型",
            "source": "https://docs.trae.cn/ide_custom-models",
            "width": 1114,
            "height": 1078
          },
          "route": "设置 → 模型 → 添加模型 → 自定义模型"
        },
        {
          "title": "填写连接",
          "body": "选择对应的 API 格式，打开「完整 URL」后粘贴本步地址。模型 ID 要和本站一致；模型展示名称可以另取。首次配置先保留高级选项的默认值。",
          "snippets": [
            0
          ],
          "reference": {
            "title": "查看官方字段说明",
            "url": "https://docs.trae.cn/ide_custom-models"
          }
        },
        {
          "title": "添加并选择",
          "body": "点击「添加模型」验证连接，可能产生费用。验证通过后，在对话输入框右下角打开模型菜单，关闭 Auto Mode，手动选择刚添加的模型。"
        },
        {
          "title": "模型不在对话菜单里？",
          "body": "在「自定义」列表打开模型右侧开关。关闭开关只会隐藏模型，配置仍然保留。",
          "image": {
            "src": "/cockpit/static/manual-images/trae-manage.webp",
            "alt": "TRAE 官方自定义模型列表中的编辑、删除和启用开关",
            "caption": "TRAE：编辑、删除与启用开关",
            "source": "https://docs.trae.cn/ide_custom-models",
            "width": 1276,
            "height": 146
          }
        },
        {
          "title": "核对地址与能力",
          "body": "地址已带 /v1/chat/completions 或 /v1/messages 时保持「完整 URL」开启。需要图片或思考模式时，再按渠道支持情况配置。"
        }
      ],
      "notes": [
        "这是 TRAE 中文版的设置路径，国际版界面另行使用其模型设置。",
        "不预填 Temperature、上下文窗口、视觉或思考参数。"
      ],
      "sources": [
        {
          "title": "TRAE 中文版官方：自定义模型",
          "url": "https://docs.trae.cn/ide_custom-models"
        },
        {
          "title": "TRAE 中文版官方：Auto 模式范围",
          "url": "https://docs.trae.cn/ide_trae-built-in-models#hcQgDy6X5"
        },
        {
          "title": "安装与系统支持",
          "url": "https://docs.trae.cn/ide_get-started-with-trae"
        }
      ],
      "scope": "中文版 IDE / Agent 窗口",
      "installURL": "https://docs.trae.cn/ide_get-started-with-trae",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "qoder",
      "title": "Qoder",
      "description": "Qoder 独立应用：添加自定义 Base URL 和会话模型。",
      "protocols": [
        "chat",
        "responses",
        "anthropic"
      ],
      "defaultProtocol": "chat",
      "steps": [
        {
          "title": "打开模型设置",
          "body": "在独立 Qoder 应用中操作。若只能选择指定供应商，请检查是否打开了 Qoder IDE，或向团队管理员确认自定义模型权限。",
          "route": "设置 → 模型 → 添加模型 → 供应商 → 自定义",
          "reference": {
            "title": "Qoder 独立应用：自定义供应商",
            "url": "https://docs.qoder.com/zh/qoder/custom-models"
          }
        },
        {
          "title": "选择自定义供应商",
          "body": "Chat 和 Responses 选择 OpenAI Compatible，再选对应 API 类型；Messages 选择 Anthropic Compatible。按下方字段填入 Base URL 和 API Key。",
          "snippets": [
            0
          ]
        },
        {
          "title": "添加模型",
          "body": "点击「下一步」，填写模型 ID。按实际能力设置上下文、视觉和思考选项，再点「校验并添加模型」。校验可能产生费用。",
          "snippets": [
            1
          ]
        },
        {
          "title": "选择会话模型",
          "body": "回到对话框，手动切换到刚添加的模型。若更换了接口地址或协议，请重新校验连接。"
        }
      ],
      "notes": [
        "官方自定义地址示例以 /v1 结尾，未单列 Messages 示例。若报 404，请核对最终请求路径是否为 /v1/messages。",
        "不要把本站 KEY 填入无法修改地址的厂商预设。"
      ],
      "sources": [
        {
          "title": "Qoder IDE 官方：自定义模型（指定供应商）",
          "url": "https://docs.qoder.com/zh/user-guide/chat/custom-models"
        },
        {
          "title": "Qoder 独立应用：自定义供应商",
          "url": "https://docs.qoder.com/zh/qoder/custom-models"
        },
        {
          "title": "安装与系统支持",
          "url": "https://qoder.com/download"
        }
      ],
      "scope": "独立 Qoder 应用",
      "installURL": "https://qoder.com/download",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "chatbox",
      "title": "Chatbox",
      "description": "Chatbox：选择 Chat、Responses 或 Claude 兼容供应商。",
      "protocols": [
        "chat",
        "responses",
        "anthropic"
      ],
      "defaultProtocol": "chat",
      "steps": [
        {
          "title": "添加自定义提供商",
          "body": "为提供商取名，例如 New API。按下方字段选择 API 模式。官方图文用其他服务商举例，只参考菜单位置，地址和 KEY 以本站为准。",
          "snippets": [
            0
          ],
          "route": "设置 → 模型提供方 → 添加 → 添加自定义提供商",
          "reference": {
            "title": "查看官方操作截图",
            "url": "https://chatboxai.app/zh/guide/byok/zenmux"
          }
        },
        {
          "title": "分开填写主机和路径",
          "body": "API 主机填到 /v1 为止。Chat 和 Responses 的 API 路径分开填写；Claude API 兼容模式会自动追加 /messages。",
          "snippets": [
            1
          ]
        },
        {
          "title": "保存密钥并添加模型",
          "body": "将本站模型 KEY 粘贴到 API Key。点击「新建」，粘贴完整模型 ID，保存模型和提供商。",
          "snippets": [
            2
          ],
          "route": "模型 → 新建"
        },
        {
          "title": "切换会话模型",
          "body": "新建会话，打开模型菜单，选择刚保存的提供商和模型。若提示模型不存在，核对模型 ID、API 模式和路径。"
        }
      ],
      "notes": [
        "若版本支持为单个模型设置 API 模式，请检查模型自身的协议是否覆盖了提供商设置。"
      ],
      "sources": [
        {
          "title": "Chatbox：添加自定义提供商（图文）",
          "url": "https://chatboxai.app/zh/guide/byok/zenmux"
        },
        {
          "title": "Chatbox：自建供应商的协议选项",
          "url": "https://github.com/chatboxai/chatbox/blob/main/src/renderer/components/settings/provider/AddProviderModal.tsx"
        },
        {
          "title": "Chatbox：Chat 请求",
          "url": "https://github.com/chatboxai/chatbox/blob/main/src/shared/providers/definitions/models/custom-openai.ts"
        },
        {
          "title": "Chatbox：Responses 请求",
          "url": "https://github.com/chatboxai/chatbox/blob/main/src/shared/providers/definitions/models/custom-openai-responses.ts"
        },
        {
          "title": "Chatbox：Claude 兼容请求",
          "url": "https://github.com/chatboxai/chatbox/blob/main/src/shared/providers/definitions/models/custom-claude.ts"
        },
        {
          "title": "Chatbox：地址规范化",
          "url": "https://github.com/chatboxai/chatbox/blob/main/src/shared/utils/llm_utils.ts"
        },
        {
          "title": "安装与系统支持",
          "url": "https://chatboxai.app/zh"
        }
      ],
      "scope": "桌面聊天工具",
      "installURL": "https://chatboxai.app/zh",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "openclaw",
      "title": "OpenClaw",
      "description": "OpenClaw：添加自定义提供商，在会话中选择模型。",
      "protocols": [
        "chat",
        "responses",
        "anthropic"
      ],
      "defaultProtocol": "chat",
      "steps": [
        {
          "title": "找到正在使用的配置",
          "body": "运行 openclaw config file，备份显示的文件。默认是 {openclawFile}；指定 profile、OPENCLAW_CONFIG_PATH 或 OPENCLAW_STATE_DIR 后路径可能不同。WSL 内运行时选择 Linux。",
          "reference": {
            "title": "OpenClaw：查找与校验配置文件",
            "url": "https://docs.openclaw.ai/cli/config"
          }
        },
        {
          "title": "合并提供商配置",
          "body": "将下方 newapi 合并到 models.providers。已有该连接时按模型 ID 更新，保留其他模型和 agents 设置。保存后运行 openclaw config validate 检查配置格式。{permissionHint}",
          "snippets": [
            0
          ]
        },
        {
          "title": "选择会话模型",
          "body": "在 Control UI 的模型菜单中选择下方模型。也可以在会话中输入 /model，空格后粘贴下方内容，再加空格和 -s，仅切换当前会话。用 /status 核对。",
          "snippets": [
            1
          ],
          "reference": {
            "title": "OpenClaw：按会话选择模型",
            "url": "https://docs.openclaw.ai/concepts/models#choose-a-model-for-a-session"
          }
        },
        {
          "title": "模型没有生效？",
          "body": "检查运行中的 Gateway 是否与刚才编辑的配置使用同一个 profile。若提示模型未获允许，请核对 agents.defaults.modelPolicy.allow；若仍连接旧地址，检查当前 Agent 的 models.json。"
        }
      ],
      "notes": [
        "OpenAI 两种协议的 baseUrl 加 /v1；Anthropic 用根地址。",
        "模型目录只声明本页选择的模型；不写价格、上下文窗口或输出上限。"
      ],
      "sources": [
        {
          "title": "OpenClaw：自定义提供商",
          "url": "https://docs.openclaw.ai/gateway/config-tools/custom-providers"
        },
        {
          "title": "OpenClaw：按会话选择模型",
          "url": "https://docs.openclaw.ai/concepts/models#choose-a-model-for-a-session"
        },
        {
          "title": "OpenClaw：环境变量与字面量转义",
          "url": "https://docs.openclaw.ai/gateway/configuration/environment-variables"
        },
        {
          "title": "安装与系统支持",
          "url": "https://docs.openclaw.ai/install"
        },
        {
          "title": "OpenClaw 官方：Windows 原生与 WSL",
          "url": "https://docs.openclaw.ai/platforms/windows"
        },
        {
          "title": "OpenClaw：查找与校验配置文件",
          "url": "https://docs.openclaw.ai/cli/config"
        }
      ],
      "scope": "本地 Gateway / Control UI",
      "installURL": "https://docs.openclaw.ai/install",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    },
    {
      "id": "pi-agent",
      "title": "Pi Agent",
      "scope": "终端编程 Agent",
      "description": "Pi 官方 CLI：models.json 可选择 OpenAI Chat、Responses 或 Anthropic Messages。",
      "protocols": [
        "chat",
        "responses",
        "anthropic"
      ],
      "defaultProtocol": "chat",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01",
      "installURL": "https://github.com/earendil-works/pi/tree/main/packages/coding-agent#readme",
      "steps": [
        {
          "title": "安装 Pi",
          "body": "官方仓库已迁移至 earendil-works/pi，npm 包为 @earendil-works/pi-coding-agent。先准备 Node.js 22.19+，再手动执行安装命令。Windows 原生还需 Git for Windows 提供 Bash；WSL 使用 Linux 教程。",
          "snippets": [
            0
          ]
        },
        {
          "title": "找到配置文件",
          "body": "备份 {piFile}。文件不存在时先创建父目录；设置了 PI_CODING_AGENT_DIR 时以该目录为准。",
          "reference": {
            "title": "Pi 官方：自定义模型与凭据",
            "url": "https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md"
          }
        },
        {
          "title": "合并模型连接",
          "body": "把下方 providers.newapi 合并到 {piFile}。api 明确指定所选协议；只声明这次选择的模型，不填写价格、上下文或推理能力。",
          "snippets": [
            1
          ]
        },
        {
          "title": "启动或切换本次会话",
          "body": "在项目目录运行下方命令。Pi 已启动时直接输入 /model，重新加载并选择 newapi 下的模型。仅在希望设为默认模型时按 Ctrl+S。",
          "snippets": [
            2
          ]
        },
        {
          "title": "排查凭据冲突",
          "body": "若换 KEY 后仍使用旧凭据，按优先级检查 --api-key、auth.json、models.json 和环境变量。费用以本站日志为准。{permissionHint}"
        }
      ],
      "notes": [
        "CLI、models.json 和 /model 属于 Pi Agent，不是同名聊天应用。",
        "旧教程中的 @mariozechner/pi-coding-agent 属于历史包名，安装以当前官方 README 为准。"
      ],
      "sources": [
        {
          "title": "Pi 官方：安装与系统要求",
          "url": "https://github.com/earendil-works/pi/tree/main/packages/coding-agent#readme"
        },
        {
          "title": "Pi 官方：自定义模型与凭据",
          "url": "https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md"
        },
        {
          "title": "Pi 官方：配置字段和协议",
          "url": "https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models-configuration.md"
        },
        {
          "title": "Pi 官方：Windows 原生与 WSL",
          "url": "https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/windows.md"
        }
      ]
    },
    {
      "id": "deepseek-harness",
      "title": "DeepSeek Harness",
      "scope": "本地 Web UI / Agent",
      "description": "通过自定义模型 API 接入本站，不使用内置 DeepSeek 提供商的官方地址。",
      "protocols": [
        "chat",
        "responses",
        "anthropic"
      ],
      "defaultProtocol": "chat",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01",
      "installURL": "https://github.com/deepseek-ai/deepseek-harness/blob/master/README.zh.md#运行",
      "steps": [
        {
          "title": "启动并登录本地 Web UI",
          "body": "安装 Node.js 后执行下方命令。打开终端输出的完整登录链接，默认端口 3080。登录令牌来自启动链接，不是本站 KEY。首次提示填写 DeepSeek 官方密钥时选「稍后配置」。",
          "snippets": [
            0
          ]
        },
        {
          "title": "找到自定义入口",
          "body": "点击页面底部的「添加模型提供商」，再切换到「自定义模型 API」。上方的 DeepSeek API 卡片连接官方服务，不填本站 KEY。",
          "route": "设置 → 模型 → 添加模型提供商 → 自定义模型 API",
          "image": {
            "src": "/cockpit/static/manual-images/dsh-models.png",
            "width": 1648,
            "height": 1382,
            "alt": "DeepSeek Harness 模型设置底部的添加模型提供商入口",
            "caption": "选卡片下方的「添加模型提供商」，不是卡片内的「添加模型」。",
            "source": "https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/providers.zh.md"
          }
        },
        {
          "title": "填写网关连接",
          "body": "按下方字段填写。Provider ID 创建后不能改名；同一网关如需不同协议，请分别创建提供商。界面中的「API 地址」是网关地址，不是第 1 步的本机地址。",
          "snippets": [
            1
          ],
          "image": {
            "src": "/cockpit/static/manual-images/dsh-custom.png",
            "width": 1128,
            "height": 1048,
            "alt": "自定义模型 API 表单中的协议、API 地址和密钥栏",
            "caption": "图中以 Chat 为例，协议和地址按本页所选内容填写。",
            "source": "https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/providers.zh.md"
          }
        },
        {
          "title": "添加模型并保存",
          "body": "可直接点击「添加模型」填入模型 ID。也可以点「获取可用模型」，勾选后点「更新列表」。若探测失败，改用手动添加。最后点击「创建提供商」或「保存」。",
          "snippets": [
            2
          ]
        },
        {
          "title": "在新会话中选用模型",
          "body": "新建会话，打开模型选择器，选中此提供商下的模型。选择同时改变新会话的默认值；已有对话可能仍使用原模型。无需重启服务。"
        }
      ],
      "notes": [
        "已保存的密钥只能更换或清除，不能把脱敏预览当作 KEY 再次填写。",
        "如需标题、翻译也使用本站，请单独核对「设置 → 模型 → 辅助模型」。",
        "远程启动时，请先转发 Web UI 端口再访问。"
      ],
      "sources": [
        {
          "title": "DeepSeek：启动 Web UI",
          "url": "https://github.com/deepseek-ai/deepseek-harness/blob/master/README.zh.md#运行"
        },
        {
          "title": "DeepSeek：提供商、模型与辅助模型（图文）",
          "url": "https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/providers.zh.md"
        }
      ]
    },
    {
      "id": "codebuddy",
      "title": "CodeBuddy",
      "scope": "IDE / VS Code 插件 / CLI",
      "description": "IDE / VS Code 插件使用 Chat。CLI 可选 Chat 或 Responses，均通过 models.json 添加本站模型。",
      "protocols": [
        "chat"
      ],
      "defaultProtocol": "chat",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01",
      "installURL": "https://www.codebuddy.cn/docs/cli/installation",
      "variants": [
        {
          "id": "ide",
          "title": "IDE / VS Code 插件"
        },
        {
          "id": "cli",
          "title": "CodeBuddy Code CLI",
          "protocols": [
            "chat",
            "responses"
          ]
        }
      ],
      "steps": [
        {
          "title": "安装正确的客户端",
          "body": "从官网安装 CodeBuddy IDE，或在 VS Code 商店安装 Tencent Cloud CodeBuddy。Windows、macOS、Linux 使用相同 models.json 结构；不是 WorkBuddy 桌面版。"
        },
        {
          "title": "找到本人配置",
          "body": "备份 {buddyFile}，缺少目录时先创建。项目中的 .codebuddy/models.json 优先级更高，配置未生效时请检查是否存在同名模型。"
        },
        {
          "title": "合并所选模型",
          "body": "将下方 models 数组中的这一项合并到 {buddyFile}；同 id 的旧项替换，不重复追加，不覆盖原有其他模型。IDE / 插件教程只使用官方已确认的 Chat 格式，url 是完整请求地址。",
          "snippets": [
            0
          ],
          "reference": {
            "title": "CodeBuddy IDE：models.json 与模型白名单",
            "url": "https://www.codebuddy.cn/docs/ide/Features/models"
          }
        },
        {
          "title": "重载并选择",
          "body": "保存 UTF-8 JSON 后重启客户端，关闭 Auto，在模型菜单中选择下方模型 ID。若已有 availableModels 白名单，把所选 ID 加进去；本教程不生成或覆盖白名单。",
          "snippets": [
            1
          ]
        },
        {
          "title": "检查连接",
          "body": "发送一条短消息后核对本站日志。不要把用户 API PAT 填到 apiKey；也不要把模型 KEY 写进项目共享配置。{permissionHint}"
        }
      ],
      "notes": [
        "IDE 和 CLI 共用用户级文件。只替换目标模型，保留其他项。",
        "CODEBUDDY_BASE_URL 只改内置 Chat 的地址，不能用它接入 Messages。第三方网关按本页的 models.json 配置。"
      ],
      "sources": [
        {
          "title": "CodeBuddy IDE：models.json 与模型白名单",
          "url": "https://www.codebuddy.cn/docs/ide/Features/models"
        },
        {
          "title": "CodeBuddy CLI：Chat 与 Responses 配置",
          "url": "https://www.codebuddy.cn/docs/cli/models"
        },
        {
          "title": "CodeBuddy CLI：环境变量的适用范围",
          "url": "https://www.codebuddy.cn/docs/cli/env-vars"
        },
        {
          "title": "CodeBuddy CLI：安装",
          "url": "https://www.codebuddy.cn/docs/cli/installation"
        }
      ]
    },
    {
      "id": "curl",
      "title": "curl",
      "description": "curl：按所选协议生成一次请求。",
      "protocols": [
        "chat",
        "responses",
        "anthropic"
      ],
      "defaultProtocol": "chat",
      "steps": [
        {
          "title": "选择接口",
          "body": "选择目标接口。第 3 步会同时生成对应的网址、请求头和 JSON 请求体。"
        },
        {
          "title": "检查终端版本",
          "body": "示例使用 --fail-with-body，需要 curl 7.76.0 或更高版本。",
          "reference": {
            "title": "curl 版本要求",
            "url": "https://curl.se/docs/manpage.html#--fail-with-body"
          }
        },
        {
          "title": "发送一条测试消息",
          "body": "命令会向所选模型发送一次“你好”，可能计费。复制整段命令，不要在每行的续行符后添加空格。请勿把包含 KEY 的命令贴到工单或群聊。",
          "snippets": [
            0
          ]
        },
        {
          "title": "查找回复正文",
          "body": "若返回错误，查看状态码和 error.message；命令超时后先核对本站使用日志。"
        }
      ],
      "notes": [
        "Messages 示例带 max_tokens 和 anthropic-version；OpenAI 两种接口使用 Bearer 凭据。"
      ],
      "sources": [
        {
          "title": "OpenAI 官方：Chat 到 Responses 的请求示例",
          "url": "https://developers.openai.com/api/docs/guides/migrate-to-responses"
        },
        {
          "title": "OpenAI 官方：文本生成与 Responses",
          "url": "https://developers.openai.com/api/docs/guides/text"
        },
        {
          "title": "Anthropic 官方：Messages 请求",
          "url": "https://platform.claude.com/docs/en/api/messages/create"
        },
        {
          "title": "安装与系统支持",
          "url": "https://curl.se/download.html"
        },
        {
          "title": "curl 官方：命令选项",
          "url": "https://curl.se/docs/manpage.html"
        }
      ],
      "scope": "终端 HTTP 请求",
      "installURL": "https://curl.se/download.html",
      "platforms": [
        "macos",
        "windows",
        "linux"
      ],
      "checkedAt": "2027-01-01"
    }
  ];

  function freeze(value) {
    for (const child of Object.values(value)) if (child && typeof child === 'object') freeze(child);
    return Object.freeze(value);
  }
  freeze(guides);

  function input(value, label) {
    if (typeof value !== 'string' || !value.trim()) throw new Error(label + '不能为空，且必须是字符串。');
    // C0/C1, line separators, bidi controls and unpaired UTF-16 surrogates.
    if (/[\u0000-\u001f\u007f-\u009f\u2028\u2029\u200e\u200f\u202a-\u202e\u2066-\u2069]/u.test(value)
        || /[\ud800-\udfff]/u.test(value)) throw new Error(label + '不能包含控制字符或无效 Unicode。');
    return value;
  }

  function rootOrigin(value) {
    input(value, '站点地址');
    // Check raw input BEFORE URL normalisation (which removes dot paths,
    // default ports and empty query/hash delimiters).
    const parts = /^(https?):\/\/(\[[0-9a-f:.]+\]|[^\s/:?#@\\]+)(?::([0-9]+))?\/?$/i.exec(value);
    if (!parts) throw new Error('站点地址必须是 http(s) 根地址，可带端口，但不能带用户信息、路径、查询或片段。');
    let url;
    try { url = new URL(value); } catch { throw new Error('站点地址不是合法的 http(s) 地址。'); }
    if (!url.hostname || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
      throw new Error('站点地址只能包含 http(s)、主机和可选端口。');
    }
    // Keep explicit ports, including :443/:80; strip only the root slash.
    return url.protocol + '//' + url.hostname + (parts[3] === undefined ? '' : ':' + parts[3]);
  }

  const json = value => JSON.stringify(value, null, 2);
  const posixQuote = value => "'" + value.replace(/'/g, "'\\''") + "'";
  // PowerShell treats U+2018..U+201B as single-quote delimiters too.
  const powershellQuote = value => "'" + value.replace(/['\u2018-\u201b]/g, char => char + char) + "'";
  const quote = (value, platform) => platform === 'powershell' ? powershellQuote(value) : posixQuote(value);
  const shellLanguage = platform => platform === 'powershell' ? 'powershell' : 'bash';
  const block = (title, language, content, containsKey = true, destination = '') => ({title, language, content, containsKey, destination});
  const fields = (title, entries) => [{...block(title + '（逐项填写，不是导入文件）', 'text',
    entries.map(([name, value]) => name + '：' + value).join('\n'), entries.some(entry => entry[2] === true)),
    fields: entries.map(([label, value, containsKey = false]) => ({label, value, containsKey}))}];
  const env = (name, value, platform) => platform === 'powershell'
    ? '$env:' + name + ' = ' + quote(value, platform)
    : 'export ' + name + '=' + quote(value, platform);
  const launch = (client, model, platform) => block(client + ' CLI · 本次启动选择模型',
    shellLanguage(platform), client + ' --model=' + quote(model, platform), false);
  // OpenClaw interpolates configuration string VALUES, not JSON object keys.
  const clawLiteral = value => value.replace(/\$\{([A-Z_][A-Z0-9_]*)\}/g, (_, name) => '$${' + name + '}');
  const piLiteral = value => value.replace(/\$/g, () => '$$').replace(/^!/, '$!');
  const apiType = protocol => ({chat: 'openai-completions', responses: 'openai-responses', anthropic: 'anthropic-messages'})[protocol];
  function operatingSystem(value = 'macos') {
    // Shell aliases remain accepted by the pure builder; the page exposes three OS choices.
    if (value === 'posix') return 'macos';
    if (value === 'powershell') return 'windows';
    if (!['macos', 'windows', 'linux'].includes(value)) throw new Error('系统只能是 macos、windows 或 linux。');
    return value;
  }
  function paths(os) {
    const home = os === 'windows' ? '%USERPROFILE%\\' : '~/';
    return {
      commandPalette: os === 'macos' ? '⌘⇧P' : 'Ctrl+Shift+P',
      codexDir: home + '.codex', hermesFile: home + '.hermes' + (os === 'windows' ? '\\' : '/') + 'config.yaml',
      piFile: home + '.pi' + (os === 'windows' ? '\\agent\\' : '/agent/') + 'models.json',
      buddyFile: home + '.codebuddy' + (os === 'windows' ? '\\' : '/') + 'models.json',
      openclawFile: home + '.openclaw' + (os === 'windows' ? '\\' : '/') + 'openclaw.json',
      vscodeFile: os === 'windows' ? '%APPDATA%\\Code\\User\\settings.json'
        : os === 'macos' ? '~/Library/Application Support/Code/User/settings.json' : '~/.config/Code/User/settings.json',
      terminalHint: os === 'windows' ? '本页 Windows 命令使用 PowerShell；在 WSL 内运行时请改选 Linux。' : '在本机 Bash 或 Zsh 终端执行；SSH 远端运行时，配置写到远端用户目录。',
      permissionHint: os === 'windows' ? '含 KEY 的文件只允许本人读取，不放入项目仓库。' : '含 KEY 的配置文件保存后设为仅本人可读写（chmod 600），不要加入仓库。',
    };
  }
  const ccDirect = (target, protocol) => protocol === (target === 'claude-code' ? 'anthropic' : 'responses');
  function resolve(id, options = {}) {
    const item = guides.find(guide => guide.id === id);
    if (!item) throw new Error('未知工具，不能生成教程。');
    const os = operatingSystem(options.platform), values = paths(os);
    const variant = options.variant ?? item.variants?.[0]?.id ?? '';
    const surface = item.variants?.find(entry => entry.id === variant);
    if (item.variants && !surface) throw new Error('请选择此工具支持的接入方式。');
    const result = {...item, ...surface, id: item.id, title: item.title, variantTitle: surface?.title || '', variant, os};
    const protocol = result.protocols.includes(options.protocol) ? options.protocol : result.defaultProtocol;
    if (id === 'claude-code' && variant === 'vscode') result.installURL = 'https://code.claude.com/docs/en/vs-code';
    if (id === 'codex' && variant !== 'cli') result.installURL = 'https://learn.chatgpt.com/docs/'
      + (variant === 'vscode' ? 'ide' : os === 'linux' ? 'linux/linux-app' : 'app');
    if (id === 'codebuddy' && variant === 'ide') result.installURL = 'https://www.codebuddy.cn/docs/ide/';
    if (id === 'workbuddy') result.installURL = 'https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Installation-'
      + ({macos: 'Mac', windows: 'Win', linux: 'UOS'})[os] + '-Guide';
    // Adapt a fresh set of steps. Never leave a previous client's screenshot or
    // instructions on the next selection, even when the protocol is unchanged.
    let steps = item.steps.map(step => ({...step}));
    if (id === 'claude-code' && variant === 'vscode') steps = [
      {title: '安装 VS Code 扩展', body: '在扩展商店安装 Anthropic 的 Claude Code。扩展可以直接读取用户设置，无需在终端先执行 export。'},
      {title: '打开用户设置 JSON', route: '命令面板 → 首选项: 打开用户设置(JSON)',
        body: '英文界面搜索 Preferences: Open User Settings (JSON)。默认路径为 {vscodeFile}；使用 Profile、Remote SSH 或 WSL 时，以命令打开的文件为准。不要写入项目 .vscode/settings.json。',
        reference: {title: '查看扩展配置示例', url: 'https://code.claude.com/docs/en/llm-gateway-connect#vs-code-extension'}},
      {title: '合并连接配置', body: '找到 claudeCode.environmentVariables 数组，同名项替换，保留其他项。ANTHROPIC_AUTH_TOKEN 填本站模型 KEY，ANTHROPIC_API_KEY 留空。', snippets: [0]},
      {title: '重载 VS Code', route: '命令面板 → Developer: Reload Window', body: '保存 settings.json 并重载窗口，在 Claude 扩展中选择模型。'},
      {title: '核对调用', body: '新建会话并发送一条短消息，到本站使用日志核对。若仍要求登录，检查扩展所在环境的用户设置。'},
    ];
    if (id === 'codex' && variant !== 'cli') {
      if (variant === 'desktop') {
        steps[0].route = 'Settings → Model Providers';
        if (os === 'linux') steps[0].body = 'Linux 桌面版为预览版，先确认发行版受支持。' + steps[0].body;
      } else {
        steps[0].route = '齿轮 → Codex Settings → Open config.toml';
        steps[0].body = '从 Codex 扩展打开配置，备份同一目录的 config.toml 和 auth.json。默认目录是 {codexDir}；Remote SSH 或 WSL 中以运行扩展的环境为准。';
        steps[0].reference = {title: '查看 IDE 配置入口', url: 'https://learn.chatgpt.com/docs/ide/settings'};
      }
      steps[4] = {title: '重启并选择会话模型', body: (variant === 'desktop' ? '完全退出并重开桌面应用。' : '保存两个文件并重载 IDE 窗口。')
        + '在新会话的模型菜单中选择模型。若找不到自定义别名，可切换到 CLI 教程，用 --model 指定本次会话。'};
      steps[5] = {title: '确认连接', body: '手动发送一条短消息，到本站使用日志核对模型。没有请求时，检查当前提供商是否为 newapi，配置目录是否正确。'};
    }
    if (id === 'github-copilot' && protocol === 'responses') {
      steps[5].body += '若首轮成功、续问却提示找不到 previous_response_id，确认服务不保存会话后，可在模型对象中加入 "statefulResponses": false。';
    }
    if (id === 'cc-switch') {
      const target = options.target ?? 'claude-code';
      const direct = ccDirect(target, protocol);
      steps[0].route = steps[0].route.replace('目标应用', target === 'codex' ? 'Codex' : 'Claude Code');
      steps[1].image = steps[1].routingImages[target + ':' + protocol];
      if (target === 'codex') {
        steps[2].body = '新建供应商时，如需填写默认模型，请用本站支持的模型 ID。已有模型列表的首行是默认模型，只想临时切换时不要重排列表。';
      } else if (!direct) {
        steps[2].body = '保留已有的角色映射。跨协议时，在「默认兜底模型」中填写上游可用的模型 ID，避免未匹配的角色把原始 Claude 模型名发给上游。';
      }
      if (!direct) {
        steps[3].route = '路由 → 开始路由';
        steps[3].reference = {title: '查看路由说明', url: 'https://github.com/farion1231/cc-switch/blob/main/docs/user-manual/zh/4-proxy/4.1-service.md'};
        steps[3].body = '为目标应用开启并保持本地路由运行，再执行下方命令。客户端显示本机地址是正常的，上游地址和 KEY 在 CC Switch 中核对。';
      }
    }
    if (id === 'codebuddy' && variant === 'cli') {
      steps[0] = {title: '安装并打开 CLI', body: '按官方说明安装 CLI，运行 codebuddy --version。{terminalHint}'};
      steps[2].reference = {title: '查看官方 models.json 示例', url: 'https://www.codebuddy.cn/docs/cli/models'};
      steps[2].body = '合并到 models 数组，同 id 替换，保留其他模型。' + (protocol === 'responses'
        ? 'Responses 需要 api 设为 openai-responses，url 填到 /v1。'
        : 'Chat 的 url 填完整地址，末尾是 /v1/chat/completions。');
      steps[3] = {title: '启动本次会话', body: '进入项目目录后执行命令，--model 选择本次会话的模型。', snippets: [1]};
      steps[4].body = '用 /status、/model 检查当前模型，再发送一条短消息并核对本站使用日志。{permissionHint}';
    }
    if (id === 'curl') {
      steps[1].body = (os === 'windows' ? '使用 PowerShell 7.3 或更高版本，运行 curl.exe --version。' : '在 Bash 或 Zsh 中运行 curl --version。') + steps[1].body;
      steps[3].body = {
        chat: '在 choices[0].message.content 查看回复。',
        responses: '在 output 数组中找到 type 为 message 的项，再读取 content 中 type 为 output_text 的 text 字段。',
        anthropic: '在 content 数组中找到 type 为 text 的块，读取它的 text 字段。',
      }[protocol] + steps[3].body;
    }
    for (const step of steps) step.body = step.body.replace(/\{([a-zA-Z]+)\}/g, (all, name) => values[name] || all);
    result.steps = steps;
    result.platformHint = os === 'windows' ? 'Windows 原生；本页命令使用 PowerShell。WSL 内运行请选择 Linux。'
      : os === 'macos' ? 'macOS；终端命令使用 Bash / Zsh，桌面启动不继承另一个终端的环境变量。'
        : 'Linux；选择客户端提供的发行版和架构，终端使用 Bash。';
    if (id === 'github-copilot') result.platformHint = '在 VS Code 桌面端操作。用 ' + values.commandPalette + ' 打开命令面板，无需执行终端命令。';
    if (id === 'workbuddy') result.platformHint = {
      macos: 'macOS：按芯片选择 ARM64 或 x64 安装包，拖到「应用程序」。',
      windows: 'Windows：下载安装包，双击运行安装程序。',
      linux: 'Linux：统信 UOS、银河麒麟 V10 可在系统应用商店搜索 WorkBuddy。其他发行版请先确认支持情况。',
    }[os];
    if (id === 'cc-switch' && os === 'linux') result.platformHint = 'Linux：按 Releases 选择包；当前文档要求 glibc 2.35+、WebKitGTK 4.1，RHEL / Rocky / Alma 8–9 不在支持范围。';
    if (id === 'claude-app' && os === 'linux') result.platformHint = 'Claude Linux 桌面版处于 beta。先确认安装版提供 Gateway 入口；没有入口可使用 Claude Code。';
    return result;
  }

  const endpointPaths = {chat: '/v1/chat/completions', responses: '/v1/responses', anthropic: '/v1/messages'};
  function curlText(origin, model, key, platform, protocol) {
    const path = endpointPaths[protocol];
    const payload = protocol === 'responses' ? {model, input: '你好'}
      : {model, ...(protocol === 'anthropic' ? {max_tokens: 1024} : {}), messages: [{role: 'user', content: '你好'}]};
    const headers = ['Content-Type: application/json', protocol === 'anthropic' ? 'x-api-key: ' + key : 'Authorization: Bearer ' + key];
    if (protocol === 'anthropic') headers.push('anthropic-version: 2023-06-01');
    const lines = [
      (platform === 'powershell' ? 'curl.exe' : 'curl') + ' --fail-with-body --max-time 60 --request POST ' + quote(origin + path, platform),
      ...headers.map(header => '  -H ' + quote(header, platform)),
      '  --data-raw ' + quote(JSON.stringify(payload), platform),
    ];
    const content = platform === 'powershell'
      ? "# PowerShell 7.3+：保留原生程序参数中的 JSON 引号\nif ($PSVersionTable.PSVersion -lt [version]'7.3') { throw '需要 PowerShell 7.3 或更高版本。' }\n$PSNativeCommandArgumentPassing = 'Standard'\n" + lines.join(' `\n')
      : lines.join(' \\\n');
    return [block('curl · ' + protocol + '（手动执行可能计费）', shellLanguage(platform), content)];
  }

  function build(id, options) {
    input(id, '工具 ID');
    if (!options || typeof options !== 'object' || Array.isArray(options)) throw new Error('请提供配置参数对象。');
    const selected = resolve(id, options);
    const origin = rootOrigin(options.origin);
    const model = input(options.model, '模型 ID');
    const key = input(options.key === undefined ? 'API_KEY' : options.key, 'API Key');
    if (options.platform !== undefined) input(options.platform, '系统');
    const os = operatingSystem(options.platform), filePaths = paths(os);
    const platform = os === 'windows' ? 'powershell' : 'posix';
    const protocol = options.protocol === undefined || options.protocol === '' ? selected.defaultProtocol : options.protocol;
    input(protocol, '协议');
    if (!selected.protocols.includes(protocol)) throw new Error('所选协议不在此教程确认的客户端范围内。');

    switch (id) {
      case 'claude-code': {
        if (selected.variant === 'vscode') return [block('Claude Code · VS Code 用户设置（合并勿覆盖）', 'json',
          json({'claudeCode.environmentVariables': [
            {name: 'ANTHROPIC_BASE_URL', value: origin}, {name: 'ANTHROPIC_AUTH_TOKEN', value: key},
            {name: 'ANTHROPIC_API_KEY', value: ''},
          ]}), true, filePaths.vscodeFile)];
        const clear = platform === 'powershell' ? 'Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue' : 'unset ANTHROPIC_API_KEY';
        return [block('Claude Code CLI · 当前终端环境（Bearer）', shellLanguage(platform),
          [clear, env('ANTHROPIC_BASE_URL', origin, platform), env('ANTHROPIC_AUTH_TOKEN', key, platform)].join('\n')),
          launch('claude', model, platform)];
      }
      case 'codex':
        return [
          block('Codex · 合并到用户 config.toml（顶层键放在表头前）', 'toml',
            'model_provider = "newapi"\ncli_auth_credentials_store = "file"\n\n'
            + '[model_providers.newapi]\nname = "New API"\nbase_url = ' + JSON.stringify(origin + '/v1')
            + '\nwire_api = "responses"\nrequires_openai_auth = true', false, filePaths.codexDir + (os === 'windows' ? '\\' : '/') + 'config.toml'),
          block('Codex · auth.json（认证文件，先备份原登录）', 'json',
            json({auth_mode: 'apikey', OPENAI_API_KEY: key}), true, filePaths.codexDir + (os === 'windows' ? '\\' : '/') + 'auth.json'),
          ...(selected.variant === 'cli' ? [launch('codex', model, platform)] : []),
        ];
      case 'github-copilot': {
        const apiType = {chat: 'chat-completions', responses: 'responses', anthropic: 'messages'}[protocol];
        const group = 'New API · ' + new URL(origin).host;
        const entry = {id: model, name: model, apiType, url: origin + endpointPaths[protocol]};
        const [connection] = fields('GitHub Copilot · Custom Endpoint', [
          ['分组名 / 显示名', group], ['API Key', key, true],
          ['API Type', {chat: 'Chat Completions', responses: 'Responses', anthropic: 'Messages'}[protocol]],
        ]);
        const [modelFields] = fields('chatLanguageModels.json · models[]', Object.entries(entry));
        return [connection, {...modelFields, title: 'chatLanguageModels.json · 单个模型对象', copilotModel: entry}];
      }
      case 'workbuddy':
        return [...fields('WorkBuddy · 供应商', [['供应商', '自定义 / Custom']]),
          ...fields('WorkBuddy · 自定义模型（完整 URL）', [
            ['接口地址', origin + '/v1/chat/completions'], ['模型名称', model], ['API KEY', key, true],
            ['自定义协议（高级配置）', '开启'],
          ])];
      case 'hermes':
        return [block('Hermes · 合并 providers.newapi', 'yaml',
          'providers:\n  newapi:\n    api: ' + JSON.stringify(origin + (protocol === 'anthropic' ? '' : '/v1'))
          + '\n    transport: ' + {chat: 'chat_completions', responses: 'codex_responses', anthropic: 'anthropic_messages'}[protocol]
          + '\n    api_key: ' + JSON.stringify(key), true, filePaths.hermesFile),
          block('Hermes · 选择本次提供商和模型', shellLanguage(platform), "hermes --provider=newapi --model=" + quote(model, platform), false)];
      case 'claude-app':
        return [...fields('Claude App · 桌面第三方推理 Gateway', [
          ['Inference provider', 'Gateway'], ['Gateway base URL', origin],
          ['Credential kind', 'Static API key'], ['Gateway auth scheme', 'Bearer'],
          ['Gateway API key', key, true],
        ]), ...fields('Claude App · Models', [['Model ID', model], ['Display name（可选）', model]])];
      case 'cursor':
        return [...fields('Cursor · 网关地址', [['Override OpenAI Base URL', origin + '/v1']]),
          ...fields('Cursor · OpenAI API Key', [
            ['OpenAI API Key', key, true], ['OpenAI API Key 开关', '启用'],
          ]),
          ...fields('Cursor · 添加模型', [['Add Custom Model（模型 ID）', model]])];
      case 'cc-switch': {
        const target = options.target === undefined ? 'claude-code' : options.target;
        if (!['claude-code', 'codex'].includes(target)) throw new Error('CC Switch 目标只能是 Claude Code 或 Codex。');
        const direct = ccDirect(target, protocol);
        return [...fields('CC Switch · ' + (direct ? 'Direct' : 'Routing'), [
          ['目标工具', target === 'claude-code' ? 'Claude Code' : 'Codex'],
          ['上游格式', {chat: 'OpenAI Chat Completions', responses: 'OpenAI Responses', anthropic: 'Anthropic Messages'}[protocol]],
          ['请求地址 / Endpoint URL', origin + (protocol === 'anthropic' ? '' : '/v1')],
          ['API Key', key, true], ['模式', direct ? 'Direct（原生直连）' : 'Routing（启动本地路由，并为目标工具启用）'],
        ]), launch(target === 'claude-code' ? 'claude' : 'codex', model, platform)];
      }
      case 'trae':
        return fields('TRAE 中文版 · 自定义模型', [
          ['API 格式', protocol === 'anthropic' ? 'Anthropic Messages' : 'OpenAI Chat Completions'],
          ['完整 URL 开关', '打开'], ['自定义请求地址', origin + (protocol === 'anthropic' ? '/v1/messages' : '/v1/chat/completions')],
          ['模型 ID', model], ['API 密钥', key, true], ['使用方式', '手动选择此模型；Auto 不使用自定义模型'],
        ]);
      case 'chatbox':
        return [...fields('Chatbox · 供应商协议', [
          ['协议类型', {chat: 'OpenAI API Compatible', responses: 'OpenAI Responses API Compatible', anthropic: 'Claude API Compatible'}[protocol]],
        ]), ...fields('Chatbox · 服务地址', [
          ['API 主机（apiHost）', origin + '/v1'],
          ...(protocol === 'anthropic' ? [] : [['API 路径（apiPath）', protocol === 'responses' ? '/responses' : '/chat/completions']]),
        ]), ...fields('Chatbox · 密钥与模型', [
          ['API Key', key, true], ['模型 ID', model],
        ])];
      case 'qoder':
        return [...fields('Qoder 独立应用 · 不适用于 IDE', [
          ['适用客户端', '独立 Qoder 应用'],
          ['Provider', 'Custom → ' + (protocol === 'anthropic' ? 'Anthropic Compatible' : 'OpenAI Compatible')],
          ...(protocol === 'anthropic' ? [] : [['API 类型', protocol === 'responses' ? 'Responses API' : 'Chat Completions API']]),
          ['Base URL', origin + '/v1'], ['API Key', key, true],
        ]), ...fields('Qoder · 添加模型', [['Model ID', model]])];
      case 'openclaw': {
        return [block('OpenClaw · 合并到用户 openclaw.json（不要覆盖整份文件）', 'json', json({
          models: {providers: {newapi: {
            baseUrl: origin + (protocol === 'anthropic' ? '' : '/v1'),
            api: {chat: 'openai-completions', responses: 'openai-responses', anthropic: 'anthropic-messages'}[protocol],
            auth: 'api-key', apiKey: clawLiteral(key), models: [{id: clawLiteral(model), name: clawLiteral(model)}],
          }}},
        }), true, filePaths.openclawFile), block('OpenClaw · 会话模型 ID（在聊天模型菜单中选择）', 'text', 'newapi/' + model, false)];
      }
      case 'pi-agent':
        return [block('Pi · 官方 npm 安装（手动执行）', shellLanguage(platform),
          'npm install -g --ignore-scripts @earendil-works/pi-coding-agent', false),
          block('Pi · 合并 providers.newapi', 'json', json({providers: {newapi: {
            baseUrl: origin + (protocol === 'anthropic' ? '' : '/v1'), api: apiType(protocol),
            apiKey: piLiteral(key), models: [{id: model, name: model}],
          }}}), true, filePaths.piFile),
          block('Pi · 选择本次提供商和模型', shellLanguage(platform), 'pi --provider newapi --model ' + quote(model, platform), false)];
      case 'deepseek-harness':
        return [block('DeepSeek Harness · 启动本机 Web UI', shellLanguage(platform), 'npx @deepseek-ai/dsh web', false),
          ...fields('DeepSeek Harness · 自定义模型 API', [
            ['Provider ID', 'newapi-' + protocol], ['显示名称', 'New API ' + protocol],
            ['API 协议', {chat: 'OpenAI Chat Completions', responses: 'OpenAI Responses', anthropic: 'Anthropic Messages'}[protocol]],
            ['API 地址', origin + (protocol === 'anthropic' ? '' : '/v1')],
            ['API 密钥', key, true],
          ]), ...fields('DeepSeek Harness · 模型', [['模型 ID', model], ['显示名称', model]])];
      case 'codebuddy': {
        if (/\$\{/.test(key)) throw new Error('此 KEY 含客户端会展开的环境变量语法，请改用客户端的安全凭据输入。');
        return [block('CodeBuddy · 合并到 models 数组（同 id 替换）', 'json', json({models: [{
          id: model, name: model, vendor: 'New API', apiKey: key,
          ...(protocol === 'responses' ? {api: 'openai-responses'} : {}),
          url: origin + (protocol === 'responses' ? '/v1' : '/v1/chat/completions'),
        }]}), true, filePaths.buddyFile), selected.variant === 'cli' ? launch('codebuddy', model, platform)
          : block('CodeBuddy · 在模型菜单中选择', 'text', model, false)];
      }
      case 'curl':
        return curlText(origin, model, key, platform, protocol);
      default:
        throw new Error('此工具尚无已确认的配置生成方式。');
    }
  }

  function buildMcp(id, origin) {
    const url = rootOrigin(origin) + '/cockpit/mcp';
    if (id === 'codex') return block('Codex · 合并到 config.toml（MCP 使用独立的用户 PAT）', 'toml',
      '[mcp_servers.newapi_account]\nurl = ' + JSON.stringify(url)
      + '\nbearer_token_env_var = "NEW_API_USER_PAT"\nenabled_tools = ["get_balance", "get_usage", "list_keys", "list_key_groups", "create_key", "delete_key", "change_key_group", "reveal_key"]', false);
    if (id === 'cursor') return block('Cursor · 合并到 MCP 配置（替换用户 PAT 占位符）', 'json', json({
      mcpServers: {newapi_account: {url, headers: {Authorization: 'Bearer USER_API_TOKEN'}}},
    }), false);
    throw new Error('未知 MCP 客户端。');
  }

  const api = Object.freeze({guides, resolve, build, buildMcp});
  if (typeof window === 'object') window.CockpitManualGuides = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})();
