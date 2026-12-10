# GPT Researcher v3.8.0 精简镜像（AIRadar 自建）
#
# 与上游官方 Dockerfile 的差异（均为 AIRadar 场景的必要裁剪）：
# 1) 不安装 Chromium/Firefox/geckodriver：
#    - 服务器无法直连 github.com，geckodriver 装不上；
#    - 抓取统一走 SCRAPER=bs（BeautifulSoup），无需浏览器；
#    - 检索统一走 RETRIEVER=searx，复用 AIRadar 已有 SearXNG。
# 2) 使用 python:3.12-slim-bookworm（上游用 3.14，LangChain v1 最低 3.10 即可）。
# 3) 保留 report 生成的 Markdown 正文依赖，PDF/DOCX 失败由上游 try/except 兜底。
FROM python:3.12-slim-bookworm

ENV PIP_ROOT_USER_ACTION=ignore \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    WORKERS=1

WORKDIR /usr/src/app

COPY ./requirements.txt ./requirements.txt
COPY ./multi_agents/requirements.txt ./multi_agents/requirements.txt

RUN pip install --upgrade pip \
    && pip install -r requirements.txt --prefer-binary \
    && pip install -r multi_agents/requirements.txt --prefer-binary

# 非 root 运行；outputs 需可写（报告落盘）
RUN useradd -ms /bin/bash gpt-researcher \
    && chown -R gpt-researcher:gpt-researcher /usr/src/app \
    && mkdir -p /usr/src/app/outputs \
    && chown -R gpt-researcher:gpt-researcher /usr/src/app/outputs \
    && chmod 777 /usr/src/app/outputs

USER gpt-researcher
WORKDIR /usr/src/app

COPY --chown=gpt-researcher:gpt-researcher ./ ./

EXPOSE 8000
CMD uvicorn main:app --host ${HOST} --port ${PORT} --workers ${WORKERS}
