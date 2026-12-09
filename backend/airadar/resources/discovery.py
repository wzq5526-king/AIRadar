"""规则候选发现与可解释热度。候选默认 pending，不调用大模型。"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from urllib.parse import urlparse

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.storage.models import EntityCandidate, Item


class HeatResult(BaseModel):
    score: float
    reasons: list[str] = Field(default_factory=list)


def compute_heat_score(signals: dict) -> HeatResult:
    score = 0.0
    reasons: list[str] = []
    growth = min(1.0, math.log1p(max(0, int(signals.get("star_growth", 0)))) / math.log(101))
    if growth:
        score += 0.30 * growth
        reasons.append("近期 Star 增长")
    if signals.get("recent_release"):
        score += 0.20
        reasons.append("近期有正式版本")
    if signals.get("maintained"):
        score += 0.15
        reasons.append("仓库维护活跃")
    sources = min(3, int(signals.get("independent_sources", 0)))
    if sources:
        score += 0.10 * sources / 3
        reasons.append(f"{sources} 个独立信源")
    if signals.get("has_docs"):
        score += 0.15
        reasons.append("具备文档或快速开始")
    relevance = min(1.0, max(0.0, float(signals.get("topic_relevance", 0.0))))
    score += 0.10 * relevance
    if relevance:
        reasons.append("与 AI/Agent/工作流主题相关")
    return HeatResult(score=round(score, 6), reasons=reasons)


def _repository_candidate(item: Item) -> tuple[str, str, str] | None:
    parsed = urlparse(item.url)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.hostname and parsed.hostname.lower().removeprefix("www.") == "github.com" and len(parts) >= 2:
        return parts[1], "project", f"https://github.com/{parts[0]}/{parts[1]}"
    if parsed.hostname and parsed.hostname.lower().removeprefix("www.") == "huggingface.co" and parts:
        name = parts[-1]
        candidate_type = "model" if parts[0] != "datasets" else "project"
        return name, candidate_type, item.url
    return None


def discover_candidate_from_url(db: Session, url: str) -> EntityCandidate | None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    item = Item(
        title=url,
        url=url,
        canonical_url=url,
        summary="AI Agent workflow project",
        source="user",
    )
    candidates = discover_candidates_from_item(db, item)
    return candidates[0] if candidates else None


def discover_candidates_from_item(db: Session, item: Item) -> list[EntityCandidate]:
    discovered = _repository_candidate(item)
    if discovered is None:
        return []
    name, candidate_type, repository = discovered
    if len(name) < 3 or not re.search(r"[a-zA-Z\u4e00-\u9fff]", name):
        return []
    existing = db.execute(
        select(EntityCandidate).where(
            EntityCandidate.name == name, EntityCandidate.github_repo == repository
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.status == "pending" and item.url not in (existing.evidence_links or []):
            existing.evidence_links = [*(existing.evidence_links or []), item.url]
            existing.related_item_count += 1
        return [existing]
    text = f"{item.title} {item.summary or ''}".lower()
    signals = {
        "star_growth": 0,
        "recent_release": "release" in text or "发布" in text,
        "maintained": False,
        "independent_sources": 1,
        "has_docs": any(term in text for term in ("documentation", "docs", "quickstart", "文档", "快速开始")),
        "topic_relevance": 1.0 if any(term in text for term in ("ai", "agent", "model", "workflow", "智能体")) else 0.5,
    }
    heat = compute_heat_score(signals)
    candidate = EntityCandidate(
        name=name,
        candidate_type=candidate_type,
        aliases=[],
        confidence=0.75,
        github_repo=repository,
        evidence_links=[item.url],
        first_source_item_id=item.id,
        heat_signals={**signals, "reasons": heat.reasons},
        heat_score=heat.score,
        heat_calculated_at=datetime.now(UTC),
        status="pending",
    )
    db.add(candidate)
    db.flush()
    return [candidate]
