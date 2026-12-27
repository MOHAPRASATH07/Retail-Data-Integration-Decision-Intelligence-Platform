"""Signed HMAC-SHA256 bearer token auth with expiry, key rotation, and pluggable revocation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

_EPHEMERAL_DEV_SECRET = secrets.token_urlsafe(32)
_REVOKED_JTIS: set[str] = set()
_REVOKE_STORE: Callable[[str, str | None, int], None] | None = None
_REVOKE_CHECK: Callable[[str], bool] | None = None


def set_revocation_backend(
    store_fn: Callable[[str, str | None, int], None] | None,
    check_fn: Callable[[str], bool] | None,
) -> None:
    """Attach persistent token revocation callbacks (e.g., PostgreSQL meta_revoked_tokens)."""
    global _REVOKE_STORE, _REVOKE_CHECK
    _REVOKE_STORE = store_fn
    _REVOKE_CHECK = check_fn


def _get_signing_secret() -> bytes:
    env_val = os.getenv("RETAIL_AUTH_SECRET", "").strip()
    if env_val:
        return env_val.encode("utf-8")
    if os.getenv("RETAIL_ENV", "development").lower() == "production":
        raise ValueError("RETAIL_AUTH_SECRET must be set when RETAIL_ENV=production.")
    return _EPHEMERAL_DEV_SECRET.encode("utf-8")


def _get_verification_secrets() -> list[bytes]:
    all_secrets = [_get_signing_secret()]
    prev_raw = os.getenv("RETAIL_AUTH_PREVIOUS_SECRETS", "").strip()
    if prev_raw:
        for item in prev_raw.split(","):
            cleaned = item.strip()
            if cleaned:
                all_secrets.append(cleaned.encode("utf-8"))
    return all_secrets


@dataclass(frozen=True)
class AuthContext:
    tenant_id: str
    user_id: str
    role: str  # 'admin' | 'analyst' | 'viewer'
    jti: str


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii"))


def revoke_token_jti(jti: str, tenant_id: str | None = None, expires_at: int | None = None) -> None:
    """Revoke a token ID against replay/reuse (persisted when backend is configured)."""
    if not jti:
        return
    _REVOKED_JTIS.add(jti)
    if _REVOKE_STORE is not None:
        exp = expires_at if expires_at is not None else int(time.time()) + 3600
        _REVOKE_STORE(jti, tenant_id, exp)


def clear_revoked_tokens() -> None:
    """Clear in-memory revocation set (for isolated tests)."""
    _REVOKED_JTIS.clear()


def issue_token(
    tenant_id: str,
    user_id: str = "dev_user",
    role: str = "analyst",
    ttl_seconds: int = 3600,
) -> str:
    """Issue a signed HMAC-SHA256 bearer token binding tenant_id, user_id, role, jti, and exp."""
    if role not in {"admin", "analyst", "viewer"}:
        raise ValueError(f"Invalid role '{role}'")
    if not tenant_id or not tenant_id.strip():
        raise ValueError("tenant_id cannot be empty")
    now = int(time.time())
    payload = {
        "tenant_id": tenant_id.strip(),
        "user_id": user_id.strip(),
        "role": role,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    body = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64url_encode(hmac.new(_get_signing_secret(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_token(token: str) -> AuthContext:
    """Verify HMAC signature (supporting rotated previous keys), expiry, and revocation status."""
    parts = token.strip().split(".")
    if len(parts) != 2:
        raise ValueError("Malformed bearer token")
    body, sig = parts

    valid_sig = False
    for secret in _get_verification_secrets():
        expected_sig = _b64url_encode(hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest())
        if hmac.compare_digest(sig, expected_sig):
            valid_sig = True
            break
    if not valid_sig:
        raise ValueError("Invalid token signature")

    payload = json.loads(_b64url_decode(body).decode("utf-8"))
    if int(payload.get("exp", 0)) < int(time.time()):
        raise ValueError("Token expired")

    jti = str(payload.get("jti", "")).strip()
    is_revoked = (not jti) or (jti in _REVOKED_JTIS) or (_REVOKE_CHECK is not None and _REVOKE_CHECK(jti))
    if is_revoked:
        raise ValueError("Token revoked or missing jti")

    tenant_id = str(payload.get("tenant_id", "")).strip()
    user_id = str(payload.get("user_id", "")).strip()
    role = str(payload.get("role", "")).strip()
    if not tenant_id or not user_id or role not in {"admin", "analyst", "viewer"}:
        raise ValueError("Missing or invalid token claims")
    return AuthContext(tenant_id=tenant_id, user_id=user_id, role=role, jti=jti)
