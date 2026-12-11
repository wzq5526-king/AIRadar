"""国内搜索 API 适配器。

目前支持智谱（bigmodel）网络搜索：
- 端点：POST https://open.bigmodel.cn/api/paas/v4/web_search
- 价格：search_std 0.01 元/次、search_pro 0.03 元/次、
  search_pro_sogou / search_pro_quark 0.05 元/次（按次计费，不计 token）
- 优点：国内直连、延迟低、中文质量好、可切换搜狗/夸克生态

未配置 API Key 时自动跳过，不影响其它检索通道。
"""

from __future__ import annotations

import httpx

from airadar.core.config import get_settings
from airadar.core.logging import get_logger
from airadar.providers.contracts import SearchRequest, SearchResult

logger = get_logger("provider")

# 智谱支持的搜索引擎编码 → 展示名。
# 搜狗/夸克覆盖腾讯系内容（新闻、企鹅号、知乎），补充自研索引的盲区。
_ENGINE_NAMES = {
    "search_std": "智谱自研",
    "search_pro": "智谱专业",
    "search_pro_sogou": "搜狗",
    "search_pro_quark": "夸克",
}


class ZhipuSearchProvider:
    """智谱网络搜索。"""

    def __init__(self, api_key: str | None = None, engine: str | None = None) -> None:
        settings = get_settings()
        self._api_key = api_key if api_key is not None else settings.zhipu_api_key
        self._base_url = settings.zhipu_search_url
        self._engine = engine or settings.zhipu_search_engine
        self._client: httpx.AsyncClient | None = None

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search(self, request: SearchRequest) -> list[SearchResult]:
        if not self._api_key:
            return []

        client = await self._get_client()
        payload = {
            "search_query": request.query,
            "search_engine": self._engine,
            # 显式关闭 query 改写：我们要的就是用户原词的结果，
            # 让模型改写会偏离用户意图。
            "search_intent": False,
            "count": max(1, min(request.limit, 50)),
        }
        try:
            response = await client.post(
                self._base_url,
                json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"},
            )
        except httpx.HTTPError as exc:
            logger.warning("search.zhipu_failed", error=str(exc))
            return []

        if response.status_code != 200:
            # 不把上游响应体原样带出去，避免泄露凭据或内部信息。
            logger.warning(
                "search.zhipu_bad_status",
                status=response.status_code,
                engine=self._engine,
            )
            return []

        try:
            body = response.json()
        except ValueError:
            logger.warning("search.zhipu_invalid_json", engine=self._engine)
            return []

        if isinstance(body, dict) and body.get("error"):
            logger.warning(
                "search.zhipu_error",
                code=str((body["error"] or {}).get("code", ""))[:20],
                engine=self._engine,
            )
            return []

        rows = body.get("search_result") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            return []

        engine_name = _ENGINE_NAMES.get(self._engine, self._engine)
        results: list[SearchResult] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = str(row.get("link") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(row.get("title") or url).strip(),
                    url=url,
                    snippet=str(row.get("content") or "").strip() or None,
                    source=str(row.get("media") or engine_name).strip() or engine_name,
                    engine=engine_name,
                    published_at=str(row.get("publish_date") or "").strip() or None,
                    provider="zhipu",
                )
            )
        return results


class BaiduSearchProvider:
    """百度搜索 API。

    端点：POST https://qianfan.baidubce.com/v2/ai_search/web_search
    价格：标准版 0.036 元/次，每月 1500 次免费额度（按天发放约 50 次）
    优点：国内内容覆盖广、免费额度按天刷新

    未配置 API Key 时自动跳过。
    """

    def __init__(self, api_key: str | None = None) -> None:
        settings = get_settings()
        self._api_key = api_key if api_key is not None else settings.baidu_search_api_key
        self._base_url = settings.baidu_search_url
        self._client: httpx.AsyncClient | None = None

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search(self, request: SearchRequest) -> list[SearchResult]:
        if not self._api_key:
            return []

        client = await self._get_client()
        payload = {
            "query": request.query,
            "count": max(1, min(request.limit, 20)),
        }
        try:
            response = await client.post(
                self._base_url,
                json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"},
            )
        except httpx.HTTPError as exc:
            logger.warning("search.baidu_failed", error=str(exc))
            return []

        if response.status_code != 200:
            logger.warning("search.baidu_bad_status", status=response.status_code)
            return []

        try:
            body = response.json()
        except ValueError:
            logger.warning("search.baidu_invalid_json")
            return []

        if isinstance(body, dict) and body.get("error_code"):
            logger.warning(
                "search.baidu_error",
                code=str(body.get("error_code"))[:20],
            )
            return []

        rows = body.get("web_results") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            return []

        results: list[SearchResult] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = str(row.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(row.get("title") or url).strip(),
                    url=url,
                    snippet=str(row.get("content") or "").strip() or None,
                    source=str(row.get("site_name") or "百度").strip() or "百度",
                    engine="百度",
                    published_at=str(row.get("date") or "").strip() or None,
                    provider="baidu",
                )
            )
        return results
