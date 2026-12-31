# 全新安装：New API + Cockpit

适用于**空目录、单台 Linux 服务器**。从 [GitHub Releases](https://github.com/ilove323/new-api-cockpit/releases) 下载安装包，服务器只拉镜像，不编译。

| 现状 | 操作 |
| --- | --- |
| 新服务器，整套安装 | 按本文执行 |
| 已有 New API，只加 Cockpit | [接入已有网关](existing-installation.md) |
| 已有 Cockpit，含旧版三个应用容器 | [迁移、升级、备份与回退](upgrading.md)，不要执行 `install` |
| 要使用自己的 Git 提交 | [源码构建](deployment-source.md)，构建和运行分目录 |

## 1. 端口和主机

建议 4 核、8 GiB 内存。空间按数据库、聊天文件、镜像和至少两批备份预留，空站建议留 20 GiB 以上。需要 root、Bash 4+、Docker Engine、Docker Compose **2.30+**（支持 `env_file.format: raw`）、OpenSSL 1.1.1+、curl、tar、gzip、coreutils、flock 和 ss。宿主机不用安装 Python、Node、Nginx、PostgreSQL 或 Redis。镜像仓库为 Docker Hub 与 GHCR。

```bash
id -u
docker info --format '{{.ServerVersion}}'
docker compose version
command -v bash openssl curl tar gzip sha256sum flock ss
df -h /root
ss -lnt '( sport = :80 or sport = :443 )'
ip -4 route
docker network ls -q | xargs -r docker network inspect -f '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}'
```

默认项目名 `new-api`。同机多套实例须分别设置项目名、网段、目录和端口。默认入口网络 `172.28.241.0/24`，如和现有网络或 VPN 重合，首装时指定 `--subnet 172.28.242.0/24` 等未使用的私网 /24。不要为新站停止其他站点的 Nginx。公网安全组只放行所选入口端口。

## 2. 下载并校验

下面命令在**同一个 root Bash 终端**分段执行。更换版本时只替换 `TAG`。新装示例路径为 `/root/new-api`，安装包和临时文件在项目外。下载失败、摘要不符或目录非空就停止。

```bash
set -euo pipefail
umask 077
TAG=v0.6.4
ROOT=/root/new-api
WORK=$(mktemp -d /var/tmp/cockpit-kit.XXXXXXXX)
PKG="new-api-cockpit-$TAG-deploy.tar.gz"
URL="https://github.com/ilove323/new-api-cockpit/releases/download/$TAG"
cd "$WORK"
for f in "$PKG" "$PKG.sha256"; do
  curl -fLsS --proto '=https' --proto-redir '=https' "$URL/$f" -o "$f"
done
sha256sum -c "$PKG.sha256"
tar -xzf "$PKG"
KIT="$WORK/install"
test -x "$KIT/ctl"
```

**已有站点、独立接入或升级**到这里就转对应手册，不执行下面的首装步骤。安装包的 `migrate`、`legacy.py`、`verify-backup`、`nginx.conf.example` 仅在迁移、恢复演练或接入已有代理时使用，不放在运行目录。

```bash
test ! -L "$ROOT"
mkdir -p "$ROOT"
test -z "$(find "$ROOT" -mindepth 1 -maxdepth 1 -print -quit)"
chmod 700 "$ROOT"
cp "$KIT"/{docker-compose.yml,cockpit.yml,ctl} "$ROOT/"
cd "$ROOT"
```

## 3. 选择一种入口并安装

**以下命令四选一**。域名改成自己的，证书用包含中间证书的 PEM 文件和匹配的无口令私钥。使用域名时，先把 DNS 指向服务器。直接用 IP 时填浏览器实际访问的 IP，不填示例 IP。

**域名、正式证书，80 自动跳转 443：**

```bash
./ctl install --mode redirect --host api.example.com \
  --cert /path/to/fullchain.pem --key /path/to/privkey.key
```

**只开放 443，IP 自签名：**

```bash
./ctl install --mode https --host 192.168.20.11
```

**80 和 443 都直接访问，IP 自签名：**

```bash
./ctl install --mode dual --host 192.168.20.11
```

**只开放 80，内网 HTTP：**

```bash
./ctl install --mode http --host 192.168.20.11
```

- `https` 和 `redirect` 开启安全 Cookie，按 `--host` 和 HTTPS 端口设置 New API 的可信登录地址。`dual` 和 `http` 放开 HTTP Cookie，只用于可信环境。HTTP 不能保护密码、会话和令牌。
- 没有传证书的 HTTPS 模式会签发一张有效期 365 天、带目标 IP 或域名的自签证书。客户端须先核对指纹并信任，不能作为公开可信证书。正式证书不会由程序自动续期。执行 `./ctl check` 时，距证书到期不足 14 天会提示换证。
- 只供 SSH 隧道访问可加 `--bind 127.0.0.1`；端口另用 `--http-port 8080 --https-port 8443`。隧道访问仍需匹配 TLS 证书和可信地址。
- **只装网关**：首装加 `--base-only` 即可，目录可只复制 `ctl` 和 `docker-compose.yml`。只建 New API 库，运行网关、PostgreSQL、Redis 和 Nginx，不拉 Cockpit 镜像，`/cockpit` 返回 404。后续要增加 Cockpit，按[已有系统接入](existing-installation.md)走。

安装时先创建密钥和目录、检查 Nginx，再启动 PostgreSQL、Redis 和 New API。按照终端提示创建官方管理员，密码不写入配置。全量安装会创建独立监控库和源库查询账号，加载同版初始化资源，完成 Cockpit 迁移。最后启动 Nginx，避免把未初始化的网关开放到公网。

如因断线或密码策略中断：

```bash
cd /root/new-api
./ctl resume-install
```

仅当 `backups/.installing` 存在时可续装。检测到管理员已经初始化时不会改密码。已有数据不能删除配置重来；证书、目录或镜像预检未完成时先修正错误，再按提示重试。再次执行 `install` 不会覆盖实例。

## 4. 验收

```bash
cd /root/new-api
./ctl status
./ctl check
./ctl nginx-test
```

全量站应只有 `nginx`、`new-api`、`postgres`、`redis`、`cockpit` 五个常驻服务。镜像与声明一致、Nginx 语法通过，应用应显示 `web=200 image=200 chat=200`，关闭聊天时不显示 chat。v0.6.0 的监控库有 21 个迁移。只装网关时没有 Cockpit 检查。

登录后，页头站点名称旁显示 Cockpit 版本，与 API 文档中的版本一致。它不是 New API 或 VS Code 插件的版本。多个开发提交可能共用同一版本号，核对具体测试镜像请看 `./ctl status`。

以域名站为例：

```bash
SITE=https://api.example.com
curl -fsS "$SITE/api/status" >/dev/null
curl -sS -o /dev/null -w '%{http_code}\n' "$SITE/cockpit/login"
curl -sS -o /dev/null -w '%{http_code}\n' "$SITE/cockpit/api/auth/session"
```

自签证书用 `curl --cacert config/nginx/ssl/fullchain.pem ...`。未登录时上面两个 HTTP 状态分别应为 200、401。浏览器在 `/` 登录 New API，再访问同一站点的 `/cockpit/`。管理员应能看到用量统计、用户、令牌和操作记录；空站无消费数据正常。普通用户仅看到获准的个人功能。

- 在 New API 配置上游、模型、用户组和本人 KEY 后，再检查模型目录。程序优先用 New API 返回的协议信息；缺项在 AI 助手或生图工作站的「模型设置」补充，**不用创建 JSON 文件**。见[聊天](chat.md)、[生图](image-studio.md)。
- 聊天可新建会话后上传小文件并下载核对。智力测试显示 HTML/SVG 动画题，点击开始才会调用模型并正常计费。检查部署无需真实生成。
- 在「文档 → 辅助工具」下载镜像内的 VSIX。客户端配置和本人账户 MCP 见[辅助工具](tools.md)。
- 预算、通知与定时调额不会因为安装自动产生新规则。配置见[余额监控](monitoring.md)、[通知](notifications.md)和[配额](quota.md)。

## 5. 运行目录

```text
/root/new-api/
├── docker-compose.yml     # 网关、PostgreSQL、New API 的 Redis、Nginx
├── cockpit.yml            # 单个 Cockpit；仅网关模式没有此文件
├── ctl
├── config/
│   ├── new-api.env        # 时区、Cookie、可信代理、连接池、站点限流
│   ├── cockpit.env        # MCP、聊天、并发/容量、图片回执 TTL
│   ├── secrets.env        # 只由 root 读取，按服务分发
│   └── nginx/
│       ├── nginx.conf
│       └── ssl/           # HTTPS：fullchain.pem、privkey.key
├── data/
│   ├── postgres/
│   ├── redis/
│   ├── new-api/
│   └── chat/
└── backups/
```

- `config` 和 `backups` 仅 root 可进入；`secrets.env` 权限 600。所有 env 文件均为每行 `名称=原值`，不加外层引号、不加行尾注释、不写多行值。密码中的特殊字符按原值保留，`ctl` 只对连接串内的密码编码。不要 `source` 这些文件或输出整份配置。
- 旧版两个项目[合并到同一目录](upgrading.md#同机两个旧项目合并)时，`secrets.env` 还会记录原角色和库名（`POSTGRES_USER`、`SOURCE_USER`、`SOURCE_DB`、`READER_USER`、`MONITOR_USER`、`MONITOR_DB`）。这些名称供连接、检查和备份使用，不会新建或重命名数据库。旧网关与 PostgreSQL 原本使用同一角色时只保存一份密码。新装不用填写这些字段。
- 全量站的 `secrets.env` 保存 PostgreSQL 管理密码、三个角色密码、New API Redis 密码、网关的 `SESSION_SECRET` 和 `CRYPTO_SECRET`、Cockpit 的 `COCKPIT_MASTER_KEY`。后者分别派生通知和托管凭据的密钥，不是用户密码。丢失后不能靠重新生成恢复已有密文。库和密钥要分开加密备份。
- 聊天目录归 `10001:10001`，权限 700；实例标识由其下唯一的 `storage.json` 维护。UID 10002、10003 分别负责 Web 和图片。不要递归修改整个 data 目录的属主。PostgreSQL 和 Redis 继续使用镜像约定的文件权限。
- New API 不再重复写文件日志。各服务用 Docker `local` 日志驱动，每份 20 MiB、最多 5 份、轮转压缩。数据库的消费、任务和审计记录不属于这些日志。

## 6. 修改配置与日常操作

```bash
./ctl help
./ctl compose config -q
./ctl compose logs --tail 60 cockpit
./ctl restart cockpit
./ctl backup
```

`restart` 只重启原容器。`./ctl up` 只启动已创建、版本一致的实例，不自动取新版。修改 env 或 Compose 后需**只重建受影响的服务**，例如：

```bash
./ctl compose up -d --no-deps --no-build --pull never cockpit
./ctl check
```

`ctl compose` 调用原生 Docker Compose，按 `docker-compose.yml`、`cockpit.yml` 的顺序合并，指定同一项目名，并在内存中按需构造连接串。不要单独执行裸 `docker compose up`；不应绕过密钥处理、误启第二个项目。没有自动升级命令。更换版本、恢复和备份校验见[升级手册](upgrading.md)。

| 需要修改 | 位置与生效方式 |
| --- | --- |
| New API 关键操作限流 | `config/new-api.env` 内的 `CRITICAL_RATE_LIMIT_ENABLE`、`CRITICAL_RATE_LIMIT`、`CRITICAL_RATE_LIMIT_DURATION`；仅按本网站需要配置，重建 new-api |
| 聊天、MCP、附件存储、图片回执有效时间 | `config/cockpit.env`；重建 cockpit。图片 TTL 单位秒，默认 86400 |
| 时区、访问协议 | `config/new-api.env` 内的 `TZ` 和 `SESSION_COOKIE_SECURE` 同时用于两个应用，HTTPS 还要改 `SESSION_COOKIE_TRUSTED_URL`；分别重建 new-api、cockpit |
| 域名和证书 | `config/nginx/`；更新域名时还要核对网关可信地址。只换证书用下节的平滑重载 |

## 7. Nginx 入口与换证

只有 Nginx 对外监听。网关走 `/`、`/api/`、`/v1/`，网页走 `/cockpit`、`/cockpit/`；聊天 API 走 8093，生图生成和编辑走 8092，其他 Cockpit 请求走 8091。内部端口、数据库、缓存、工作池健康检查不对外发布。上游地址随容器 IP 重新解析。

**代理缓冲和响应压缩**：新装、仅安装 New API 和旧站迁移生成的 `config/nginx/nginx.conf` 都在 `http` 块统一设置：

```nginx
proxy_buffering off;         # 响应：收到流式数据就向客户端转发
proxy_request_buffering on;  # 请求：由 Nginx 收完上传内容再交给后端
gzip on;
gzip_comp_level 1;
gzip_min_length 256;
gzip_vary on;
gzip_proxied any;
gzip_types application/json text/event-stream text/plain text/css text/javascript application/javascript application/xml text/xml image/svg+xml;
```

New API 和 Cockpit 共用这套配置，不单列 `/v1/`。自定义路由时检查下层是否覆盖了 `gzip` 或 `proxy_buffering`。直连 New API 端口不经过 Nginx。

客户端声明支持 gzip 时，Nginx 可压缩 HTML、JSON、SSE 和文本资源。256 字节门槛按响应的 `Content-Length` 判断，不能用它推算流式首包的大小。这套配置不压缩上传给上游的请求体。

验收时带 `Accept-Encoding: gzip` 请求较大的 JS 文件，检查 `Content-Encoding: gzip` 和 `Vary: Accept-Encoding`。对 SSE 还要验证客户端逐段收到事件。HTTPS 页面若把秘密值和用户可控内容放在同一响应里，需评估 [Nginx 提示的压缩侧信道风险](https://nginx.org/en/docs/http/ngx_http_gzip_module.html)。

站点统一使用 128m 请求体、连接 360s、发送 300s、读取 1800s。模型转发关闭缓存和自动改投。智力测试沿用站点超时，不设特殊规则。聊天单文件最多 50 MiB，请求额外留 64 KiB 表单空间；生成图片请求 192 KiB、编辑请求 24 MiB。更改代理总上限不等于解除应用限制。

证书替换前备份旧证书。Nginx 挂载的是整个配置目录，替换目录内的文件即可：

```bash
./ctl backup
install -m 600 /path/to/fullchain.pem config/nginx/ssl/fullchain.pem
install -m 600 /path/to/privkey.key config/nginx/ssl/privkey.key
./ctl nginx-test
./ctl nginx-reload
openssl s_client -connect api.example.com:443 -servername api.example.com </dev/null 2>/dev/null |
  openssl x509 -noout -subject -enddate
```

语法检查失败不会发送重载信号。先恢复正确的证书和私钥文件，不要在磁盘配置无效时重启。端口映射变动需要重建 nginx，不能仅重载。

## 8. 排错与收尾

| 现象 | 检查 |
| --- | --- |
| 容器启动后反复退出 | `./ctl status` 查看具体服务，再查看其本地日志。网关检查数据库、Redis、可信登录地址；Cockpit 优先检查密钥和监控库迁移 |
| 入口 502 | 确认两份 Compose 使用同一项目名、Nginx 与应用同在入口网络、对应进程就绪；重建后的 DNS 解析可能需要几秒 |
| 统计正常、图片或聊天不可用 | `./ctl check` 区分工作池，再检查聊天数据权限、源库读权限、本人 KEY 和模型设置。不要重复提交已发出的计费请求 |
| HTTPS 更新后不能登录 | 核对证书、站点 URL、协议及端口、代理转发的 Host 和安全 Cookie；不要将 HTTP 与 HTTPS 混作同一会话 |
| 部署显示旧版本或缺失 | 按实际镜像摘要和 `./ctl status` 核查。不要回填旧 .env 或从历史目录启动 |
| SSH 转发 | 例如 `ssh -N -L 127.0.0.1:8443:127.0.0.1:443 user@host`；浏览器使用匹配域名及可信地址的入口 |

验收通过后，保留正式安装包的来源和摘要用于离线恢复。临时解包目录可移除：

```bash
cd "$ROOT"
[[ $WORK == /var/tmp/cockpit-kit.???????? ]] && rm -rf -- "$WORK"
```
