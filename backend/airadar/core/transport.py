"""一次性挑战与 libsodium SealedBox 字段级安全传输。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, SealedBox
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.api.schemas import SecretEnvelope
from airadar.core.config import get_settings
from airadar.core.errors import SecurePayloadInvalid
from airadar.storage.models import TransportChallenge

_SECURITY_NOTICE = (
    "SealedBox 仅保护指定字段，不等同 HTTPS；纯 HTTP 仅限受控内网、VPN 或临时内测。"
)


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _challenge_hash(challenge_id: str) -> str:
    return hashlib.sha256(challenge_id.encode()).hexdigest()


def _write_keyring(path: Path, keyring: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(keyring), encoding="utf-8")
    with contextlib_suppress_oserror():
        os.chmod(temporary, 0o600)
    temporary.replace(path)
    with contextlib_suppress_oserror():
        os.chmod(path, 0o600)


class contextlib_suppress_oserror:
    """Windows 对 POSIX 权限支持有限；部署检查仍会验证实际权限。"""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return exc_type is not None and issubclass(exc_type, OSError)


def _load_keyring() -> tuple[dict, str, PrivateKey]:
    path = get_settings().transport_private_key_file
    if path.exists():
        keyring = json.loads(path.read_text(encoding="utf-8"))
    else:
        private = PrivateKey.generate()
        encoded = base64.b64encode(bytes(private)).decode()
        kid = hashlib.sha256(bytes(private.public_key)).hexdigest()[:16]
        keyring = {"active_kid": kid, "keys": {kid: encoded}}
        _write_keyring(path, keyring)
    active_kid = str(keyring["active_kid"])
    private = PrivateKey(base64.b64decode(keyring["keys"][active_kid]))
    return keyring, active_kid, private


def public_key_info() -> dict[str, str]:
    _, kid, private = _load_keyring()
    public = bytes(private.public_key)
    return {
        "kid": kid,
        "public_key": base64.b64encode(public).decode(),
        "public_key_fingerprint": hashlib.sha256(public).hexdigest(),
    }


def create_challenge(db: Session, purpose: str) -> dict:
    settings = get_settings()
    info = public_key_info()
    challenge_id = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.transport_challenge_ttl_seconds)
    db.add(
        TransportChallenge(
            kid=info["kid"],
            challenge_hash=_challenge_hash(challenge_id),
            purpose=purpose,
            expires_at=expires_at,
        )
    )
    db.flush()
    return {**info, "challenge_id": challenge_id, "expires_at": expires_at, "security_notice": _SECURITY_NOTICE}


def decrypt_payload(
    db: Session,
    envelope: SecretEnvelope,
    *,
    purpose: str,
    method: str,
    path: str,
) -> str:
    """消费挑战并解密。所有失败使用统一错误，且已存在挑战不可重放。"""
    invalid = SecurePayloadInvalid("安全载荷无效或已过期")
    challenge = db.execute(
        select(TransportChallenge).where(
            TransportChallenge.challenge_hash == _challenge_hash(envelope.challenge_id)
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if challenge is None:
        raise invalid
    expires_at = challenge.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if challenge.used_at is not None or expires_at <= now:
        raise invalid
    challenge.used_at = now
    db.commit()
    if challenge.kid != envelope.kid or challenge.purpose != purpose:
        raise invalid
    try:
        keyring, _, _ = _load_keyring()
        private = PrivateKey(base64.b64decode(keyring["keys"][envelope.kid]))
        plaintext = SealedBox(private).decrypt(_b64url_decode(envelope.ciphertext))
        payload = json.loads(plaintext.decode("utf-8"))
    except (KeyError, ValueError, TypeError, UnicodeError, json.JSONDecodeError, CryptoError) as exc:
        raise invalid from exc
    if not isinstance(payload, dict) or any(
        (
            payload.get("purpose") != purpose,
            payload.get("challenge_id") != envelope.challenge_id,
            payload.get("method") != method.upper(),
            payload.get("path") != path,
        )
    ):
        raise invalid
    secret = payload.get("secret")
    if not isinstance(secret, str) or not secret or len(secret) > 4096:
        raise invalid
    return secret


def rotate_transport_key() -> str:
    """轮换 active_kid；旧私钥保留用于短期挑战过渡，清理由运维命令执行。"""
    keyring, _, _ = _load_keyring()
    private = PrivateKey.generate()
    kid = hashlib.sha256(bytes(private.public_key)).hexdigest()[:16]
    keyring["keys"][kid] = base64.b64encode(bytes(private)).decode()
    keyring["active_kid"] = kid
    _write_keyring(get_settings().transport_private_key_file, keyring)
    return kid


def prune_transport_keys(db: Session) -> int:
    """删除已没有未过期、未使用挑战的旧私钥。"""
    keyring, active_kid, _ = _load_keyring()
    now = datetime.now(UTC)
    challenges = db.execute(
        select(TransportChallenge).where(TransportChallenge.used_at.is_(None))
    ).scalars().all()
    retain = {
        challenge.kid
        for challenge in challenges
        if (challenge.expires_at if challenge.expires_at.tzinfo else challenge.expires_at.replace(tzinfo=UTC)) > now
    }
    removable = [kid for kid in keyring["keys"] if kid != active_kid and kid not in retain]
    for kid in removable:
        del keyring["keys"][kid]
    if removable:
        _write_keyring(get_settings().transport_private_key_file, keyring)
    return len(removable)

