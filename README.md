# AIRadar

AI 资讯学习与深度研究平台。开源自托管，将多平台 AI 资讯转化为可学习、可实践、可继续研究的对象。

## 核心链路

```text
多源采集 → 标准化/去重/评分 → 资讯列表与详情
→ 点击学习 → 实体识别 → 资源搜索/验证/关联 → 学习卡
→ 点击深研 → 异步研究 → 证据与引用 → 研究报告
```

## 技术栈

| 层次 | 技术 | 说明 |
|---|---|---|
| 采集 | [TrendRadar](https://github.com/sansan0/TrendRadar) v6.12.0 | 多平台热榜、RSS、定时搜索 |
| 搜索 | [SearXNG](https://github.com/searxng/searxng) | 自托管元搜索，内部服务 |
| 深研 | [GPT Researcher](https://github.com/assafelovic/gpt-researcher) v3.8.0 | 问题拆解、检索、带引用报告 |
| 后端 | Python 3.12 · FastAPI · Pydantic · SQLAlchemy · Alembic | 类型明确的 API 与迁移 |
| 前端 | React 19 · TypeScript · Vite | 资讯、学习卡、深研界面 |
| 存储 | SQLite (WAL) + 文件目录 | 低并发共享数据与证据 |
| 编排 | Docker Compose v2 | 单机多容器 |
| 入口 | Nginx | HTTP 统一入口，`/wzq` 前缀 |
| 备份 | Restic | 加密上传 S3 兼容对象存储 |

## 目录结构

```text
AIRadar/
├─ backend/           # FastAPI 后端、Provider、领域模型与测试
├─ frontend/          # React 前端
├─ deploy/            # Compose、Dockerfile、Nginx、脚本、环境模板
├─ docs/              # PRD 与 CI/CD 方案
└─ .github/workflows/ # CI 与手动部署工作流
```

## 快速开始

### 本地开发

```bash
# 后端
cd backend
uv venv && uv pip install --system -e ".[dev]"
uv run alembic upgrade head
uv run uvicorn airadar.api.main:app --reload

# 前端
cd frontend
pnpm install
pnpm dev
```

### 云服务器部署

```bash
cp deploy/env/.env.example deploy/env/.env
# 填写真实配置后
cd deploy && docker compose up -d
```

访问 `http://<服务器地址>/wzq/`。

### 一键自动化部署（GitHub Actions）

`deploy` 工作流支持手动触发，填写目标提交 SHA 即可完成发布：

1. CI 用 `git archive` 打包目标提交，通过 scp 上传到服务器（服务器无法直连 github.com）。
2. 服务器用目标提交的源码本地构建 `api` / `web` / `trendradar` 三个镜像，标签与提交一致。
3. 依次执行：备份 → 停止 API 与 Worker → 数据库迁移 → 更新容器 → 健康检查 → 记录版本。

```bash
# 手动触发（GitHub Actions 页面填写 image_tag 为 40 位 SHA）
gh workflow run deploy -f image_tag=<sha> -f action=deploy -f environment=staging
```

要点：

- 部署账号不是 root，只被允许 `sudo /usr/bin/docker`；所有 Docker 调用统一经过 `deploy/scripts/lib-common.sh`。
- 镜像标签写入 `/opt/airadar/deploy/.env`，并在迁移前校验 compose 解析结果，避免误发布旧镜像。
- 回滚用同一工作流把 `action` 改为 `rollback`，会先构建目标版本镜像再启动，不回退数据库。
- 备份默认只落本地 `/opt/airadar/data/backups`，配置 `RESTIC_REPOSITORY` 后才上传异地存储。

### 初始化管理员

```bash
docker compose -f deploy/compose.yml run --rm --no-deps airadar-api \
  python -m airadar.cli init-admin --username admin
```

## 当前迭代能力

- 资讯按 `primary_type` 与 `event_type` 分类，支持频道、全量筛选、URL 恢复和可解释推荐。
- 实体、别名、追踪规则、信源、个人订阅与候选审核均由数据库驱动；Coze/Dify 仅是初始种子。
- 学习卡用于 10–20 分钟快速入门，深研用于带证据地回答具体问题；报告、证据和引用一致性决定任务状态。
- 管理员可维护模型配置并显式测试连接。运行中任务保留原配置版本，新任务使用最新默认配置。
- 登录密码和模型 API Key 使用一次性 libsodium SealedBox 信封，密码仍以 Argon2id 哈希保存。

> **安全边界：** SealedBox 不等同 HTTPS。纯 HTTP 仅限受控内网、VPN 或临时内测，并配合 Nginx IP 白名单、短会话与限流；公网正式开放仍需 CA 或自签名证书 HTTPS。模型 API Key 永不回显、不会写入前端持久存储。

### SealedBox 密钥轮换

```bash
# 新挑战立即使用新 kid；旧挑战只在短过渡期内可解密
python -m airadar.cli rotate-transport-key
# 清理已没有未过期、未使用挑战的旧私钥
python -m airadar.cli prune-transport-keys
```

GPT Researcher 必须在任务响应中返回匹配的 `model_config_applied.config_id/config_version`。未确认时 AIRadar 会尽力取消上游任务并明确报配置不可用，不会静默回退到旧环境变量；真实服务适配与连通性需要单独验收。

## 部署与运维文档

- 需求基线：`docs/AIRadar_PRD.md`
- CI/CD 方案：`docs/AIRadar_CI_CD_方案.md`

## 许可证

本项目代码部分采用 MIT 许可证。上游组件各自遵循其许可证：
TrendRadar 为 GPL-3.0，SearXNG 与 RSSHub 为 AGPL-3.0，GPT Researcher 为 Apache-2.0。
对外分发或商业化前请完成依赖许可证审查。
