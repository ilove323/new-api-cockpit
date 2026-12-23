# 接入已有 New API

适用场景：网关、数据库、缓存和入口已经在运行，**只增加一个 Cockpit 容器**。如果原来已有 Cockpit，先看[旧版独立接入实例](upgrading.md#旧版独立接入实例)，不能直接连接原监控库启动新程序。

如果旧版 Cockpit 和网关是同机两个项目，想让新版统一管理 Nginx、数据库、缓存和数据目录，走[双项目合并](upgrading.md#同机两个旧项目合并)，不要重复接入。

## 1. 确认网络和账号

- 现有 New API 使用 PostgreSQL，符合[兼容范围](compatibility.md)。不要改用 SQLite、MySQL 或 New API 的只读从库作为监控库。
- 确认网关和 PostgreSQL 的 Docker 网络名、网络别名、内部端口、源库名和查询角色。Cockpit 只需要连到网关和数据库，不需要连 Redis。
- 独立目录示例：`/root/new-api-cockpit`。不要将文件解压到现有网关的目录里。默认项目名为 `new-api-cockpit`；与已有项目重复时，生成后调整 `cockpit.yml` 顶层 `name`。
- 保留原来的反向代理。默认只发布 `127.0.0.1:8091–8093`，若端口冲突先修改映射并同步修改代理。不要对外开放这三个端口。

```bash
docker ps --format '{{.Names}} {{.Image}} {{.Ports}}'
docker network ls
# 替换下面两个容器名；只看网络和别名，不要打印整个 inspect。
docker inspect -f '{{range $n,$v := .NetworkSettings.Networks}}{{$n}} {{$v.Aliases}} {{end}}' \
  my-new-api my-postgres
```

## 2. 生成接入配置

按[下载并校验](deployment.md#2-下载并校验)执行到 `test -x "$KIT/ctl"`，不要执行全量安装。以下命令使用两个已有网络；如两者在同一网络，传两次相同的名字。

```bash
ROOT=/root/new-api-cockpit
test ! -e "$ROOT"
install -d -m 700 "$ROOT"
cp "$KIT"/{ctl,cockpit.yml} "$ROOT/"
cd "$ROOT"
./ctl attach my_gateway_network my_database_network
```

`attach` 只准备受保护的配置、数据目录和固定镜像，不连接数据库，也不启动服务。`config/cockpit.env` 中填写：

| 项目 | 示例或说明 |
| --- | --- |
| `GATEWAY_URL` | `http://new-api:3000`，容器内能访问的官方接口，不是外部登录地址 |
| `SOURCE_HOST`、`SOURCE_PORT` | PostgreSQL 服务别名和端口，如 `postgres`、`5432` |
| `SOURCE_DB`、`READER_USER` | 网关实际数据库名、查询角色；默认 `new_api`、`cockpit_reader` |
| `TZ`、`SESSION_COOKIE_SECURE` | 与入口匹配。正式 HTTPS 用 `true`；不修改已有网关 |
| `CHAT_ENABLED`、`COCKPIT_MCP_ENABLED` | 聊天和账户 MCP 的开关，不再使用 Compose profile |
| `CHAT_MAX_CONCURRENT_RUNS`、`CHAT_TOTAL_STORAGE_BYTES` | 默认同时 2 个聊天任务、全站 10 GiB 聊天存储 |
| `IMAGE_STUDIO_RECEIPT_TTL` | 图片请求防重时间，默认 86400 秒，允许 3600–604800 |

`config/secrets.env` 保留首次生成的 `COCKPIT_MASTER_KEY`，填好 `READER_DB_PASSWORD` 和 `MONITOR_DATABASE_URL`。前者是查询角色的原始密码，后者是独立监控库完整 URI，例如 `postgresql://cockpit_monitor:URL编码后的密码@postgres:5432/new_api_cockpit?sslmode=disable`。跨主机按实际证书使用 TLS。不要写入 New API 管理密码、用户 PAT、模型 KEY、网关会话密钥或 PostgreSQL 超级用户凭据。

## 3. 数据库初始化与迁移

以下是**第一次接入**的例子。要求当前源库为 `new_api`、所有者为 `newapi_owner`，按实际环境替换。角色/监控库已有时跳过创建并核对归属，不能覆盖密码。先备份再操作。使用管理连接的交互终端设置密码，勿写入 shell 历史。

```bash
PG=my-postgres
docker exec -it "$PG" psql -X -U postgres -d postgres
```

```sql
\set ON_ERROR_STOP on
CREATE ROLE cockpit_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE cockpit_monitor LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
\password cockpit_reader
\password cockpit_monitor
CREATE DATABASE new_api_cockpit OWNER cockpit_monitor;
REVOKE CONNECT ON DATABASE new_api_cockpit FROM PUBLIC;
GRANT CONNECT ON DATABASE new_api_cockpit TO cockpit_monitor;
GRANT CONNECT ON DATABASE new_api TO cockpit_reader;
\q
```

### 用户与令牌管理授权

普通统计查询使用源库只读事务。完整管理功能还需要现有的受限函数与相应的执行权限，不给查询角色源表写权限。安装资源从同版镜像一次性读取，不把数据库所有者密码交给运行容器。下面的脚本使用固定查询角色 `cockpit_reader`；使用其他角色时先由 DBA 审核授权脚本，不能把它直接套到不同角色上。

```bash
./ctl package-check
IMAGE=$(awk '$1=="image:" {print $2; exit}' cockpit.yml)
for f in source_pat_function.sql source-grants.sql; do
  docker run --rm --read-only --network none --entrypoint cat "$IMAGE" "/app/setup/$f" > "$WORK/$f"
done
# 在授权范围和源库版本核对无误后，由源库所有者执行：
cat "$WORK/source_pat_function.sql" "$WORK/source-grants.sql" |
  docker exec -i "$PG" psql -qX -v ON_ERROR_STOP=1 -U newapi_owner -d new_api
```

检查源库 `users`、`tokens`、`logs`、`channels`、`options`，`abilities` 所需的六列，以及存在 `user_access_tokens` 时的 `token_hash`、`user_id`、`scopes`、`expires_at` 四列只读授权。管理用户和配额使用执行管理员身份，管理 KEY 使用所属用户身份。原有权限边界见[用户与令牌](users.md#使用所属用户-pat)。旧全量站已有的源库授权无需因容器合并重新发放。

## 4. 配合 Nginx

**已有宿主机 Nginx**：将安装包中 `nginx.conf.example` 放在配置目录，用 `include` 引入**原站同一个 server**，不要创建第二个默认站。先移除旧的重复 location。下列参数如果已有，调整原来的一处即可。

```bash
install -m 644 "$KIT/nginx.conf.example" /etc/nginx/cockpit-locations.inc
```

```nginx
# 在原网关的 server { ... } 中
client_max_body_size 128m;
proxy_connect_timeout 360s;
proxy_send_timeout 300s;
proxy_read_timeout 1800s;
proxy_http_version 1.1;
proxy_buffering off;
proxy_request_buffering on;
proxy_cache off;
proxy_next_upstream off;
include /etc/nginx/cockpit-locations.inc;
# 保持原有 location / 及 WebSocket 代理。
```

`nginx.conf.example` 在当前网关的 `server` 统一开启 [gzip 响应压缩](deployment.md#7-nginx-入口与换证)，包括 JSON 和 SSE；只新增 `/cockpit` 路由。若同一 `server` 已有 `gzip` 或 `gzip_*` 指令，先合并为一份再引入，避免重复定义。共享 Nginx 不需要改其他站点。

原站 New API 的 `location /`、单列的 `/v1/` 等也应继承全站压缩和 `proxy_buffering off;`。检查旧路由中是否还留有 `gzip off;` 或 `proxy_buffering on;`。请求缓冲单独控制，关闭响应缓冲无需关闭请求缓冲。

**已有容器 Nginx**：使用共享网络的服务名，而非容器内部的 `127.0.0.1`。去掉独立 `cockpit.yml` 的三个回环端口映射，将入口网络与 nginx 共享；把示例中 `127.0.0.1:8091/8092/8093` 分别替换为该网络上的 `cockpit:8091/8092/8093`。使用支持动态解析的 upstream 或在替换应用容器后重载代理。

原站来自本版 `--base-only` 时，使用 `new-api_edge` 和 `new-api_database`（按项目名前缀调整），移除基础站点中 `location ^~ /cockpit { return 404; }` 后加入上述路由，使用基础站点的 `./ctl nginx-test`、`./ctl nginx-reload`。入口配置仍只保留一份。

## 5. 运行状态检查

```bash
cd /root/new-api-cockpit
chmod 600 config/secrets.env
./ctl compose config -q
./ctl up
./ctl check
# 仅宿主机 Nginx：
nginx -t && nginx -s reload
```

首次 `up` 创建一个容器。先执行监控库迁移和密钥校验，再启动 Web、图片、聊天。之后的 `up` 只启动原有容器。检查失败先看 `./ctl compose logs --tail 60 cockpit`，不要删除数据库或重新生成密钥。

`/cockpit/login` 应返回登录页，`/cockpit/api/auth/session` 未登录应返回 401。登录后检查统计、本人令牌目录、文件上传和登录回跳。后台定时任务在 Web 池中运行，不需要用户持续打开网页。停 Web 前检查有无通知或调额正在执行。

### 生图工作站请求池

图片创建和编辑转到 8092，其他页面和接口仍由 Web 提供。监控库承担并发锁和短时回执，**不需要第二个 Redis**。模型读取本人的可用目录，优先采用网关提供的协议；缺项在工作站补充。原站的模型限制只通过离线迁移交接，不再挂载 JSON。详见[生图工作站](image-studio.md)。

### 数据与备份

独立接入不管理网关的备份。由原数据库运维流程备份两库和角色，另备 `cockpit.yml`、`ctl`、`config` 与 `data/chat`，保留 UID 10001 和原存储标识。恢复时使用与监控库匹配的主密钥。详见[升级与回退](upgrading.md)。
