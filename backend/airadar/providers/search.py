"""SearXNG 搜索适配器与安全抓取。

SSRF 防护：
- 仅允许 http/https。
- DNS 解析后与每次重定向后重新校验目标地址。
- 默认阻断 loopback、私网、链路本地和云元数据地址。
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
from datetime import UTC, datetime
from urllib.parse import urlparse, urlunparse

import httpx

from airadar.core.config import get_settings
from airadar.core.logging import get_logger
from airadar.providers import quota_store
from airadar.providers.contracts import (
    FetchedDocument,
    FetchRequest,
    SearchProvider,
    SearchRequest,
    SearchResult,
    search_with_priority,
)
from airadar.providers.ranking import build_query, rerank
from airadar.providers.search_cn import BaiduSearchProvider, ZhipuSearchProvider

logger = get_logger("provider")

# 补充通道（按次计费的国内搜索 API）在合并结果中预留的条数。
# 语义：当主路结果足够时，补充通道最多占这么多条——太少则补充内容
# 露不出来，太多则浪费付费额度。
# 主路结果不足时（例如 Bing 网页版硬上限只有 10 条，而用户要 30 条），
# 缺口会全部让给补充通道补齐，此时不受这个上限约束。
_EXTRA_SLOTS = 3

# 兜底直连 Bing 用常规浏览器 UA；实测缺 UA 时会被重定向到空正文页。
_BING_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
    "instance-data",
}


class BlockedTargetError(Exception):
    """目标地址命中 SSRF 阻断规则。"""


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved:
        return True
    if ip.is_multicast or ip.is_unspecified:
        return True
    # 100.64.0.0/10 运营商级 NAT
    return ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")


def assert_safe_url(url: str, allowed_hosts: list[str] | None = None) -> None:
    """校验 URL 可安全抓取。失败抛 BlockedTargetError。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise BlockedTargetError(f"不支持的协议: {parsed.scheme}")

    host = parsed.hostname
    if not host:
        raise BlockedTargetError("缺少主机名")

    if allowed_hosts:
        if not any(host == h or host.endswith(f".{h}") for h in allowed_hosts):
            raise BlockedTargetError(f"主机不在白名单: {host}")
        return

    lowered = host.lower()
    if lowered in _BLOCKED_HOSTNAMES:
        raise BlockedTargetError(f"禁止访问的主机: {host}")

    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise BlockedTargetError(f"域名解析失败: {host}") from exc

    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _is_blocked_ip(ip):
            raise BlockedTargetError(f"目标解析到受限地址: {ip}")


def canonicalize_url(url: str) -> str:
    """移除跟踪参数，统一斜杠与重定向。"""
    parsed = urlparse(url)
    tracking = {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "gclid",
        "fbclid",
        "ref",
        "referrer",
        "spm",
        # 搜索引擎结果里常见的非标准跟踪参数。
        # 不去掉会导致同一页面被不同通道当成两条结果。
        "utm",
        "source",
        "from",
        "from_source",
        "src",
        "sourceid",
        "wfr",
        "for",
        "sp",
        "seid",
        "rsv_pq",
        "rsv_t",
        "rsv_spt",
        "rsv_idx",
        "rsv_dl",
        "rsv_cpt",
        "rsv_er",
        "_t",
        "yclid",
        "msclkid",
    }
    query_parts = []
    for part in parsed.query.split("&"):
        if not part:
            continue
        key = part.split("=", 1)[0].lower()
        if key.startswith("utm_") or key in tracking:
            continue
        query_parts.append(part)
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    # 知乎专栏的两种域名指向同一篇文章
    # （www.zhihu.com/p/123 与 zhuanlan.zhihu.com/p/123），
    # 不归一化会在结果里出现两条一模一样的条目。
    if netloc in {"zhihu.com", "zhuanlan.zhihu.com"}:
        netloc = "zhihu.com"
    return urlunparse((parsed.scheme.lower(), netloc, path, "", "&".join(query_parts), ""))


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SearXNGSearchProvider:
    """统一通用搜索。需在 SearXNG 显式启用 JSON 输出。"""

    def __init__(self, base_url: str | None = None, engines: str | None = None) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.searxng_base_url).rstrip("/")
        # 显式指定引擎，避免走通到当前网络下已失效的引擎而拖慢整体检索。
        self._engines = engines if engines is not None else settings.search_engines
        self._client: httpx.AsyncClient | None = None

    @property
    def max_results(self) -> int:
        """SearXNG 单次可返回较多结果，设为 30。"""
        return 30

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search(
        self,
        request: SearchRequest,
        priority: int = 0,
    ) -> list[SearchResult]:
        client = await self._get_client()
        params: dict[str, str] = {
            "q": request.query,
            "format": "json",
            "language": request.language,
        }
        if self._engines:
            params["engines"] = self._engines
        try:
            response = await client.get(f"{self._base_url}/search", params=params)
        except httpx.HTTPError as exc:
            logger.warning("search.failed", provider="searxng", error=str(exc))
            return []
        if response.status_code != 200:
            logger.warning("search.bad_status", provider="searxng", status=response.status_code)
            return []

        try:
            payload = response.json()
        except ValueError:
            logger.warning("search.invalid_json", provider="searxng")
            return []

        results: list[SearchResult] = []
        for row in payload.get("results", [])[: request.limit]:
            url = row.get("url")
            if not url:
                continue
            results.append(
                SearchResult(
                    title=row.get("title") or url,
                    url=url,
                    snippet=row.get("content"),
                    source=row.get("engine"),
                    engine=row.get("engines", [None])[0] if row.get("engines") else None,
                    published_at=row.get("publishedDate"),
                    provider="searxng",
                )
            )
        return results


class HttpFetchProvider:
    """静态网页抓取 + 正文提取。默认顺序：HTTP → Trafilatura。"""

    def __init__(self) -> None:
        settings = get_settings()
        self._timeout = settings.fetch_timeout_seconds
        self._max_bytes = settings.fetch_max_bytes
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout, connect=10.0),
                follow_redirects=False,
                headers={"User-Agent": "AIRadar/0.1 (+https://github.com/wzq5526-king)"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch(self, request: FetchRequest) -> FetchedDocument:
        now = datetime.now(UTC).isoformat()
        url = request.url
        try:
            assert_safe_url(url, request.allowed_domains)
        except BlockedTargetError as exc:
            return FetchedDocument(
                url=url,
                canonical_url=url,
                fetched_at=now,
                status_code=403,
                error=f"目标地址被安全策略阻断: {exc}",
            )

        client = await self._get_client()
        try:
            response = await client.get(url)
        except httpx.TimeoutException:
            return FetchedDocument(
                url=url, canonical_url=url, fetched_at=now, status_code=504, error="抓取超时"
            )
        except httpx.HTTPError as exc:
            return FetchedDocument(
                url=url,
                canonical_url=url,
                fetched_at=now,
                status_code=502,
                error=f"抓取失败: {exc}",
            )

        if response.is_redirect:
            location = response.headers.get("location")
            if location:
                next_url = str(httpx.URL(url).join(location))
                try:
                    assert_safe_url(next_url, request.allowed_domains)
                except BlockedTargetError as exc:
                    return FetchedDocument(
                        url=url,
                        canonical_url=url,
                        fetched_at=now,
                        status_code=403,
                        error=f"重定向目标被安全策略阻断: {exc}",
                    )
                return await self.fetch(
                    FetchRequest(
                        url=next_url,
                        timeout_seconds=request.timeout_seconds,
                        max_bytes=request.max_bytes,
                        allowed_domains=request.allowed_domains,
                    )
                )

        if response.status_code != 200:
            return FetchedDocument(
                url=url,
                canonical_url=canonicalize_url(url),
                fetched_at=now,
                status_code=response.status_code,
                error=f"HTTP {response.status_code}",
            )

        raw = response.content[: self._max_bytes]
        content_type = response.headers.get("content-type", "")
        text = ""
        title = None
        if "html" in content_type or raw.lstrip()[:1] == b"<":
            try:
                import trafilatura

                extracted = trafilatura.extract(raw, output_format="txt", include_comments=False)
                if extracted:
                    text = extracted
                metadata = trafilatura.extract_metadata(raw)
                if metadata is not None:
                    title = metadata.title
            except Exception as exc:  # noqa: BLE001
                logger.warning("fetch.extract_failed", error=str(exc))
                text = raw.decode("utf-8", errors="ignore")
        else:
            text = raw.decode("utf-8", errors="ignore")

        return FetchedDocument(
            url=url,
            canonical_url=canonicalize_url(url),
            title=title,
            content=text,
            content_hash=content_hash(text),
            content_type=content_type,
            status_code=200,
            fetched_at=now,
        )


class BingDirectSearchProvider:
    """Bing 网页直连检索。

    实测（服务器网络，2026-12）：8/8 成功、平均 0.40s、每次 10 条、无验证码，
    是当前最稳的检索通道，作主路使用。

    为什么不走 SearXNG 的 bing 引擎：SearXNG 的 curl_cffi 请求会拿到 302
    重定向且正文为空，解析结果恒为 0；而普通 HTTP 客户端直连 Bing 稳定
    返回 200 与完整结果页。因此这里维护一条不依赖 SearXNG 的直连通道。
    """

    _RESULT_BLOCK = re.compile(r'<li class="b_algo".*?</li>', re.DOTALL)
    _LINK_IN_BLOCK = re.compile(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
    _SNIPPET_IN_BLOCK = re.compile(r"<p[^>]*>(.*?)</p>", re.DOTALL)
    _TAG_RE = re.compile(r"<[^>]+>")

    def __init__(self, base_url: str | None = None) -> None:
        settings = get_settings()
        self._search_url = base_url or settings.bing_search_url
        self._client: httpx.AsyncClient | None = None

    @property
    def max_results(self) -> int:
        """Bing 网页版单页固定返回 10 条。

        实测：count=20 / count=50 / first 分页参数都无效，
        返回结果完全相同，因此硬上限就是 10。
        """
        return 10

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(20.0, connect=8.0),
                follow_redirects=True,
                headers={"User-Agent": _BING_USER_AGENT},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search(
        self,
        request: SearchRequest,
        priority: int = 0,
    ) -> list[SearchResult]:
        client = await self._get_client()
        params = {"q": request.query, "count": "20"}
        try:
            response = await client.get(self._search_url, params=params)
        except httpx.HTTPError as exc:
            logger.warning("search.fallback_failed", provider="bing", error=str(exc))
            return []
        if response.status_code != 200:
            logger.warning(
                "search.fallback_bad_status", provider="bing", status=response.status_code
            )
            return []

        html = response.text
        results: list[SearchResult] = []
        for block in self._RESULT_BLOCK.findall(html):
            match = self._LINK_IN_BLOCK.search(block)
            if match is None:
                continue
            url = match.group(1)
            title = self._TAG_RE.sub("", match.group(2)).strip()
            snippet_match = self._SNIPPET_IN_BLOCK.search(block)
            snippet = self._TAG_RE.sub("", snippet_match.group(1)).strip() if snippet_match else ""
            results.append(
                SearchResult(
                    title=title or url,
                    url=url,
                    snippet=snippet or None,
                    source="bing",
                    engine="bing",
                    provider="bing",
                )
            )
            if len(results) >= request.limit:
                break
        return results


def _merge_results(
    primary: list[SearchResult],
    extras: list[SearchResult],
    limit: int,
    extra_slots: int,
) -> list[SearchResult]:
    """合并多通道结果，按规范化 URL 去重。

    同一页面可能被多个通道收录（标题写法可能不同），
    这里以规范化 URL 为准保留首条，优先用主路的结果。

    extra_slots 是预留给补充通道（如百度、智谱）的结果条数。
    补充通道可能按次计费，不能让主路把名额占满导致补充结果全被截掉——
    那等于白花额度。因此补充结果先占住自己的槽位，
    主路结果按相关度补足剩余位置，整体排序质量不受影响。
    """
    primary_rows = [row for row in primary if row.url]
    extra_rows = [row for row in extras if row.url]

    seen: set[str] = set()

    def _take(rows: list[SearchResult], quota: int) -> list[SearchResult]:
        picked: list[SearchResult] = []
        for row in rows:
            if len(picked) >= quota:
                break
            key = canonicalize_url(row.url)
            if key in seen:
                continue
            seen.add(key)
            picked.append(row)
        return picked

    # 主路先按相关度取满自己的位置，重复项以主路版本为准。
    # 补充通道用剩余名额，不够就把主路的让出相应条数，
    # 保证按次计费的补充结果不会被完全挤掉（否则等于白花额度）。
    extra_quota = min(extra_slots, len(extra_rows), limit)
    primary_quota = limit - extra_quota
    primary_picked = _take(primary_rows, primary_quota)
    extra_picked = _take(extra_rows, extra_quota)

    # 主路结果不足时，把名额让给补充通道。
    # 这一步很关键：主路有物理上限（如 Bing 网页版只有 10 条），
    # 用户要更多时只能靠补充通道补齐，否则 limit 再大也没用。
    if len(primary_picked) < primary_quota:
        shortfall = primary_quota - len(primary_picked)
        extra_picked += _take(extra_rows[len(extra_picked) :], shortfall)

    # 仍不足时，用主路剩余结果补满（主路实际返回数可能少于请求数）
    total = len(primary_picked) + len(extra_picked)
    if total < limit:
        primary_picked += _take(primary_rows[len(primary_picked) :], limit - total)

    return primary_picked + extra_picked


class ResilientSearchProvider:
    """多通道检索聚合。
    选型依据（服务器网络实测，2026-12）：
    - Bing 网页直连：8/8 成功、平均 0.40s、每次 10 条、无验证码，作主路。
    - SearXNG：引擎层经 curl_cffi 请求 Bing 会拿到 302 且正文为空；
      360 搜索在高频访问下会跳验证码，mwmbl 成功率仅 50%。
      保留作备路，在主路异常时接管。
    - 国内搜索 API（智谱 / 百度）：按次计费，覆盖面与主路互补。
      未配置 Key 时自动跳过，不影响其它通道。

    策略：主路与国内通道并行取结果，按规范化 URL 合并去重；
    主路为空时才启用备路。
    """

    def __init__(self) -> None:
        settings = get_settings()
        self._primary = BingDirectSearchProvider()
        self._secondary = SearXNGSearchProvider()
        self._extras: list[SearchProvider] = []
        # 未配置 Key 的通道直接跳过，避免无谓的失败请求。
        zhipu = ZhipuSearchProvider()
        if zhipu.enabled:
            self._extras.append(zhipu)
        self._baidu = BaiduSearchProvider()
        if self._baidu.enabled:
            self._extras.append(self._baidu)
        self._engines = [e for e in settings.search_engines.split(",") if e.strip()]

    @property
    def baidu_remaining(self) -> int:
        """百度通道当日剩余免费额度；未启用时返回 0。"""
        return self._baidu.remaining

    @property
    def baidu_unavailable_reason(self) -> str | None:
        """百度通道不可用的原因（欠费 / 当日额度尽 / QPS 限流）。"""
        return self._baidu.unavailable_reason

    async def aclose(self) -> None:
        await self._primary.aclose()
        await self._secondary.aclose()
        for extra in self._extras:
            await extra.aclose()

    async def search(
        self,
        request: SearchRequest,
        priority: int = quota_store.PRIORITY_INTERACTIVE,
    ) -> list[SearchResult]:
        """聚合检索。

        priority 透传给按次计费的补充通道（百度），决定从哪个
        预算池扣额度：用户交互与后台跟踪分开计量。
        """
        limit = request.limit
        # 主路能给的条数有物理上限（Bing 网页版固定 10 条）。
        # 用户要的更多时，剩下的交给补充通道补齐。
        primary_cap = min(limit, getattr(self._primary, "max_results", 10))

        # 查询构造：给中文技术 query 补上下文词，缩小上游语义空间。
        # 实测 Bing 对「RAG 评估指标」这类 query 直接返回百度百科和营销软文。
        effective_query = build_query(request.query)

        primary_results: list[SearchResult] = []
        try:
            primary_results = await self._primary.search(
                request.model_copy(
                    update={"limit": primary_cap, "query": effective_query}
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("search.primary_failed", provider="bing", error=str(exc))

        extra_results = await self._search_extras(
            request.model_copy(update={"query": effective_query}),
            limit - len(primary_results),
            priority=priority,
        )

        if primary_results or extra_results:
            # 补充通道按次计费，给它们预留固定槽位，
            # 避免主路把名额占满导致补充结果被截掉（白花额度）。
            extra_slots = min(len(extra_results), _EXTRA_SLOTS)
            merged = _merge_results(
                primary_results, extra_results, limit, extra_slots
            )
            # 重排 + 去噪：剔除明显跑题与硬广，再限制单域名占比。
            # 过滤会砍掉一部分结果，所以候选要多取一些才能填满 limit。
            filtered = rerank(effective_query, merged)
            if len(filtered) < limit:
                # 过滤后不够数，用未过滤的候选按同样规则补齐
                filler = rerank(effective_query, merged, drop_noise=False)
                seen = {r.url for r in filtered}
                for item in filler:
                    if len(filtered) >= limit:
                        break
                    if item.url not in seen:
                        seen.add(item.url)
                        filtered.append(item)
            return filtered[:limit]

        logger.warning("search.primary_empty", provider="bing", query=request.query[:80])
        secondary_results = await self._secondary.search(request)
        if secondary_results:
            logger.info(
                "search.secondary_used",
                provider="searxng",
                count=len(secondary_results),
                query=request.query[:80],
            )
        return secondary_results

    async def _search_extras(
        self,
        request: SearchRequest,
        needed: int,
        priority: int = quota_store.PRIORITY_INTERACTIVE,
    ) -> list[SearchResult]:
        """并行查询国内搜索通道。单个通道失败不影响其它通道。

        - needed：主路没填满、还需要的条数。
        - 主路够用时仍会取少量补充结果（_EXTRA_SLOTS 条），
          目的是让结果来自多个来源；这部分会占用付费额度，
          但用量很小（百度按天发放 50 次免费额度）。
        - 主路给不满时，缺口全部交给补充通道补齐。
        """
        if not self._extras:
            return []
        tasks = []
        for extra in self._extras:
            cap = getattr(extra, "max_results", 10)
            # 主路有缺口时按缺口取；没有缺口时只取少量用于多样性
            want = needed if needed > 0 else _EXTRA_SLOTS
            want = max(1, min(want, cap))
            # 支持优先级的通道（百度）按优先级扣自己的预算池；
            # 不支持的通道忽略该参数。
            copied = request.model_copy(update={"limit": want})
            tasks.append(search_with_priority(extra, copied, priority))
        responses = await asyncio.gather(*tasks, return_exceptions=True)
        collected: list[SearchResult] = []
        for extra, response in zip(self._extras, responses, strict=True):
            if isinstance(response, BaseException):
                logger.warning(
                    "search.extra_failed",
                    provider=type(extra).__name__,
                    error=str(response)[:120],
                )
                continue
            collected.extend(response)
        return collected


_search_provider: ResilientSearchProvider | None = None
_fetch_provider: HttpFetchProvider | None = None


def get_search_provider() -> ResilientSearchProvider:
    global _search_provider
    if _search_provider is None:
        _search_provider = ResilientSearchProvider()
    return _search_provider


def get_fetch_provider() -> HttpFetchProvider:
    global _fetch_provider
    if _fetch_provider is None:
        _fetch_provider = HttpFetchProvider()
    return _fetch_provider
