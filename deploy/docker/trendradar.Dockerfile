# TrendRadar 采集镜像。
# 基于官方 Dockerfile（vendor/trendradar/docker/Dockerfile）改造：
#   1. uv 改用国内 PyPI 源安装，避开 GHCR 拉取缓慢
#   2. 增加 TRENDRADAR_OUTPUT_DIR 环境变量，输出目录挂载到宿主机供 AIRadar 只读投影
#   3. 固定基础镜像版本，避免跟随上游 latest 漂移
#
# 构建上下文为 TrendRadar 源码目录：
#   docker build -f /opt/airadar/deploy/docker/trendradar.Dockerfile \
#     -t airadar/trendradar:local /opt/airadar/vendor/trendradar

FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple \
    UV_DEFAULT_INDEX=https://mirrors.cloud.tencent.com/pypi/simple \
    TRENDRADAR_OUTPUT_DIR=/app/output \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates python3-pip \
    && rm -rf /var/lib/apt/lists/*

# uv 通过国内 PyPI 源安装，避免 ghcr.io 在国内网络下极慢
RUN pip install --no-cache-dir --break-system-packages \
    --index-url https://mirrors.cloud.tencent.com/pypi/simple "uv==0.5.11"

# 先复制依赖清单，利用 Docker 层缓存
COPY pyproject.toml uv.lock ./
# 不使用 --locked：上游 uv.lock 由更高版本的 uv 生成，
# 与本镜像固定的 uv 0.5.11 校验不一致会直接失败。
RUN uv sync --no-install-project --no-dev

COPY docker/manage.py .
COPY trendradar/ ./trendradar/
RUN uv sync --no-dev

COPY config/ ./config/
# 上游 .dockerignore 排除了 index.html（仅用于生成静态报告），
# 运行时不需要，报告输出走 config 里的 html 模板配置。

# 输出目录由宿主机挂载，AIRadar 只读投影
RUN mkdir -p /app/output/news \
    && useradd -m -u 10002 trendradar \
    && chown -R trendradar:trendradar /app
USER trendradar

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/ || test -d /app/output/news || exit 1

CMD ["python", "-m", "trendradar"]
