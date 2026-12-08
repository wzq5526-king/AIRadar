"""SearXNG 搜索适配器与安全抓取。

SSRF 防护：
- 仅允许 http/https。
- DNS 解析后与每次重定向后重新校验目标地址。
- 默认阻断 loopback、私网、链路本地和云元数据地址。
"""

from __future__ import annotations

import hashlib
import ipaddress
import socket
from datetime import datetime, timezone
from urllib.parse import urlparse, urlunparse

import httpx

from airadar.core.config import get_settings
from airadar.core.logging import get_logger
from airadar.providers.contracts import FetchRequest, FetchedDocument, SearchRequest, SearchResult

logger = get_logger("provider")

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
    if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):
        return True
    return False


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
    return urlunparse((parsed.scheme.lower(), netloc, path, "", "&".join(query_parts), ""))


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SearXNGSearchProvider:
    """统一通用搜索。需在 SearXNG 显式启用 JSON 输出。"""

    def __init__(self, base_url: str | None = None) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.searxng_base_url).rstrip("/")
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search(self, request: SearchRequest) -> list[SearchResult]:
        client = await self._get_client()
        params = {
            "q": request.query,
            "format": "json",
            "language": request.language,
        }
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
        now = datetime.now(timezone.utc).isoformat()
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
                url=url, canonical_url=url, fetched_at=now, status_code=502, error=f"抓取失败: {exc}"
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


_search_provider: SearXNGSearchProvider | None = None
_fetch_provider: HttpFetchProvider | None = None


def get_search_provider() -> SearXNGSearchProvider:
    global _search_provider
    if _search_provider is None:
        _search_provider = SearXNGSearchProvider()
    return _search_provider


def get_fetch_provider() -> HttpFetchProvider:
    global _fetch_provider
    if _fetch_provider is None:
        _fetch_provider = HttpFetchProvider()
    return _fetch_provider
