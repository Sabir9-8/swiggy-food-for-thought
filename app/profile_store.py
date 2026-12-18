from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Protocol
from urllib.parse import quote

import httpx

from app.models import ProfileMergeResponse, UserProfileData

SESSION_COOKIE_NAME = "fft_account_session"
_DEFAULT_DEV_SECRET = "dev-local-profile-hash-secret"


class ProfileStoreError(RuntimeError):
    """Sanitized error raised when Supabase REST profile persistence fails."""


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
        self.base_url = supabase_url.rstrip("/")
        self.service_role_key = service_role_key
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

    async def get_profile(self, account_key: str) -> StoredUserProfile | None:
        encoded_key = quote(account_key, safe="")
        url = f"{self.table_url}?account_key=eq.{encoded_key}&select=account_key,profile_json,updated_at"
        try:
            async with self._client() as client:
                resp = await client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ProfileStoreError(f"Supabase profile lookup failed: {type(exc).__name__}") from exc

        if resp.status_code >= 400:
            raise ProfileStoreError(f"Supabase profile lookup failed with HTTP {resp.status_code}.")

        rows = resp.json()
        if not isinstance(rows, list) or not rows:
            return None
        row = rows[0]
        profile = UserProfileData.model_validate(row.get("profile_json") or {})
        return StoredUserProfile(
            account_key=str(row.get("account_key") or account_key),
            profile=profile,
            updated_at=str(row.get("updated_at") or _utc_now_iso()),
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
            raise ProfileStoreError(f"Supabase profile save failed: {type(exc).__name__}") from exc

        if resp.status_code >= 400:
            raise ProfileStoreError(f"Supabase profile save failed with HTTP {resp.status_code}.")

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
            raise ProfileStoreError(f"Supabase profile delete failed: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise ProfileStoreError(f"Supabase profile delete failed with HTTP {resp.status_code}.")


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


_IN_MEMORY_FALLBACK = InMemoryProfileStore()


def get_profile_store(
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> ProfileStoreProtocol:
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if url and key:
        return SupabaseProfileStore(
            supabase_url=url,
            service_role_key=key,
            http_transport=http_transport,
        )
    return _IN_MEMORY_FALLBACK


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
      so unchecked allergies/appliances from a prior session are never resurrected.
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

    # First-time account promotion (promote guest draft; if untouched, still seeds defaults)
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
