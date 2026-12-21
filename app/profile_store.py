"""Supabase PostgREST user profile persistence with HMAC-keyed identities."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, NoReturn, Protocol
from urllib.parse import quote

import httpx

from app.config import Settings
from app.models import ProfileMergeResponse, UserProfileData

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "fft_account_session"
SWIGGY_COOKIE_NAME = "fft_swiggy_session"
_DEFAULT_DEV_SECRET = "dev-local-profile-hash-secret"


class ProfileStoreError(RuntimeError):
    """Sanitized error raised when Supabase REST profile persistence fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


@dataclass(frozen=True)
class StoredUserProfile:
    account_key: str
    profile: UserProfileData
    updated_at: str
    backend: Literal["supabase", "stub"]


class ProfileStoreProtocol(Protocol):
    backend: Literal["supabase", "stub"]

    async def get_profile(self, account_key: str) -> StoredUserProfile | None: ...
    async def upsert_profile(
        self, account_key: str, profile: UserProfileData
    ) -> StoredUserProfile: ...
    async def delete_profile(self, account_key: str) -> None: ...


def _get_hash_secret(secret: str | None = None) -> str:
    if secret is not None and secret.strip():
        return secret.strip()
    return os.getenv("PROFILE_HASH_SECRET", "").strip() or _DEFAULT_DEV_SECRET


def normalize_phone(phone: str) -> str:
    raw = str(phone or "").strip()
    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 6:
        raise ValueError("Phone number must contain at least 6 digits.")
    if not has_plus and len(digits) == 10:
        return f"+91{digits}"
    return f"+{digits}" if has_plus else f"+{digits}"


def hmac_hash_identifier(value: str, secret: str | None = None) -> str:
    key = _get_hash_secret(secret).encode("utf-8")
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).hexdigest()


def derive_phone_account_key(phone: str, secret: str | None = None) -> str:
    normalized = normalize_phone(phone)
    return f"phone:{hmac_hash_identifier(normalized, secret)}"


def extract_jwt_subject(access_token: str | None) -> str | None:
    """Extract sub/user_id/phone from an unverified JWT payload if present."""
    if not access_token or access_token.count(".") < 2:
        return None
    try:
        payload_b64 = access_token.split(".")[1]
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(claims, dict):
            return None
        for field in ("sub", "user_id", "uid", "phone_number", "mobile", "email"):
            val = claims.get(field)
            if val:
                return str(val)
    except Exception:
        return None
    return None


def derive_swiggy_account_key(
    user_id: str | None = None,
    access_token: str | None = None,
    secret: str | None = None,
) -> str:
    ident = (user_id or "").strip() or extract_jwt_subject(access_token) or (access_token or "").strip()
    if not ident:
        raise ValueError("Cannot derive Swiggy account_key without identifier or token.")
    return f"swiggy:{hmac_hash_identifier(ident, secret)}"


def sign_session_token(account_key: str, secret: str | None = None) -> str:
    payload_bytes = json.dumps(
        {"k": account_key, "iat": int(time.time())}, separators=(",", ":")
    ).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).rstrip(b"=").decode("ascii")
    sig = hmac.new(
        _get_hash_secret(secret).encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_session_token(token: str | None, secret: str | None = None) -> str | None:
    if not token or "." not in token:
        return None
    try:
        payload_b64, sig = token.split(".", 1)
        expected = hmac.new(
            _get_hash_secret(secret).encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        key = data.get("k")
        return str(key) if isinstance(key, str) and key else None
    except Exception:
        return None


def _sanitize_secret(text: str | None, secret_key: str) -> str:
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    trimmed_secret = (secret_key or "").strip()
    if trimmed_secret:
        cleaned = cleaned.replace(trimmed_secret, "[REDACTED]")
    return cleaned


def inspect_supabase_key_warning(key: str | None = None) -> str | None:
    """Detect common Supabase key misconfigurations without exposing secrets."""
    raw = (os.getenv("SUPABASE_SERVICE_ROLE_KEY", "") if key is None else key).strip()
    if not raw:
        return None
    if raw.startswith("sb_publishable_"):
        return (
            "SUPABASE_SERVICE_ROLE_KEY looks like a publishable/anon key (sb_publishable_*); "
            "RLS writes to public.user_profiles will fail with HTTP 403. "
            "Configure the backend service_role or sb_secret_* key instead."
        )
    if raw.count(".") == 2:
        try:
            payload_b64 = raw.split(".")[1]
            padded = payload_b64 + "=" * (-len(payload_b64) % 4)
            claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
            if isinstance(claims, dict):
                role = str(claims.get("role") or "").strip().lower()
                if role in {"anon", "authenticated"}:
                    return (
                        f"SUPABASE_SERVICE_ROLE_KEY is a JWT with role='{role}', not 'service_role'; "
                        "Supabase RLS will reject backend profile writes with HTTP 403."
                    )
        except Exception:
            return None
    return None


def get_supabase_config_status(settings: Settings | None = None) -> dict[str, Any]:
    """Return safe, secret-free Supabase configuration diagnostics for startup and /health."""
    if settings is not None:
        url = settings.supabase_url.strip()
        key = settings.supabase_service_role_key.strip()
    else:
        url = os.getenv("SUPABASE_URL", "").strip()
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    configured = bool(url and key)
    warning = inspect_supabase_key_warning(key) if key else None
    key_kind = "unset"
    if key:
        if key.startswith("sb_secret_"):
            key_kind = "sb_secret"
        elif key.startswith("sb_publishable_"):
            key_kind = "sb_publishable"
        elif key.count(".") == 2:
            key_kind = "jwt"
        else:
            key_kind = "custom"
    return {
        "backend": "supabase" if configured else "stub",
        "configured": configured,
        "key_kind": key_kind,
        "warning": warning,
    }


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SupabaseProfileStore:
    """Async Supabase PostgREST persistence client for `public.user_profiles`."""

    backend: Literal["supabase", "stub"] = "supabase"

    def __init__(
        self,
        supabase_url: str,
        service_role_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = supabase_url.strip().rstrip("/")
        self.service_role_key = service_role_key.strip()
        self.http_transport = http_transport
        self.table_url = f"{self.base_url}/rest/v1/user_profiles"

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        hdrs = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if extra:
            hdrs.update(extra)
        return hdrs

    def _client(self) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {"timeout": 10.0}
        if self.http_transport is not None:
            kwargs["transport"] = self.http_transport
        return httpx.AsyncClient(**kwargs)

    def _raise_postgrest_error(self, operation: str, resp: httpx.Response) -> NoReturn:
        pg_code: str | None = None
        pg_message = ""
        pg_details = ""
        pg_hint = ""
        try:
            payload = resp.json()
        except Exception:
            payload = None

        if isinstance(payload, dict):
            raw_code = payload.get("code")
            pg_code = _sanitize_secret(str(raw_code), self.service_role_key) if raw_code else None
            pg_message = _sanitize_secret(payload.get("message") or payload.get("error"), self.service_role_key)
            pg_details = _sanitize_secret(payload.get("details"), self.service_role_key)
            pg_hint = _sanitize_secret(payload.get("hint"), self.service_role_key)
        else:
            pg_message = _sanitize_secret(resp.text[:240], self.service_role_key)

        logger.error(
            "Supabase profile %s failed: http_status=%s code=%s message=%r details=%r hint=%r",
            operation,
            resp.status_code,
            pg_code,
            pg_message,
            pg_details,
            pg_hint,
        )

        msg_lower = pg_message.lower()
        hint_lower = pg_hint.lower()
        code_suffix = f", code {pg_code}" if pg_code else ""
        key_warning = inspect_supabase_key_warning(self.service_role_key)

        if resp.status_code == 401:
            client_msg = (
                f"Supabase profile {operation} failed (HTTP 401{code_suffix}): "
                "Invalid Supabase API key or unauthorized credentials."
            )
        elif resp.status_code == 403:
            if key_warning:
                client_msg = (
                    f"Supabase profile {operation} failed (HTTP 403{code_suffix}): "
                    "Backend is configured with an anon/publishable key instead of the service_role/sb_secret key."
                )
            elif "permission denied" in msg_lower or "grant " in hint_lower:
                client_msg = (
                    f"Supabase profile {operation} failed (HTTP 403{code_suffix}): "
                    f"{pg_message or 'Permission denied for table public.user_profiles.'} "
                    "Grant schema/table privileges to service_role (see sql/supabase_user_profiles.sql)."
                )
            elif "row-level security" in msg_lower or pg_code == "42501":
                client_msg = (
                    f"Supabase profile {operation} failed (HTTP 403{code_suffix}): "
                    f"{pg_message or 'RLS blocked the operation.'} "
                    "Verify SUPABASE_SERVICE_ROLE_KEY is a backend service_role / sb_secret_* key."
                )
            else:
                client_msg = (
                    f"Supabase profile {operation} failed (HTTP 403{code_suffix}): "
                    f"{pg_message or 'Forbidden by Supabase PostgREST.'}"
                )
        else:
            client_msg = (
                f"Supabase profile {operation} failed (HTTP {resp.status_code}{code_suffix}): "
                f"{pg_message or 'Unexpected PostgREST error.'}"
            )
        raise ProfileStoreError(client_msg, status_code=resp.status_code, code=pg_code)

    async def get_profile(self, account_key: str) -> StoredUserProfile | None:
        encoded_key = quote(account_key, safe="")
        url = (
            f"{self.table_url}?select=account_key,profile_json,updated_at"
            f"&account_key=eq.{encoded_key}&limit=1"
        )
        try:
            async with self._client() as client:
                resp = await client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            logger.error("Supabase profile lookup HTTP error: %s", type(exc).__name__)
            raise ProfileStoreError(f"Supabase profile lookup failed: {type(exc).__name__}") from exc

        if resp.status_code >= 400:
            self._raise_postgrest_error("lookup", resp)

        rows = resp.json()
        if not isinstance(rows, list) or not rows:
            return None
        row = rows[0]
        profile = UserProfileData.model_validate(row.get("profile_json") or {})
        updated_at = str(row.get("updated_at") or _utc_now_iso())
        return StoredUserProfile(
            account_key=str(row.get("account_key") or account_key),
            profile=profile,
            updated_at=updated_at,
            backend="supabase",
        )

    async def upsert_profile(
        self, account_key: str, profile: UserProfileData
    ) -> StoredUserProfile:
        now_iso = _utc_now_iso()
        url = f"{self.table_url}?on_conflict=account_key"
        body = {
            "account_key": account_key,
            "profile_json": profile.model_dump(),
            "updated_at": now_iso,
        }
        headers = self._headers({"Prefer": "resolution=merge-duplicates,return=representation"})
        try:
            async with self._client() as client:
                resp = await client.post(url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            logger.error("Supabase profile save HTTP error: %s", type(exc).__name__)
            raise ProfileStoreError(f"Supabase profile save failed: {type(exc).__name__}") from exc

        if resp.status_code >= 400:
            self._raise_postgrest_error("save", resp)

        returned_updated = now_iso
        returned_profile = profile
        try:
            rows = resp.json()
            if isinstance(rows, list) and rows:
                returned_updated = str(rows[0].get("updated_at") or now_iso)
                if isinstance(rows[0].get("profile_json"), dict):
                    returned_profile = UserProfileData.model_validate(rows[0]["profile_json"])
        except Exception:
            pass
        return StoredUserProfile(
            account_key=account_key,
            profile=returned_profile,
            updated_at=returned_updated,
            backend="supabase",
        )

    async def delete_profile(self, account_key: str) -> None:
        encoded_key = quote(account_key, safe="")
        url = f"{self.table_url}?account_key=eq.{encoded_key}"
        try:
            async with self._client() as client:
                resp = await client.delete(url, headers=self._headers())
        except httpx.HTTPError as exc:
            logger.error("Supabase profile delete HTTP error: %s", type(exc).__name__)
            raise ProfileStoreError(f"Supabase profile delete failed: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            self._raise_postgrest_error("delete", resp)


class InMemoryProfileStore:
    """In-memory stub profile store used strictly for offline/pytest runs when Supabase env is unset."""

    backend: Literal["supabase", "stub"] = "stub"

    def __init__(self) -> None:
        self._records: dict[str, StoredUserProfile] = {}

    async def get_profile(self, account_key: str) -> StoredUserProfile | None:
        return self._records.get(account_key)

    async def upsert_profile(
        self, account_key: str, profile: UserProfileData
    ) -> StoredUserProfile:
        rec = StoredUserProfile(
            account_key=account_key,
            profile=UserProfileData.model_validate(profile.model_dump()),
            updated_at=_utc_now_iso(),
            backend="stub",
        )
        self._records[account_key] = rec
        return rec

    async def delete_profile(self, account_key: str) -> None:
        self._records.pop(account_key, None)


def get_profile_store(
    settings: Settings | None = None,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
    fallback_store: InMemoryProfileStore | None = None,
) -> ProfileStoreProtocol:
    if settings is not None:
        url = settings.supabase_url.strip()
        key = settings.supabase_service_role_key.strip()
    else:
        url = os.getenv("SUPABASE_URL", "").strip()
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if url and key:
        return SupabaseProfileStore(
            supabase_url=url,
            service_role_key=key,
            http_transport=http_transport,
        )
    return fallback_store if fallback_store is not None else InMemoryProfileStore()


async def reconcile_guest_profile(
    store: ProfileStoreProtocol,
    account_key: str,
    guest_profile: UserProfileData,
    guest_updated_at: str | None = None,
    guest_dirty: bool = True,
) -> ProfileMergeResponse:
    """
    Reconcile a logged-out guest draft with Supabase on login:
    - Existing account profile ALWAYS wins (whole-record snapshot, never unioning arrays)
      so unchecked allergies/appliances/PG slots from a prior session are never resurrected.
    - First-time login with no existing account promotes the guest draft cleanly.
    """
    existing = await store.get_profile(account_key)
    if existing is not None:
        return ProfileMergeResponse(
            authenticated=True,
            merged=False,
            source="account",
            storage_backend=store.backend,
            account_key=account_key,
            profile=existing.profile,
            updated_at=existing.updated_at,
        )

    _ = guest_updated_at, guest_dirty
    promoted = await store.upsert_profile(account_key, guest_profile)
    return ProfileMergeResponse(
        authenticated=True,
        merged=True,
        source="guest_promoted",
        storage_backend=store.backend,
        account_key=account_key,
        profile=promoted.profile,
        updated_at=promoted.updated_at,
    )
