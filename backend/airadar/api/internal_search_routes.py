"""内部检索端点：供 GPT Researcher 复用 AIRadar 的检索能力。

GPT Researcher 支持 custom 检索器（HTTP 端点 → list[{url, raw_content}]）。
把 AIRadar 的检索逻辑（含 Bing 直连主路与 SearXNG 备路）暴露成这个端点，
可以让上游与本系统共用同一套检索实现，避免两处维护、行为不一致。

安全：该端点只应暴露在容器内网，不加用户认证；
因此要求带一个仅内网可用的共享密钥，避免被外部误用消耗搜索额度。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

from airadar.core.config import get_settings
from airadar.core.logging import get_logger
from airadar.providers import quota_store
from airadar.providers.contracts import SearchRequest, search_with_priority
from airadar.providers.search import get_search_provider

logger = get_logger("api.internal")

router = APIRouter(tags=["internal"])


async def _require_internal_token(
    x_internal_token: str | None = Header(default=None),
    token: str | None = Query(default=None),
) -> None:
    """校验内部调用令牌。

    令牌由部署时写入环境变量；未配置时直接拒绝，
    避免出现「无保护的内网接口」。

    同时支持请求头与查询参数：上游 GPT Researcher 的 custom 检索器
    会把 RETRIEVER_ARG_* 作为查询参数发送，不是请求头。
    """
    expected = get_settings().internal_search_token
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="内部检索端点未启用",
        )
    provided = x_internal_token or token
    if not provided or provided != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="内部调用令牌无效",
        )


@router.get("/internal/search")
async def internal_search(
    query: str,
    limit: int = 10,
    _: None = Depends(_require_internal_token),
) -> list[dict[str, str]]:
    """供上游深研引擎调用的检索接口。

    返回格式与 GPT Researcher 的 custom 检索器契约一致：
    list[{url, raw_content}]。raw_content 放结果摘要，
    上游会按需再抓取页面正文。
    """
    limit = max(1, min(limit, 50))
    provider = get_search_provider()
    # 上游深研引擎的检索：用户触发的任务，用交互级预算
    results = await search_with_priority(
        provider,
        SearchRequest(query=query, limit=limit),
        quota_store.PRIORITY_INTERACTIVE,
    )
    return [
        {
            "url": result.url,
            "raw_content": result.snippet or result.title or "",
        }
        for result in results
    ]
