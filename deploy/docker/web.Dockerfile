# 前端多阶段构建：Node 构建 → Nginx 运行。
# ACR_IMAGE_PREFIX 指向镜像仓库前缀，留空时回退到 Docker Hub 官方地址。
ARG ACR_IMAGE_PREFIX=""

FROM ${ACR_IMAGE_PREFIX}node:22-alpine AS builder

ENV PNPM_HOME=/pnpm
ENV PATH=$PNPM_HOME:$PATH
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
# 国内 npm 镜像源，服务器直连 registry.npmjs.org 不稳定
ENV NPM_CONFIG_REGISTRY=https://mirrors.cloud.tencent.com/npm/
ENV npm_config_registry=https://mirrors.cloud.tencent.com/npm/

WORKDIR /build

RUN corepack enable && corepack prepare pnpm@9.15.0 --activate

COPY frontend/package.json frontend/pnpm-lock.yaml /build/
# pnpm-lock.yaml 中记录的下载地址来自 npmjs.org，切换国内源后必须同步替换，
# 否则 --frozen-lockfile 会因 lockfile 与 registry 不一致而失败。
RUN sed -i 's#https://registry.npmjs.org/#https://mirrors.cloud.tencent.com/npm/#g' pnpm-lock.yaml \
    && pnpm install --frozen-lockfile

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
