"""
Real OAuth 2.0 + OIDC Authorization Code Flow with PKCE (S256)
--------------------------------------------------------------
Why every piece exists (Interview & Production Mastery):
1. `state` (random 32-byte token): Prevents Login CSRF attacks.
2. PKCE (`code_verifier` + `code_challenge = BASE64URL(SHA256(verifier))`):
   Prevents authorization code interception even if a redirect is leaked.
3. `HttpOnly; SameSite=Lax` signed session cookie:
   Blocks JavaScript/XSS from stealing the session token (unlike localStorage JWTs).
4. Token Version (`token_version` in DB):
   Instant server-side revocation on logout or compromise.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Optional
from urllib.parse import urlencode

import httpx

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

SESSION_COOKIE = "monktrack_session"
OAUTH_STATE_COOKIE = "monktrack_oauth_state"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def generate_pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge_S256) per RFC 7636."""
    verifier = _b64url(secrets.token_bytes(32))
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = _b64url(digest)
    return verifier, challenge


def sign_token(payload: dict, secret: str, ttl_seconds: int = 86400 * 7) -> str:
    """Create a compact HMAC-SHA256 signed token (JWT-style payload.sig)."""
    body = {**payload, "iat": int(time.time()), "exp": int(time.time()) + ttl_seconds}
    encoded = _b64url(json.dumps(body, separators=(",", ":")).encode("utf-8"))
    sig = _b64url(hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest())
    return f"{encoded}.{sig}"


def verify_token(token: str, secret: str) -> Optional[dict]:
    if not token or "." not in token:
        return None
    try:
        encoded, sig = token.split(".", 1)
        expected = _b64url(hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def build_google_auth_url(client_id: str, redirect_uri: str, state: str, code_challenge: str) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


async def exchange_google_code(
    code: str,
    code_verifier: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict:
    """Exchange Authorization Code + PKCE verifier for Google OIDC user profile."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        tok_resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
        )
        tok_resp.raise_for_status()
        tokens = tok_resp.json()
        access_token = tokens.get("access_token")
        if not access_token:
            raise ValueError("Missing access_token in Google token response")

        info_resp = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        info_resp.raise_for_status()
        return info_resp.json()


def is_google_oauth_configured() -> bool:
    return bool(os.environ.get("GOOGLE_CLIENT_ID", "").strip() and os.environ.get("GOOGLE_CLIENT_SECRET", "").strip())
