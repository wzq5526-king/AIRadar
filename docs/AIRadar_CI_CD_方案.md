# AIRadar 自动化部署与持续交付方案

| 文档项 | 内容 |
|---|---|
| 文档版本 | 1.1 |
| 文档状态 | 方案 A 已确认，作为 V0.1～V1.0 部署实施基线；具体仓库、ACR 地址和服务器参数待配置 |
| 更新日期 | 2026-12-08 |
| 关联文档 | `docs/AIRadar_PRD.md` v1.2（2026-12-06） |
| 适用范围 | V0.1 技术验证版～V1.0 云端内测版 |
| 选定工具链 | GitHub Actions + 阿里云 ACR + SSH + Ubuntu 24.04 + Docker Compose v2 |

> 本文是部署设计和实施说明，不表示 GitHub Actions、Dockerfile 或部署脚本已经实现。文中的命令和目录是实施模板，落地时应与真实代码保持一致。

---

## 1. 先用一句话理解方案 A

**代码提交后，由 GitHub Actions 在云端完成测试并构建 Docker 镜像；镜像保存到 ACR；需要发布时，GitHub Actions 通过 SSH 登录服务器，执行备份、数据库迁移、Compose 更新和健康检查。**

完整链路如下：

```text
开发者修改代码
  ↓
GitHub Pull Request：自动测试，不部署
  ↓
合并 main / 创建版本 Tag：构建镜像并推送到 ACR
  ↓
人工选择镜像版本并批准部署
  ↓
GitHub Actions 通过 SSH 执行服务器部署脚本
  ↓
Preflight → 拉取镜像 → 备份 → 迁移 → 更新容器 → 健康检查
  ↓
部署成功；失败则保留日志，并按上一镜像版本回滚应用
```

这里的“自动化”分为两层：

- **自动集成（CI）**：测试、构建和推送镜像自动完成。
- **受控交付（CD）**：云端内测部署由人工选择版本并批准，之后所有服务器步骤自动执行。

V1.0 不建议每次提交都直接改变云端环境。这样既支持修改后随时重新部署，也避免未确认的变更立即影响内测用户。

---

## 2. 基础概念：每个工具是什么、有什么作用

| 名词 | 是什么 | 在 AIRadar 中负责什么 |
|---|---|---|
| Git | 代码版本管理工具 | 保存每次修改，提供 Commit SHA 和版本 Tag |
| GitHub | Git 代码托管平台 | 保存源码、PR、Tag 和部署工作流 |
| CI（持续集成） | 提交代码后自动验证的流程 | 检查前端、后端、数据库迁移和镜像是否能正常构建 |
| CD（持续交付/部署） | 将已验证版本发布到运行环境的流程 | 选择版本，自动执行服务器部署和健康检查 |
| GitHub Actions | GitHub 提供的 CI/CD 执行平台 | 代替 Jenkins 执行测试、构建、推镜像和 SSH 部署 |
| Workflow | GitHub Actions 的工作流配置 | 定义“什么时候执行、执行哪些步骤” |
| Runner | 实际执行 Workflow 的机器 | GitHub 托管 Runner 用于构建；通过 SSH 连接部署服务器 |
| Docker 镜像 | 包含程序、依赖和运行环境的只读软件包 | 固化 React 静态文件或 FastAPI/Python 运行环境 |
| 容器 | 镜像启动后的运行实例 | 运行 Nginx、API、Worker、SearXNG 等服务 |
| 镜像仓库 | 集中保存镜像的服务 | 让 CI 推送一次，服务器按版本拉取同一个镜像 |
| ACR | 阿里云容器镜像服务 | 作为国内服务器可访问的镜像中转和版本存储 |
| Tag | 镜像或 Git 的版本标签 | 用 Git SHA/发布版本标识镜像，支持追踪和回滚 |
| Docker Compose | 单机多容器编排工具 | 一次管理 AIRadar 的多个服务、网络、卷和启动配置 |
| SSH | 加密远程登录协议 | 让部署工作流在服务器上执行受控部署脚本 |
| Alembic | Python 数据库迁移工具 | 将 SQLite 表结构从旧版本升级到新版本 |
| Preflight | 部署前检查 | 提前发现磁盘、端口、网络、镜像或备份不可用 |
| 健康检查 | 部署后的可用性验证 | 判断服务是否真正可用，而不只是进程存在 |
| 回滚 | 恢复到上一个可用版本 | 应用通过旧镜像恢复；数据库不能简单随镜像倒退 |
| Restic | 加密备份工具 | 将数据库快照、证据和报告备份到 S3 兼容对象存储 |
| systemd timer | Linux 定时任务机制 | 定期触发 Restic 备份，不负责应用自动部署 |

### 2.1 为什么交付物要使用镜像

传统 Java 部署常见链路是：

```text
Git → Jenkins → Maven → jar/war → 上传服务器 → 重启 Java 进程
```

AIRadar 改为：

```text
Git → GitHub Actions → Docker 镜像 → ACR → Compose 启动容器
```

主要区别：

1. **构建环境固定**：Node、Python 和系统依赖都在 CI 镜像构建过程中确定。
2. **服务器更简单**：不需要安装 Node、pnpm、Python、uv 或 Maven，也不在服务器下载 npm/PyPI 依赖。
3. **版本容易追踪**：一个 Git SHA 对应一组明确镜像。
4. **应用容易回滚**：旧镜像仍然存在时，可以重新启动旧版本。
5. **减少服务器网络风险**：服务器只需拉取镜像，不需要现场访问所有依赖源。

---

## 3. 与原有 Java 部署方案的对应关系

| 能力 | 原 Java 项目 | AIRadar 方案 A | 这样变化的作用 |
|---|---|---|---|
| 代码管理 | Git | Git + GitHub | 保存源码和发布版本 |
| CI 工具 | Jenkins | GitHub Actions | 减少 Jenkins 服务和插件维护 |
| 前端构建 | 可能单独处理 | pnpm + Vite，在 CI 构建 | 固定 Node 依赖，生成 React 静态文件 |
| 后端构建 | Maven | Docker Buildx + Python/uv | 将 Python 和系统依赖固化到镜像 |
| 制品 | jar/war | OCI/Docker 镜像 | 同时封装程序和运行环境 |
| 制品保存 | 服务器目录/制品库 | 阿里云 ACR | 按版本拉取和回滚 |
| 进程管理 | systemd/nohup | Docker Compose | 统一管理多个容器服务 |
| 部署连接 | SSH/rsync | SSH + 部署脚本 | 复用熟悉的远程部署方式 |
| 数据库变更 | 手工 SQL | Alembic 显式迁移 | 可审计、可重复执行 |
| 应用回滚 | 换旧 jar | 切换旧镜像 Tag | 恢复到明确的代码和依赖版本 |
| 定时备份 | crontab | systemd timer + Restic | 定时执行一次性容器任务 |

Jenkins 不再是必需组件，但“测试、构建、发布、回滚”这些基本思想没有改变。

---

## 4. 目标运行架构

### 4.1 服务及镜像职责

| Compose 服务 | 镜像来源 | 作用 | 是否随业务版本更新 | 公网暴露 |
|---|---|---|---|---|
| `nginx` | 自建 `airadar/web` | 提供 React 静态文件和 `/api/` 反向代理 | 是 | 仅 HTTP 80 |
| `airadar-api` | 自建 `airadar/api` | 登录、资讯、学习卡、任务和配额 API | 是 | 否 |
| `airadar-worker` | 与 API 共用镜像 | 执行学习/深研后台任务 | 是 | 否 |
| `trendradar` | 固定上游版本，必要时自建 | 采集、原有筛选和调度 | 仅上游或适配变化时 | 否 |
| `searxng` | 固定版本第三方镜像 | 通用搜索 | 仅主动升级时 | 否 |
| `gpt-researcher` | 固定版本第三方镜像 | 深度研究 | 仅主动升级时 | 否 |
| `restic-backup` | 固定版本工具镜像 | 执行一次性加密备份 | 仅主动升级时 | 否 |

API 和 Worker 共用镜像的原因：

- 两者使用同一个 Python 项目、依赖和数据库模型，避免版本不一致。
- 只维护一个后端 Dockerfile，减少构建时间和镜像存储。
- 通过不同 `command` 区分 API 进程和 Worker 进程。

### 4.2 网络和数据流

```text
用户
  ↓ HTTP 80
Nginx 容器
  ├─ /       → 镜像内的 React 静态文件
  └─ /api/   → airadar-api:8000
                  ├─ airadar-worker：共享 SQLite/任务状态
                  ├─ searxng:8080：内部访问，SearXNG 自身需要出网搜索
                  ├─ gpt-researcher:8000：内部访问
                  ├─ 云端 LLM API：需要出网
                  └─ /data/sqlite：持久化数据卷

systemd timer → 一次性 restic-backup 容器 → S3 兼容对象存储
```

“内部服务不暴露公网”不等于“内部服务不能出网”。SearXNG、模型 API、采集源和备份都需要按配置访问外部服务。

---

## 5. 发布触发规则

| 触发事件 | 自动执行 | 是否推送镜像 | 是否部署云端 |
|---|---|---:|---:|
| PR 创建或更新 | 前端/后端测试、迁移测试、镜像构建验证 | 否 | 否 |
| 合并或推送到 `main` | 完整 CI，构建 Git SHA 镜像 | 是 | 否 |
| 创建 `v*` Tag | 构建 Git SHA 和发布版本镜像 | 是 | 否 |
| 手动运行 Deploy Workflow | 选择待部署版本，经过 GitHub Environment 批准后 SSH 部署 | 不重复构建 | 是 |
| 手动运行回滚 | 选择上一个已验证版本，重新执行应用部署和健康检查 | 不重复构建 | 是 |

这样设计的作用：

- PR 阶段只验证，防止未审核代码接触部署凭证。
- `main` 的每次有效修改都会生成可部署镜像，不需要临时本机打包。
- 发布版本和部署动作分离，可以选择任意已构建版本重新部署。
- 部署使用 GitHub Environment 审批，避免误操作直接影响云端内测环境。

---

## 6. CI：自动测试和构建镜像

### 6.1 推荐目录及作用

```text
.github/workflows/
  ci.yml                    # PR/main/Tag：测试、构建、推送镜像
  deploy.yml                # 手动选择版本：审批、SSH 部署或回滚

deploy/
  docker/
    api.Dockerfile          # Python 3.12 + uv + FastAPI/Worker
    web.Dockerfile          # Node 22 + pnpm 构建 React，再复制到 Nginx
    trendradar.Dockerfile   # 仅在需要定制上游镜像时使用
  compose.yml               # 服务、网络、数据卷和启动命令
  nginx/nginx.conf          # 静态站点、/api/ 代理和缓存规则
  searxng/settings.yml      # SearXNG 配置，包含 JSON 输出设置
  env/.env.example          # 配置模板，不包含真实密钥
  scripts/
    preflight.sh            # 部署前检查
    deploy.sh               # 执行一次完整部署
    healthcheck.sh          # 部署后健康检查
    rollback.sh             # 服务器应急应用回滚
    backup.sh               # SQLite 一致性快照和 Restic 备份
```

这些文件全部进入 Git。真实 `.env`、数据目录和密钥不进入 Git。

### 6.2 前端 CI 每一步做什么

```text
pnpm install --frozen-lockfile
  → 严格按 pnpm-lock.yaml 安装依赖，防止构建时依赖发生变化

lint
  → 检查代码风格和常见错误

typecheck
  → 检查 TypeScript 类型，提前发现接口和字段使用错误

Vitest
  → 执行前端单元测试

pnpm build
  → 生成 React/Vite 的 dist/ 静态文件

web.Dockerfile
  → 将 dist/ 和 Nginx 配置打入 airadar/web 镜像
```

前端镜像使用 Node 构建阶段和 Nginx 运行阶段，多阶段构建可以避免把 npm 缓存、Node 工具和源码全部带进最终运行镜像。

### 6.3 后端 CI 每一步做什么

```text
uv sync --locked
  → 严格按 uv.lock 安装 Python 依赖

ruff check
  → 检查 Python 代码风格和常见错误

pytest
  → 执行后端单元、集成和契约测试

Alembic 全新安装测试
  → 验证空数据库能够升级到最新 Schema

Alembic 上一版本升级测试
  → 验证已有数据的数据库能够升级到最新 Schema

api.Dockerfile
  → 生成同时供 API 和 Worker 使用的 airadar/api 镜像
```

常规 CI 使用固定响应夹具，不调用真实付费模型，不执行真实深研任务。

### 6.4 GitHub Actions 示例及解释

下面是简化示例，重点展示流程；实施时需要根据真实项目脚本调整：

```yaml
name: ci

on:
  push:
    branches: [main]
    tags: ['v*']
  pull_request:
    branches: [main]

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: pnpm/action-setup@v4
      - uses: actions/setup-node@v4
        with:
          node-version: 22
          cache: pnpm
          cache-dependency-path: web/pnpm-lock.yaml

      - run: pnpm -C web install --frozen-lockfile
      - run: pnpm -C web lint
      - run: pnpm -C web typecheck
      - run: pnpm -C web test

      - uses: astral-sh/setup-uv@v5
      - run: uv sync --locked
      - run: uv run ruff check .
      - run: uv run pytest -q

  build:
    needs: test
    runs-on: ubuntu-latest
    strategy:
      matrix:
        image:
          - { name: api, dockerfile: deploy/docker/api.Dockerfile }
          - { name: web, dockerfile: deploy/docker/web.Dockerfile }
    steps:
      - uses: actions/checkout@v4
      - uses: docker/setup-buildx-action@v3

      - uses: docker/login-action@v3
        if: github.event_name != 'pull_request'
        with:
          registry: ${{ vars.ACR_REGISTRY }}
          username: ${{ secrets.ACR_USERNAME }}
          password: ${{ secrets.ACR_PASSWORD }}

      - uses: docker/build-push-action@v6
        with:
          context: .
          file: ${{ matrix.image.dockerfile }}
          push: ${{ github.event_name != 'pull_request' }}
          tags: |
            ${{ vars.ACR_REGISTRY }}/${{ vars.ACR_NAMESPACE }}/airadar/${{ matrix.image.name }}:${{ github.sha }}
            ${{ vars.ACR_REGISTRY }}/${{ vars.ACR_NAMESPACE }}/airadar/${{ matrix.image.name }}:${{ github.ref_name }}
```

关键配置解释：

| 配置 | 作用 |
|---|---|
| `on` | 定义 PR、main 和版本 Tag 何时触发工作流 |
| `permissions: contents: read` | 工作流只读源码，缩小令牌权限 |
| `needs: test` | 测试失败时不进入镜像构建 |
| `matrix` | 用同一套步骤构建 API 和 Web；需要定制 TrendRadar 时再加入对应 Dockerfile |
| `setup-buildx-action` | 准备现代 Docker Buildx 构建能力 |
| `login-action` | 仅在非 PR 任务中登录 ACR |
| `push: github.event_name != 'pull_request'` | PR 只验证构建，不向镜像仓库发布 |
| `github.sha` | 用唯一提交 ID 作为镜像版本，便于追踪和回滚 |

其中 `ACR_REGISTRY` 只保存仓库域名，例如 `registry.cn-<region>.aliyuncs.com`，供 Docker 登录使用；`ACR_NAMESPACE` 单独保存 ACR 命名空间。两者组合成完整镜像地址，避免把路径误传给登录步骤。

初版不必加入复杂缓存。构建变慢后，再增加 ACR Registry Cache；缓存只是加速手段，不影响镜像正确性。

### 6.5 为什么使用 Git SHA，而不是 `latest`

`latest` 只是一个会变化的标签，无法直接说明运行的是哪次代码。方案 A 使用：

```text
airadar/api:<完整 Git SHA>     唯一、不可变、用于实际部署和回滚
airadar/api:<v0.1.0>           人可读发布标签，可用于版本管理
```

实际部署记录完整 SHA。第三方镜像固定版本 Tag 或 Digest，不跟随上游 `latest` 自动升级。

---

## 7. ACR 镜像仓库与网络

### 7.1 ACR 是什么、为什么使用它

ACR 是镜像的存储和分发中心：

```text
GitHub Actions：push 镜像 → ACR
AIRadar 服务器：pull 镜像 ← ACR
```

此前服务器实测 Docker Hub 和 Hugging Face 存在 DNS/超时问题，因此不能让部署依赖服务器临时访问 Docker Hub。自建镜像和必要基础镜像统一从 ACR 获取，GHCR 只作为经过实测后的备选。

### 7.2 各类镜像如何处理

| 镜像类型 | 处理方式 | 作用 |
|---|---|---|
| API、Web、必要的 TrendRadar 镜像 | CI 构建后直接推送 ACR | 保存每次业务版本 |
| `python`、`node`、`nginx` 基础镜像 | 预先同步到 ACR，Dockerfile 引用 ACR 地址 | 避免构建时访问 Docker Hub |
| SearXNG、GPT Researcher、Restic | 固定版本后同步到 ACR | 避免服务器直接拉取外部仓库 |
| 所有第三方镜像 | 记录上游来源、版本、Digest 和许可证 | 保证可追溯和可恢复 |

基础镜像示例：

```dockerfile
ARG ACR_IMAGE_PREFIX=registry.cn-<region>.aliyuncs.com/<namespace>
FROM ${ACR_IMAGE_PREFIX}/library/python:3.12-slim AS base
```

这里的 `ARG` 是构建参数，用来避免把实际仓库地址散落在多个 Dockerfile 中。

**不要把普通 ACR 仓库地址直接写成 Docker `registry-mirrors`。** 镜像仓库地址和 Docker Hub 镜像加速地址不是同一概念；方案 A 通过 Dockerfile 和 Compose 中的完整 ACR 镜像地址明确拉取来源。

### 7.3 离线镜像包只是可选兜底

当服务器暂时无法访问 ACR，但镜像已在其他环境构建完成时，可以手工传输：

```bash
# 构建侧：docker save 导出镜像，gzip 负责压缩
docker save airadar/api:$SHA airadar/web:$SHA | gzip > airadar-$SHA.tar.gz

# 服务器侧：加载镜像后仍按 Compose 部署
docker load -i airadar-$SHA.tar.gz
```

该方式只作为应急手段，不作为常规部署链路。是否保留离线包由磁盘空间决定，不强制每版保存。

---

## 8. 服务器目录和配置

### 8.1 推荐目录

```text
/opt/airadar/
  deploy/                 # CI 通过 SCP 更新的 Compose、Nginx 和脚本
  env/
    .env                  # 真实密钥和运行配置，chmod 600，不入 Git
    images.env            # 当前成功部署的镜像版本
  data/
    sqlite/               # SQLite 数据库
    evidence/             # 证据文件
    cache/                # 可清理缓存
    reports/              # 研究报告
    backups/              # 上传前临时快照
  logs/                   # 部署和健康检查日志
```

部署工作流只更新 `deploy/` 和版本记录，**不会覆盖 `env/` 与 `data/`**。

### 8.2 服务器需要安装什么

必需：

- Ubuntu 24.04。
- Docker Engine。
- Docker Compose v2。
- SSH 服务和独立部署账号。
- 基础系统工具，如 `curl`、`tar`、`sqlite3`；也可以将检查工具放入维护容器。

不需要：

- Node.js、pnpm、Python、uv、Maven、Jenkins。
- 前端或后端源码构建环境。
- 服务器上的 GitHub 拉取凭证；部署配置由 CI 通过 SCP 更新。

### 8.3 配置与密钥分别放在哪里

| 配置/密钥 | 保存位置 | 原因 |
|---|---|---|
| LLM API Key、对象存储密钥、Restic 密码 | 服务器 `/opt/airadar/env/.env` | 应用运行需要，不能进入镜像和 Git |
| ACR 推送账号 | GitHub Actions Secrets | 只有 CI 构建需要推送权限 |
| ACR 拉取凭证 | 服务器 Docker 凭据配置 | 只授予必要仓库的拉取权限 |
| SSH 私钥 | GitHub Environment 的部署 Secret | 只有受保护 Deploy Workflow 可以使用 |
| 服务器地址和部署用户 | GitHub Environment Variables/Secrets | 部署工作流据此建立 SSH 连接 |
| admin 初始密码 | 不保存为环境变量 | 按 PRD 通过一次性管理命令初始化 |

---

## 9. CD：GitHub Actions 如何通过 SSH 部署

### 9.1 Deploy Workflow 做什么

手动启动 `deploy.yml` 时输入：

- `image_tag`：准备部署的完整 Git SHA 或发布版本。
- `environment`：当前 V1.0 可只设 `staging`。
- `action`：`deploy` 或 `rollback`。

随后执行：

1. 校验镜像 Tag 格式和目标环境。
2. 等待 GitHub Environment 审批。
3. 读取该环境的服务器地址、SSH 用户和私钥。
4. 通过 SCP 更新服务器 `/opt/airadar/deploy/` 中的配置和脚本。
5. 根据 `action`，通过 SSH 执行 `deploy.sh <image_tag>` 或 `rollback.sh <image_tag>`。
6. 将部署日志和结果回传到 GitHub Actions。
7. 部署失败时停止，不无限重试；根据日志决定重新部署或回滚。

PR 工作流与部署工作流分离，可以防止未审核代码获取 SSH 和部署凭证。

### 9.2 SSH 的作用及安全边界

SSH 只用于执行部署，不用于传输整个源码构建环境。

建议：

- 使用独立部署账号和专用密钥，不使用 root 直接登录。
- 禁止 SSH 密码登录，只接受密钥。
- 部署密钥只放入受保护的 GitHub Environment。
- 通过安全组限制 SSH 管理来源；GitHub 托管 Runner 的出口地址可能变化，需要按实际网络策略配置。
- 部署账号只获得 AIRadar 目录和必要 Docker 操作权限；Docker 权限本身较高，因此不能让 PR 任务使用。
- 部署完成后不在日志中输出私钥、`.env` 或完整敏感环境变量。

### 9.3 服务器 `deploy.sh` 的正确顺序

以下是逻辑模板，而不是要求原样复制的最终脚本：

```bash
#!/usr/bin/env bash
set -euo pipefail

TAG="${1:?必须提供镜像版本}"
cd /opt/airadar/deploy
source ../env/.env
export AIRADAR_IMAGE_TAG="$TAG"

# 1. 检查目标版本和运行条件
./scripts/preflight.sh "$TAG"

# 2. 先拉取新镜像，确保后续迁移使用的就是目标版本
docker compose pull

# 3. 迁移前生成一致性备份
./scripts/backup.sh pre-deploy

# 4. API 和 Worker 都可能写 SQLite，迁移期间都停止写入
docker compose stop airadar-api airadar-worker

# 5. 用目标 API 镜像执行一次性数据库迁移
docker compose run --rm --no-deps airadar-api alembic upgrade head

# 6. 按目标版本更新全部业务容器
docker compose up -d

# 7. 验证服务可用性
./scripts/healthcheck.sh

# 8. 健康检查成功后记录当前版本
printf 'AIRADAR_IMAGE_TAG=%s\n' "$TAG" > ../env/images.env
```

每一步的作用：

| 步骤 | 作用 | 如果缺少会怎样 |
|---|---|---|
| Preflight | 提前发现环境或网络问题 | 可能部署到一半才失败 |
| 先 `pull` | 确保新代码和迁移镜像已在服务器 | 可能误用旧镜像执行新迁移 |
| 部署前备份 | 为迁移失败保留恢复点 | 数据问题只能依赖更早的每日备份 |
| 停止 API 和 Worker | 防止迁移期间继续写 SQLite | 可能出现锁冲突或 Schema 不一致 |
| 独立执行 Alembic | 迁移只执行一次，失败立即中止 | API/Worker 同时启动时可能重复迁移 |
| `compose up -d` | 按目标版本重建有变化的容器 | 新镜像不会自动成为运行实例 |
| 健康检查 | 验证服务真正可用 | 进程存在但接口异常时也可能误判成功 |
| 成功后记录版本 | 留下当前版本和回滚依据 | 无法准确知道服务器运行版本 |

### 9.4 部署是否零停机

不是。V1.0 使用单机 Compose，并且迁移前会暂停 API 和 Worker，因此会有短暂服务中断。

本次方案目标是：

- 部署可重复。
- 版本可追踪。
- 失败可发现。
- 应用可回滚。
- 数据可备份和恢复。

不承诺零停机或高可用；这些能力留待后续架构升级。

---

## 10. 数据库迁移和回滚

### 10.1 为什么迁移不能放在容器 Entrypoint 中自动执行

如果 API 和 Worker 启动时都自动执行迁移：

- 两个容器可能同时修改同一个 SQLite 数据库。
- 迁移失败可能变成容器反复重启，难以判断真实原因。
- 部署系统无法清楚区分“应用启动失败”和“数据库升级失败”。

因此迁移是部署脚本中的一个独立、一次性、可审计步骤。

### 10.2 Expand/Contract：让旧应用仍能读取新数据库

为了支持应用回滚，优先采用兼容式迁移：

第一阶段只扩展：

- 新建表。
- 新增可空字段或有安全默认值的字段。
- 新增必要索引。
- 代码同时兼容旧数据和新数据。

破坏性修改后置：

```text
版本 1：新增结构，代码保持兼容
版本 2：确认所有环境已升级并完成数据处理
版本 3：单独评审后删除旧字段或旧表
```

CI 必须测试“空库升级”和“上一版本升级”。不强制每次迁移执行 `downgrade`，因为应用回滚策略不依赖数据库自动降级。

### 10.3 应用回滚怎么做

```text
发现新版本异常
  ↓
确认旧版本与新 Schema 兼容
  ↓
Deploy Workflow 选择上一成功镜像 Tag，action=rollback
  ↓
调用 rollback.sh（不执行 Alembic）
  ↓
重新拉取/使用旧镜像并启动容器
  ↓
健康检查
```

`rollback.sh` 只执行目标镜像检查、拉取、停止 API/Worker、Compose 更新和健康检查，成功后更新 `images.env`。它不能简单复用 `deploy.sh`，否则旧镜像中的迁移脚本可能无法识别已经升级的新 Schema。

回滚恢复的是应用代码和依赖，**不自动执行 Alembic downgrade，也不自动覆盖数据库**。

如果新版本已经执行了不兼容的数据修改，则不能直接回滚镜像，需要进入人工恢复流程：暂停写入、评估数据变化、决定修复或从备份恢复。

---

## 11. Preflight 与健康检查

### 11.1 Preflight：部署之前检查什么

`preflight.sh` 至少检查：

| 检查项 | 目的 |
|---|---|
| Ubuntu、CPU、内存、Swap、磁盘空间 | 防止资源不足导致部署或运行失败 |
| `/opt/airadar/data` 和日志目录可写 | 防止数据库、证据和日志无法保存 |
| Docker 与 Compose v2 可用 | 确认能够拉取和启动服务 |
| Nginx 目标端口可用 | 避免启动时才发现端口冲突 |
| 时间同步和 `Asia/Shanghai` 时区 | 保证任务、配额、日志和备份时间准确 |
| ACR 可访问、目标镜像全部存在 | 防止更新到一半才发现镜像不存在 |
| LLM API、采集源和对象存储连通性 | 提前识别关键外部依赖异常 |
| Restic 仓库可访问 | 防止部署前备份无法生成 |

结果保存到 `/opt/airadar/logs/preflight-<时间>.log`。

镜像不存在、Docker/Compose 不可用、数据目录不可写、必要模型 API 不可达或部署前备份失败，属于阻断项。单个可选信源不可用可以降级，但必须显示为“部分不可用”，不能伪装成完整成功。

### 11.2 部署后健康检查做什么

| 对象 | 检查方式 | 判断目的 |
|---|---|---|
| Nginx | 请求本机 `/healthz` | 确认公网入口和静态服务正常 |
| API | 通过 Nginx 请求 `/api/health` | 确认反向代理和 API 链路正常 |
| Worker | 检查容器状态及最近心跳 | 防止进程存在但任务已经卡死 |
| TrendRadar | 检查容器及最近同步状态 | 确认采集没有静默停止 |
| SearXNG/GPT Researcher | 容器内 HTTP 健康检查 | 确认内部 Provider 可用 |
| SQLite | 简单只读查询 | 确认迁移后数据库可读取 |

Worker 心跳建议每 30 秒更新一次，超过 90 秒没有更新则标记异常。心跳可以复用 AIRadar 的状态存储和健康接口，不需要引入独立监控系统。

应用自身的健康检查与外部可选 Provider 降级要分开，避免因为某个搜索源暂时失败而反复重启全部容器。

---

## 12. 前端和 Nginx 部署说明

### 12.1 为什么前端不需要单独发版服务器

React 构建后的结果只是 HTML、JavaScript、CSS 等静态文件，被打入 `airadar/web` 镜像，由同一个 Nginx 容器提供。

这样可以让前端静态文件和当次发布使用同一个 Git SHA，便于确认版本。

### 12.2 API 使用相对路径

前端统一访问 `/api/`，不硬编码服务器 IP 或域名：

```nginx
location /api/ {
    proxy_pass http://airadar-api:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_read_timeout 60s;
}
```

深研是异步任务：创建任务后立即返回任务 ID，前端随后查询进度，因此不依赖 Nginx 长时间等待一个同步请求完成。

### 12.3 静态缓存为什么分两类

```nginx
location /assets/ {
    root /usr/share/nginx/html;
    expires 1y;
    add_header Cache-Control "public, immutable";
}

location = /index.html {
    root /usr/share/nginx/html;
    add_header Cache-Control "no-cache";
}
```

- `assets/` 文件名包含内容 Hash，内容变化会生成新文件名，因此可以长期缓存。
- `index.html` 负责引用新的资源文件，不能长期缓存，否则用户可能一直打开旧版本。

SPA 路由还需要 `try_files $uri $uri/ /index.html;`，保证用户刷新前端路由时仍能打开应用。

### 12.4 `.dockerignore` 的作用

至少排除：

```text
data/
.git/
node_modules/
.venv/
__pycache__/
*.log
.env
.env.*
!.env.example
```

作用是减小构建上下文，并防止生产数据、日志和密钥被打入镜像。真实密钥只能通过部署环境或服务器 `.env` 注入。

---

## 13. Restic 定时备份与恢复

### 13.1 为什么使用 systemd timer

`restic-backup` 是一次性任务，不需要常驻运行。systemd timer 负责在宿主机定时启动它：

```ini
# /etc/systemd/system/airadar-backup.timer
[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true
```

- `OnCalendar`：每天 03:30 触发。
- `Persistent=true`：如果服务器当时关机，启动后补跑一次错过的任务。

它只负责备份，不负责轮询镜像或自动更新应用。

### 13.2 SQLite 为什么不能直接复制文件

SQLite 开启 WAL 后，数据库变化可能同时存在于主数据库和 WAL 文件。直接复制其中一个文件不能代表一致快照。

备份脚本应使用 SQLite Online Backup API 或 `sqlite3 .backup` 生成一致性快照，然后让 Restic 备份：

```text
SQLite 一致性快照
+ data/evidence/
+ data/reports/
+ 必要部署配置
  ↓
Restic 加密
  ↓
S3 兼容对象存储
```

SQLite Online Backup 可以处理正常运行时的数据一致性，不需要像数据库迁移那样停止 API 和 Worker。

### 13.3 恢复演练是验证备份真的可用

V1.0 验收前至少执行一次：

1. 将 Restic 快照恢复到独立临时目录。
2. 找到其中的 SQLite 一致性快照。
3. 执行 `PRAGMA integrity_check;`。
4. 用隔离的测试服务启动恢复后的数据库、证据和报告。
5. 验证核心数据可以查询。
6. 确认完成后才清理临时数据。

不能直接覆盖正在使用的数据库进行“演练”。

---

## 14. 分阶段实施顺序

### P0：准备代码仓库和镜像链路

1. 初始化 Git 并创建 GitHub 仓库，配置 `.gitignore`。
2. 确定 ACR 地域、命名空间和访问凭证。
3. 将必要基础镜像和第三方镜像按固定版本同步到 ACR。
4. 准备 Ubuntu 24.04 服务器、Docker、Compose 和独立部署账号。
5. 编写并实际运行 `preflight.sh`。

**完成标志：** 服务器能够从 ACR 拉取指定版本镜像，关键网络和目录检查通过。

### P1：打通最小 CI/CD

1. 编写 API、Web 和必要的 TrendRadar Dockerfile。
2. 编写 Compose 和 Nginx 配置。
3. 实现前端、后端测试及镜像构建 Workflow。
4. 实现 Deploy Workflow、SSH/SCP 和 `deploy.sh`。
5. 实现健康检查和版本记录。
6. 用一个固定样本执行首次端到端部署。

**完成标志：** 修改代码后自动生成新镜像，能够手动选择该镜像完成部署。

### P2：补齐迁移、备份和回滚

1. 将 Alembic 全新安装和上一版本升级测试加入 CI。
2. 部署前自动执行 SQLite 一致性备份。
3. 配置 Restic systemd timer。
4. 验证上一应用版本回滚。
5. 完成一次真实异地恢复演练。
6. 验证部署失败不会泄露密钥，也不会自动删除数据卷。

**完成标志：** 满足 PRD 的部署、备份恢复、故障可见和应用回滚要求。

---

## 15. 方案 A 验收清单

### 15.1 构建与版本

- [ ] PR 自动执行前端、后端和迁移测试，不推送镜像、不部署。
- [ ] main/Tag 能构建 API、Web 和必要的 TrendRadar 镜像。
- [ ] 镜像推送到 ACR，并使用 Git SHA 标识。
- [ ] 第三方镜像固定版本，未使用浮动 `latest` 部署。
- [ ] 服务器不需要 Node、pnpm、Python、uv 或 Maven 构建环境。

### 15.2 部署与回滚

- [ ] 能手动选择一个已构建版本并经过审批部署。
- [ ] GitHub Actions 能通过 SSH/SCP 更新配置并执行部署脚本。
- [ ] 部署按 Preflight → pull → backup → stop → migrate → up → healthcheck 执行。
- [ ] 部署日志可查看，失败不会无限重试或伪造成功。
- [ ] 上一个兼容版本可以通过镜像 Tag 恢复。
- [ ] 回滚不会自动降级数据库或删除数据卷。

### 15.3 数据与安全

- [ ] `.env`、SSH 私钥和 ACR 凭证不进入 Git、镜像和日志。
- [ ] CI 部署配置不会覆盖服务器 `env/` 和 `data/`。
- [ ] SQLite 使用一致性快照备份，Restic 每日上传到异地对象存储。
- [ ] 已完成一次真实恢复演练。
- [ ] 内部 Provider 不对公网暴露，HTTP 方案仍遵循 PRD 原决策。

---

## 16. 实施前还需填写的参数

以下只影响具体配置，不影响方案 A 架构：

1. GitHub 组织和仓库地址。
2. ACR 地域、Registry 地址和 Namespace。
3. 云服务器地址、SSH 端口和部署用户。
4. GitHub Environment 名称及部署审批人。
5. 首个发布 Tag，例如 `v0.1.0`。
6. 是否已有可用域名；没有域名时仍按 PRD 使用 HTTP 小范围内测。

这些参数确认后，即可按本文目录生成真实 Workflow、Dockerfile、Compose 和部署脚本。
