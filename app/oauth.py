from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from app.profile_store import derive_swiggy_account_key


class OAuthError(RuntimeError):
    """Sanitized OAuth 2.1 PKCE error (never includes raw tokens or verifiers)."""


class OAuth2PKCEClient:
    """OAuth 2.1 + PKCE client with RFC 8414/9728 discovery, DCR, and refresh rotation."""

    def __init__(
        self,
        client_id: str | None = None,
        redirect_uri: str | None = None,
        token_path: Path | str | None = None,
        scope: str | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.client_id = (
            client_id
            if client_id is not None
            else os.getenv("SWIGGY_OAUTH_CLIENT_ID", "").strip()
        )
        self.redirect_uri = redirect_uri or os.getenv(
            "SWIGGY_OAUTH_REDIRECT_URI", "http://localhost:8000/oauth/callback"
        )
        raw_path = token_path if token_path is not None else os.getenv(
            "SWIGGY_OAUTH_TOKEN_PATH", ".tokens/swiggy_tokens.json"
        )
        self.token_path: Path | None = Path(raw_path) if raw_path else None
        self.scope = scope or os.getenv("SWIGGY_OAUTH_SCOPES", "mcp:tools")
        self.http_transport = http_transport
        self._memory_store: dict[str, Any] = {}

    @staticmethod
    def generate_pkce_pair() -> tuple[str, str]:
        verifier = (
            base64.urlsafe_b64encode(secrets.token_bytes(32))
            .rstrip(b"=")
            .decode("ascii")
        )
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def _make_http_client(self) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {"timeout": 15.0}
        if self.http_transport is not None:
            kwargs["transport"] = self.http_transport
        return httpx.AsyncClient(**kwargs)

    # ---- private storage (0o600 file or in-memory fallback) ---------------
    def _read_store(self) -> dict[str, Any]:
        if self.token_path is None:
            return dict(self._memory_store)
        if not self.token_path.exists():
            return {}
        try:
            return json.loads(self.token_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _write_store(self, data: dict[str, Any]) -> None:
        if self.token_path is None:
            self._memory_store = data
            return
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(self.token_path, 0o600)
        except OSError:
            pass

    def _patch_store(self, patch: dict[str, Any]) -> None:
        current = self._read_store()
        current.update(patch)
        self._write_store(current)

    # ---- discovery & dynamic client registration --------------------------
    async def discover_metadata(self, resource_url: str) -> dict[str, Any]:
        """Discover OAuth 2.1 authorization & token endpoints for an MCP server."""
        explicit_auth = os.getenv("SWIGGY_OAUTH_AUTH_URL", "").strip()
        explicit_token = os.getenv("SWIGGY_OAUTH_TOKEN_URL", "").strip()
        if explicit_auth and explicit_token:
            return {
                "authorization_endpoint": explicit_auth,
                "token_endpoint": explicit_token,
                "registration_endpoint": os.getenv("SWIGGY_OAUTH_REGISTER_URL", "").strip() or None,
            }

        parsed = urlparse(resource_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        path = parsed.path.rstrip("/")

        async with self._make_http_client() as client:
            auth_server_base = origin
            prm_candidates = []
            if path:
                prm_candidates.append(f"{origin}/.well-known/oauth-protected-resource{path}")
                prm_candidates.append(f"{origin}{path}/.well-known/oauth-protected-resource")
            prm_candidates.append(f"{origin}/.well-known/oauth-protected-resource")

            for prm_url in prm_candidates:
                resp = await client.get(prm_url)
                if resp.status_code == 200:
                    prm_data = resp.json()
                    servers = prm_data.get("authorization_servers") or []
                    if servers:
                        auth_server_base = str(servers[0]).rstrip("/")
                    break

            as_parsed = urlparse(auth_server_base)
            as_origin = f"{as_parsed.scheme}://{as_parsed.netloc}"
            as_path = as_parsed.path.rstrip("/")

            # RFC 8414 Section 3: insert /.well-known/* between origin and path
            as_candidates: list[str] = []
            if as_path:
                as_candidates.append(f"{as_origin}/.well-known/oauth-authorization-server{as_path}")
                as_candidates.append(f"{as_origin}/.well-known/openid-configuration{as_path}")
            as_candidates.extend(
                [
                    f"{as_origin}/.well-known/oauth-authorization-server",
                    f"{as_origin}/.well-known/openid-configuration",
                ]
            )
            if as_path:
                as_candidates.append(f"{as_origin}{as_path}/.well-known/oauth-authorization-server")
                as_candidates.append(f"{as_origin}{as_path}/.well-known/openid-configuration")

            for as_url in as_candidates:
                resp = await client.get(as_url)
                if resp.status_code == 200:
                    meta = resp.json()
                    if "authorization_endpoint" in meta and "token_endpoint" in meta:
                        return meta

        raise OAuthError(
            f"OAuth metadata discovery failed for {origin}; configure SWIGGY_OAUTH_AUTH_URL and SWIGGY_OAUTH_TOKEN_URL."
        )

    async def ensure_client_id(self, metadata: dict[str, Any]) -> str:
        """Return configured/saved client_id or perform Dynamic Client Registration (public PKCE)."""
        if self.client_id:
            return self.client_id

        store = self._read_store()
        saved_client = store.get("client_registration") or {}
        if saved_client.get("client_id"):
            return str(saved_client["client_id"])

        reg_url = metadata.get("registration_endpoint")
        if not reg_url:
            raise OAuthError(
                "No SWIGGY_OAUTH_CLIENT_ID configured and authorization server provides no registration_endpoint."
            )

        reg_payload = {
            "client_name": "Swiggy Food for Thought 2.0",
            "redirect_uris": [self.redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": self.scope,
        }
        async with self._make_http_client() as client:
            resp = await client.post(str(reg_url), json=reg_payload)
        if resp.status_code not in {200, 201}:
            raise OAuthError(f"Dynamic client registration failed with HTTP {resp.status_code}.")

        info = resp.json()
        cid = info.get("client_id")
        if not cid:
            raise OAuthError("Dynamic client registration response missing client_id.")
        self._patch_store({"client_registration": {"client_id": cid}})
        return str(cid)

    # ---- authorization code flow ------------------------------------------
    async def start_authorization(
        self,
        resource_url: str,
        channel: str = "default",
    ) -> dict[str, str]:
        """Discover endpoints, persist PKCE verifier & CSRF state, and build auth URL."""
        metadata = await self.discover_metadata(resource_url)
        client_id = await self.ensure_client_id(metadata)
        verifier, challenge = self.generate_pkce_pair()
        state = secrets.token_urlsafe(24)

        self._patch_store(
            {
                "oauth_meta": {
                    "authorization_endpoint": metadata["authorization_endpoint"],
                    "token_endpoint": metadata["token_endpoint"],
                    "client_id": client_id,
                },
                "pending_auth": {
                    "state": state,
                    "code_verifier": verifier,
                    "channel": channel,
                    "token_endpoint": metadata["token_endpoint"],
                    "client_id": client_id,
                    "redirect_uri": self.redirect_uri,
                    "created_at": time.time(),
                },
            }
        )

        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": self.redirect_uri,
            "scope": self.scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        auth_url = f"{metadata['authorization_endpoint']}?{urlencode(params)}"
        return {
            "authorization_url": auth_url,
            "state": state,
            "redirect_uri": self.redirect_uri,
            "channel": channel,
        }

    async def exchange_code(self, code: str, state: str) -> dict[str, Any]:
        """Validate CSRF state and exchange authorization code + PKCE verifier for tokens."""
        store = self._read_store()
        pending = store.get("pending_auth")
        if not pending or not pending.get("state") or not pending.get("code_verifier"):
            raise OAuthError("No pending OAuth login session found. Start from /oauth/login.")

        expected_state = str(pending["state"])
        if not state or not secrets.compare_digest(state, expected_state):
            raise OAuthError("Invalid OAuth state parameter; possible CSRF or stale session.")

        form_data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": str(pending["redirect_uri"]),
            "client_id": str(pending["client_id"]),
            "code_verifier": str(pending["code_verifier"]),
        }
        token_endpoint = str(pending["token_endpoint"])
        channel = str(pending.get("channel") or "default")

        async with self._make_http_client() as client:
            resp = await client.post(
                token_endpoint,
                data=form_data,
                headers={"Accept": "application/json"},
            )

        # Consume pending PKCE session immediately regardless of outcome
        store.pop("pending_auth", None)
        self._write_store(store)

        if resp.status_code != 200:
            raise OAuthError(f"OAuth token exchange failed with HTTP {resp.status_code}.")

        token_payload = resp.json()
        if not token_payload.get("access_token"):
            raise OAuthError("OAuth token response missing access_token.")

        saved_record = self._persist_token_payload(
            channel=channel,
            payload=token_payload,
            token_endpoint=token_endpoint,
            client_id=str(pending["client_id"]),
        )
        return {
            "authenticated": True,
            "channel": channel,
            "scope": saved_record.get("scope"),
            "expires_at": saved_record.get("expires_at"),
            "has_refresh_token": bool(saved_record.get("refresh_token")),
            "account_key": saved_record.get("account_key"),
        }

    def _persist_token_payload(
        self,
        channel: str,
        payload: dict[str, Any],
        token_endpoint: str | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        store = self._read_store()
        tokens_map = store.get("tokens") or {}
        existing_rec = tokens_map.get(channel) or tokens_map.get("default") or {}
        existing_key = (
            existing_rec.get("account_key") if isinstance(existing_rec, dict) else None
        )
        raw_user_id = (
            payload.get("user_id")
            or payload.get("sub")
            or payload.get("phone_number")
            or payload.get("mobile")
        )
        account_key = (
            str(payload["account_key"])
            if payload.get("account_key")
            else str(existing_key)
            if existing_key
            else derive_swiggy_account_key(
                user_id=str(raw_user_id) if raw_user_id else None,
                access_token=str(payload["access_token"]),
            )
        )

        expires_in = payload.get("expires_in")
        expires_at = (
            round(time.time() + float(expires_in), 2)
            if expires_in is not None
            else payload.get("expires_at")
        )
        record = {
            "access_token": str(payload["access_token"]),
            "token_type": str(payload.get("token_type", "Bearer")),
            "refresh_token": payload.get("refresh_token"),
            "scope": payload.get("scope", self.scope),
            "expires_at": expires_at,
            "token_endpoint": token_endpoint,
            "client_id": client_id,
            "account_key": account_key,
        }
        tokens_map[channel] = record
        # Swiggy MCP servers (/im and /food) share a user OAuth session; mirror to "default"
        tokens_map["default"] = record
        store["tokens"] = tokens_map
        self._write_store(store)
        return record

    def save_tokens(self, channel: str, payload: dict[str, Any]) -> None:
        self._persist_token_payload(
            channel=channel,
            payload=payload,
            token_endpoint=payload.get("token_endpoint"),
            client_id=payload.get("client_id") or self.client_id or None,
        )

    def _get_token_record(self, channel: str = "default") -> dict[str, Any] | None:
        store = self._read_store()
        tokens_map = store.get("tokens") or {}
        record = tokens_map.get(channel) or tokens_map.get("default")
        if record:
            return record
        # Backwards compatibility with earlier flat channel dict format
        legacy = store.get(channel) or store.get("default")
        if isinstance(legacy, dict) and legacy.get("access_token"):
            return legacy
        return None

    def clear_tokens(self, channel: str | None = None) -> None:
        store = self._read_store()
        if channel is None:
            store.pop("tokens", None)
            for ch in ("instamart", "food", "default"):
                store.pop(ch, None)
        else:
            tokens_map = store.get("tokens") or {}
            tokens_map.pop(channel, None)
            store["tokens"] = tokens_map
            store.pop(channel, None)
        self._write_store(store)

    def has_tokens(self, channel: str = "default") -> bool:
        if os.getenv("SWIGGY_MCP_BEARER_TOKEN", "").strip():
            return True
        rec = self._get_token_record(channel)
        return bool(rec and rec.get("access_token"))

    def status_summary(self, channel: str = "default") -> dict[str, Any]:
        """Return safe auth metadata without exposing raw token secrets."""
        env_token = bool(os.getenv("SWIGGY_MCP_BEARER_TOKEN", "").strip())
        rec = self._get_token_record(channel)
        if env_token:
            return {
                "authenticated": True,
                "source": "env_bearer",
                "has_refresh_token": False,
                "expires_at": None,
                "scope": self.scope,
                "account_key": derive_swiggy_account_key(
                    access_token=os.getenv("SWIGGY_MCP_BEARER_TOKEN", "").strip()
                ),
            }
        if not rec or not rec.get("access_token"):
            return {
                "authenticated": False,
                "source": None,
                "has_refresh_token": False,
                "expires_at": None,
                "scope": None,
                "account_key": None,
            }
        return {
            "authenticated": True,
            "source": "token_store",
            "has_refresh_token": bool(rec.get("refresh_token")),
            "expires_at": rec.get("expires_at"),
            "scope": rec.get("scope"),
            "account_key": rec.get("account_key")
            or derive_swiggy_account_key(access_token=str(rec["access_token"])),
        }

    # ---- refresh & access token retrieval ---------------------------------
    @staticmethod
    def _is_expired(record: dict[str, Any], leeway_sec: float = 60.0) -> bool:
        exp = record.get("expires_at")
        if exp is None:
            return False
        return time.time() >= (float(exp) - leeway_sec)

    async def refresh_access_token(self, channel: str = "default") -> str | None:
        """Refresh an expired/rejected access token using refresh_token rotation."""
        rec = self._get_token_record(channel)
        if not rec or not rec.get("refresh_token"):
            return None

        store = self._read_store()
        oauth_meta = store.get("oauth_meta") or {}
        token_endpoint = (
            rec.get("token_endpoint")
            or oauth_meta.get("token_endpoint")
            or os.getenv("SWIGGY_OAUTH_TOKEN_URL", "").strip()
        )
        client_id = (
            rec.get("client_id")
            or oauth_meta.get("client_id")
            or self.client_id
            or (store.get("client_registration") or {}).get("client_id")
        )
        if not token_endpoint or not client_id:
            return None

        form_data = {
            "grant_type": "refresh_token",
            "refresh_token": str(rec["refresh_token"]),
            "client_id": str(client_id),
        }
        async with self._make_http_client() as client:
            resp = await client.post(
                str(token_endpoint),
                data=form_data,
                headers={"Accept": "application/json"},
            )

        if resp.status_code != 200:
            self.clear_tokens()
            raise OAuthError(f"OAuth token refresh failed with HTTP {resp.status_code}.")

        new_payload = resp.json()
        if not new_payload.get("access_token"):
            self.clear_tokens()
            raise OAuthError("OAuth refresh response missing access_token.")

        # Preserve old refresh_token if server did not rotate it
        if not new_payload.get("refresh_token"):
            new_payload["refresh_token"] = rec["refresh_token"]

        saved = self._persist_token_payload(
            channel=channel,
            payload=new_payload,
            token_endpoint=str(token_endpoint),
            client_id=str(client_id),
        )
        return str(saved["access_token"])

    def load_access_token(self, channel: str = "default") -> str | None:
        env_token = os.getenv("SWIGGY_MCP_BEARER_TOKEN", "").strip()
        if env_token:
            return env_token
        rec = self._get_token_record(channel)
        if not rec:
            return None
        token = rec.get("access_token")
        return str(token) if token else None

    async def get_valid_access_token(
        self,
        channel: str = "default",
        force_refresh: bool = False,
    ) -> str | None:
        env_token = os.getenv("SWIGGY_MCP_BEARER_TOKEN", "").strip()
        if env_token:
            return env_token

        rec = self._get_token_record(channel)
        if not rec or not rec.get("access_token"):
            return None

        if force_refresh or self._is_expired(rec):
            refreshed = await self.refresh_access_token(channel)
            if refreshed:
                return refreshed
            if force_refresh:
                return None

        return str(rec["access_token"])
