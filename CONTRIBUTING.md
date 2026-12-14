# Contributing

当前维护者和贡献者：[@ilove323](https://github.com/ilove323)。

使用 Python 3.12 或更高版本：

Linux 源码检查还需要 `antiword` 和文泉驿正黑字体；Debian / Ubuntu 可执行 `sudo apt-get install antiword fonts-wqy-zenhei`。CI 与 Docker 安装相同依赖，PDF 和图片测试不因缺字体而跳过。镜像部署不需要在宿主机额外安装。

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/pip install ruff build 'setuptools>=77'
.venv/bin/python -m unittest discover -s tests
.venv/bin/ruff check src tests deploy
.venv/bin/ruff format --check src tests deploy
node --test tests/*.cjs
npm ci --prefix frontend/studio --ignore-scripts
npm --prefix frontend/studio run check
npm ci --prefix tests --ignore-scripts
tests/node_modules/.bin/tsc -p tests/tsconfig.studio.json
tests/node_modules/.bin/tsc -p frontend/studio/tsconfig.json
.venv/bin/python -m build
```

## 完整回归

普通 `unittest` 或 `node --test` 允许无本机依赖的开发者只跑一部分。CI 在 `develop`、`main` 和 PR 上分开运行下列任务，**空套件、未满足依赖、必跑用例被跳过都不是通过**。使用 Python 3.12～3.14、PostgreSQL 15/16 和 Node 22。

- 在隔离 PostgreSQL 环境执行 `.venv/bin/python tests/required.py`。单独运行的项目用 `tests/required.py 测试模块或类`，例如 `test_image_receipts`。SDK、源库授权、实际镜像分开执行；真实站点源表检查是另行选择的只读操作，不属于 CI。
- `npm ci --prefix tests --ignore-scripts` 安装锁定的测试工具。执行 `tests/node_modules/.bin/playwright install --only-shell chromium` 和 `bash tests/check-node.sh web`，在 Linux 上需要系统库时给安装命令增加 `--with-deps`。也可设置 `COCKPIT_BROWSER_EXECUTABLE` 指向已有 Chromium。独立脚本使用项目的 `.venv/bin/python` 或 `COCKPIT_PYTHON`。除了 Node 用例，还会启动 `tests/browser/*.cjs`；不读取付费生图中继。
- Excel 下载另跑 `.venv/bin/python tests/browser/workbooks.py`，必须显式设置 `COCKPIT_BROWSER_TEST_DSN`，只接收本机 Unix socket 或 `127.0.0.1` 上专用的 `cockpit_browser_fixture` 库。用空库和临时账号，脚本会创建并删除自己的随机 schema。Chromium 操作实际页面，通过本地 Flask 和 PostgreSQL 下载并回读工作簿，包括分两个页面的同名用户、未提交的时间、分令牌和长名单 POST。验证账本与筛选两种范围，USD 界面仍只导出 RMB。
- [性能复测](docs/performance.md#隔离复测)先核对金额、Token、调用预算、扫描次数和工作簿内容。共享机器的毫秒数只作记录，固定机器才用耗时阈值。

## 开发环境

开发启动：`.venv/bin/python -m new_api_cockpit.app`。
Python 依赖版本范围继续在 `requirements.txt` 维护。工作站构建工具单独使用 `frontend/studio/package-lock.json` 锁定。
VS Code 插件源码独立放在 `vsix/`；Docker 的 Node 构建阶段打包 VSIX，Python 包和运行镜像只携带安装包及清单，不带 Node 或 node_modules。开发检查与打包：`npm ci --prefix vsix --ignore-scripts`、`npm run --prefix vsix check`、`npm test --prefix vsix`、`npm run --prefix vsix package`。源码开发需要系统下载时执行 `npm run --prefix vsix bundle` 后重启应用。VS Code 宿主检查及独立 New API 接口验证见[插件说明](vsix/README.md#开发与打包)。
插件测试只在开发者本机执行，不属于 GitHub CI 或发布检查。先 `npm ci --prefix vsix --ignore-scripts`，再 `bash tests/check-node.sh vsix`；原生宿主用 `npm --prefix vsix run test:host`，不设置 `COCKPIT_DIAGNOSTIC_ORIGIN`。本地需安装 VS Code，Linux 无桌面时前置 `xvfb-run -a`。每次用新配置目录，真正运行激活及编辑器保存检查才算通过。

Linux CI 只验收服务端。镜像任务用 `test_runtime_image.ServerImageTest` 检查运行用户、应用安装版本以及镜像中没有 Node、源码目录或私有文件。需要额外核对内置安装包与下载行为时，在本地构建的运行镜像里单独执行 `test_runtime_image.BundledClientTest`。镜像构建仍打包插件，发布从同一个镜像导出 VSIX 和下载清单。
在只读容器内执行聊天存储回归时，给测试用 `TMPDIR` 挂载独立可写目录，并保留大于 512 MiB 的可用空间；64/128 MiB 的进程临时盘不适合作为聊天数据卷。不要为测试下调程序的磁盘安全余量。
提交前执行 CI 中的检查，修改数据库行为需运行 PostgreSQL 集成测试。
测试必须使用独立数据库和虚构数据，绝不使用生产凭据。

账户 MCP 的协议联调使用独立 SDK 环境，不给应用增加运行时依赖，不访问真实 New API 或模型服务：

```sh
python3 -m venv /tmp/cockpit-mcp-sdk
/tmp/cockpit-mcp-sdk/bin/pip install mcp==2.3.0
MCP_SDK_PYTHON=/tmp/cockpit-mcp-sdk/bin/python .venv/bin/python -m unittest discover -s tests -p 'test_account_mcp_sdk.py'
```

该测试在 loopback 随机端口启动短生命周期 fixture，验证现代客户端自动回退到支持的 MCP 生命周期、列工具与两项查询。
`test_account_mcp.py` 另验证 PAT/模型 KEY/会话边界和读权限；配置隔离 PostgreSQL 后会实际执行用户隔离、缓存归一化与时间边界 SQL。
`test_account_mcp_keys.py` 覆盖本人 KEY 归属、官方 PUT、修改前后查询、回执丢失读回、敏感结果与请求白名单；不操作真实 KEY，不调用模型。MCP 不提供客户端配置草稿，VS Code 插件不提供用量查询。

SQL 集成测试使用独立 PostgreSQL 库。在当前终端设置仅属于测试库的
`PGHOST`、`PGPORT`、`PGUSER`、`PGPASSWORD`、`PGDATABASE` 和 `MONITOR_DATABASE_URL` 后运行：

```bash
export TEST_SCHEDULE_DATABASE_URL="$MONITOR_DATABASE_URL"
.venv/bin/python -m unittest discover -s tests
```

定时配额与用户/KEY 管理集成测试使用 `TEST_SCHEDULE_DATABASE_URL`；与 CI 一样指向同一个隔离测试库。
这些测试会创建和删除临时 schema，但不得指向生产库；真实 New API 配额变更均由 fixture/mock 替代。
定时调额回归覆盖 10 人并发、整批资格变化、排队 299/300/301 秒边界，以及两个进程使用 PostgreSQL 领导锁接管中断任务。手动调额和 KEY 批量改组仍按各自的 5 人或 5 个 KEY 上限验证。

源库列级授权另由 `test_source_grants_database.py` 验证，使用全新 PostgreSQL 实例，
不能复用上述测试库或生产库。仅给该测试进程设置 `TEST_SOURCE_GRANTS_DATABASE_URL`：
库名必须是 `cockpit_grants_fixture_` 加独立后缀，连接用户为 `fixture_admin`，
服务端 `listen_addresses=''`，通过本机 Unix socket 连接。测试在创建表前核对这些条件及 public 下没有旧表，
再用虚构源表执行真实 PAT 函数和部署授权；结束后删除自己的表与角色。
CI 对 PostgreSQL 15、16 分别运行该套件，使用无网络容器与独立 Unix socket，不能仅依赖未配置专用变量时的跳过结果。
通过 Docker 验证时，不发布端口、不加入业务网络，使用独立卷；测试客户端可挂载只读 socket 卷。
未设置此专用变量时明确跳过，不把普通 `PG*` 或站点连接串当成默认值。

`test_internal_timers.py` 还包含真实 Gunicorn 双进程启动、领导者接管和退出回归：
它根据 `MONITOR_DATABASE_URL` 连接隔离 PostgreSQL，为测试新建随机名称的数据库，结束后仅删除自己创建的库。
测试角色必须在**隔离测试实例**具有 `CREATEDB`，否则该项明确跳过；不要因此提升生产账号权限。
临时库不创建配额规则，不调用真实额度修改或报警接口。其余 DOM 测试不启动浏览器。

工作站协议、画布像素和错误响应测试均使用虚构素材，不调用模型。三个前端边界模块通过 JSDoc 做类型检查；复用的画板、视图及合成源码另做 TypeScript 检查。构建工具只用于开发，运行镜像使用预编译的本地 JavaScript。
修改 `frontend/studio` 后运行 `npm --prefix frontend/studio run build`，同时更新生成的静态资源；上游源码与许可证见[源码维护](docs/image-studio-sources.md)。
图片回执使用隔离 PostgreSQL。`tests/required.py test_image_receipts` 覆盖事务占位、过期重用、迟到回写和回执导入。只有演练旧站迁移时才需要旧的图片 Redis。网页验收使用虚构 KEY、模型和截获的响应，不将真实生图放入 CI。

### 真实安装与回退演练

先按[源码构建](docs/deployment-source.md)在独立 Linux Docker 测试机准备 `KIT` 和本地镜像。下列脚本需 root，会起临时项目、在回环端口创建临时管理员、登录、核验动画预览和文件存储，演练备份及配置回滚。不要传入现网站点或现有服务目录；不连接真实模型。

```bash
python3 tests/deployment_stack.py "$KIT" --mode redirect --large
python3 tests/deployment_stack.py "$KIT" --mode http --base-only
```

可选 `--mode dual` 或 `--mode https`。默认使用 `172.28.249.0/24`，冲突时用 `--subnet` 指定未占用的私网 /24。全量与外接旧站迁移还需按[升级说明](docs/upgrading.md)在隔离副本验证正向、重跑、反向及回执防重。

本地浏览器回归涵盖原位文字、标注缩放/擦除、竖横图输出、局部合成和大图预览。安装 Playwright 后运行（使用本机 Chromium 时设置 `STUDIO_BROWSER_EXECUTABLE`）：

```bash
node tests/browser/studio-size-regression.cjs
```

默认只连本机测试页面、截获响应，不登录生产账号，不收费。

## AI 助手离线回归

聊天与生图的边界检查、HTTP 契约和文件/跨进程测试都包含在前述 `unittest discover` 中；前端回归包含在 `node --test tests/*.cjs` 中。
未配置独立 PostgreSQL 时，对应环境测试明确跳过，不应临时接入生产库来消除跳过。

聊天重点覆盖本人会话和账号隔离、完整历史分页与崩溃恢复、三协议连续状态、有界文件/公网工具、自动 Memory 的来源与版本保护、上下文压缩，以及 50 MiB 上传与超限拒绝。
旧模块兼容别名、HTML 解析器回调和 Gunicorn 生命周期钩子均有实际调用，不应仅因缺少直接函数引用而删除。

可选的真实浏览器回归使用本地 Flask 和合成上游；安装 Playwright 后运行：

```bash
node tests/browser/chat-integration.cjs
```

默认使用 Playwright 的 Chromium，可通过 `COCKPIT_BROWSER_EXECUTABLE` 指定 Chromium 路径，或用 `COCKPIT_PYTHON` 指定项目 Python。
Playwright 必须能通过标准 Node 模块查找找到；单独安装开发工具时，可用 `NODE_PATH` 指向其 `node_modules`，测试不依赖维护者机器的目录。
脚本自行启动本地网页/聊天池和临时文件目录，不登录真实站点、不使用个人 Chrome 配置、不调用付费模型；结束时清理自身进程和测试数据。
同一脚本覆盖 53 条聊天翻页、无附件首发、断流后只读恢复、50 MiB 上传和下载一致性、引用与删除、生成文件、候选分支、记忆审计和撤销。三协议、压缩及跨用户权限在独立服务端测试中验证。

运行镜像使用 Linux/POSIX 的文件锁和本地存储；本机检查通过不等于 Linux 镜像、真实供应商计费或具体站点部署已验收。

智力测试预览的离线浏览器回归：`node tests/browser/intelligence-preview-regression.cjs`。它模拟 HTTP/HTTPS 页面、缺少 `randomUUID`、双标签页、重播和页面恢复，所有模型响应均为虚构数据；使用本机 Chromium 时设置 `COCKPIT_BROWSER_EXECUTABLE`。

令牌管理的离线浏览器回归：`node tests/browser/keys-regression.cjs`。使用真实页面和模拟接口，检查旧预览迟到后的确认目标、改名请求体及非东八区的秒级到期时间。冻结名单与每批实际写入的对照由 `test_user_management_database.py` 在隔离 PostgreSQL 中验证，上游写请求由测试替身接收。

渠道分流的离线浏览器回归：`node tests/browser/channel-flow-regression.cjs`，覆盖桌面/手机布局、第四个标签、结果复用、时间查询更新及零金额/无消费渠道。`test_channel_flow.py` 包含只读 SQL、金额和权限回归；配置独立 PostgreSQL 后检查真实 SQL，不连接站点数据库。

通过 Issue 说明问题，通过 PR 提交修改；PR 说明行为变化、验证结果及升级影响。
Python 单元与 PostgreSQL 集成测试统一由 `unittest discover` 执行，不需要额外的手工检查脚本。
迁移脚本追加到 `src/new_api_cockpit/migrations/`，编号递增，不修改已发布迁移。
发版流程见 [releasing.md](docs/releasing.md)。
Release Note 按[写作规范](docs/releasing.md#release-note-写作规范)说明用户能做什么、怎么使用和升级，不直接发布自动生成的 PR 摘要。

贡献按项目 Apache-2.0 许可证提交；第三方代码必须保留原许可证与归属。

## 怎么判断回归有效

- 先写清输入、独立算出的期望值和可见结果。账单用原始日志逐条核对金额、行数及身份；Excel 从生成的文件回读，不从报表函数反推期望。质量测试用混合的 9 条样本核对分母和分位数，不检查 SQL 的写法。
- 对 KEY 关注实际请求的目标、分组、次数和结果。分组页使用与数据库测试共同核对的 `tests/fixtures/key-groups.json`；MCP 和 VS Code 共同读取 `tests/fixtures/key-receipts.json`，模拟写成功或丢回执、读回存在或已删、核对限流。只用虚构数据。
- 布局、可见性、键盘、窄屏直接命中和剪贴板用真实浏览器；时间竞争在可控延迟下验证。除协议、鉴权和请求预算外，不应因改空格、布局实现或局部变量名而失败。
- 检查用例区分能力时，在一次性源码副本里一次改错一个条件，**不要**在运行环境改代码。举例：只换币种符号或沿用上站汇率、把 RMB 按 USD 写入、强制改组到 auto、忽略筛选、消费清零、失败用户进排行、接受过期预览、漏发仍报成功、回查 429 报写失败或重发、拒绝恰好 50 MiB。先确认基线通过，再确认相应业务断言能失败；仅改变等价表达式格式应继续通过。
