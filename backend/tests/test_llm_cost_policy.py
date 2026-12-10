"""模型额度使用约束测试。

目标：保证「只有学习卡与深度研究才消耗大模型额度」这条规则不会被绕过。
"""

from __future__ import annotations

import json

import pytest

from airadar.core.errors import LlmSchemaFailed
from airadar.providers.contracts import StructuredRequest
from airadar.providers.llm import OpenAICompatibleLLM

ALLOWED_PURPOSES = {"learning_card", "deep_research", "connection_test"}


def _provider() -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        base_url="https://llm.example.com",
        api_key="sk-test",
        fast_model="fast-v1",
        research_model="research-v1",
        max_tokens=4096,
        reasoning_effort="high",
    )


async def test_call_without_user_initiation_is_blocked(monkeypatch):
    """未标记用户主动触发的调用必须被阻止。"""
    provider = _provider()
    called = False

    async def fake_post(payload, request_id):  # noqa: ANN001
        nonlocal called
        called = True
        return json.dumps({"ok": True}), {}

    monkeypatch.setattr(provider, "_post_with_retry", fake_post)

    with pytest.raises(LlmSchemaFailed, match="user_initiated"):
        await provider.generate_structured(
            StructuredRequest(
                system_prompt="s",
                user_prompt="u",
                purpose="learning_card",
            )
        )
    assert called is False


async def test_call_without_purpose_is_blocked(monkeypatch):
    """未标注用途的调用必须被阻止，保证可追溯。"""
    provider = _provider()
    called = False

    async def fake_post(payload, request_id):  # noqa: ANN001
        nonlocal called
        called = True
        return json.dumps({"ok": True}), {}

    monkeypatch.setattr(provider, "_post_with_retry", fake_post)

    with pytest.raises(LlmSchemaFailed, match="用途"):
        await provider.generate_structured(
            StructuredRequest(
                system_prompt="s",
                user_prompt="u",
                user_initiated=True,
            )
        )
    assert called is False, "用途闸门失效：未标注用途的调用仍然发起了请求"


@pytest.mark.parametrize("purpose", sorted(ALLOWED_PURPOSES))
async def test_allowed_purposes_can_call(monkeypatch, purpose):
    """允许的用途在标记用户触发后可以正常调用。"""
    provider = _provider()
    called = False

    async def fake_post(payload, request_id):  # noqa: ANN001
        nonlocal called
        called = True
        return json.dumps({"ok": True}), {}

    monkeypatch.setattr(provider, "_post_with_retry", fake_post)

    result = await provider.generate_structured(
        StructuredRequest(
            system_prompt="s",
            user_prompt="u",
            user_initiated=True,
            purpose=purpose,
        )
    )
    assert called is True
    assert result.data == {"ok": True}


def test_unknown_purpose_is_rejected_by_schema():
    """未在白名单内的用途在构造请求时就被拒绝。"""
    with pytest.raises(ValueError):
        StructuredRequest(
            system_prompt="s",
            user_prompt="u",
            user_initiated=True,
            purpose="auto_summary",  # type: ignore[arg-type]
        )


def test_learning_card_path_marks_purpose():
    """学习卡生成必须同时标记 user_initiated 与 learning_card。

    用源码断言而非运行时 mock：学习卡流程涉及配额与资源快照，
    搭完整桩容易失真；这里直接守住「唯一允许消耗模型额度的两个入口」之一。
    """
    from pathlib import Path

    service = Path(__file__).resolve().parents[1] / "airadar" / "learning" / "service.py"
    source = service.read_text(encoding="utf-8")

    assert 'purpose="learning_card"' in source, "学习卡调用必须标注 purpose"
    assert "user_initiated=True" in source, "学习卡调用必须标记 user_initiated"


def _stub_config():
    class _Config:
        id = 1
        config_version = 1
        provider_type = "openai_compatible"
        base_url = "https://llm.example.com"
        api_key = "sk-test"
        fast_model = "fast-v1"
        research_model = "research-v1"
        max_tokens = 4096
        reasoning_effort = "high"

    return _Config()


async def test_connection_test_goes_through_shared_client(monkeypatch):
    """管理员连通性测试必须走 provider 客户端，不允许绕过统一出口。"""
    from airadar.api.model_config_routes import run_connection_test

    captured: dict = {}

    class FakeProvider:
        def __init__(self, *args, **kwargs):
            captured["init"] = kwargs

        @classmethod
        def from_model_config(cls, config):  # noqa: ANN001
            captured["config"] = config
            return cls()

        async def check_connection(self, role):  # noqa: ANN001
            captured["role"] = role

        async def aclose(self):
            captured["closed"] = True

    import airadar.api.model_config_routes as routes

    monkeypatch.setattr(routes, "OpenAICompatibleLLM", FakeProvider)

    result = await run_connection_test(_stub_config(), "fast")
    assert result["status"] == "passed"
    assert captured["role"] == "fast"
    assert captured.get("closed") is True


async def test_connection_test_failure_is_reported(monkeypatch):
    """连通性测试失败要返回失败状态而不是抛异常。"""
    from airadar.api.model_config_routes import run_connection_test

    class FakeProvider:
        def __init__(self, *args, **kwargs):
            pass

        @classmethod
        def from_model_config(cls, config):  # noqa: ANN001
            return cls()

        async def check_connection(self, role):  # noqa: ANN001
            raise LlmSchemaFailed("模型服务返回错误状态 401")

        async def aclose(self):
            return None

    import airadar.api.model_config_routes as routes

    monkeypatch.setattr(routes, "OpenAICompatibleLLM", FakeProvider)

    result = await run_connection_test(_stub_config(), "fast")
    assert result["status"] == "failed"
    assert "鉴权" in (result["error"] or "")


def test_no_background_task_calls_llm():
    """后台同步与追踪任务不得直接引用模型调用接口。"""
    from pathlib import Path

    worker = Path(__file__).resolve().parents[1] / "airadar" / "worker" / "main.py"
    source = worker.read_text(encoding="utf-8")
    for forbidden in ("generate_structured", "check_connection", "chat/completions"):
        assert forbidden not in source, f"worker 不应调用 {forbidden}"
