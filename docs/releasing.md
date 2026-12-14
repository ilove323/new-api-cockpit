# 发版与镜像

维护者：ilove323。正式版本唯一来源为 `pyproject.toml`，历史发布说明保存在 [GitHub Releases](https://github.com/ilove323/new-api-cockpit/releases)。
部署使用预构建镜像；源码构建部署另见[独立手册](deployment-source.md)。本页说明维护者如何生成和发布配套制品，不在服务器上执行安装。

## 仓库权限

GitHub Actions 需要 `packages:write` 和 `contents:write`。GHCR 包须设为 public 才能匿名拉取，公开仓库不会自动使包公开。
`main` 建议禁止强制推送并要求 CI 通过；当前只有一个维护者，不强制另一人的 PR 审批。

## 发布流程

1. 确认源码、Compose、部署文档、迁移及功能范围一致，在 `pyproject.toml` 更新为新的正式版本，插件需要更新时，执行 `npm --prefix vsix version A.B.C --no-git-tag-version` 同步插件及锁文件。应用和插件分别编号，发布记录明确镜像内包含的插件版本；不能用新代码覆盖已发布标签或旧版本镜像。
2. 通过 PR 合并到 `main` 并通过 CI，按下方 [Release Note 写作规范](#release-note-写作规范)编写正文草稿，在推送标签前完成。
3. 创建与版本匹配的 `vX.Y.Z` 标签并推送标签；目前仅支持正式标签，不接受预发布后缀。
4. `release.yml` 复用 CI，校验标签与版本后构建 AMD64/ARM64 镜像，推送 `ghcr.io/ilove323/new-api-cockpit:X.Y.Z`；保留 `latest` 供发现，部署固定精确版本或 digest。
5. 工作流执行 `deploy/build_release_bundle.py`，把构建返回的镜像摘要写入统一安装包，生成独立校验文件。新装、升级和已有系统接入使用同一个包。
6. 工作流从已推送的镜像导出 VSIX 和校验清单，与安装包、`image-digest.txt` 一起上传 Release；提前创建 Release 时仅补充附件，不覆盖手写说明。人工核对最终正文、镜像和附件全部就绪后再部署；只创建 Release 页面不表示镜像和安装包已就绪。

GitHub 的测试只在 Linux 上运行，不安装 VS Code，也不运行插件检查。涉及插件改动时，在开发机按[本地验收步骤](../CONTRIBUTING.md#开发环境)完成类型检查、单元测试和真实编辑器验收。发布镜像仍内置 VSIX，Release 附件从镜像直接导出。

开发分支推送不发布镜像或 Release，发布工作流也不部署服务器。尚未发布的功能不能通过把现有正式镜像换上新模板获得。
Python 依赖使用 `requirements.txt`；前端构建由 `frontend/studio/package-lock.json` 锁定，提交配套生成文件，运行镜像不在启动时构建前端。

## Release Note 写作规范

发布说明面向使用者，写清**本版能做什么、用户怎么用、怎么升级**，不是开发总结或运维交接记录。默认分为“更新内容”和“升级说明”两节。

- **更新内容**：按功能分条，用短句说明入口、操作和结果。修复要说清用户遇到的问题及修复后的表现，不用“全面优化”“能力升级”等空话凑条目。
- **升级说明**：只列本版必须处理的兼容性、配置、SQL 或授权变更，明确哪些自动完成、哪些需要用户执行，以及需要保留的数据和密钥。新装与已有实例步骤不同时简要区分；没有额外要求就直接说明更新范围。
- **保留必要名称，不展开实现**：用户要填写的配置项、要执行的 SQL 文件名可以写；表字段清单、函数签名、调用链、锁和状态机等放技术文档。
- **详细操作用链接**：安装、备份、回退和长命令链接目标标签下的对应手册，不在正文重复。不要塞入多代版本历史、测试清单、CI 记录或具体站点部署过程。
- **发布前核实**：对照上一正式版本、目标标签代码和配套制品检查，不把旧功能写成新增，也不为缩短篇幅漏掉必要升级步骤。

自动生成的 PR/commit 摘要只能用来核对变更，不能直接作为最终正文。当前工作流在未提前建立 Release 时会生成摘要，维护者必须替换为准备好的用户说明，并人工核对后才算发布说明完成。

## 发布附件

| 附件 | 内容 |
| --- | --- |
| `new-api-cockpit-vX.Y.Z-deploy.tar.gz`、`.tar.gz.sha256` | 安装、升级和外接系统共用的发布包及校验值 |
| `new-api-cockpit-balance-A.B.C.vsix`、`vscode-extension.json` | 从发布镜像导出的 VS Code 插件，清单含版本、文件名、大小与 SHA-256 |
| `image-digest.txt` | GHCR 多架构索引摘要 |
| `SHA256SUMS` | 安装包、VSIX、客户端清单及镜像摘要文件的校验值 |

安装包 `install/` 内只有七个公开文件。全量实例只复制 `docker-compose.yml`、`cockpit.yml` 和 `ctl`。旧站交接用 `migrate` 和 `legacy.py`；还原演练用 `verify-backup`；已有代理可用 `nginx.conf.example`。实际初始化、授权、迁移 SQL 随应用镜像交付。`ctl package-check` 比较包版本、迁移和安装资源的内容摘要；缺失、错配均不得继续。

发布前按[开发指南](../CONTRIBUTING.md)用当前提交的构建结果验证实际服务、登录、聊天持久化和回退。正式发布后检查：

1. GitHub Release 不是草稿或预发布，标签指向验收通过的 main 提交。
2. 从 GHCR 按摘要读取索引，至少包括 `linux/amd64` 与 `linux/arm64`，安装包内 `cockpit.yml` 和 `image-digest.txt` 记录同一摘要。
3. 实际下载发行附件，核对 `sha256sum -c SHA256SUMS`，用发布镜像验证 `package-check`。VSIX 与镜像内文件一致。
4. 对照[全量安装](deployment.md)、[已有系统接入](existing-installation.md)、[升级与回退](upgrading.md)抽查命令，不保留旧模板或多份版本真值。
