"""认证、会话与用户隔离测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from airadar.storage.db import session_scope
from airadar.storage.models import LearningCard, ResearchJob
from tests.secure_payload import login


def _login(client: TestClient, username: str, password: str):
    response = login(client, username, password)
    assert response.status_code == 200, response.text
    return response.json()


def test_login_and_me(client: TestClient, admin_user):
    payload = _login(client, "admin", "admin-password-123")
    assert payload["user"]["username"] == "admin"
    assert payload["user"]["role"] == "admin"
    assert payload["quota"]["unlimited"] is True
    assert payload["csrf_token"]

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["username"] == "admin"


def test_login_with_wrong_password(client: TestClient, admin_user):
    response = login(client, "admin", "wrong-password")
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_CREDENTIALS"


def test_login_rejects_plaintext_password(client: TestClient, admin_user):
    response = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "admin-password-123"}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_challenge_endpoint_is_rate_limited(client: TestClient):
    for _ in range(20):
        response = client.post("/api/v1/security/challenges", json={"purpose": "login"})
        assert response.status_code == 201
    response = client.post("/api/v1/security/challenges", json={"purpose": "login"})
    assert response.status_code == 429


def test_protected_endpoint_requires_login(client: TestClient):
    response = client.get("/api/v1/items")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_REQUIRED"


def test_admin_only_endpoints_reject_normal_user(client: TestClient, normal_user):
    _login(client, "alice", "alice-password-123")
    response = client.get("/api/v1/admin/users")
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_admin_can_create_and_disable_user(client: TestClient, admin_user):
    payload = _login(client, "admin", "admin-password-123")
    headers = {"X-CSRF-Token": payload["csrf_token"]}
    created = client.post(
        "/api/v1/admin/users",
        json={"username": "carol", "password": "carol-pass-123"},
        headers=headers,
    )
    assert created.status_code == 201
    user_id = created.json()["id"]

    disabled = client.patch(
        f"/api/v1/admin/users/{user_id}", json={"status": "disabled"}, headers=headers
    )
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "disabled"


def test_disabled_user_session_is_revoked(client: TestClient, admin_user):
    admin_payload = _login(client, "admin", "admin-password-123")
    admin_headers = {"X-CSRF-Token": admin_payload["csrf_token"]}
    created = client.post(
        "/api/v1/admin/users",
        json={"username": "dave", "password": "dave-pass-1234"},
        headers=admin_headers,
    )
    user_id = created.json()["id"]

    client.post("/api/v1/auth/logout")
    dave_payload = _login(client, "dave", "dave-pass-1234")
    dave_headers = {"X-CSRF-Token": dave_payload["csrf_token"]}
    assert client.get("/api/v1/items").status_code == 200

    client.post("/api/v1/auth/logout", headers=dave_headers)
    _login(client, "admin", "admin-password-123")
    admin_headers = {"X-CSRF-Token": _login(client, "admin", "admin-password-123")["csrf_token"]}
    client.patch(
        f"/api/v1/admin/users/{user_id}", json={"status": "disabled"}, headers=admin_headers
    )

    client.post("/api/v1/auth/logout", headers=admin_headers)
    response = login(client, "dave", "dave-pass-1234")
    assert response.status_code == 403
    assert response.json()["code"] == "ACCOUNT_DISABLED"


def test_users_cannot_read_each_others_cards(
    client: TestClient, normal_user, second_user, sample_item
):
    with session_scope() as db:
        card = LearningCard(
            user_id=normal_user.id,
            item_id=sample_item.id,
            status="ready",
            goals=["私密目标"],
            idempotency_key="test-key-alice",
        )
        db.add(card)
        db.flush()
        card_id = card.id

    _login(client, "bob", "bob-password-123")
    response = client.get(f"/api/v1/learning-cards/{card_id}")
    # 越权统一返回 RESOURCE_NOT_FOUND，避免泄露对象是否存在
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"


def test_users_cannot_read_each_others_jobs(
    client: TestClient, normal_user, second_user, sample_item
):
    with session_scope() as db:
        job = ResearchJob(
            user_id=normal_user.id,
            item_id=sample_item.id,
            question="私密问题",
            mode="standard",
            status="queued",
            idempotency_key="test-job-alice",
        )
        db.add(job)
        db.flush()
        job_id = job.id

    _login(client, "bob", "bob-password-123")
    response = client.get(f"/api/v1/research-jobs/{job_id}")
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"


def test_csrf_required_for_state_changing_requests(client: TestClient, admin_user):
    _login(client, "admin", "admin-password-123")
    response = client.post(
        "/api/v1/admin/users", json={"username": "eve", "password": "eve-pass-12345"}
    )
    # 缺少 CSRF Header 必须被拒绝
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
