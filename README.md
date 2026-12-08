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

### 初始化管理员

```bash
docker compose -f deploy/compose.yml run --rm --no-deps airadar-api \
  python -m airadar.cli init-admin --username admin
```

## 部署与运维文档

- 需求基线：`docs/AIRadar_PRD.md`
- CI/CD 方案：`docs/AIRadar_CI_CD_方案.md`

## 许可证

本项目代码部分采用 MIT 许可证。上游组件各自遵循其许可证：
TrendRadar 为 GPL-3.0，SearXNG 与 RSSHub 为 AGPL-3.0，GPT Researcher 为 Apache-2.0。
对外分发或商业化前请完成依赖许可证审查。
