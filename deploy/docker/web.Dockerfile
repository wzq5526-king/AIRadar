# 前端多阶段构建：Node 构建 → Nginx 运行。
# ACR_IMAGE_PREFIX 指向镜像仓库前缀，留空时回退到 Docker Hub 官方地址。
ARG ACR_IMAGE_PREFIX=""

FROM ${ACR_IMAGE_PREFIX}node:22-alpine AS builder

ENV PNPM_HOME=/pnpm
ENV PATH=$PNPM_HOME:$PATH
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0

WORKDIR /build

RUN corepack enable && corepack prepare pnpm@9.15.0 --activate

COPY frontend/package.json frontend/pnpm-lock.yaml /build/
RUN pnpm install --frozen-lockfile

COPY frontend/ /build/
RUN pnpm run build

FROM ${ACR_IMAGE_PREFIX}nginx:1.27-alpine AS runtime

RUN apk add --no-cache curl \
    && rm -rf /etc/nginx/conf.d/default.conf

COPY deploy/nginx/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /build/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]
