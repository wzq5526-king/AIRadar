# 前端多阶段构建：Node 构建 → Nginx 运行。
ARG ACR_IMAGE_PREFIX

FROM ${ACR_IMAGE_PREFIX}/library/node:22-alpine AS builder

ENV PNPM_HOME=/pnpm
ENV PATH=$PNPM_HOME:$PATH
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0

WORKDIR /build

RUN corepack enable && corepack prepare pnpm@9.15.0 --activate

COPY frontend/package.json frontend/pnpm-lock.yaml* /build/
RUN pnpm install --frozen-lockfile || pnpm install --no-frozen-lockfile

COPY frontend/ /build/
RUN pnpm run build

FROM ${ACR_IMAGE_PREFIX}/library/nginx:1.27-alpine AS runtime

RUN apk add --no-cache curl \
    && rm -rf /etc/nginx/conf.d/default.conf

COPY deploy/nginx/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /build/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]
