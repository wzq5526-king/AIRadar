"""学习资源、版本与深研证据闭环测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from airadar.providers.contracts import (
    FetchedDocument,
    ResearchHandle,
    ResearchStatus,
    SearchResult,
    StructuredResult,
)
from airadar.storage.db import session_scope
from airadar.storage.models import (
    Evidence,
    LearningCard,
    ReportCitation,
    ResearchJob,
    ResearchReport,
    ResourceLink,
)
from tests.secure_payload import login


class FakeSearch:
    async def search(self, request):
        # 不按 resource_kinds 判断——资源发现已改为「合并搜索 + 本地分类」，
        # 查询方式不再携带类型信息。这里按查询词判断是否该返回结果：
        # 合并查询含 "documentation"，补搜 official_doc 时也含该词。
        if "documentation" not in request.query:
            return []
        return [
            SearchResult(
                title="Official Docs",
                url="https://docs.example.com/quickstart",
                snippet="Quickstart",
                provider="fake",
            )
        ]


class FakeFetch:
    async def fetch(self, request):
        assert request.url == "https://docs.example.com/quickstart"
        return FetchedDocument(
            url=request.url,
            canonical_url=request.url,
            title="Official Docs",
            content="Verified quickstart documentation",
            status_code=200,
            fetched_at="2026-12-09T00:00:00+00:00",
        )


class FakeLLM:
    async def generate_structured(self, request):
        return StructuredResult(
            model="fast-v1",
            data={
                "goals": ["理解本次发布并完成一次调用"],
                "prerequisites": ["基础 API 知识"],
                "steps": ["阅读发布说明", "查看文档", "完成最小调用"],
                "practices": ["实践：调用一次模型；验收：返回符合预期的响应"],
                "resource_ids": [1],
                "recommended_questions": ["它与上一版有什么差异？"],
            },
        )


def test_learning_resources_snapshot_regenerate_and_config_version(
    client: TestClient, normal_user, sample_item, model_config, monkeypatch
):
    monkeypatch.setattr("airadar.learning.service.get_search_provider", lambda: FakeSearch())
    monkeypatch.setattr("airadar.learning.service.get_fetch_provider", lambda: FakeFetch())

    async def fake_provider(db, **kwargs):
        return FakeLLM(), db.get(type(model_config), model_config.id)

    monkeypatch.setattr("airadar.providers.model_config.get_configured_llm_provider", fake_provider)
    login_payload = login(client, "alice", "alice-password-123").json()
    headers = {"X-CSRF-Token": login_payload["csrf_token"]}
    path = f"/api/v1/items/{sample_item.id}/learning-card"

    first = client.post(path, headers=headers)
    assert first.status_code == 200, first.text
    first_card = first.json()["card"]
    assert first_card["status"] == "ready"
    assert first_card["resources"][0]["url"] == "https://docs.example.com/quickstart"
    assert first_card["model_config_id"] == model_config.id
    assert first_card["model_config_version"] == 1

    reused = client.post(path, headers=headers)
    assert reused.json()["reused"] is True
    assert reused.json()["card"]["id"] == first_card["id"]

    regenerated = client.post(f"{path}?regenerate=true", headers=headers)
    assert regenerated.status_code == 200, regenerated.text
    assert regenerated.json()["card"]["id"] != first_card["id"]
    assert regenerated.json()["card"]["generation"] == 1

    with session_scope() as db:
        links = db.execute(select(ResourceLink)).scalars().all()
        assert len(links) == 1
        card = db.get(LearningCard, first_card["id"])
        assert card.resource_snapshot_version != "0"
        config = db.get(type(model_config), model_config.id)
        config.config_version = 2
        config.fast_model = "fast-v2"
        db.commit()

    changed = client.post(path, headers=headers)
    assert changed.status_code == 200, changed.text
    assert changed.json()["card"]["model_config_version"] == 2
    assert changed.json()["card"]["id"] not in {first_card["id"], regenerated.json()["card"]["id"]}


def test_learning_prompt_differentiates_research_and_model_release(sample_item):
    from airadar.learning.service import build_card_prompt

    sample_item.primary_type = "research"
    system, user = build_card_prompt(sample_item, [], [])
    assert "研究问题" in user
    assert "局限" in user
    assert "overview" in system
    assert "why_it_matters" in system
    assert "验收标准" in system
    sample_item.primary_type = "model"
    _, model_prompt = build_card_prompt(sample_item, [], [])
    assert "旧版差异" in model_prompt


def _research_job(user, item, config) -> int:
    with session_scope() as db:
        job = ResearchJob(
            user_id=user.id,
            item_id=item.id,
            question="比较两个方案",
            status="writing",
            idempotency_key="closure-job",
            model_config_id=config.id,
            model_config_version=config.config_version,
            research_model=config.research_model,
        )
        db.add(job)
        db.flush()
        return job.id


def test_research_result_persists_report_evidence_and_citations(
    normal_user, sample_item, model_config
):
    from airadar.research.service import persist_research_result

    job_id = _research_job(normal_user, sample_item, model_config)
    status = ResearchStatus(
        status="succeeded",
        report="关键结论：方案 A 更适合。[官方文档](https://docs.example.com/a)",
        sources=[
            {
                "title": "Official A",
                "url": "https://docs.example.com/a",
                "snippet": "方案 A 的验证证据",
                "content": "完整证据正文",
            }
        ],
    )
    with session_scope() as db:
        job = db.get(ResearchJob, job_id)
        report = persist_research_result(db, job, status)
        assert report.status == "ready"
        assert job.status == "succeeded"
        report_id = report.id
        assert Path(report.outline["report_path"]).exists()

    with session_scope() as db:
        evidence = db.execute(select(Evidence)).scalars().all()
        citations = db.execute(select(ReportCitation)).scalars().all()
        assert len(evidence) == 1
        assert Path(evidence[0].content_path).exists()
        assert len(citations) == 1
        assert citations[0].evidence_id == evidence[0].id
        assert db.get(ResearchReport, report_id) is not None


def test_research_result_with_unmapped_url_is_not_complete_success(
    normal_user, sample_item, model_config
):
    from airadar.research.service import persist_research_result

    job_id = _research_job(normal_user, sample_item, model_config)
    status = ResearchStatus(
        status="succeeded",
        report="结论引用了[未取证来源](https://unknown.example.com/evidence)",
        sources=[],
    )
    with session_scope() as db:
        job = db.get(ResearchJob, job_id)
        report = persist_research_result(db, job, status)
        assert report.status == "incomplete"
        assert job.status == "incomplete"
        assert job.error


@pytest.mark.asyncio
async def test_worker_persists_completed_report_and_uses_job_config(
    normal_user, sample_item, model_config, monkeypatch
):
    from airadar.worker.main import run_job

    class Provider:
        async def start(self, request):
            assert request.context["model_config"]["config_version"] == 1
            assert request.context["model_config"]["api_key"] == "sk-test-default"
            return ResearchHandle(provider_job_id="upstream-report")

        async def get_status(self, handle):
            return ResearchStatus(
                status="succeeded",
                progress=1,
                report="结论有[证据](https://docs.example.com/worker)",
                sources=[{"title": "Worker Evidence", "url": "https://docs.example.com/worker", "snippet": "证据"}],
            )

    monkeypatch.setattr("airadar.providers.research.get_research_provider", lambda: Provider())

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("airadar.worker.main.asyncio.sleep", no_sleep)
    job_id = _research_job(normal_user, sample_item, model_config)
    with session_scope() as db:
        job = db.get(ResearchJob, job_id)
        await run_job(job, "worker-test")
    with session_scope() as db:
        job = db.get(ResearchJob, job_id)
        assert job.status == "succeeded"
        report = db.execute(select(ResearchReport).where(ResearchReport.job_id == job_id)).scalar_one()
        assert report.status == "ready"
        assert db.execute(select(Evidence).where(Evidence.job_id == job_id)).scalars().all()


def test_failed_job_retry_uses_latest_config(
    client: TestClient, normal_user, sample_item, model_config
):
    login_payload = login(client, "alice", "alice-password-123").json()
    headers = {"X-CSRF-Token": login_payload["csrf_token"]}
    created = client.post(
        f"/api/v1/items/{sample_item.id}/research",
        headers=headers,
        json={"question": "重试后应使用新配置", "mode": "standard"},
    )
    assert created.status_code == 200, created.text
    job_id = created.json()["job"]["id"]
    with session_scope() as db:
        from airadar.api.quota import METRIC_RESEARCH, release

        job = db.get(ResearchJob, job_id)
        job.status = "failed"
        # 模拟 Worker 在进入外部计费调用前失败，配额预占已释放。
        release(db, normal_user, METRIC_RESEARCH)
        config = db.get(type(model_config), model_config.id)
        config.config_version = 2
        config.research_model = "research-v2"
        db.commit()
    retried = client.post(f"/api/v1/research-jobs/{job_id}/retry", headers=headers)
    assert retried.status_code == 200, retried.text
    assert retried.json()["job"]["status"] == "queued"
    assert retried.json()["job"]["model_config_version"] == 2
    assert retried.json()["job"]["research_model"] == "research-v2"


@pytest.mark.asyncio
async def test_worker_recovers_expired_lease(normal_user, sample_item):
    from airadar.worker.main import claim_job

    with session_scope() as db:
        job = ResearchJob(
            user_id=normal_user.id,
            item_id=sample_item.id,
            question="重启恢复",
            status="searching",
            lease_owner="dead-worker",
            lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
            idempotency_key="expired-job",
        )
        db.add(job)
        db.flush()
        job_id = job.id
    claimed = await claim_job("new-worker")
    assert claimed is not None
    assert claimed.id == job_id
    assert claimed.lease_owner == "new-worker"
    assert claimed.attempt == 1


@pytest.mark.asyncio
async def test_cancel_attempts_upstream_cancellation(normal_user, sample_item, model_config, monkeypatch):
    from airadar.research.service import cancel_job

    class Provider:
        async def cancel(self, handle):
            assert handle.provider_job_id == "upstream-1"
            from airadar.providers.contracts import CancelResult

            return CancelResult(cancelled=False, upstream_not_cancellable=True, detail="上游不可取消")

    monkeypatch.setattr("airadar.research.service.get_research_provider", lambda: Provider())
    with session_scope() as db:
        job = ResearchJob(
            user_id=normal_user.id,
            item_id=sample_item.id,
            question="取消测试",
            status="searching",
            provider_job_id="upstream-1",
            idempotency_key="cancel-job",
        )
        db.add(job)
        db.flush()
        job_id = job.id
    with session_scope() as db:
        job = db.get(ResearchJob, job_id)
        result = await cancel_job(db, normal_user, job)
        assert result["cancelled"] is True
        assert job.upstream_cancel_status == "unsupported"
        assert job.status == "cancelled"
