"""动态模型配置与安全传输契约测试。"""

from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from airadar.storage.db import session_scope
from airadar.storage.models import ModelConfig
from tests.secure_payload import encrypt_payload, login


def _admin(client: TestClient) -> dict[str, str]:
    payload = login(client, "admin", "admin-password-123")
    assert payload.status_code == 200, payload.text
    return {"X-CSRF-Token": payload.json()["csrf_token"]}


def _create_config(client: TestClient, headers: dict[str, str], name: str = "primary"):
    path = "/api/v1/admin/model-configs"
    envelope = encrypt_payload(
        client,
        "sk-test-secret",
        purpose="model_config_write",
        method="POST",
        path=path,
        headers=headers,
    )
    return client.post(
        path,
        headers=headers,
        json={
            "name": name,
            "provider_type": "openai_compatible",
            "base_url": "https://llm.example.com",
            "api_key_encrypted": envelope,
            "fast_model": "fast-v1",
            "research_model": "research-v1",
            "enabled": True,
            "is_default": True,
            "timeout_seconds": 30,
            "max_retries": 1,
        },
    )


def test_model_config_crud_never_returns_api_key(client: TestClient, admin_user):
    headers = _admin(client)
    created = _create_config(client, headers)
    assert created.status_code == 201, created.text
    config = created.json()
    assert config["api_key_configured"] is True
    assert config["config_version"] == 1
    assert "api_key" not in config
    assert "sk-test-secret" not in created.text

    listed = client.get("/api/v1/admin/model-configs", headers=headers)
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "primary"
    assert "sk-test-secret" not in listed.text

    path = f"/api/v1/admin/model-configs/{config['id']}"
    updated = client.patch(path, headers=headers, json={"fast_model": "fast-v2"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["config_version"] == 2
    with session_scope() as db:
        stored = db.get(ModelConfig, config["id"])
        assert stored is not None
        assert stored.api_key == "sk-test-secret"
        assert stored.fast_model == "fast-v2"

    deleted = client.delete(f"{path}?replacement_default_id={config['id']}", headers=headers)
    assert deleted.status_code == 409
    assert deleted.json()["code"] == "CONFLICT"


def test_updating_config_invalidates_versioned_clients(client: TestClient, admin_user, monkeypatch):
    headers = _admin(client)
    config_id = _create_config(client, headers).json()["id"]
    invalidated = []

    async def fake_invalidate(config_id):
        invalidated.append(config_id)

    monkeypatch.setattr("airadar.api.model_config_routes.model_client_pool.invalidate", fake_invalidate)
    response = client.patch(
        f"/api/v1/admin/model-configs/{config_id}", headers=headers, json={"fast_model": "fast-v2"}
    )
    assert response.status_code == 200
    assert invalidated == [config_id]


def test_model_config_rejects_plaintext_and_replayed_envelope(client: TestClient, admin_user):
    headers = _admin(client)
    path = "/api/v1/admin/model-configs"
    base = {
        "name": "primary",
        "provider_type": "openai_compatible",
        "base_url": "https://llm.example.com",
        "fast_model": "fast-v1",
        "research_model": "research-v1",
    }
    plaintext = client.post(path, headers=headers, json={**base, "api_key": "sk-plain"})
    assert plaintext.status_code == 422

    created = _create_config(client, headers)
    assert created.status_code == 201
    envelope = encrypt_payload(
        client,
        "sk-second-secret",
        purpose="model_config_write",
        method="POST",
        path=path,
        headers=headers,
    )
    first = client.post(path, headers=headers, json={**base, "name": "second", "api_key_encrypted": envelope})
    assert first.status_code == 201
    replay = client.post(path, headers=headers, json={**base, "name": "replay", "api_key_encrypted": envelope})
    assert replay.status_code == 400
    assert replay.json()["code"] == "SECURE_PAYLOAD_INVALID"
    assert "sk-second-secret" not in replay.text


def test_secure_payload_rejects_tampering_and_wrong_path(client: TestClient, admin_user):
    path = "/api/v1/auth/login"
    envelope = encrypt_payload(client, "admin-password-123", purpose="login", method="POST", path=path)
    raw = base64.urlsafe_b64decode(envelope["ciphertext"] + "==")
    envelope["ciphertext"] = base64.urlsafe_b64encode(bytes([raw[0] ^ 1]) + raw[1:]).decode().rstrip("=")
    response = client.post(path, json={"username": "admin", "password_encrypted": envelope})
    assert response.status_code == 400
    assert response.json() == {"code": "SECURE_PAYLOAD_INVALID", "message": "安全载荷无效或已过期"}

    envelope = encrypt_payload(client, "admin-password-123", purpose="login", method="POST", path="/api/v1/other")
    response = client.post(path, json={"username": "admin", "password_encrypted": envelope})
    assert response.status_code == 400
    assert response.json()["code"] == "SECURE_PAYLOAD_INVALID"


def test_config_with_running_job_cannot_be_deleted(client: TestClient, admin_user, sample_item):
    headers = _admin(client)
    first_id = _create_config(client, headers, "first").json()["id"]
    _create_config(client, headers, "second")
    with session_scope() as db:
        from airadar.storage.models import ResearchJob

        db.add(
            ResearchJob(
                user_id=admin_user.id,
                item_id=sample_item.id,
                question="运行中引用",
                status="searching",
                model_config_id=first_id,
                idempotency_key="running-config-job",
            )
        )
        db.commit()
    response = client.delete(f"/api/v1/admin/model-configs/{first_id}", headers=headers)
    assert response.status_code == 409
    assert "运行中" in response.json()["message"]


def test_transport_key_rotation_keeps_short_lived_challenge_valid(client: TestClient, admin_user):
    from airadar.core.transport import public_key_info, rotate_transport_key

    path = "/api/v1/auth/login"
    before = public_key_info()["kid"]
    envelope = encrypt_payload(client, "admin-password-123", purpose="login", method="POST", path=path)
    after = rotate_transport_key()
    assert after != before
    response = client.post(path, json={"username": "admin", "password_encrypted": envelope})
    assert response.status_code == 200
    assert public_key_info()["kid"] == after
    import json

    from airadar.core.config import get_settings
    from airadar.core.transport import prune_transport_keys

    with session_scope() as db:
        prune_transport_keys(db)
    keyring = json.loads(get_settings().transport_private_key_file.read_text(encoding="utf-8"))
    assert before not in keyring["keys"]
    assert after in keyring["keys"]


def test_model_config_permissions(client: TestClient, normal_user):
    assert client.get("/api/v1/admin/model-configs").status_code == 401
    payload = login(client, "alice", "alice-password-123")
    assert payload.status_code == 200
    assert client.get("/api/v1/admin/model-configs").status_code == 403


def test_connection_test_is_explicit_and_sanitized(client: TestClient, admin_user, monkeypatch):
    headers = _admin(client)
    config_id = _create_config(client, headers).json()["id"]

    async def fake_test(config, role):
        assert role == "fast"
        assert config.api_key == "sk-test-secret"
        return {"status": "failed", "error": "鉴权失败，请检查模型配置"}

    monkeypatch.setattr("airadar.api.model_config_routes.run_connection_test", fake_test)
    response = client.post(
        f"/api/v1/admin/model-configs/{config_id}/test", headers=headers, json={"role": "fast"}
    )
    assert response.status_code == 200
    assert response.json()["last_test_status"] == "failed"
    assert response.json()["last_test_error"] == "鉴权失败，请检查模型配置"
    assert "sk-test-secret" not in response.text
