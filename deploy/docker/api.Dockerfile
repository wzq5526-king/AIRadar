# API 与 Worker 共用镜像。
# ACR_IMAGE_PREFIX 指向镜像仓库前缀，例如 registry.cn-hangzhou.aliyuncs.com/<namespace>
# 留空时回退到 Docker Hub 官方地址。
ARG ACR_IMAGE_PREFIX=""
FROM ${ACR_IMAGE_PREFIX}python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple \
    UV_DEFAULT_INDEX=https://mirrors.cloud.tencent.com/pypi/simple \
    UV_HTTP_TIMEOUT=120 \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates python3-pip \
    && rm -rf /var/lib/apt/lists/*

# uv 通过 pip 从国内 PyPI 镜像安装，避免依赖 GHCR（国内网络不稳定）
RUN pip install --no-cache-dir --break-system-packages \
    --index-url https://mirrors.cloud.tencent.com/pypi/simple "uv==0.5.11"

# 先复制依赖清单，利用 Docker 层缓存
COPY backend/pyproject.toml /app/pyproject.toml
RUN uv venv /opt/venv \
    && uv pip install \
        "fastapi>=0.115.0" \
        "uvicorn[standard]>=0.34.0" \
        "pydantic>=2.10.0" \
        "pydantic-settings>=2.7.0" \
        "sqlalchemy>=2.0.36" \
        "alembic>=1.14.0" \
        "httpx>=0.28.0" \
        "argon2-cffi>=23.1.0" \
        "python-multipart>=0.0.20" \
        "structlog>=24.4.0" \
        "trafilatura>=2.0.0" \
        "tenacity>=9.0.0" \
        "PyNaCl>=1.5.0"

COPY backend/ /app/

RUN useradd -m -u 10001 airadar \
    && mkdir -p /data/sqlite /data/evidence /data/cache /data/reports /data/security \
    && chown -R airadar:airadar /app /data \
    && chmod 700 /data/security
USER airadar

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/healthz || exit 1

CMD ["uvicorn", "airadar.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
