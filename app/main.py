from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from app.mcp_client import LiveMCPError, SwiggyMCPGateway
from app.models import (
    AddressListResponse,
    CartPlan,
    CartSyncRequest,
    CartSyncResponse,
    MacroTargets,
    MonthlyEssentialsPlan,
    MonthlyEssentialsRequest,
    PhoneLoginRequest,
    PhoneLoginResponse,
    ProfileMergeRequest,
    ProfileMergeResponse,
    ProfileResponse,
    RecipeAllocationRequest,
    RecipeAllocationResponse,
    RerollEssentialsRequest,
    RerollItemRequest,
    StudentIntake,
    UserProfileData,
)
from app.nutrition import NutritionExtractor, compute_macro_targets
from app.oauth import OAuth2PKCEClient, OAuthError
from app.optimizer import (
    filter_candidates,
    item_reroll_group,
    optimize_cart,
    optimize_monthly_essentials,
    reroll_cart_item,
    reroll_monthly_essential,
)
from app.profile_store import (
    SESSION_COOKIE_NAME,
    ProfileStoreError,
    ProfileStoreProtocol,
    derive_phone_account_key,
    get_profile_store,
    get_supabase_config_status,
    inspect_supabase_key_warning,
    reconcile_guest_profile,
    sign_session_token,
    verify_session_token,
)
from app.recipes import allocate_recipes
from data.seed_nutrition import DEFAULT_DB_PATH, seed_database

load_dotenv()
logger = logging.getLogger(__name__)


def _get_db_path() -> Path:
    return Path(os.getenv("DATABASE_PATH", str(DEFAULT_DB_PATH)))


def _get_oauth_client() -> OAuth2PKCEClient:
    return OAuth2PKCEClient()


def _get_profile_store() -> ProfileStoreProtocol:
    return get_profile_store()


def _resolve_active_account_key(
    request: Request,
    oauth: OAuth2PKCEClient | None = None,
) -> str | None:
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    from_cookie = verify_session_token(cookie_token)
    if from_cookie:
        return from_cookie
    oauth_client = oauth or _get_oauth_client()
    summary = oauth_client.status_summary()
    if summary.get("authenticated") and summary.get("account_key"):
        return str(summary["account_key"])
    return None


def _resolve_cookie_settings(request: Request | None = None) -> tuple[bool, Literal["lax", "none", "strict"]]:
    """Compute (secure, samesite) safely for plain HTTP localhost vs HTTPS cross-origin deployments."""
    raw_secure = os.getenv("COOKIE_SECURE", "").strip().lower()
    if raw_secure in {"1", "true", "yes", "on"}:
        secure = True
    elif raw_secure in {"0", "false", "no", "off"}:
        secure = False
    else:
        proto = ""
        host = ""
        if request is not None:
            proto = (
                request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
                or request.url.scheme.lower()
            )
            host = (
                request.headers.get("x-forwarded-host")
                or request.headers.get("host")
                or request.url.hostname
                or ""
            ).split(":")[0].strip().lower()
        if proto == "https":
            secure = True
        elif host in {"localhost", "127.0.0.1", "0.0.0.0"} or proto == "http":
            # Plain HTTP localhost silently drops Secure cookies; never set Secure=True on http://localhost
            secure = False
        else:
            ui_url = os.getenv("UI_REDIRECT_URL", "").strip().lower()
            if ui_url.startswith("https://"):
                secure = True
            elif ui_url.startswith("http://localhost") or ui_url.startswith("http://127.0.0.1"):
                secure = False
            else:
                secure = os.getenv("APP_ENV", "development").strip().lower() == "production"

    raw_samesite = os.getenv("COOKIE_SAMESITE", "").strip().lower()
    if raw_samesite in {"lax", "none", "strict"}:
        samesite: Literal["lax", "none", "strict"] = raw_samesite  # type: ignore[assignment]
        if samesite == "none" and not secure:
            samesite = "lax"
    else:
        # Cross-origin HTTPS (e.g., Vercel <-> Render) requires SameSite=None; Secure=True,
        # while plain HTTP localhost requires SameSite=Lax; Secure=False.
        samesite = "none" if secure else "lax"
    return secure, samesite


def _attach_session_cookie(
    response: JSONResponse | RedirectResponse,
    account_key: str,
    request: Request | None = None,
) -> None:
    token = sign_session_token(account_key)
    secure, samesite = _resolve_cookie_settings(request)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite=samesite,
        secure=secure,
        max_age=60 * 60 * 24 * 30,
        path="/",
    )


def _clear_session_cookie(
    response: JSONResponse | RedirectResponse,
    request: Request | None = None,
) -> None:
    secure, samesite = _resolve_cookie_settings(request)
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path="/",
        secure=secure,
        samesite=samesite,
    )


_GATEWAY_CACHE: dict[tuple[str, str], SwiggyMCPGateway] = {}


def _get_gateway() -> SwiggyMCPGateway:
    db_path = _get_db_path()
    oauth = _get_oauth_client()
    # Only cache when using default factory so test monkeypatches remain isolated
    if type(oauth) is OAuth2PKCEClient and oauth.http_transport is None:
        key = (str(db_path), str(oauth.token_path or ""))
        cached = _GATEWAY_CACHE.get(key)
        if cached is not None:
            cached.instamart.use_mock = os.getenv("USE_MOCK_MCP", "true").strip().lower() in {"1", "true", "yes", "on"}
            cached.food.use_mock = cached.instamart.use_mock
            return cached
        gw = SwiggyMCPGateway(db_path=db_path, oauth_manager=oauth)
        _GATEWAY_CACHE[key] = gw
        return gw
    return SwiggyMCPGateway(db_path=db_path, oauth_manager=oauth)


async def _cache_reaper_loop(interval_seconds: float) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            for gw in list(_GATEWAY_CACHE.values()):
                gw.purge_expired_caches()
            NutritionExtractor(_get_db_path()).purge_expired_cache()
        except Exception:
            # Never crash background lifespan reaper on transient SQLite/lock errors
            pass


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed_database(_get_db_path())
    supa_warning = inspect_supabase_key_warning()
    if supa_warning:
        logger.warning(supa_warning)
    try:
        interval = float(os.getenv("CACHE_SWEEP_INTERVAL_SECONDS", "30"))
    except ValueError:
        interval = 30.0
    interval = max(1.0, min(interval, 300.0))
    reaper_task = asyncio.create_task(_cache_reaper_loop(interval))
    try:
        yield
    finally:
        reaper_task.cancel()
        with suppress(asyncio.CancelledError):
            await reaper_task


app = FastAPI(
    title="Swiggy Food for Thought 2.0",
    description="AI Student Nutrition & +/-10% Weekly Budget Planner aligned with Swiggy MCP (/im & /food)",
    version="0.1.0",
    lifespan=lifespan,
)

cors_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip() and origin.strip() != "*"
]
ui_redirect_raw = os.getenv("UI_REDIRECT_URL", "").strip()
if ui_redirect_raw:
    parsed_ui = urlparse(ui_redirect_raw)
    if parsed_ui.scheme in {"http", "https"} and parsed_ui.netloc:
        ui_origin = f"{parsed_ui.scheme}://{parsed_ui.netloc}"
        if ui_origin not in cors_origins:
            cors_origins.append(ui_origin)
if not cors_origins:
    cors_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check() -> dict[str, Any]:
    gateway = _get_gateway()
    return {
        "status": "ok",
        "mcp_mode": gateway.mode,
        "im_endpoint": gateway.instamart.endpoint_url,
        "food_endpoint": gateway.food.endpoint_url,
        "oauth": gateway.oauth.status_summary(),
        "supabase": get_supabase_config_status(),
    }


def _profile_store_error_response(exc: ProfileStoreError) -> JSONResponse:
    payload: dict[str, Any] = {"detail": str(exc)}
    if exc.status_code is not None:
        payload["upstream_status"] = exc.status_code
    if exc.code:
        payload["code"] = exc.code
    return JSONResponse(status_code=502, content=payload)


@app.get("/oauth/status")
async def oauth_status(request: Request) -> JSONResponse:
    """Return safe OAuth + profile session status without exposing raw tokens or phones."""
    gateway = _get_gateway()
    summary = gateway.oauth.status_summary()
    cookie_key = verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    active_key = _resolve_active_account_key(request, gateway.oauth)
    auth_method: Literal["phone", "swiggy"] | None = None
    if active_key:
        auth_method = "phone" if active_key.startswith("phone:") else "swiggy"
    payload = {
        "mcp_mode": gateway.mode,
        "redirect_uri": gateway.oauth.redirect_uri,
        **summary,
        "profile_authenticated": bool(active_key),
        "auth_method": auth_method,
        "account_key": active_key,
    }
    resp = JSONResponse(status_code=200, content=payload, headers={"Cache-Control": "no-store"})
    if active_key and cookie_key != active_key:
        _attach_session_cookie(resp, active_key, request=request)
    return resp


@app.get("/oauth/login")
async def oauth_login(
    channel: Literal["default", "instamart", "food"] = "default",
    redirect: bool = Query(default=False),
):
    """Start OAuth 2.1 + PKCE authorization flow against Swiggy MCP."""
    gateway = _get_gateway()
    resource_url = (
        gateway.instamart.endpoint_url
        if channel == "instamart"
        else gateway.food.endpoint_url
    )
    try:
        auth = await gateway.oauth.start_authorization(
            resource_url=resource_url,
            channel=channel,
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=502,
            content={"authenticated": False, "error": str(exc)},
        )

    if redirect:
        return RedirectResponse(url=auth["authorization_url"], status_code=302)
    return auth


@app.get("/oauth/callback")
async def oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    error_description: str | None = Query(default=None),
    redirect_to_ui: bool = Query(default=False),
):
    """Handle OAuth 2.1 callback, validate CSRF state, and exchange code + PKCE verifier."""
    ui_url = os.getenv("UI_REDIRECT_URL", "http://localhost:5173").rstrip("/")
    wants_html = redirect_to_ui or ("text/html" in request.headers.get("accept", "").lower())

    if error:
        msg = error_description or error
        if wants_html:
            from urllib.parse import urlencode
            return RedirectResponse(url=f"{ui_url}/?{urlencode({'auth': 'error', 'reason': msg})}", status_code=302)
        return JSONResponse(status_code=400, content={"authenticated": False, "error": msg})
    if not code or not state:
        msg = "Missing authorization code or state parameter."
        if wants_html:
            from urllib.parse import urlencode
            return RedirectResponse(url=f"{ui_url}/?{urlencode({'auth': 'error', 'reason': msg})}", status_code=302)
        return JSONResponse(status_code=400, content={"authenticated": False, "error": msg})

    oauth = _get_oauth_client()
    try:
        result = await oauth.exchange_code(code=code, state=state)
        _GATEWAY_CACHE.clear()
    except OAuthError as exc:
        status = 400 if "state" in str(exc).lower() or "pending" in str(exc).lower() else 502
        if wants_html:
            from urllib.parse import urlencode
            return RedirectResponse(url=f"{ui_url}/?{urlencode({'auth': 'error', 'reason': str(exc)})}", status_code=302)
        return JSONResponse(
            status_code=status,
            content={"authenticated": False, "error": str(exc)},
        )
    if wants_html:
        resp = RedirectResponse(url=f"{ui_url}/?auth=ok", status_code=302)
        if result.get("account_key"):
            _attach_session_cookie(resp, str(result["account_key"]), request=request)
        return resp
    resp_json = JSONResponse(status_code=200, content=result)
    if result.get("account_key"):
        _attach_session_cookie(resp_json, str(result["account_key"]), request=request)
    return resp_json


@app.post("/oauth/logout")
async def oauth_logout(request: Request) -> JSONResponse:
    """Best-effort revoke Swiggy MCP token and clear local token store + session cookie."""
    oauth = _get_oauth_client()
    token = oauth.load_access_token()
    if token:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(
                    "https://mcp.swiggy.com/auth/logout",
                    headers={"Authorization": f"Bearer {token}"},
                )
        except Exception:
            pass
    oauth.clear_tokens()
    _GATEWAY_CACHE.clear()
    resp = JSONResponse(status_code=200, content={"ok": True, "authenticated": False, "profile_authenticated": False})
    _clear_session_cookie(resp, request=request)
    return resp


@app.post("/auth/phone", response_model=PhoneLoginResponse)
async def phone_login(request: Request, body: PhoneLoginRequest):
    """Attach a signed HttpOnly session cookie keyed by HMAC-SHA256 phone hash."""
    try:
        account_key = derive_phone_account_key(body.phone)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    store = _get_profile_store()
    try:
        existing = await store.get_profile(account_key)
    except ProfileStoreError as exc:
        return _profile_store_error_response(exc)

    payload = PhoneLoginResponse(
        authenticated=True,
        auth_method="phone",
        account_key=account_key,
        has_saved_profile=existing is not None,
    )
    resp = JSONResponse(status_code=200, content=payload.model_dump())
    _attach_session_cookie(resp, account_key, request=request)
    return resp


@app.get("/profile", response_model=ProfileResponse)
async def get_user_profile(request: Request):
    """Fetch canonical saved profile from Supabase when signed in, else guest status."""
    account_key = _resolve_active_account_key(request)
    if not account_key:
        return ProfileResponse(
            authenticated=False,
            source="guest",
            account_key=None,
            profile=None,
            updated_at=None,
        )

    store = _get_profile_store()
    try:
        stored = await store.get_profile(account_key)
    except ProfileStoreError as exc:
        return _profile_store_error_response(exc)

    return ProfileResponse(
        authenticated=True,
        source=store.backend,
        account_key=account_key,
        profile=stored.profile if stored else None,
        updated_at=stored.updated_at if stored else None,
    )


@app.put("/profile", response_model=ProfileResponse)
async def save_user_profile(request: Request, profile: UserProfileData):
    """Upsert the signed-in user's profile in Supabase."""
    account_key = _resolve_active_account_key(request)
    if not account_key:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": "Sign in required to persist profile."},
        )

    store = _get_profile_store()
    try:
        stored = await store.upsert_profile(account_key, profile)
    except ProfileStoreError as exc:
        return _profile_store_error_response(exc)

    return ProfileResponse(
        authenticated=True,
        source=store.backend,
        account_key=account_key,
        profile=stored.profile,
        updated_at=stored.updated_at,
    )


@app.post("/profile/merge", response_model=ProfileMergeResponse)
async def merge_guest_profile(request: Request, payload: ProfileMergeRequest):
    """Reconcile a logged-out guest draft with Supabase on sign-in."""
    account_key = _resolve_active_account_key(request)
    if not account_key:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": "Sign in required to merge profile."},
        )

    store = _get_profile_store()
    try:
        return await reconcile_guest_profile(
            store=store,
            account_key=account_key,
            guest_profile=payload.guest_profile,
            guest_updated_at=payload.guest_updated_at,
            guest_dirty=payload.guest_dirty,
        )
    except ProfileStoreError as exc:
        return _profile_store_error_response(exc)


@app.delete("/profile")
async def delete_user_profile(request: Request):
    """Reset/remove the signed-in user's persisted profile (useful for demo reset)."""
    account_key = _resolve_active_account_key(request)
    if not account_key:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": "Sign in required to reset profile."},
        )

    store = _get_profile_store()
    try:
        await store.delete_profile(account_key)
    except ProfileStoreError as exc:
        return _profile_store_error_response(exc)

    return {"ok": True, "account_key": account_key, "deleted": True}


@app.get("/locations/addresses", response_model=AddressListResponse)
async def list_saved_addresses(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    latitude: float | None = Query(default=None, ge=-90, le=90),
    longitude: float | None = Query(default=None, ge=-180, le=180),
):
    """Fetch saved Swiggy delivery addresses (or mock hostel address when USE_MOCK_MCP=true)."""
    gateway = _get_gateway()
    try:
        return await gateway.list_addresses(
            page=page,
            page_size=page_size,
            latitude=latitude,
            longitude=longitude,
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": str(exc)},
        )
    except LiveMCPError as exc:
        status = 429 if "429" in str(exc) else 502
        return JSONResponse(status_code=status, content={"detail": str(exc)})


@app.get("/mcp/tools")
async def list_mcp_tools(
    server: Literal["im", "food"] = Query(default="im"),
) -> JSONResponse:
    """Inspect available MCP tools on /im or /food for live schema verification."""
    gateway = _get_gateway()
    client = gateway.instamart if server == "im" else gateway.food
    if not client._is_live_ready():
        mock_tools = (
            [
                {"name": "get_addresses", "description": "Mock saved addresses"},
                {"name": "search_products", "description": "Mock Instamart product search"},
                {"name": "your_go_to_items", "description": "Mock frequent grocery staples"},
                {"name": "get_cart", "description": "Mock Instamart cart"},
            ]
            if server == "im"
            else [
                {"name": "get_addresses", "description": "Mock saved addresses"},
                {"name": "search_restaurants", "description": "Mock restaurant search"},
                {"name": "search_menu", "description": "Mock dish search"},
                {"name": "get_food_cart", "description": "Mock Food cart"},
            ]
        )
        return JSONResponse(
            status_code=200,
            content={"server": server, "mode": "mock", "tools": mock_tools},
        )
    try:
        tools = await client.list_live_tools()
        return JSONResponse(
            status_code=200,
            content={"server": server, "mode": "live", "tools": tools},
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": str(exc)},
        )
    except LiveMCPError as exc:
        status = 429 if "429" in str(exc) else 502
        return JSONResponse(status_code=status, content={"detail": str(exc)})


@app.post("/intake/targets", response_model=MacroTargets)
async def calculate_intake_targets(intake: StudentIntake) -> MacroTargets:
    """Step 1 intake endpoint: computes daily + 7-day macros and +/-10% budget bounds."""
    return compute_macro_targets(intake)


@app.post("/plan", response_model=CartPlan)
async def create_nutrition_plan(intake: StudentIntake):
    """Fetches /im and /food candidates, extracts nutrition, and optimizes +/-10% budget cart."""
    targets = compute_macro_targets(intake)
    gateway = _get_gateway()
    try:
        candidates = await gateway.fetch_candidates(
            channel_mode=intake.channel_mode,
            city=intake.city,
            address_id=intake.address_id,
            latitude=intake.latitude,
            longitude=intake.longitude,
            dietary_preference=intake.dietary_preference,
            allergies=intake.allergies,
            appliances=intake.appliances,
            force_refresh=intake.force_refresh,
            include_monthly_essentials=intake.include_monthly_essentials,
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": str(exc)},
        )
    except LiveMCPError as exc:
        status = 429 if "429" in str(exc) else 502
        return JSONResponse(status_code=status, content={"detail": str(exc)})
    return optimize_cart(
        intake=intake,
        candidates=candidates,
        targets=targets,
        mcp_mode=gateway.mode,
    )


@app.post("/plan/reroll", response_model=CartPlan)
async def reroll_plan_item(request: RerollItemRequest):
    """
    Replace a single disliked item strictly within its same culinary/protein line
    (e.g. chicken/egg/fish stays chicken/egg/fish, never oats/bread).
    """
    intake = request.plan.intake
    gateway = _get_gateway()
    try:
        candidates = await gateway.fetch_candidates(
            channel_mode=intake.channel_mode,
            city=intake.city,
            address_id=intake.address_id,
            latitude=intake.latitude,
            longitude=intake.longitude,
            dietary_preference=intake.dietary_preference,
            allergies=intake.allergies,
            appliances=intake.appliances,
            force_refresh=False,
            include_monthly_essentials=intake.include_monthly_essentials,
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": str(exc)},
        )
    except LiveMCPError as exc:
        status = 429 if "429" in str(exc) else 502
        return JSONResponse(status_code=status, content={"detail": str(exc)})

    target_row = next(
        (p for p in request.plan.items if p.item.item_id == request.target_item_id),
        None,
    )
    if target_row is not None and gateway.mode == "live":
        target_group = item_reroll_group(target_row.item)
        if target_group == "animal_protein_instamart":
            merged_excluded = {
                *intake.excluded_item_ids,
                *request.excluded_item_ids,
                request.target_item_id,
            }
            check_intake = intake.model_copy(update={"excluded_item_ids": list(merged_excluded)})
            existing_group = [
                c
                for c in filter_candidates(candidates, check_intake)
                if item_reroll_group(c) == target_group
            ]
            if not existing_group:
                # Fetch targeted live egg/fish alternatives only when permitted by diet & allergies
                reroll_queries = [
                    q
                    for q in ("eggs", "fish")
                    if not (q == "eggs" and ("egg" in intake.allergies or intake.dietary_preference not in {"eggetarian", "non_veg"}))
                    and not (q == "fish" and ("fish" in intake.allergies or intake.dietary_preference != "non_veg"))
                ]
                for live_q in reroll_queries:
                    try:
                        extra = await gateway.instamart.search_catalog(
                            query=live_q,
                            city=intake.city,
                            address_id=intake.address_id,
                            latitude=intake.latitude,
                            longitude=intake.longitude,
                            dietary_preference=intake.dietary_preference,
                        )
                        seen_ids = {c.item_id for c in candidates}
                        candidates.extend(c for c in extra if c.item_id not in seen_ids)
                        if extra:
                            break
                    except (OAuthError, LiveMCPError):
                        break

    return reroll_cart_item(
        plan=request.plan,
        target_item_id=request.target_item_id,
        candidates=candidates,
        excluded_item_ids=request.excluded_item_ids,
    )


@app.post("/essentials/plan", response_model=MonthlyEssentialsPlan)
async def create_monthly_essentials_plan(request: MonthlyEssentialsRequest):
    """Independently compute 1-month cooking & pantry essentials within monthly_budget_inr."""
    gateway = _get_gateway()
    try:
        candidates = await gateway.fetch_candidates(
            channel_mode="instamart_only",
            city=request.city,
            address_id=request.address_id,
            latitude=request.latitude,
            longitude=request.longitude,
            dietary_preference=request.dietary_preference,
            allergies=request.allergies,
            appliances=request.appliances,
            force_refresh=request.force_refresh,
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": str(exc)},
        )
    except LiveMCPError as exc:
        status = 429 if "429" in str(exc) else 502
        return JSONResponse(status_code=status, content={"detail": str(exc)})
    return optimize_monthly_essentials(
        request=request,
        candidates=candidates,
        mcp_mode=gateway.mode,
    )


@app.post("/essentials/reroll", response_model=MonthlyEssentialsPlan)
async def reroll_monthly_essentials_item(request: RerollEssentialsRequest):
    """Swap a disliked 1-month essential independently of the weekly plan."""
    req = request.plan.request
    gateway = _get_gateway()
    try:
        candidates = await gateway.fetch_candidates(
            channel_mode="instamart_only",
            city=req.city,
            address_id=req.address_id,
            latitude=req.latitude,
            longitude=req.longitude,
            dietary_preference=req.dietary_preference,
            allergies=req.allergies,
            appliances=req.appliances,
            force_refresh=False,
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": str(exc)},
        )
    except LiveMCPError as exc:
        status = 429 if "429" in str(exc) else 502
        return JSONResponse(status_code=status, content={"detail": str(exc)})
    return reroll_monthly_essential(
        plan=request.plan,
        target_item_id=request.target_item_id,
        candidates=candidates,
        excluded_item_ids=request.excluded_item_ids,
    )


@app.post("/cart/sync", response_model=CartSyncResponse)
async def sync_cart(request: CartSyncRequest):
    """Syncs selected Weekly Plan and/or Monthly Essentials items to /im and/or /food MCP."""
    gateway = _get_gateway()

    if request.weekly_items is not None or request.monthly_items is not None:
        selected_weekly = (
            [it.model_copy(update={"source_plan": "weekly"}) for it in (request.weekly_items or [])]
            if request.include_weekly
            else []
        )
        selected_monthly = (
            [it.model_copy(update={"source_plan": "monthly"}) for it in (request.monthly_items or [])]
            if request.include_monthly
            else []
        )
    else:
        selected_weekly = (
            [it.model_copy() for it in request.items if it.source_plan != "monthly"]
            if request.include_weekly
            else []
        )
        selected_monthly = (
            [it.model_copy() for it in request.items if it.source_plan == "monthly"]
            if request.include_monthly
            else []
        )

    working_items = [*selected_weekly, *selected_monthly]
    weekly_planned_total = round(sum(it.unit_price_inr * it.quantity for it in selected_weekly), 2)
    monthly_planned_total = round(sum(it.unit_price_inr * it.quantity for it in selected_monthly), 2)

    if not working_items:
        return CartSyncResponse(
            synced=False,
            mcp_mode=gateway.mode,  # type: ignore[arg-type]
            included_weekly=False,
            included_monthly=False,
            weekly_planned_total_inr=0.0,
            monthly_planned_total_inr=0.0,
            instamart_verified_total_inr=0.0,
            food_verified_total_inr=0.0,
            grand_verified_total_inr=0.0,
            checkout_ready=False,
            within_budget_tolerance=True,
            details=["No items selected for sync. Enable include_weekly and/or include_monthly with planned items."],
        )

    try:
        response = await gateway.sync_and_verify(
            items=working_items,
            verify_checkout=request.verify_checkout,
            fees_and_taxes_inr=request.fees_and_taxes_inr,
            address_id=request.address_id,
            latitude=request.latitude,
            longitude=request.longitude,
        )
    except OAuthError as exc:
        return JSONResponse(
            status_code=401,
            content={"needs_auth": True, "detail": str(exc)},
        )
    except LiveMCPError as exc:
        status = 429 if "429" in str(exc) else 502
        return JSONResponse(status_code=status, content={"detail": str(exc)})

    weekly_cap = (
        round(request.weekly_budget_inr * 1.10, 2)
        if (request.include_weekly and selected_weekly and request.weekly_budget_inr is not None)
        else 0.0
    )
    monthly_cap = (
        round(request.monthly_essentials_budget_inr, 2)
        if (request.include_monthly and selected_monthly and request.monthly_essentials_budget_inr > 0)
        else 0.0
    )

    response.included_weekly = bool(request.include_weekly and selected_weekly)
    response.included_monthly = bool(request.include_monthly and selected_monthly)
    response.weekly_planned_total_inr = weekly_planned_total
    response.monthly_planned_total_inr = monthly_planned_total

    scope_parts: list[str] = []
    if response.included_weekly:
        scope_parts.append(f"Weekly Plan ({len(selected_weekly)} items, planned ₹{weekly_planned_total:.2f})")
    if response.included_monthly:
        scope_parts.append(f"Monthly Essentials ({len(selected_monthly)} items, planned ₹{monthly_planned_total:.2f})")
    if scope_parts:
        response.details.insert(0, f"Sync scope: {' + '.join(scope_parts)}.")

    if weekly_cap <= 0 and monthly_cap <= 0:
        return response

    # Preserve full budget allowance for whichever portion has an explicit cap (if only one side has cap, allow the other side's planned subtotal too)
    unbounded_part = 0.0
    if response.included_weekly and weekly_cap <= 0:
        unbounded_part += weekly_planned_total
    if response.included_monthly and monthly_cap <= 0:
        unbounded_part += monthly_planned_total
    budget_max = round(weekly_cap + monthly_cap + unbounded_part, 2)

    trimmed_items: list[str] = []
    weekly_trimmed: list[str] = []
    monthly_trimmed: list[str] = []

    def _trim_one_lowest_value_unit() -> tuple[str, str] | None:
        if not working_items:
            return None
        worst_idx = min(
            range(len(working_items)),
            key=lambda idx: (
                gateway.resolve_item_protein(working_items[idx])
                / max(1.0, working_items[idx].unit_price_inr),
                gateway.resolve_item_protein(working_items[idx]),
                -working_items[idx].quantity,
            ),
        )
        target = working_items[worst_idx]
        name = target.name
        src = target.source_plan
        if target.quantity > 1:
            target.quantity -= 1
        else:
            working_items.pop(worst_idx)
        return name, src

    max_rounds = 12
    rounds = 0
    while response.grand_verified_total_inr > budget_max and working_items and rounds < max_rounds:
        rounds += 1
        excess = response.grand_verified_total_inr - budget_max
        removed_price = 0.0
        # Batch enough lowest protein/rupee units to cover observed excess before re-hitting MCP
        while working_items and (removed_price < excess or not trimmed_items):
            worst_idx = min(
                range(len(working_items)),
                key=lambda idx: (
                    gateway.resolve_item_protein(working_items[idx])
                    / max(1.0, working_items[idx].unit_price_inr),
                    gateway.resolve_item_protein(working_items[idx]),
                    -working_items[idx].quantity,
                ),
            )
            removed_price += working_items[worst_idx].unit_price_inr
            trimmed = _trim_one_lowest_value_unit()
            if trimmed:
                t_name, t_src = trimmed
                trimmed_items.append(t_name)
                if t_src == "monthly":
                    monthly_trimmed.append(t_name)
                else:
                    weekly_trimmed.append(t_name)
            if removed_price >= excess:
                break

        response = await gateway.sync_and_verify(
            items=working_items,
            verify_checkout=request.verify_checkout,
            fees_and_taxes_inr=request.fees_and_taxes_inr,
            address_id=request.address_id,
            latitude=request.latitude,
            longitude=request.longitude,
        )

    response.included_weekly = bool(request.include_weekly and selected_weekly)
    response.included_monthly = bool(request.include_monthly and selected_monthly)
    response.weekly_planned_total_inr = round(
        sum(it.unit_price_inr * it.quantity for it in working_items if it.source_plan != "monthly"),
        2,
    )
    response.monthly_planned_total_inr = round(
        sum(it.unit_price_inr * it.quantity for it in working_items if it.source_plan == "monthly"),
        2,
    )
    response.weekly_trimmed_items = weekly_trimmed
    response.monthly_trimmed_items = monthly_trimmed
    if scope_parts and not any(d.startswith("Sync scope:") for d in response.details):
        response.details.insert(0, f"Sync scope: {' + '.join(scope_parts)}.")

    if trimmed_items:
        response.resynced = True
        response.trimmed_items = trimmed_items
        trim_notes: list[str] = []
        if weekly_trimmed:
            trim_notes.append(f"Weekly trimmed: {', '.join(weekly_trimmed)}")
        if monthly_trimmed:
            trim_notes.append(f"Monthly trimmed: {', '.join(monthly_trimmed)}")
        response.details.append(
            f"Trimmed {len(trimmed_items)} unit(s) ({'; '.join(trim_notes)}) "
            f"to stay within budget cap (INR {budget_max:.2f}) and re-synced."
        )

    response.within_budget_tolerance = response.grand_verified_total_inr <= budget_max
    if not response.within_budget_tolerance:
        response.checkout_ready = False
        response.details.append(
            f"Verified total INR {response.grand_verified_total_inr:.2f} still exceeds "
            f"budget cap INR {budget_max:.2f} after trimming all items."
        )
    return response


@app.post("/recipes/allocate", response_model=RecipeAllocationResponse)
async def allocate_cart_recipes(
    request: RecipeAllocationRequest,
) -> RecipeAllocationResponse:
    """Future-scope endpoint: scores highest-resource-allocated recipes from cart items."""
    return allocate_recipes(request=request, db_path=_get_db_path())
