"""深研报告衍生文件的下载与归档。

上游 GPT Researcher 在同步模式下会一并生成 PDF 与 DOCX，路径由
`/outputs` 静态路由提供。这里把文件拉回 AIRadar 自己的报告目录，
好处有三：
- 不依赖上游容器的文件生命周期（上游容器重建后文件就没了）；
- 归档文件与证据、Markdown 报告放在一起，便于统一备份；
- 下载入口由 AIRadar 把关，不必把上游地址直接暴露给前端。

设计取舍：
- 每个附件单独失败不影响整体：Markdown 正文仍是主产物。
- 校验魔数，避免把上游返回的 HTML 错误页当成 PDF 存下来。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

from airadar.core.config import get_settings
from airadar.core.logging import get_logger
from airadar.providers.contracts import ResearchAttachment

logger = get_logger("research.attachments")

# 文件魔数：用来确认拿到的是真文件而不是上游的错误页。
_MAGIC = {
    "pdf": b"%PDF-",
    "docx": b"PK\x03\x04",
}

# 单个附件的大小上限，防止异常响应把磁盘写满。
_MAX_BYTES = 20 * 1024 * 1024

_KIND_SUFFIX = {"pdf": ".pdf", "docx": ".docx", "md": ".md"}


@dataclass(frozen=True)
class DownloadedAttachment:
    """已归档的附件。"""

    kind: str
    path: Path
    size_bytes: int


async def download_attachments(
    attachments: list[ResearchAttachment],
    job_id: int,
) -> list[DownloadedAttachment]:
    """下载并归档附件，返回成功落盘的那些。

    单个附件失败只记日志，不抛异常——Markdown 正文才是主产物，
    附件缺失不应让整个深研任务失败。
    """
    if not attachments:
        return []

    settings = get_settings()
    report_dir = Path(settings.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)

    results: list[DownloadedAttachment] = []
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(60.0, connect=10.0), follow_redirects=True
    ) as client:
        for attachment in attachments:
            try:
                saved = await _download_one(client, attachment, report_dir, job_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "research.attachment_failed",
                    kind=attachment.kind,
                    error=str(exc)[:150],
                )
                continue
            if saved is not None:
                results.append(saved)
    return results


async def _download_one(
    client: httpx.AsyncClient,
    attachment: ResearchAttachment,
    report_dir: Path,
    job_id: int,
) -> DownloadedAttachment | None:
    response = await client.get(attachment.url)
    response.raise_for_status()
    data = response.content

    expected = _MAGIC.get(attachment.kind)
    if expected and not data.startswith(expected):
        # 上游返回了 HTML 错误页而不是真文件
        logger.warning(
            "research.attachment_bad_magic",
            kind=attachment.kind,
            got=data[:16],
        )
        return None

    if len(data) > _MAX_BYTES:
        logger.warning("research.attachment_too_large", kind=attachment.kind, size=len(data))
        return None

    suffix = _KIND_SUFFIX.get(attachment.kind, ".bin")
    target = report_dir / f"research-job-{job_id}{suffix}"
    target.write_bytes(data)
    logger.info(
        "research.attachment_saved",
        kind=attachment.kind,
        path=str(target),
        size=len(data),
    )
    return DownloadedAttachment(kind=attachment.kind, path=target, size_bytes=len(data))
