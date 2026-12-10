"""LLM 调用成本闸门、reasoning_effort 下发与结构化修复重试测试。"""

from __future__ import annotations

import json

import httpx
import pytest

from airadar.core.errors import LlmSchemaFailed
from airadar.providers.contracts import StructuredRequest
from airadar.providers.llm import OpenAICompatibleLLM


def _provider() -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        base_url="https://llm.example.com",
        api_key="sk-test",
        fast_model="fast-v1",
        research_model="research-v1",
        max_tokens=4096,
        reasoning_effort="high",
    )


def _request(**overrides) -> StructuredRequest:
    payload = {
        "system_prompt": "s",
        "user_prompt": "u",
        "user_initiated": True,
        "purpose": "learning_card",
    }
    payload.update(overrides)
    return StructuredRequest(**payload)


async def test_non_user_initiated_request_is_blocked(monkeypatch):
    """成本闸门：未标记为用户主动触发的请求不得真正调用模型。"""
    provider = _provider()

    called = False

    async def fake_post(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        nonlocal called
        called = True
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    monkeypatch.setattr(provider, "_post_with_retry", fake_post)

    with pytest.raises(LlmSchemaFailed, match="user_initiated"):
        await provider.generate_structured(_request(user_initiated=False))

    assert called is False, "成本闸门失效：自动路径仍然调用了模型"


async def test_reasoning_effort_and_max_tokens_are_sent(monkeypatch):
    """reasoning_effort 与 max_tokens 必须下发，且不再下发 temperature。"""
    provider = _provider()
    captured: dict = {}

    async def fake_post(payload, request_id):  # noqa: ANN001
        captured.update(payload)
        return json.dumps({"ok": True}), {}

    monkeypatch.setattr(provider, "_post_with_retry", fake_post)

    await provider.generate_structured(_request(reasoning_effort="high"))

    assert captured["reasoning_effort"] == "high"
    assert captured["max_tokens"] == 4096
    assert "temperature" not in captured


async def test_schema_repair_retry_fixes_invalid_json(monkeypatch):
    """模型首次输出非法 JSON 时，最多做一次修复重试。"""
    provider = _provider()
    calls: list[dict] = []

    async def fake_post(payload, request_id):  # noqa: ANN001
        calls.append(payload)
        if len(calls) == 1:
            return "这不是 JSON", {}
        return json.dumps({"ok": True}), {}

    monkeypatch.setattr(provider, "_post_with_retry", fake_post)

    result = await provider.generate_structured(_request(schema_hint={"type": "object"}))

    assert len(calls) == 2, "应当只做一次修复重试"
    assert result.data == {"ok": True}


async def test_schema_repair_gives_up_after_one_retry(monkeypatch):
    """连续两次非法输出后必须明确失败，不能无限重试。"""
    provider = _provider()
    calls: list[dict] = []

    async def fake_post(payload, request_id):  # noqa: ANN001
        calls.append(payload)
        return "仍然不是 JSON", {}

    monkeypatch.setattr(provider, "_post_with_retry", fake_post)

    with pytest.raises(LlmSchemaFailed):
        await provider.generate_structured(_request(schema_hint={"type": "object"}))

    assert len(calls) == 2


async def test_markdown_fenced_json_is_accepted(monkeypatch):
    """模型用 ```json 包裹输出时也应被接受。"""
    provider = _provider()

    async def fake_post(payload, request_id):  # noqa: ANN001
        return '```json\n{"ok": true}\n```', {}

    monkeypatch.setattr(provider, "_post_with_retry", fake_post)

    result = await provider.generate_structured(_request())
    assert result.data == {"ok": True}


def test_card_normalization_flattens_object_items():
    """学习卡归一化：对象型数组元素应被压成纯文本。"""
    from airadar.learning.service import _normalize_card_data

    normalized = _normalize_card_data(
        {
            "practices": [{"task": "跑通一次调用", "accept": "返回 200"}],
            "goals": ["理解本次发布"],
            "steps": [{"a": 1}],
        }
    )

    assert normalized["practices"] == ["跑通一次调用：返回 200"]
    assert normalized["goals"] == ["理解本次发布"]
    assert normalized["steps"] == ["1"]
