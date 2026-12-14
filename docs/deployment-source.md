# 从源码构建和部署

只在需要运行某个开发提交或私有修改时用。正式版本可直接[下载发布镜像](deployment.md)。两种方式的目录、配置、数据库迁移与回退相同，区别是镜像来源。

## 构建

在独立构建目录操作，不能把仓库、构建日志和缓存复制到运行目录。需要 Git、Python 3.11+ 及带 BuildKit 的 Docker。前端静态文件已入库；修改工作站源码后先按[开发说明](image-studio-sources.md)重新生成并核对。

```bash
set -euo pipefail
umask 077
cd /path/to/new-api-cockpit
test -z "$(git status --porcelain)"
REV=$(git rev-parse HEAD)
TAG=v$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')
IMAGE="cockpit-local:${REV:0:12}"
WORK=$(mktemp -d /var/tmp/cockpit-build.XXXXXXXX)
mkdir "$WORK/src"
git archive "$REV" | tar -x -C "$WORK/src"
cd "$WORK/src"
docker build --label "org.opencontainers.image.revision=$REV" -t "$IMAGE" .
python3 deploy/build_release_bundle.py --tag "$TAG" --local-image "$IMAGE" --output-dir "$WORK"
cd "$WORK"
PKG="new-api-cockpit-$TAG-local.tar.gz"
sha256sum -c "$PKG.sha256"
tar -xzf "$PKG"
KIT="$WORK/install"
"$KIT/ctl" package-check
```

`package-check` 校验版本、迁移文件内容及安装 SQL。不要把本地构建结果标成官方镜像，也不要重复使用同一个本地标签。镜像内已带 VSIX，运行时没有 Node 或源码副本。跨机器交付时用 `docker save`、`docker load`，在**项目外**传输、核对镜像 ID、安装包和校验文件；构建平台要和目标机器一致。

## 新服务器全量安装

从[全量安装](deployment.md#2-下载并校验)复制运行文件那一步继续，`ROOT=/root/new-api`、`KIT` 使用上一步的解包目录，不再下载 Release。仍然只安装两份 YAML 和 `ctl`；其余工具留在维护目录，验收后清理。New API、PostgreSQL、Redis 和 Nginx 均使用模板指定的镜像。

## 接入已有 New API 的源码构建

用本地 `KIT` 代替公开发行包，按[已有系统接入](existing-installation.md#2-生成接入配置)操作。服务仍叫 `cockpit`，不需要 `compose.source.yml` 或在服务器容器启动时挂载源码。

## 源码实例的更新

- **旧版多容器**：保留旧镜像和实际生效的启动文件，先看[旧站迁移](upgrading.md)。纯构建覆盖文件可以在确认运行容器、镜像、网络、挂载和参数完全一致后退出；有业务覆盖不能直接忽略。如果旧底座只有本地标签，先确认其来源和摘要，不要套用新装模板的默认版本。
- **已完成单容器迁移**：先备份。使用新构建目录的 `ctl` 和 `cockpit.yml`，将站点特有映射保留到新模板，按[单服务更新](upgrading.md#全量安装实例的更新)操作。本地镜像已加载，不执行拉取官方 Cockpit 镜像的命令。
- 不把 Git 工作区当作回滚材料。保存上一版的提交、镜像 ID、配套模板和必要备份，观察期结束后仅清理已确认无引用的本项目构建产物。
