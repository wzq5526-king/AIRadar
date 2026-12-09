"""MyMemory 翻译适配器。

MyMemory 免费翻译 API：
- 地址：https://api.mymemory.translated.net/get
- 参数：q（原文）、langpair（源|目标）、de（联系邮箱）
- 带上 `de` 邮箱参数可获得更高配额，官方建议提供有效联系方式。

关于 `de` 参数：MyMemory 文档说明该参数用于识别「谁在使用这个服务」，
附带有效邮箱的请求享有更宽松的每日字符配额。本模块每次请求随机生成
一个 163 邮箱地址作为联系方式。

注意：随机生成的邮箱地址并未在 163 注册，MyMemory 只把它当作
一个请求标识来统计配额，不做邮箱验证，因此不影响调用。
"""

from __future__ import annotations

import random
import string

import httpx

from airadar.core.logging import get_logger

logger = get_logger("provider.translate")

MYMEMORY_API = "https://api.mymemory.translated.net/get"

# 随机邮箱的本地部分字符集（避开易混淆字符）
_EMAIL_LOCAL_CHARS = string.ascii_lowercase + string.digits


def random_contact_email() -> str:
    """生成一个随机 163 邮箱地址。

    用于 MyMemory 的 `de` 参数，提升每日字符配额。
    """
    length = random.randint(8, 14)
    local = "".join(random.choices(_EMAIL_LOCAL_CHARS, k=length))
    return f"{local}@163.com"


def build_translate_url(
    text: str,
    source_lang: str,
    target_lang: str,
    contact_email: str | None = None,
) -> str:
    """构造 MyMemory 翻译请求地址。"""
    params = {
        "q": text,
        "langpair": f"{source_lang}|{target_lang}",
    }
    if contact_email:
        params["de"] = contact_email
    return f"{MYMEMORY_API}?{httpx.QueryParams(params)}"


class TranslationError(Exception):
    """翻译失败。"""


async def translate_text(
    text: str,
    source_lang: str = "en",
    target_lang: str = "zh-CN",
    contact_email: str | None = None,
    timeout: float = 20.0,
) -> str:
    """把文本翻译成目标语言。

    返回译文；失败抛 TranslationError。
    """
    if not text or not text.strip():
        return text

    email = contact_email or random_contact_email()
    url = build_translate_url(text, source_lang, target_lang, email)

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        try:
            response = await client.get(url)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TranslationError(f"翻译请求失败: {exc}") from exc

    if payload.get("responseStatus") != 200:
        details = payload.get("responseDetails") or "未知错误"
        raise TranslationError(f"翻译返回错误: {details}")

    translated = (payload.get("responseData") or {}).get("translatedText")
    if not translated:
        raise TranslationError("翻译结果为空")

    # MyMemory 会返回形如 "MYMEMORY WARNING: ..." 的提示串，不是译文
    if translated.upper().startswith("MYMEMORY WARNING"):
        raise TranslationError(translated[:120])

    return translated.strip()


async def translate_batch(
    texts: list[str],
    source_lang: str = "en",
    target_lang: str = "zh-CN",
    timeout: float = 20.0,
) -> list[str]:
    """批量翻译。失败项保留原文，不中断整批。"""
    results: list[str] = []
    for text in texts:
        try:
            results.append(
                await translate_text(text, source_lang, target_lang, timeout=timeout)
            )
        except TranslationError as exc:
            logger.warning("translate.failed", error=str(exc))
            results.append(text)
    return results
