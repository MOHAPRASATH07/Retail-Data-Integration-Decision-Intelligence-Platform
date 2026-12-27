"""Signed HMAC-SHA256 bearer token auth with expiry, key rotation, and token revocation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from dataclasses import dataclass


_DEFAULT_DEV_SECRET = "retail-platform-dev-secret-change-in-prod"
_REVOKED_JTIS: set[str] = set()


def _get_signing_secret() -> bytes:
    val = os.getenv("RETAIL_AUTH_SECRET", _DEFAULT_DEV_SECRET).strip()
    if not val:
        raise ValueError("RETAIL_AUTH_SECRET cannot be empty.")
    return val.encode("utf-8")


def _get_verification_secrets() -> list[bytes]:
    secrets = [_get_signing_secret()]
    prev_raw = os.getenv("RETAIL_AUTH_PREVIOUS_SECRETS", "").strip()
    if prev_raw:
        for item in prev_raw.split(","):
            cleaned = item.strip()
            if cleaned:
                secrets.append(cleaned.encode("utf-8"))
    return secrets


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


def revoke_token_jti(jti: str) -> None:
    """Revoke a token ID against replay/reuse."""
    if jti:
        _REVOKED_JTIS.add(jti)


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
    if not jti or jti in _REVOKED_JTIS:
        raise ValueError("Token revoked or missing jti")

    tenant_id = str(payload.get("tenant_id", "")).strip()
    user_id = str(payload.get("user_id", "")).strip()
    role = str(payload.get("role", "")).strip()
    if not tenant_id or not user_id or role not in {"admin", "analyst", "viewer"}:
        raise ValueError("Missing or invalid token claims")
    return AuthContext(tenant_id=tenant_id, user_id=user_id, role=role, jti=jti)
