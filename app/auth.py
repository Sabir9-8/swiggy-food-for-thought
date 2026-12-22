"""OAuth 2.1 PKCE (S256) authentication & secure token management for Swiggy MCP."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import Settings, get_settings
from app.profile_store import derive_swiggy_account_key

_BEARER_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_KV_SECRET_PATTERN = re.compile(
    r"((?:access_token|refresh_token|id_token|client_secret|authorization|x-api-key|api_key|apikey|set-cookie|cookie|supabase_service_role_key)\s*[\"']?\s*[:=]\s*[\"']?)(?!\[REDACTED\])([^\"'\s&,;]+)",
    re.IGNORECASE,
)
_KNOWN_KEY_PREFIX_PATTERN = re.compile(
    r"\b(?:sb_secret_[A-Za-z0-9_\-]{12,}|AIza[A-Za-z0-9_\-]{20,}|AQ\.[A-Za-z0-9_\-\.]{20,})",
)


def redact_secrets(text: str) -> str:
    """Redact bearer tokens, headers, and known API/OAuth secret formats before logging."""
    if not text:
        return ""
    masked = _BEARER_PATTERN.sub(r"\1[REDACTED]", text)
    masked = _KV_SECRET_PATTERN.sub(r"\1[REDACTED]", masked)
    masked = _KNOWN_KEY_PREFIX_PATTERN.sub("[REDACTED]", masked)
    return masked


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 code_verifier and S256 code_challenge."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


@dataclass(slots=True)
class TokenRecord:
    access_token: str
    refresh_token: str | None = None
    expires_at: float = 0.0
    scope: str = "mcp:tools"
    token_type: str = "Bearer"
    account_key: str | None = None

    @property
    def is_expired(self) -> bool:
        return self.expires_at > 0 and time.time() >= (self.expires_at - 30)

    def to_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "scope": self.scope,
            "token_type": self.token_type,
            "account_key": self.account_key,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TokenRecord":
        return cls(
            access_token=str(data["access_token"]),
            refresh_token=data.get("refresh_token"),
            expires_at=float(data.get("expires_at", 0.0)),
            scope=str(data.get("scope", "mcp:tools")),
            token_type=str(data.get("token_type", "Bearer")),
            account_key=data.get("account_key"),
        )


class SwiggyOAuthManager:
    """Manages OAuth 2.1 PKCE state, authorization URL, code exchange, and refresh."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.token_path: Path = self.settings.token_store_path
        self.client_reg_path: Path = self.token_path.parent / "swiggy_oauth_client.json"
        self._pending_verifiers: dict[str, str] = {}
        self._shared_http_client: httpx.AsyncClient | None = None

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._shared_http_client is None or self._shared_http_client.is_closed:
            self._shared_http_client = httpx.AsyncClient(
                timeout=15.0,
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return self._shared_http_client

    async def aclose(self) -> None:
        if self._shared_http_client is not None and not self._shared_http_client.is_closed:
            await self._shared_http_client.aclose()

    def _load_registered_client_id(self) -> str | None:
        if not self.client_reg_path.exists():
            return None
        try:
            data = json.loads(self.client_reg_path.read_text(encoding="utf-8"))
            if data.get("redirect_uri") == self.settings.swiggy_oauth_redirect_uri and data.get("client_id"):
                return str(data["client_id"])
        except Exception:
            return None
        return None

    def _active_client_id(self) -> str:
        return self._load_registered_client_id() or self.settings.swiggy_oauth_client_id

    async def ensure_registered_client(self, client: httpx.AsyncClient | None = None) -> str:
        """Dynamically register an OAuth 2.1 public client (RFC 7591) if supported."""
        saved = self._load_registered_client_id()
        if saved:
            return saved
        if self.settings.use_mock_mcp:
            return self.settings.swiggy_oauth_client_id

        http = client or self._get_http_client()
        try:
            meta = await self.discover_metadata(http)
            reg_url = meta.get("registration_endpoint")
            if not reg_url:
                return self.settings.swiggy_oauth_client_id

            resp = await http.post(
                reg_url,
                json={
                    "client_name": "Swiggy Food for Thought 2.0",
                    "redirect_uris": [self.settings.swiggy_oauth_redirect_uri],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "scope": self.settings.swiggy_oauth_scope,
                    "token_endpoint_auth_method": "none",
                },
            )
            resp.raise_for_status()
            body = resp.json()
            client_id = str(body.get("client_id") or "").strip()
            if not client_id:
                return self.settings.swiggy_oauth_client_id
            self._write_secure_json(
                self.client_reg_path,
                {
                    "client_id": client_id,
                    "redirect_uri": self.settings.swiggy_oauth_redirect_uri,
                },
            )
            return client_id
        except Exception:
            return self.settings.swiggy_oauth_client_id

    def _write_secure_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(path, 0o600)

    def save_token(self, token: TokenRecord) -> None:
        self._write_secure_json(self.token_path, token.to_dict())

    def load_token(self) -> TokenRecord | None:
        if not self.token_path.exists():
            return None
        try:
            data = json.loads(self.token_path.read_text(encoding="utf-8"))
            if "access_token" not in data:
                return None
            return TokenRecord.from_dict(data)
        except Exception:
            return None

    def clear_token(self) -> None:
        if self.token_path.exists():
            self.token_path.unlink()

    def build_authorization_url(
        self,
        state: str | None = None,
        client_id: str | None = None,
    ) -> dict[str, str]:
        verifier, challenge = generate_pkce_pair()
        oauth_state = state or secrets.token_urlsafe(24)
        self._pending_verifiers[oauth_state] = verifier
        params = {
            "response_type": "code",
            "client_id": client_id or self._active_client_id(),
            "redirect_uri": self.settings.swiggy_oauth_redirect_uri,
            "scope": self.settings.swiggy_oauth_scope,
            "state": oauth_state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return {
            "authorization_url": f"{self.settings.swiggy_oauth_auth_url}?{urlencode(params)}",
            "state": oauth_state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }

    async def discover_metadata(self, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
        """Discover OAuth 2.1 metadata document if hosted by Swiggy MCP."""
        base = self.settings.swiggy_oauth_auth_url.split("/auth/")[0]
        url = f"{base}/.well-known/oauth-authorization-server"
        owns_client = client is None
        http = client or httpx.AsyncClient(timeout=10.0)
        try:
            resp = await http.get(url)
            resp.raise_for_status()
            return resp.json()
        finally:
            if owns_client:
                await http.aclose()

    async def exchange_code(
        self,
        code: str,
        state: str,
        client: httpx.AsyncClient | None = None,
    ) -> TokenRecord:
        verifier = self._pending_verifiers.pop(state, None)
        if not verifier:
            raise ValueError("Invalid or expired OAuth state parameter.")

        http = client or self._get_http_client()
        try:
            resp = await http.post(
                self.settings.swiggy_oauth_token_url,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.settings.swiggy_oauth_redirect_uri,
                    "client_id": self._active_client_id(),
                    "code_verifier": verifier,
                },
            )
            resp.raise_for_status()
            body = resp.json()
            expires_in = float(body.get("expires_in", 3600))
            raw_uid = body.get("user_id") or body.get("sub") or body.get("phone_number") or body.get("mobile")
            acct_key = derive_swiggy_account_key(
                user_id=str(raw_uid) if raw_uid else None,
                access_token=str(body["access_token"]),
                secret=self.settings.profile_hash_secret or None,
            )
            record = TokenRecord(
                access_token=str(body["access_token"]),
                refresh_token=body.get("refresh_token"),
                expires_at=time.time() + expires_in,
                scope=str(body.get("scope", self.settings.swiggy_oauth_scope)),
                token_type=str(body.get("token_type", "Bearer")),
                account_key=acct_key,
            )
            self.save_token(record)
            return record
        except httpx.HTTPStatusError as exc:
            safe_body = redact_secrets(exc.response.text)
            raise RuntimeError(f"OAuth token exchange failed ({exc.response.status_code}): {safe_body}") from None

    async def refresh_access_token(self, client: httpx.AsyncClient | None = None) -> TokenRecord:
        current = self.load_token()
        if not current or not current.refresh_token:
            raise PermissionError("No refresh token available. Please re-authenticate with Swiggy.")

        owns_client = client is None
        http = client or httpx.AsyncClient(timeout=15.0)
        try:
            resp = await http.post(
                self.settings.swiggy_oauth_token_url,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": current.refresh_token,
                    "client_id": self._active_client_id(),
                },
            )
            resp.raise_for_status()
            body = resp.json()
            expires_in = float(body.get("expires_in", 3600))
            acct_key = current.account_key or derive_swiggy_account_key(
                access_token=str(body["access_token"]),
                secret=self.settings.profile_hash_secret or None,
            )
            updated = TokenRecord(
                access_token=str(body["access_token"]),
                refresh_token=body.get("refresh_token") or current.refresh_token,
                expires_at=time.time() + expires_in,
                scope=str(body.get("scope", current.scope)),
                token_type=str(body.get("token_type", "Bearer")),
                account_key=acct_key,
            )
            self.save_token(updated)
            return updated
        except httpx.HTTPStatusError as exc:
            safe_body = redact_secrets(exc.response.text)
            raise PermissionError(f"OAuth token refresh failed ({exc.response.status_code}): {safe_body}") from None
        finally:
            if owns_client:
                await http.aclose()

    def is_authenticated(self) -> bool:
        tok = self.load_token()
        return tok is not None and bool(tok.access_token) and (not tok.is_expired or bool(tok.refresh_token))

    def status(self) -> dict[str, Any]:
        tok = self.load_token()
        if not tok:
            return {"authenticated": False, "expired": False, "scope": None, "account_key": None}
        acct_key = tok.account_key
        if not acct_key and tok.access_token:
            acct_key = derive_swiggy_account_key(
                access_token=tok.access_token,
                secret=self.settings.profile_hash_secret or None,
            )
        return {
            "authenticated": bool(tok.access_token) and (not tok.is_expired or bool(tok.refresh_token)),
            "expired": tok.is_expired,
            "scope": tok.scope,
            "has_refresh_token": bool(tok.refresh_token),
            "account_key": acct_key,
        }
