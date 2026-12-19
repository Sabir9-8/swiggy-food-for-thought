from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.models import UserProfileData
from app.oauth import OAuth2PKCEClient
from app.profile_store import (
    InMemoryProfileStore,
    ProfileStoreError,
    SESSION_COOKIE_NAME,
    SupabaseProfileStore,
    derive_phone_account_key,
    derive_swiggy_account_key,
    get_profile_store,
    inspect_supabase_key_warning,
    sign_session_token,
    verify_session_token,
)
from data.seed_nutrition import seed_database


def _make_jwt(claims: dict) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode("ascii")
    body = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{hdr}.{body}.sig"


def test_hmac_account_key_hashing_and_cookie_tamper_resistance(monkeypatch) -> None:
    monkeypatch.setenv("PROFILE_HASH_SECRET", "unit-test-hmac-secret-123")

    k1 = derive_phone_account_key("9876543210")
    k2 = derive_phone_account_key("+91 98765-43210")
    k3 = derive_phone_account_key("+919876543211")
    assert k1 == k2
    assert k1 != k3
    assert k1.startswith("phone:")
    assert "9876543210" not in k1

    # Different server secret produces distinct HMAC key
    assert derive_phone_account_key("+919876543210", secret="other-secret") != k1

    # Swiggy JWT sub stays stable across access token rotations
    jwt_a = _make_jwt({"sub": "swiggy_user_42", "jti": "tok_1"})
    jwt_b = _make_jwt({"sub": "swiggy_user_42", "jti": "tok_2"})
    assert derive_swiggy_account_key(access_token=jwt_a) == derive_swiggy_account_key(
        access_token=jwt_b
    )
    assert derive_swiggy_account_key(access_token=jwt_a).startswith("swiggy:")

    # Signed session cookie verification rejects tampering
    cookie_val = sign_session_token(k1)
    assert verify_session_token(cookie_val) == k1
    assert verify_session_token(cookie_val[:-2] + "xx") is None
    assert verify_session_token("invalid") is None


def test_supabase_rest_client_headers_upsert_lookup_and_error_sanitization(
    monkeypatch,
) -> None:
    recorded: list[tuple[str, str, dict, object]] = []
    db_rows: dict[str, dict] = {}
    service_secret = "sb_service_secret_do_not_leak"

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, str(request.url), dict(request.headers), body))

        if request.headers.get("apikey") != service_secret:
            return httpx.Response(401, json={"message": "Unauthorized"})

        if request.method == "GET":
            acct = request.url.params.get("account_key", "").removeprefix("eq.")
            if acct in db_rows:
                return httpx.Response(200, json=[db_rows[acct]])
            return httpx.Response(200, json=[])

        if request.method == "POST":
            assert "resolution=merge-duplicates" in request.headers.get("prefer", "")
            acct = body["account_key"]
            db_rows[acct] = {
                "account_key": acct,
                "profile_json": body["profile_json"],
                "updated_at": "2026-12-18T10:00:00+00:00",
            }
            return httpx.Response(201, json=[db_rows[acct]])

        if request.method == "DELETE":
            acct = request.url.params.get("account_key", "").removeprefix("eq.")
            db_rows.pop(acct, None)
            return httpx.Response(204)

        return httpx.Response(400)

    store = SupabaseProfileStore(
        supabase_url="https://demo.supabase.co",
        service_role_key=service_secret,
        http_transport=httpx.MockTransport(handler),
    )

    acct_key = derive_phone_account_key("+919900112233", secret="test-secret")
    assert asyncio.run(store.get_profile(acct_key)) is None

    profile = UserProfileData(
        height_cm=178,
        weight_kg=74,
        age=22,
        sex="male",
        activity_level="active",
        goal="muscle_gain",
        dietary_preference="non_veg",
        allergies=["Gluten", "DAIRY"],
        appliances=["induction", "pan", "fridge"],
        max_cook_time_min=25,
    )
    saved = asyncio.run(store.upsert_profile(acct_key, profile))
    assert saved.backend == "supabase"
    assert saved.profile.allergies == ["dairy", "gluten"]
    assert saved.updated_at == "2026-12-18T10:00:00+00:00"

    # Session-only fields never enter stored profile_json
    dumped = saved.profile.model_dump()
    assert "weekly_budget_inr" not in dumped
    assert "channel_mode" not in dumped
    assert "address_id" not in dumped

    fetched = asyncio.run(store.get_profile(acct_key))
    assert fetched is not None
    assert fetched.profile == saved.profile

    asyncio.run(store.delete_profile(acct_key))
    assert asyncio.run(store.get_profile(acct_key)) is None

    # Error sanitization never leaks service_role_key
    bad_store = SupabaseProfileStore(
        supabase_url="https://demo.supabase.co",
        service_role_key="wrong_secret_never_leak",
        http_transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ProfileStoreError) as exc_info:
        asyncio.run(bad_store.get_profile(acct_key))
    assert "wrong_secret_never_leak" not in str(exc_info.value)

    # Without Supabase env vars, get_profile_store falls back to stub (never SQLite)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    assert get_profile_store().backend == "stub"


def test_profile_routes_guest_merge_account_precedence_and_multi_evaluator_isolation(
    tmp_path: Path, monkeypatch
) -> None:
    db_file = tmp_path / "ephemeral_only.db"
    seed_database(db_file, force=True)
    stub_store = InMemoryProfileStore()

    monkeypatch.setenv("USE_MOCK_MCP", "true")
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setenv("PROFILE_HASH_SECRET", "route-test-secret")
    monkeypatch.setattr(main_mod, "_get_profile_store", lambda: stub_store)
    monkeypatch.setattr(
        main_mod,
        "_get_oauth_client",
        lambda: OAuth2PKCEClient(token_path=tmp_path / "tokens.json"),
    )

    client = TestClient(main_mod.app)

    # 1. Unauthenticated guest gets guest status and cannot PUT/POST profile
    r_guest = client.get("/profile")
    assert r_guest.status_code == 200
    assert r_guest.json() == {
        "authenticated": False,
        "source": "guest",
        "account_key": None,
        "profile": None,
        "updated_at": None,
    }
    assert client.put("/profile", json=UserProfileData().model_dump()).status_code == 401
    assert (
        client.post(
            "/profile/merge",
            json={"guest_profile": UserProfileData().model_dump()},
        ).status_code
        == 401
    )

    # 2. Evaluator A logs in by phone -> promotes guest draft on first-time login
    r_login_a = client.post("/auth/phone", json={"phone": "+91 98765 00001"})
    assert r_login_a.status_code == 200
    assert r_login_a.json()["has_saved_profile"] is False
    assert SESSION_COOKIE_NAME in client.cookies

    r_merge_a = client.post(
        "/profile/merge",
        json={
            "guest_id": "guest_a",
            "guest_profile": UserProfileData(
                height_cm=180,
                weight_kg=76,
                dietary_preference="non_veg",
                allergies=["soy"],
                appliances=["induction", "pan", "fridge"],
                max_cook_time_min=30,
            ).model_dump(),
            "guest_updated_at": "2026-12-18T06:00:00Z",
            "guest_dirty": True,
        },
    )
    assert r_merge_a.status_code == 200
    assert r_merge_a.json()["source"] == "guest_promoted"
    assert r_merge_a.json()["merged"] is True

    # Evaluator A unchecks soy allergy and pan via PUT /profile
    r_put_a = client.put(
        "/profile",
        json=UserProfileData(
            height_cm=180,
            weight_kg=76,
            dietary_preference="non_veg",
            allergies=[],
            appliances=["kettle"],
            max_cook_time_min=10,
        ).model_dump(),
    )
    assert r_put_a.status_code == 200
    assert r_put_a.json()["profile"]["allergies"] == []
    assert r_put_a.json()["profile"]["appliances"] == ["kettle"]

    # 3. Evaluator B logs in inside SAME browser -> zero leakage from Evaluator A
    r_login_b = client.post("/auth/phone", json={"phone": "+91 98765 00002"})
    assert r_login_b.status_code == 200
    assert r_login_b.json()["has_saved_profile"] is False
    assert r_login_b.json()["account_key"] != r_login_a.json()["account_key"]

    r_get_b = client.get("/profile")
    assert r_get_b.status_code == 200
    assert r_get_b.json()["profile"] is None

    client.put(
        "/profile",
        json=UserProfileData(
            height_cm=162,
            weight_kg=54,
            sex="female",
            dietary_preference="jain",
            allergies=["peanut"],
            appliances=["microwave", "fridge"],
            max_cook_time_min=15,
        ).model_dump(),
    )

    # 4. Switching back to Evaluator A restores A's profile & ignores guest draft arrays
    client.post("/auth/phone", json={"phone": "+91 98765 00001"})
    r_merge_again = client.post(
        "/profile/merge",
        json={
            "guest_id": "guest_stale",
            "guest_profile": UserProfileData(
                allergies=["dairy", "gluten"],
                appliances=["gas_stove", "pan"],
            ).model_dump(),
            "guest_updated_at": "2099-01-01T00:00:00Z",
            "guest_dirty": True,
        },
    )
    assert r_merge_again.status_code == 200
    merged_a = r_merge_again.json()
    assert merged_a["source"] == "account"
    assert merged_a["merged"] is False
    # Account wins and NEVER resurrects unchecked allergies/appliances
    assert merged_a["profile"]["allergies"] == []
    assert merged_a["profile"]["appliances"] == ["kettle"]

    # 5. Logout clears session cookie
    r_out = client.post("/oauth/logout")
    assert r_out.status_code == 200
    assert client.get("/profile").json()["authenticated"] is False

    # 6. Verify SQLite remains strictly ephemeral (no user_profiles table)
    with sqlite3.connect(db_file) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert "user_profiles" not in tables


def test_oauth_callback_attaches_account_key_and_profile_cookie(
    tmp_path: Path, monkeypatch
) -> None:
    stub_store = InMemoryProfileStore()
    monkeypatch.setenv("PROFILE_HASH_SECRET", "oauth-cookie-secret")
    monkeypatch.setattr(main_mod, "_get_profile_store", lambda: stub_store)

    jwt_tok = _make_jwt({"sub": "swiggy_cust_777"})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "authorization_endpoint": "https://auth.swiggy.example/authorize",
                    "token_endpoint": "https://auth.swiggy.example/token",
                    "registration_endpoint": "https://auth.swiggy.example/register",
                },
            )
        if request.url.path == "/register":
            return httpx.Response(201, json={"client_id": "dcr_cli_1"})
        if request.url.path == "/token":
            return httpx.Response(
                200,
                json={
                    "access_token": jwt_tok,
                    "refresh_token": "ref_777",
                    "expires_in": 3600,
                },
            )
        return httpx.Response(404)

    oauth = OAuth2PKCEClient(
        token_path=tmp_path / "tok.json",
        http_transport=httpx.MockTransport(handler),
    )
    monkeypatch.setattr(main_mod, "_get_oauth_client", lambda: oauth)

    client = TestClient(main_mod.app)
    login_data = client.get("/oauth/login").json()
    cb_resp = client.get(
        "/oauth/callback",
        params={"code": "auth_code_1", "state": login_data["state"]},
    )
    assert cb_resp.status_code == 200
    body = cb_resp.json()
    assert body["authenticated"] is True
    assert body["account_key"].startswith("swiggy:")
    assert SESSION_COOKIE_NAME in cb_resp.cookies

    # Profile routes now key off that Swiggy account cleanly
    put_res = client.put(
        "/profile",
        json=UserProfileData(dietary_preference="eggetarian", weight_kg=68).model_dump(),
    )
    assert put_res.status_code == 200
    assert put_res.json()["account_key"] == body["account_key"]
    assert client.get("/profile").json()["profile"]["dietary_preference"] == "eggetarian"


def test_supabase_403_propagation_header_stripping_logging_and_health_warning(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    seen_headers: list[dict[str, str]] = []
    secret_key = "sb_secret_super_secret_do_not_expose"

    def permission_denied_handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        return httpx.Response(
            403,
            json={
                "code": "42501",
                "details": "role service_role lacks INSERT/UPDATE",
                "hint": "Grant the required privileges to the current role with: GRANT SELECT, INSERT, UPDATE ON public.user_profiles TO service_role;",
                "message": "permission denied for table user_profiles",
            },
        )

    monkeypatch.setenv("USE_MOCK_MCP", "true")
    monkeypatch.setenv("PROFILE_HASH_SECRET", "403-test-secret")
    monkeypatch.setenv("SUPABASE_URL", "  https://demo.supabase.co/  ")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", f"  {secret_key}\n ")
    monkeypatch.setattr(
        main_mod,
        "_get_oauth_client",
        lambda: OAuth2PKCEClient(token_path=tmp_path / "tok.json"),
    )

    real_get_store = get_profile_store
    monkeypatch.setattr(
        main_mod,
        "_get_profile_store",
        lambda: real_get_store(http_transport=httpx.MockTransport(permission_denied_handler)),
    )

    client = TestClient(main_mod.app)

    # First attach session cookie via Swiggy OAuth mock or direct cookie, avoiding GET /profile during phone auth
    acct_key = derive_phone_account_key("+919876500099")
    client.cookies.set(SESSION_COOKIE_NAME, sign_session_token(acct_key))

    caplog.clear()
    with caplog.at_level("ERROR", logger="app.profile_store"):
        resp = client.put("/profile", json=UserProfileData(weight_kg=71).model_dump())

    assert resp.status_code == 502
    body = resp.json()
    assert body["upstream_status"] == 403
    assert body["code"] == "42501"
    assert "403" in body["detail"]
    assert "42501" in body["detail"]
    assert "permission denied" in body["detail"].lower()
    assert "service_role" in body["detail"]
    assert secret_key not in body["detail"]

    # Headers must be stripped of whitespace and carry both apikey + Authorization Bearer
    assert len(seen_headers) == 1
    assert seen_headers[0]["apikey"] == secret_key
    assert seen_headers[0]["authorization"] == f"Bearer {secret_key}"

    # Server log records PostgREST status, code, message, details without leaking the key
    assert "http_status=403" in caplog.text
    assert "42501" in caplog.text
    assert "permission denied for table user_profiles" in caplog.text
    assert "role service_role lacks INSERT/UPDATE" in caplog.text
    assert secret_key not in caplog.text

    # Anon JWT or sb_publishable_* key triggers clear warning in health check & RLS diagnostic
    anon_jwt = _make_jwt({"role": "anon", "iss": "supabase"})
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", anon_jwt)
    assert "role='anon'" in (inspect_supabase_key_warning() or "")
    health = client.get("/health").json()
    assert health["supabase"]["warning"] is not None
    assert "role='anon'" in health["supabase"]["warning"]
    assert anon_jwt not in json.dumps(health)

    def rls_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "code": "42501",
                "details": None,
                "hint": None,
                "message": 'new row violates row-level security policy for table "user_profiles"',
            },
        )

    monkeypatch.setattr(
        main_mod,
        "_get_profile_store",
        lambda: real_get_store(http_transport=httpx.MockTransport(rls_handler)),
    )
    rls_resp = client.put("/profile", json=UserProfileData(weight_kg=71).model_dump())
    assert rls_resp.status_code == 502
    assert "anon/publishable key" in rls_resp.json()["detail"].lower()
    assert anon_jwt not in rls_resp.json()["detail"]

    # sb_publishable_ prefix warning also detected
    assert "sb_publishable_*" in (inspect_supabase_key_warning("sb_publishable_abc123") or "")


def test_session_cookie_flags_and_persistence_across_refresh_and_reload(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify persistent session cookie works on HTTP localhost and HTTPS cross-origin
    deployments, and survives simulated browser refresh + server cache reset."""
    monkeypatch.setenv("PROFILE_HASH_SECRET", "session-persist-secret")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.delenv("COOKIE_SAMESITE", raising=False)

    token_file = tmp_path / "oauth_tokens.json"
    store = InMemoryProfileStore()
    monkeypatch.setattr(main_mod, "_get_profile_store", lambda: store)
    monkeypatch.setattr(
        main_mod,
        "_get_oauth_client",
        lambda: OAuth2PKCEClient(token_path=token_file),
    )

    # 1. Local HTTP localhost MUST NOT force Secure=True even if APP_ENV=production
    monkeypatch.setenv("APP_ENV", "production")
    local_client = TestClient(main_mod.app, base_url="http://localhost:8000")
    login_resp = local_client.post("/auth/phone", json={"phone": "+919800011223"})
    assert login_resp.status_code == 200
    set_cookie_hdr = login_resp.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie_hdr
    assert "Path=/" in set_cookie_hdr
    assert "Max-Age=2592000" in set_cookie_hdr
    assert "HttpOnly" in set_cookie_hdr
    assert "SameSite=lax" in set_cookie_hdr
    assert "; Secure" not in set_cookie_hdr

    # Save profile while authenticated
    put_resp = local_client.put(
        "/profile",
        json=UserProfileData(weight_kg=68, dietary_preference="jain").model_dump(),
    )
    assert put_resp.status_code == 200

    # Simulate browser page refresh + server gateway cache clear with persisted cookie
    saved_cookie = login_resp.cookies.get(SESSION_COOKIE_NAME)
    assert saved_cookie
    main_mod._GATEWAY_CACHE.clear()
    refresh_client = TestClient(main_mod.app, base_url="http://localhost:8000")
    refresh_client.cookies.set(SESSION_COOKIE_NAME, saved_cookie)

    status_after_refresh = refresh_client.get("/oauth/status")
    assert status_after_refresh.status_code == 200
    st = status_after_refresh.json()
    assert st["profile_authenticated"] is True
    assert st["auth_method"] == "phone"
    assert st["account_key"] == login_resp.json()["account_key"]

    profile_after_refresh = refresh_client.get("/profile")
    assert profile_after_refresh.status_code == 200
    prof = profile_after_refresh.json()
    assert prof["authenticated"] is True
    assert prof["profile"]["weight_kg"] == 68.0
    assert prof["profile"]["dietary_preference"] == "jain"

    # 2. Cross-origin HTTPS (Vercel <-> Render behind x-forwarded-proto: https) -> SameSite=none; Secure
    https_client = TestClient(main_mod.app, base_url="https://api.example.com")
    https_login = https_client.post(
        "/auth/phone",
        json={"phone": "+919800011223"},
        headers={"x-forwarded-proto": "https"},
    )
    assert https_login.status_code == 200
    https_cookie_hdr = https_login.headers.get("set-cookie", "")
    assert "SameSite=none" in https_cookie_hdr
    assert "Secure" in https_cookie_hdr
    assert "Path=/" in https_cookie_hdr

    https_logout = https_client.post("/oauth/logout", headers={"x-forwarded-proto": "https"})
    assert https_logout.status_code == 200
    logout_cookie_hdr = https_logout.headers.get("set-cookie", "")
    assert "SameSite=none" in logout_cookie_hdr
    assert "Secure" in logout_cookie_hdr
    assert "Max-Age=0" in logout_cookie_hdr

    # 3. Persisted Swiggy OAuth token store self-heals missing cookie on /oauth/status refresh
    oauth_mgr = OAuth2PKCEClient(token_path=token_file)
    oauth_mgr.save_tokens("default", {"access_token": "tok_swiggy_persist_1"})
    heal_client = TestClient(main_mod.app, base_url="http://localhost:8000")
    heal_resp = heal_client.get("/oauth/status")
    assert heal_resp.status_code == 200
    heal_data = heal_resp.json()
    assert heal_data["authenticated"] is True
    assert heal_data["profile_authenticated"] is True
    assert heal_data["auth_method"] == "swiggy"
    assert f"{SESSION_COOKIE_NAME}=" in heal_resp.headers.get("set-cookie", "")

