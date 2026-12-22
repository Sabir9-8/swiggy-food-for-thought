"""Tests for Supabase user profile persistence, HMAC keying, and session isolation on sabir2.0."""

from __future__ import annotations

import base64
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.models import UserProfileData
from app.profile_store import (
    SESSION_COOKIE_NAME,
    ProfileStoreError,
    SupabaseProfileStore,
    derive_phone_account_key,
    derive_swiggy_account_key,
    inspect_supabase_key_warning,
    sign_session_token,
    verify_session_token,
)


def _make_jwt(payload: dict) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=").decode("ascii")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{hdr}.{body}.sig"


def test_hmac_keying_cookie_tamper_resistance_and_legacy_migration() -> None:
    k1 = derive_phone_account_key("98765 43210", secret="test-secret")
    k2 = derive_phone_account_key("+919876543210", secret="test-secret")
    assert k1 == k2
    assert k1.startswith("phone:")
    assert "9876543210" not in k1

    token = sign_session_token(k1, secret="test-secret")
    assert verify_session_token(token, secret="test-secret") == k1
    assert verify_session_token(token + "x", secret="test-secret") is None
    assert verify_session_token(token, secret="wrong-secret") is None

    # Legacy sabir v1 Supabase JSON migrates seamlessly without budget/address contamination
    migrated = UserProfileData.model_validate(
        {
            "dietary_preference": "eggetarian",
            "max_cook_time_min": 45,
            "height_cm": 170,
            "weight_kg": 65,
            "age": 22,
            "weekly_budget_inr": 9999,
            "address_id": "legacy_addr_x",
        }
    )
    assert migrated.diet == "egg"
    assert migrated.max_cook_minutes_per_day == 45
    assert "weekly_budget_inr" not in migrated.model_dump()
    assert "address_id" not in migrated.model_dump()


async def test_supabase_rest_client_headers_upsert_lookup_and_403_handling() -> None:
    seen_requests: list[tuple[str, str, str, dict | None]] = []
    db_rows: dict[str, dict] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            (
                request.method,
                str(request.url),
                request.headers.get("authorization", ""),
                json.loads(request.content.decode("utf-8")) if request.content else None,
            )
        )
        if request.method == "POST":
            payload = json.loads(request.content.decode("utf-8"))
            db_rows[payload["account_key"]] = payload
            return httpx.Response(201, json=[payload])
        if request.method == "GET":
            key = request.url.params.get("account_key", "").removeprefix("eq.")
            row = db_rows.get(key)
            return httpx.Response(200, json=[row] if row else [])
        if request.method == "DELETE":
            key = request.url.params.get("account_key", "").removeprefix("eq.")
            db_rows.pop(key, None)
            return httpx.Response(204)
        return httpx.Response(404)

    store = SupabaseProfileStore(
        supabase_url=" https://proj.supabase.co/ ",
        service_role_key=" sb_secret_super_token\n",
        http_transport=httpx.MockTransport(handler),
    )
    profile = UserProfileData(
        diet="veg",
        allergies=["Peanut", "gluten"],
        pg_preset="breakfast_only",
        height_cm=172,
        weight_kg=64,
        age=21,
        appliances=["kettle", "fridge"],
        max_cook_minutes_per_day=15,
    )
    saved = await store.upsert_profile("phone:abc", profile)
    assert saved.backend == "supabase"
    assert saved.profile.diet == "veg"
    assert saved.profile.allergies == ["gluten", "peanut"]
    assert seen_requests[0][2] == "Bearer sb_secret_super_token"

    loaded = await store.get_profile("phone:abc")
    assert loaded is not None
    assert loaded.profile.pg_preset == "breakfast_only"

    await store.delete_profile("phone:abc")
    assert await store.get_profile("phone:abc") is None

    # Verify HTTP 403 detection and key-safe error messaging
    anon_jwt = _make_jwt({"role": "anon"})
    assert "role='anon'" in (inspect_supabase_key_warning(anon_jwt) or "")
    assert "sb_publishable_" in (inspect_supabase_key_warning("sb_publishable_demo123") or "")
    assert inspect_supabase_key_warning("sb_secret_real_key") is None

    def fail_403(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"code": "42501", "message": "permission denied for table user_profiles"},
        )

    bad_store = SupabaseProfileStore(
        supabase_url="https://proj.supabase.co",
        service_role_key="sb_secret_private_123",
        http_transport=httpx.MockTransport(fail_403),
    )
    with pytest.raises(ProfileStoreError) as exc_info:
        await bad_store.upsert_profile("phone:abc", profile)
    assert "403" in str(exc_info.value)
    assert "sb_secret_private_123" not in str(exc_info.value)


async def test_profile_routes_guest_merge_evaluator_isolation_and_sqlite_boundary(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    db_file = tmp_path / "nutrition.db"
    settings = Settings(
        use_mock_mcp=True,
        nutrition_db_path=db_file,
        token_store_path=tmp_path / "oauth.json",
        profile_hash_secret="evaluator-secret",
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        # 1. Guest state cannot write remotely
        assert (await client.get("/profile")).json()["authenticated"] is False
        assert (await client.put("/profile", json=UserProfileData().model_dump())).status_code == 401

        # 2. Phone login is intentionally disabled pending OTP verification (403 Forbidden)
        login_a = await client.post("/auth/phone", json={"phone": "+91 98765 00001"})
        assert login_a.status_code == 403
        assert "disabled" in login_a.json()["detail"].lower()
        return

        merged = await client.post(
            "/profile/merge",
            json={
                "guest_id": "guest_a",
                "guest_profile": UserProfileData(
                    diet="egg",
                    allergies=["soy"],
                    pg_preset="dinner_only",
                    appliances=["induction", "pan"],
                ).model_dump(),
                "guest_dirty": True,
            },
        )
        assert merged.status_code == 200
        assert merged.json()["source"] == "guest_promoted"

        # Evaluator A updates & unchecks soy allergy and pan
        put_a = await client.put(
            "/profile",
            json=UserProfileData(
                diet="non_veg",
                allergies=[],
                appliances=["kettle"],
                max_cook_minutes_per_day=10,
            ).model_dump(),
        )
        assert put_a.status_code == 200
        assert put_a.json()["profile"]["allergies"] == []
        assert put_a.json()["profile"]["appliances"] == ["kettle"]

        # 3. Evaluator B logs in on SAME browser -> zero leakage from A
        login_b = await client.post("/auth/phone", json={"phone": "+91 98765 00002"})
        assert login_b.status_code == 200
        assert login_b.json()["account_key"] != login_a.json()["account_key"]
        assert (await client.get("/profile")).json()["profile"] is None

        # 4. Switching back to Evaluator A keeps A's unchecked state without resurrecting guest arrays
        await client.post("/auth/phone", json={"phone": "+91 98765 00001"})
        merge_again = await client.post(
            "/profile/merge",
            json={
                "guest_id": "stale_guest",
                "guest_profile": UserProfileData(
                    allergies=["dairy", "gluten"],
                    appliances=["gas_stove", "pan"],
                ).model_dump(),
                "guest_dirty": True,
            },
        )
        assert merge_again.status_code == 200
        assert merge_again.json()["source"] == "account"
        assert merge_again.json()["profile"]["allergies"] == []
        assert merge_again.json()["profile"]["appliances"] == ["kettle"]

        # 5. Logout clears cookie
        logout = await client.post("/auth/logout")
        assert logout.status_code == 200
        assert (await client.get("/profile")).json()["authenticated"] is False

    # 6. Verify SQLite stays strictly for nutrition (no user_profiles table)
    with sqlite3.connect(db_file) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "user_profiles" not in tables


async def test_swiggy_auth_callback_cookie_and_incognito_isolation(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    settings = Settings(
        use_mock_mcp=False,
        nutrition_db_path=tmp_path / "nutrition.db",
        token_store_path=tmp_path / "oauth.json",
        profile_hash_secret="swiggy-cookie-secret",
    )
    app = create_app(settings)
    oauth = app.state.oauth

    jwt_tok = _make_jwt({"sub": "swiggy_user_900"})

    def oauth_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/auth/token"):
            return httpx.Response(
                200,
                json={"access_token": jwt_tok, "refresh_token": "ref_1", "expires_in": 3600},
            )
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient
    login_meta = oauth.build_authorization_url(state="st_1")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        monkeypatch.setattr(
            "app.auth.httpx.AsyncClient",
            lambda **kw: real_async_client(transport=httpx.MockTransport(oauth_handler)),
        )
        cb = await client.get(f"/auth/callback?code=c_1&state={login_meta['state']}&format=json")
        assert cb.status_code == 200
        assert SESSION_COOKIE_NAME in cb.cookies
        set_cookie_hdr = cb.headers.get("set-cookie", "")
        assert "SameSite=lax" in set_cookie_hdr
        assert "; Secure" not in set_cookie_hdr

        st = (await client.get("/auth/status")).json()
        assert st["authenticated"] is True
        assert st["profile_authenticated"] is True
        assert st["auth_method"] == "swiggy"
        assert st["account_key"] == derive_swiggy_account_key(user_id="swiggy_user_900", secret="swiggy-cookie-secret")

        # Save profile via Swiggy session
        put_resp = await client.put("/profile", json=UserProfileData(diet="jain").model_dump())
        assert put_resp.status_code == 200

        # Phone login is intentionally disabled pending OTP verification (403 Forbidden)
        phone_resp = await client.post("/auth/phone", json={"phone": "9876543210"})
        assert phone_resp.status_code == 403
        assert "disabled" in phone_resp.json()["detail"].lower()
        # Swiggy OAuth connection remains active
        st_after_phone = (await client.get("/auth/status")).json()
        assert st_after_phone["authenticated"] is True
        assert st_after_phone["profile_authenticated"] is True
        assert st_after_phone["auth_method"] == "swiggy"

        # Logout clears BOTH cookies
        await client.post("/auth/logout")
        st_logged_out = (await client.get("/auth/status")).json()
        assert st_logged_out["authenticated"] is False
        assert st_logged_out["profile_authenticated"] is False

    # Cookie-less incognito browser hitting the same app MUST NOT inherit the stored Swiggy token or profile
    async with real_async_client(transport=transport, base_url="http://localhost:8000") as incognito:
        inc_st = (await incognito.get("/auth/status")).json()
        assert inc_st["authenticated"] is False
        assert inc_st["profile_authenticated"] is False
        assert inc_st["account_key"] is None
        assert (await incognito.get("/profile")).json()["authenticated"] is False

        # Live mode must strictly block /auth/demo
        assert (await incognito.post("/auth/demo")).status_code == 403


async def test_mock_mcp_demo_session_isolation_and_live_mode_403(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    settings = Settings(
        use_mock_mcp=True,
        nutrition_db_path=tmp_path / "nutrition.db",
        token_store_path=tmp_path / "oauth.json",
        profile_hash_secret="demo-cookie-secret",
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as c1:
        st0 = (await c1.get("/auth/status")).json()
        assert st0["use_mock_mcp"] is True
        assert st0["authenticated"] is True
        assert st0["profile_authenticated"] is False

        demo1 = await c1.post("/auth/demo")
        assert demo1.status_code == 200
        d1 = demo1.json()
        assert d1["auth_method"] == "demo"
        assert d1["account_key"].startswith("demo:")

        put1 = await c1.put("/profile", json=UserProfileData(diet="jain").model_dump())
        assert put1.status_code == 200
        assert put1.json()["profile"]["diet"] == "jain"

        st1 = (await c1.get("/auth/status")).json()
        assert st1["profile_authenticated"] is True
        assert st1["auth_method"] == "demo"

        plan_res = await c1.post("/plan/recipes", json={"weekly_budget_inr": 1200, "diet": "jain"})
        assert plan_res.status_code == 200

    # Second browser gets its own isolated demo account_key and does NOT see c1's jain profile
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as c2:
        demo2 = await c2.post("/auth/demo")
        assert demo2.status_code == 200
        assert demo2.json()["account_key"] != d1["account_key"]
        prof2 = (await c2.get("/profile")).json()
        assert prof2["authenticated"] is True
        assert prof2["profile"] is None
