"""深研报告 PDF/DOCX 附件导出测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from airadar.providers.contracts import ResearchAttachment, ResearchStatus
from airadar.providers.research import GPTResearcherProvider
from airadar.research.attachments import download_attachments
from airadar.storage.db import session_scope
from airadar.storage.models import ResearchJob, ResearchReport
from tests.secure_payload import login


def _auth(client: TestClient) -> dict:
    response = login(client, "alice", "alice-password-123")
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


class _Resp:
    def __init__(self, status: int, content: bytes, ctype: str = "") -> None:
        self.status_code = status
        self.content = content
        self.headers = {"content-type": ctype}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeClient:
    """模拟 httpx 客户端，按 URL 返回不同内容。"""

    def __init__(self, responses: dict[str, _Resp]) -> None:
        self.responses = responses
        self.requested: list[str] = []

    async def get(self, url: str, **kwargs):  # noqa: ANN003
        self.requested.append(url)
        for key, resp in self.responses.items():
            if key in url:
                return resp
        return _Resp(404, b"")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):  # noqa: ANN002
        return False


# ---------- 适配器：解析上游路径 ----------


def test_extract_attachments_from_upstream_paths():
    """把上游 pdf_path / docx_path 转成可下载地址。"""
    provider = GPTResearcherProvider(base_url="http://gptr:8000")
    body = {
        "pdf_path": "outputs/task_123_some title.pdf",
        "docx_path": "outputs/task_123_some title.docx",
    }
    attachments = provider._extract_attachments(body)

    assert len(attachments) == 2
    kinds = {a.kind for a in attachments}
    assert kinds == {"pdf", "docx"}
    for attachment in attachments:
        # 文件名含空格，必须被编码
        assert " " not in attachment.url
        assert "%20" in attachment.url
        assert attachment.url.startswith("http://gptr:8000/outputs/")


def test_extract_attachments_skips_missing_fields():
    """上游没给某个格式时就不产出该附件。"""
    provider = GPTResearcherProvider(base_url="http://gptr:8000")
    attachments = provider._extract_attachments({"pdf_path": "outputs/a.pdf"})
    assert len(attachments) == 1
    assert attachments[0].kind == "pdf"


def test_extract_attachments_handles_empty_body():
    """空响应不报错。"""
    provider = GPTResearcherProvider(base_url="http://gptr:8000")
    assert provider._extract_attachments({}) == []
    assert provider._extract_attachments({"pdf_path": "", "docx_path": None}) == []


# ---------- 下载归档 ----------


async def test_download_attachments_saves_valid_files(tmp_path, monkeypatch):
    """合法文件被归档到报告目录。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "report_dir", tmp_path, raising=False)

    attachments = [
        ResearchAttachment(kind="pdf", url="http://gptr/outputs/a.pdf"),
        ResearchAttachment(kind="docx", url="http://gptr/outputs/a.docx"),
    ]
    fake = _FakeClient(
        {
            "a.pdf": _Resp(200, b"%PDF-1.7 fake", "application/pdf"),
            "a.docx": _Resp(200, b"PK\x03\x04fake", "application/octet-stream"),
        }
    )

    original = httpx_client_factory(monkeypatch, fake)
    saved = await download_attachments(attachments, 7)

    assert len(saved) == 2
    kinds = {s.kind for s in saved}
    assert kinds == {"pdf", "docx"}
    for item in saved:
        assert item.path.exists()
        assert item.path.parent == tmp_path
        assert item.path.name == "research-job-7." + item.kind
    assert original


def httpx_client_factory(monkeypatch, fake):
    """把 attachments 模块里的 httpx.AsyncClient 换成假客户端。"""
    import airadar.research.attachments as module

    class _Ctx:
        def __init__(self, client):
            self.client = client

        async def __aenter__(self):
            return self.client

        async def __aexit__(self, *args):
            return False

    def factory(**kwargs):
        return _Ctx(fake)

    monkeypatch.setattr(module.httpx, "AsyncClient", factory)
    return True


async def test_download_rejects_non_pdf_content(tmp_path, monkeypatch):
    """上游返回 HTML 错误页时不当成 PDF 存下来。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "report_dir", tmp_path, raising=False)

    attachments = [ResearchAttachment(kind="pdf", url="http://gptr/outputs/a.pdf")]
    fake = _FakeClient({"a.pdf": _Resp(200, b"<html>404</html>", "text/html")})
    httpx_client_factory(monkeypatch, fake)

    saved = await download_attachments(attachments, 7)
    assert saved == []
    assert list(tmp_path.iterdir()) == []


async def test_download_skips_when_no_attachments(tmp_path, monkeypatch):
    """没有附件时不做任何事。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "report_dir", tmp_path, raising=False)

    assert await download_attachments([], 7) == []


async def test_download_one_failure_does_not_block_others(tmp_path, monkeypatch):
    """一个附件失败不影响其它附件。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "report_dir", tmp_path, raising=False)

    attachments = [
        ResearchAttachment(kind="pdf", url="http://gptr/outputs/missing.pdf"),
        ResearchAttachment(kind="docx", url="http://gptr/outputs/ok.docx"),
    ]
    fake = _FakeClient({"ok.docx": _Resp(200, b"PK\x03\x04ok", "application/octet-stream")})
    httpx_client_factory(monkeypatch, fake)

    saved = await download_attachments(attachments, 7)
    assert len(saved) == 1
    assert saved[0].kind == "docx"


# ---------- 落库 ----------


def test_persist_stores_attachment_paths(client, normal_user, sample_item):
    """附件路径随报告一起落库。"""
    from airadar.research.service import persist_research_result

    with session_scope() as db:
        job = ResearchJob(
            user_id=normal_user.id,
            item_id=sample_item.id,
            question="测试问题",
            status="running",
            idempotency_key="attach-1",
        )
        db.add(job)
        db.flush()

        status = ResearchStatus(status="succeeded", report="# 报告正文")
        report = persist_research_result(
            db, job, status, {"pdf": "research-job-1.pdf", "docx": "research-job-1.docx"}
        )
        db.commit()
        report_id = report.id

    with session_scope() as db:
        stored = db.get(ResearchReport, report_id)
        assert stored.pdf_path == "research-job-1.pdf"
        assert stored.docx_path == "research-job-1.docx"


def test_persist_without_attachments_leaves_paths_empty(client, normal_user, sample_item):
    """没有附件时字段保持为空。"""
    from airadar.research.service import persist_research_result

    with session_scope() as db:
        job = ResearchJob(
            user_id=normal_user.id,
            item_id=sample_item.id,
            question="测试问题",
            status="running",
            idempotency_key="attach-2",
        )
        db.add(job)
        db.flush()
        status = ResearchStatus(status="succeeded", report="# 正文")
        report = persist_research_result(db, job, status)
        db.commit()
        report_id = report.id

    with session_scope() as db:
        stored = db.get(ResearchReport, report_id)
        assert stored.pdf_path is None
        assert stored.docx_path is None


# ---------- 下载端点 ----------


def test_download_endpoint_requires_login(client):
    """未登录不能下载。"""
    response = client.get("/api/v1/research-jobs/1/report/pdf")
    assert response.status_code in (401, 403)


def test_download_endpoint_rejects_unknown_kind(client, normal_user):
    """只允许 pdf / docx。"""
    _auth(client)
    response = client.get("/api/v1/research-jobs/1/report/txt")
    assert response.status_code == 404


def test_download_endpoint_returns_file(
    client, normal_user, sample_item, tmp_path, monkeypatch
):
    """能下载到真实文件。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "report_dir", tmp_path, raising=False)
    target = tmp_path / "research-job-5.pdf"
    target.write_bytes(b"%PDF-1.7 content")

    _auth(client)
    with session_scope() as db:
        job = ResearchJob(
            user_id=normal_user.id,
            item_id=sample_item.id,
            question="q",
            status="succeeded",
            idempotency_key="dl-5",
        )
        db.add(job)
        db.flush()
        job_id = job.id
        report = ResearchReport(
            user_id=normal_user.id,
            job_id=job_id,
            content_markdown="# 正文",
            pdf_path="research-job-5.pdf",
        )
        db.add(report)
        db.commit()

    response = client.get(f"/api/v1/research-jobs/{job_id}/report/pdf")
    assert response.status_code == 200
    assert response.content == b"%PDF-1.7 content"


def test_download_endpoint_blocks_path_traversal(
    client, normal_user, sample_item, tmp_path, monkeypatch
):
    """库里的路径若指向目录外，一律拒绝。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "report_dir", tmp_path, raising=False)
    outside = tmp_path.parent / "secret.pdf"
    outside.write_bytes(b"%PDF-secret")

    _auth(client)
    with session_scope() as db:
        job = ResearchJob(
            user_id=normal_user.id,
            item_id=sample_item.id,
            question="q",
            status="succeeded",
            idempotency_key="dl-trav",
        )
        db.add(job)
        db.flush()
        job_id = job.id
        report = ResearchReport(
            user_id=normal_user.id,
            job_id=job_id,
            content_markdown="# 正文",
            pdf_path="../secret.pdf",
        )
        db.add(report)
        db.commit()

    response = client.get(f"/api/v1/research-jobs/{job_id}/report/pdf")
    assert response.status_code == 404


def test_download_endpoint_cannot_access_other_users_report(
    client, normal_user, admin_user, sample_item, tmp_path, monkeypatch
):
    """不能下载别人的报告。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "report_dir", tmp_path, raising=False)
    target = tmp_path / "research-job-9.pdf"
    target.write_bytes(b"%PDF-1.7 other")

    _auth(client)
    with session_scope() as db:
        job = ResearchJob(
            user_id=admin_user.id,
            item_id=sample_item.id,
            question="q",
            status="succeeded",
            idempotency_key="dl-other",
        )
        db.add(job)
        db.flush()
        job_id = job.id
        report = ResearchReport(
            user_id=admin_user.id,
            job_id=job_id,
            content_markdown="# 正文",
            pdf_path="research-job-9.pdf",
        )
        db.add(report)
        db.commit()

    response = client.get(f"/api/v1/research-jobs/{job_id}/report/pdf")
    assert response.status_code == 404


def test_report_out_exposes_attachment_urls(
    client, normal_user, sample_item, tmp_path, monkeypatch
):
    """报告详情里带下载链接。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "report_dir", tmp_path, raising=False)
    (tmp_path / "research-job-3.pdf").write_bytes(b"%PDF-1.7 x")

    _auth(client)
    with session_scope() as db:
        job = ResearchJob(
            user_id=normal_user.id,
            item_id=sample_item.id,
            question="q",
            status="succeeded",
            idempotency_key="dl-3",
        )
        db.add(job)
        db.flush()
        job_id = job.id
        report = ResearchReport(
            user_id=normal_user.id,
            job_id=job_id,
            content_markdown="# 正文",
            pdf_path="research-job-3.pdf",
        )
        db.add(report)
        db.commit()

    response = client.get(f"/api/v1/research-jobs/{job_id}/report")
    assert response.status_code == 200
    body = response.json()
    assert body["pdf_url"] == f"/api/v1/research-jobs/{job_id}/report/pdf"
    # 没有 docx 时不返回链接
    assert body["docx_url"] is None
