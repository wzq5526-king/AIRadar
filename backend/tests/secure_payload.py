"""测试用 SealedBox 客户端；只在测试进程中接触明文。"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from nacl.public import PublicKey, SealedBox


def encrypt_payload(
    client: TestClient,
    secret: str,
    *,
    purpose: str,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    challenge_id: str | None = None,
    ciphertext_override: str | None = None,
) -> dict[str, str]:
    response = client.post(
        "/api/v1/security/challenges", json={"purpose": purpose}, headers=headers or {}
    )
    assert response.status_code == 201, response.text
    challenge = response.json()
    challenge_id = challenge_id or challenge["challenge_id"]
    plaintext = json.dumps(
        {
            "secret": secret,
            "purpose": purpose,
            "challenge_id": challenge_id,
            "method": method,
            "path": path,
            "client_time": datetime.now(UTC).isoformat(),
        },
        separators=(",", ":"),
    ).encode()
    ciphertext = SealedBox(PublicKey(base64.b64decode(challenge["public_key"]))).encrypt(plaintext)
    encoded = base64.urlsafe_b64encode(ciphertext).decode().rstrip("=")
    return {
        "kid": challenge["kid"],
        "challenge_id": challenge_id,
        "ciphertext": ciphertext_override or encoded,
    }


def login(client: TestClient, username: str, password: str):
    path = "/api/v1/auth/login"
    envelope = encrypt_payload(client, password, purpose="login", method="POST", path=path)
    return client.post(path, json={"username": username, "password_encrypted": envelope})
