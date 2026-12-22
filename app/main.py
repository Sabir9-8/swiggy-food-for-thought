"""FastAPI application for Swiggy Food for Thought 2.0."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import secrets
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.ai_recipe_generator import generate_ai_recipes_with_gemini
from app.auth import SwiggyOAuthManager, redact_secrets
from app.cart_sync import sync_cart_per_item
from app.config import PROJECT_ROOT, Settings, get_settings
from app.gemini_curator import curate_catalog_with_gemini, generate_meal_schedule_with_gemini
from app.mcp_client import MCPAuthRequiredError, MCPToolError, SwiggyMCPClient
from app.models import (
    CartPlan,
    CartPreviewRequest,
    CartPreviewResponse,
    CartSyncRequest,
    CartSyncResponse,
    PhoneLoginRequest,
    PhoneLoginResponse,
    ProfileMergeRequest,
    ProfileMergeResponse,
    ProfileResponse,
    RecipePlan,
    RerollRequest,
    SlotRerollRequest,
    StudentIntake,
    UserProfileData,
)
from app.nutrition import NutritionResolver
from app.optimizer import optimize_cart, reroll_plan
from app.pg_offsets import PG_PRESETS, compute_pg_offsets, parse_custom_pg_menu_with_gemini
from app.profile_store import (
    SESSION_COOKIE_NAME,
    SWIGGY_COOKIE_NAME,
    InMemoryProfileStore,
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
from app.telemetry import compute_planner_metrics, record_recovery_events
from app.recipe_planner import (
    build_cart_preview,
    build_recipe_plan,
    extract_bom_queries,
    reroll_recipe_slot,
    resolve_recipe_plan_skus,
)
from data.seed_nutrition import seed_database

logger = logging.getLogger(__name__)


def _resolve_cookie_settings(
    cfg: Settings,
    request: Request | None = None,
) -> tuple[bool, Literal["lax", "none", "strict"]]:
    """Compute (secure, samesite) safely for plain HTTP localhost vs HTTPS cross-origin deployments."""
    if cfg.cookie_secure in {"1", "true", "yes", "on"}:
        secure = True
    elif cfg.cookie_secure in {"0", "false", "no", "off"}:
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
            secure = False
        elif cfg.ui_redirect_url.startswith("https://"):
            secure = True
        else:
            secure = False

    if cfg.cookie_samesite in {"lax", "none", "strict"}:
        samesite: Literal["lax", "none", "strict"] = cfg.cookie_samesite  # type: ignore[assignment]
        if samesite == "none" and not secure:
            samesite = "lax"
    else:
        samesite = "none" if secure else "lax"
    return secure, samesite


def _attach_session_cookie(
    response: JSONResponse | RedirectResponse,
    account_key: str,
    cfg: Settings,
    request: Request | None = None,
    cookie_name: str = SESSION_COOKIE_NAME,
) -> None:
    token = sign_session_token(account_key, secret=cfg.profile_hash_secret or None)
    secure, samesite = _resolve_cookie_settings(cfg, request=request)
    response.set_cookie(
        key=cookie_name,
        value=token,
        httponly=True,
        samesite=samesite,
        secure=secure,
        max_age=60 * 60 * 24 * 30,
        path="/",
    )


def _clear_session_cookie(
    response: JSONResponse | RedirectResponse,
    cfg: Settings,
    request: Request | None = None,
    cookie_name: str = SESSION_COOKIE_NAME,
) -> None:
    secure, samesite = _resolve_cookie_settings(cfg, request=request)
    response.delete_cookie(
        cookie_name,
        path="/",
        secure=secure,
        samesite=samesite,
    )


def _profile_store_error_response(exc: ProfileStoreError) -> JSONResponse:
    payload: dict[str, Any] = {"detail": str(exc)}
    if exc.status_code is not None:
        payload["upstream_status"] = exc.status_code
    if exc.code:
        payload["code"] = exc.code
    return JSONResponse(status_code=502, content=payload)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    seed_database(cfg.nutrition_db_path)

    supa_warning = inspect_supabase_key_warning(cfg.supabase_service_role_key)
    if supa_warning:
        logger.warning(supa_warning)

    mcp_http_client = httpx.AsyncClient(
        timeout=20.0,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    )
    gemini_http_client = httpx.AsyncClient(
        timeout=25.0,
        limits=httpx.Limits(max_connections=15, max_keepalive_connections=10),
    )
    oauth = SwiggyOAuthManager(cfg)
    nutrition = NutritionResolver(cfg)
    mcp_client = SwiggyMCPClient(cfg, oauth=oauth, nutrition=nutrition, http_client=mcp_http_client)
    fallback_profile_store = InMemoryProfileStore()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            await oauth.aclose()
            await mcp_http_client.aclose()
            await gemini_http_client.aclose()

    def _get_profile_store() -> ProfileStoreProtocol:
        return get_profile_store(cfg, fallback_store=fallback_profile_store)

    def _resolve_active_account_key(request: Request, cookie_name: str = SESSION_COOKIE_NAME) -> str | None:
        cookie_token = request.cookies.get(cookie_name)
        return verify_session_token(cookie_token, secret=cfg.profile_hash_secret or None)

    application = FastAPI(
        title="Swiggy Food for Thought 2.0",
        version="2.0.0",
        description="Dual-horizon student meal planner powered by Swiggy MCP & IFCT/INDB nutrition.",
        lifespan=lifespan,
    )

    application.state.settings = cfg
    application.state.oauth = oauth
    application.state.nutrition = nutrition
    application.state.mcp_client = mcp_client
    application.state.mcp_http_client = mcp_http_client
    application.state.gemini_http_client = gemini_http_client
    application.state.fallback_profile_store = fallback_profile_store

    allowed_origins = [o.strip().rstrip("/") for o in cfg.cors_origins if o.strip() and o.strip() != "*"]
    if cfg.ui_redirect_url:
        parsed_ui = urlparse(cfg.ui_redirect_url)
        if parsed_ui.scheme in {"http", "https"} and parsed_ui.netloc:
            ui_origin = f"{parsed_ui.scheme}://{parsed_ui.netloc}"
            if ui_origin not in allowed_origins:
                allowed_origins.append(ui_origin)
    if not allowed_origins:
        allowed_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]

    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "version": "2.0.0",
            "use_mock_mcp": cfg.use_mock_mcp,
            "authenticated": True if cfg.use_mock_mcp else oauth.is_authenticated(),
            "gemini_enabled": bool(cfg.gemini_api_key),
            "gemini_model": cfg.gemini_model if cfg.gemini_api_key else None,
            "supabase": get_supabase_config_status(cfg),
        }

    @application.get("/pg-presets")
    async def list_pg_presets() -> dict[str, object]:
        return {
            "presets": [
                {
                    "id": spec.preset,
                    "label": spec.label,
                    "description": spec.description,
                    "daily_protein_g": spec.daily_protein_g,
                    "daily_calories_kcal": spec.daily_calories_kcal,
                    "weekly_protein_g": spec.daily_protein_g * 7,
                    "weekly_calories_kcal": spec.daily_calories_kcal * 7,
                }
                for spec in PG_PRESETS.values()
            ]
        }

    @application.get("/auth/status")
    async def auth_status(request: Request) -> JSONResponse:
        summary = oauth.status()
        cookie_key = _resolve_active_account_key(request, SESSION_COOKIE_NAME)
        swiggy_cookie_key = _resolve_active_account_key(request, SWIGGY_COOKIE_NAME)
        auth_method: Literal["phone", "swiggy", "demo"] | None = None
        if cookie_key:
            if cookie_key.startswith("phone:"):
                auth_method = "phone"
            elif cookie_key.startswith("demo:"):
                auth_method = "demo"
            else:
                auth_method = "swiggy"
        has_swiggy_cookie = bool(
            (cookie_key and cookie_key.startswith("swiggy:"))
            or (swiggy_cookie_key and swiggy_cookie_key.startswith("swiggy:"))
        )
        # Never expose another browser's disk token_store into a cookie-less incognito window,
        # but preserve Swiggy live connection even if user switches profile key to phone:...
        swiggy_authenticated = bool(summary.get("authenticated")) and has_swiggy_cookie
        payload = {
            "use_mock_mcp": cfg.use_mock_mcp,
            "authenticated": True if cfg.use_mock_mcp else swiggy_authenticated,
            "expired": False if cfg.use_mock_mcp else (bool(summary.get("expired")) if has_swiggy_cookie else False),
            "scope": summary.get("scope") if has_swiggy_cookie else None,
            "has_refresh_token": bool(summary.get("has_refresh_token")) if has_swiggy_cookie else False,
            "profile_authenticated": bool(cookie_key),
            "auth_method": auth_method,
            "account_key": cookie_key,
            "gemini_enabled": bool(cfg.gemini_api_key),
            "gemini_model": cfg.gemini_model if cfg.gemini_api_key else None,
        }
        return JSONResponse(status_code=200, content=payload, headers={"Cache-Control": "no-store"})

    @application.get("/auth/login")
    async def auth_login() -> dict[str, str]:
        client_id = await oauth.ensure_registered_client()
        return oauth.build_authorization_url(client_id=client_id)

    @application.get("/auth/callback")
    async def auth_callback(
        request: Request,
        code: str = Query(...),
        state: str = Query(...),
        fmt: str | None = Query(default=None, alias="format"),
    ):
        try:
            record = await oauth.exchange_code(code=code, state=state)
            mcp_client.clear_address_cache()
            redirect_target = f"{cfg.ui_redirect_url}/?auth=success" if cfg.ui_redirect_url else "/?auth=success"
            if fmt == "json":
                resp: JSONResponse | RedirectResponse = JSONResponse(
                    status_code=200,
                    content={
                        "status": "authenticated",
                        "profile_authenticated": bool(record.account_key),
                        "auth_method": "swiggy",
                        **oauth.status(),
                    },
                )
            else:
                resp = RedirectResponse(url=redirect_target, status_code=302)
            if record.account_key:
                _attach_session_cookie(resp, record.account_key, cfg, request=request, cookie_name=SESSION_COOKIE_NAME)
                _attach_session_cookie(resp, record.account_key, cfg, request=request, cookie_name=SWIGGY_COOKIE_NAME)
            return resp
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except Exception as exc:
            raise HTTPException(status_code=502, detail=redact_secrets(str(exc))) from None

    @application.post("/auth/logout")
    async def auth_logout(request: Request) -> JSONResponse:
        oauth.clear_token()
        mcp_client.clear_address_cache()
        resp = JSONResponse(
            status_code=200,
            content={"status": "logged_out", "authenticated": False, "profile_authenticated": False},
        )
        _clear_session_cookie(resp, cfg, request=request, cookie_name=SESSION_COOKIE_NAME)
        _clear_session_cookie(resp, cfg, request=request, cookie_name=SWIGGY_COOKIE_NAME)
        return resp

    @application.post("/auth/phone", response_model=PhoneLoginResponse)
    async def phone_login(request: Request, body: PhoneLoginRequest):
        """Disabled until OTP verification is added."""
        raise HTTPException(
            status_code=403,
            detail="Phone login is disabled pending OTP verification. Sign in with Swiggy OAuth instead.",
        )

    @application.post("/auth/demo")
    async def demo_login(request: Request) -> JSONResponse:
        """Issue an isolated per-browser session cookie for Supabase profile saving in Mock MCP mode."""
        if not cfg.use_mock_mcp:
            raise HTTPException(
                status_code=403,
                detail="Demo profile sessions are disabled in live MCP mode.",
            )
        account_key = _resolve_active_account_key(request, SESSION_COOKIE_NAME)
        if not account_key:
            account_key = f"demo:{secrets.token_hex(16)}"
        resp = JSONResponse(
            status_code=200,
            content={
                "use_mock_mcp": True,
                "authenticated": True,
                "profile_authenticated": True,
                "auth_method": "demo",
                "account_key": account_key,
            },
            headers={"Cache-Control": "no-store"},
        )
        _attach_session_cookie(resp, account_key, cfg, request=request, cookie_name=SESSION_COOKIE_NAME)
        return resp

    @application.get("/profile", response_model=ProfileResponse)
    async def get_user_profile(request: Request):
        """Fetch saved user profile from Supabase when signed in, else guest metadata."""
        account_key = _resolve_active_account_key(request)
        store = _get_profile_store()
        if not account_key:
            return ProfileResponse(
                authenticated=False,
                source="guest",
                storage_backend=store.backend,
                account_key=None,
                profile=None,
                updated_at=None,
            )
        try:
            stored = await store.get_profile(account_key)
        except ProfileStoreError as exc:
            return _profile_store_error_response(exc)

        if stored is None:
            return ProfileResponse(
                authenticated=True,
                source=store.backend,
                storage_backend=store.backend,
                account_key=account_key,
                profile=None,
                updated_at=None,
            )
        return ProfileResponse(
            authenticated=True,
            source=stored.backend,
            storage_backend=stored.backend,
            account_key=account_key,
            profile=stored.profile,
            updated_at=stored.updated_at,
        )

    @application.put("/profile", response_model=ProfileResponse)
    async def put_user_profile(request: Request, profile: UserProfileData):
        """Explicitly upsert the signed-in user's profile in Supabase."""
        account_key = _resolve_active_account_key(request)
        if not account_key:
            return JSONResponse(
                status_code=401,
                content={"needs_auth": True, "detail": "Sign in required to save profile."},
            )
        store = _get_profile_store()
        try:
            saved = await store.upsert_profile(account_key, profile)
        except ProfileStoreError as exc:
            return _profile_store_error_response(exc)

        return ProfileResponse(
            authenticated=True,
            source=saved.backend,
            storage_backend=saved.backend,
            account_key=account_key,
            profile=saved.profile,
            updated_at=saved.updated_at,
        )

    @application.post("/profile/merge", response_model=ProfileMergeResponse)
    async def merge_guest_profile(request: Request, payload: ProfileMergeRequest):
        """Reconcile a logged-out guest draft with Supabase on login."""
        account_key = _resolve_active_account_key(request)
        if not account_key:
            return JSONResponse(
                status_code=401,
                content={"needs_auth": True, "detail": "Sign in required to merge guest profile."},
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

    @application.delete("/profile")
    async def delete_user_profile(request: Request):
        """Remove the signed-in user's persisted profile (for demo reset)."""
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

    @application.get("/addresses")
    async def get_addresses():
        try:
            addresses = await mcp_client.get_addresses()
            return {"addresses": addresses, "use_mock_mcp": cfg.use_mock_mcp}
        except MCPAuthRequiredError as exc:
            return JSONResponse(
                status_code=401,
                content={"detail": str(exc), "login_url": exc.login_url},
            )
        except MCPToolError as exc:
            msg = redact_secrets(str(exc))
            code = 429 if "429" in msg else 502
            raise HTTPException(
                status_code=code,
                detail="Swiggy MCP is temporarily rate-limiting requests (HTTP 429). Please wait 20–30 seconds and retry."
                if code == 429
                else msg,
            ) from None

    @application.post("/plan", response_model=CartPlan)
    async def create_plan(intake: StudentIntake):
        if not cfg.use_mock_mcp and not (intake.address_id or intake.addressId):
            raise HTTPException(
                status_code=400,
                detail="A real Swiggy addressId is required before generating a plan in live mode.",
            )
        try:
            catalog, queries_used = await mcp_client.fetch_catalog(intake)
            ai_used = False
            if not cfg.use_mock_mcp and cfg.gemini_api_key:
                catalog, ai_used = await curate_catalog_with_gemini(
                    catalog,
                    settings=cfg,
                    http_client=gemini_http_client,
                )
            plan = optimize_cart(catalog=catalog, intake=intake, queries_used=queries_used)
            plan.ai_curated = ai_used
            plan.ai_provider = f"gemini:{cfg.gemini_model}" if ai_used else None
            if ai_used and intake.include_ai_schedule:
                plan.meal_schedule = await generate_meal_schedule_with_gemini(
                    plan,
                    intake,
                    settings=cfg,
                    http_client=gemini_http_client,
                )
            return plan
        except MCPAuthRequiredError as exc:
            return JSONResponse(
                status_code=401,
                content={"detail": str(exc), "login_url": exc.login_url},
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except MCPToolError as exc:
            msg = redact_secrets(str(exc))
            code = 429 if "429" in msg else 502
            raise HTTPException(
                status_code=code,
                detail="Swiggy MCP is temporarily rate-limiting requests (HTTP 429). Please wait 20–30 seconds and retry."
                if code == 429
                else msg,
            ) from None

    @application.post("/plan/schedule")
    async def generate_plan_schedule(plan: CartPlan) -> dict[str, Any]:
        """Lazily generate the 7-day student hostel meal schedule for an existing CartPlan."""
        schedule = await generate_meal_schedule_with_gemini(
            plan,
            plan.intake,
            settings=cfg,
            http_client=gemini_http_client,
        )
        return {"plan_id": plan.plan_id, "meal_schedule": schedule}

    @application.post("/plan/reroll", response_model=CartPlan)
    async def reroll_item(payload: RerollRequest):
        if not cfg.use_mock_mcp and not (payload.plan.intake.address_id or payload.plan.intake.addressId):
            raise HTTPException(
                status_code=400,
                detail="A real Swiggy addressId is required in live mode.",
            )
        try:
            catalog, _ = await mcp_client.fetch_catalog(payload.plan.intake)
            ai_used = False
            if not cfg.use_mock_mcp and cfg.gemini_api_key:
                catalog, ai_used = await curate_catalog_with_gemini(
                    catalog,
                    settings=cfg,
                    http_client=gemini_http_client,
                )
            updated = reroll_plan(
                existing_plan=payload.plan,
                exclude_item_id=payload.exclude_item_id,
                catalog=catalog,
            )
            updated.ai_curated = ai_used
            updated.ai_provider = f"gemini:{cfg.gemini_model}" if ai_used else None
            return updated
        except MCPAuthRequiredError as exc:
            return JSONResponse(
                status_code=401,
                content={"detail": str(exc), "login_url": exc.login_url},
            )
        except MCPToolError as exc:
            msg = redact_secrets(str(exc))
            code = 429 if "429" in msg else 502
            raise HTTPException(
                status_code=code,
                detail="Swiggy MCP is temporarily rate-limiting requests (HTTP 429). Please wait 20–30 seconds and retry."
                if code == 429
                else msg,
            ) from None

    @application.post("/plan/recipes", response_model=RecipePlan)
    async def create_recipe_plan(intake: StudentIntake):
        address_id = intake.address_id or intake.addressId
        if not cfg.use_mock_mcp and not address_id:
            raise HTTPException(
                status_code=400,
                detail="A real Swiggy addressId is required before generating a recipe plan in live mode.",
            )
        try:
            # Step 1: Parse custom PG menu via Gemini (+ SQLite cache) & ground AI recipes
            pg_preview, _ = (
                await parse_custom_pg_menu_with_gemini(
                    intake,
                    settings=cfg,
                    http_client=gemini_http_client,
                )
                if intake.pg_preset == "custom" and intake.pg_custom_description and cfg.gemini_api_key
                else compute_pg_offsets(intake)
            )
            ai_recipes = []
            ai_rec_used = False
            if not cfg.use_mock_mcp and cfg.gemini_api_key:
                cached_real_skus = mcp_client.get_cached_catalog_for_address(address_id or "")
                ai_recipes, ai_rec_used = await generate_ai_recipes_with_gemini(
                    intake,
                    pg_preview,
                    catalog=cached_real_skus or None,
                    settings=cfg,
                    http_client=gemini_http_client,
                )
            # Step 2: Solve the 7x3 Recipe Matrix (AI recipes + static fallback, strict validation)
            draft = build_recipe_plan(
                catalog=[],
                intake=intake,
                settings=cfg,
                extra_recipes=ai_recipes,
                ai_curated=ai_rec_used,
                pg_override=pg_preview,
            )
            # Step 3: Fetch ONLY the exact Reverse-BOM ingredients live from Swiggy MCP
            im_queries, food_queries = extract_bom_queries(draft)
            catalog, queries_used = await mcp_client.fetch_catalog_for_queries(
                address_id=address_id or "",
                im_queries=im_queries,
                food_queries=food_queries,
                diet=intake.diet,
                allow_food_topup=intake.allow_food_topup,
            )
            # Step 4: Optionally curate live SKUs with Gemini AI (SQLite cached)
            ai_sku_used = False
            if not cfg.use_mock_mcp and cfg.gemini_api_key and catalog:
                catalog, ai_sku_used = await curate_catalog_with_gemini(
                    catalog,
                    settings=cfg,
                    http_client=gemini_http_client,
                    min_uncached_skus=cfg.gemini_curator_min_uncached,
                )
            # Step 5: Resolve real SKUs & 3-tier macros onto the Reverse-BOM
            t_resolve = time.perf_counter()
            resolved_plan = resolve_recipe_plan_skus(
                draft,
                catalog=catalog,
                settings=cfg,
                queries_used=queries_used,
                ai_curated=(ai_rec_used or ai_sku_used),
            )
            resolve_ms = (time.perf_counter() - t_resolve) * 1000.0
            if resolved_plan.recovery_events:
                record_recovery_events(
                    cfg.nutrition_db_path,
                    resolved_plan.recovery_events,
                    latency_ms=resolve_ms,
                    jsonl_path=cfg.telemetry_jsonl_path,
                )
            if pg_preview.ai_parsed or pg_preview.provided_staples:
                resolved_plan = resolved_plan.model_copy(
                    update={"pg_baseline_macros": pg_preview}
                )
            return resolved_plan
        except MCPAuthRequiredError as exc:
            return JSONResponse(
                status_code=401,
                content={"detail": str(exc), "login_url": exc.login_url},
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except MCPToolError as exc:
            msg = redact_secrets(str(exc))
            code = 429 if "429" in msg else 502
            raise HTTPException(
                status_code=code,
                detail="Swiggy MCP is temporarily rate-limiting requests (HTTP 429). Please wait 20–30 seconds and retry."
                if code == 429
                else msg,
            ) from None

    @application.post("/plan/reroll-slot", response_model=RecipePlan)
    async def reroll_slot(payload: SlotRerollRequest):
        address_id = payload.plan.intake.address_id or payload.plan.intake.addressId
        if not cfg.use_mock_mcp and not address_id:
            raise HTTPException(
                status_code=400,
                detail="A real Swiggy addressId is required in live mode.",
            )
        try:
            # Reroll slot first, then fetch ONLY the updated exact BOM queries (cached ones cost 0 MCP calls!)
            swapped = reroll_recipe_slot(
                existing_plan=payload.plan,
                day=payload.day,
                slot=payload.slot,
                catalog=[],
                exclude_recipe_id=payload.exclude_recipe_id,
                settings=cfg,
            )
            im_queries, food_queries = extract_bom_queries(swapped)
            catalog, queries_used = await mcp_client.fetch_catalog_for_queries(
                address_id=address_id or "",
                im_queries=im_queries,
                food_queries=food_queries,
                diet=payload.plan.intake.diet,
                allow_food_topup=payload.plan.intake.allow_food_topup,
            )
            ai_used = swapped.ai_curated
            if not cfg.use_mock_mcp and cfg.gemini_api_key and catalog:
                catalog, ai_used = await curate_catalog_with_gemini(
                    catalog,
                    settings=cfg,
                    http_client=gemini_http_client,
                )
            return resolve_recipe_plan_skus(
                swapped,
                catalog=catalog,
                settings=cfg,
                queries_used=queries_used,
                ai_curated=ai_used,
            )
        except MCPAuthRequiredError as exc:
            return JSONResponse(
                status_code=401,
                content={"detail": str(exc), "login_url": exc.login_url},
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except MCPToolError as exc:
            msg = redact_secrets(str(exc))
            code = 429 if "429" in msg else 502
            raise HTTPException(
                status_code=code,
                detail="Swiggy MCP is temporarily rate-limiting requests (HTTP 429). Please wait 20–30 seconds and retry."
                if code == 429
                else msg,
            ) from None

    @application.post("/plan/cart-preview", response_model=CartPreviewResponse)
    async def cart_preview(payload: CartPreviewRequest):
        return build_cart_preview(
            plan=payload.plan,
            horizon=payload.horizon,
            address_id=payload.address_id or payload.addressId,
            essential_quantities=payload.essential_quantities,
        )

    @application.get("/metrics/planner")
    async def planner_metrics(window_hours: float = Query(default=24.0, ge=0.1, le=720.0)):
        """Aggregate-only planner telemetry metrics (zero PII, tokens, or raw reasons)."""
        return compute_planner_metrics(cfg.nutrition_db_path, window_hours=window_hours)

    @application.post("/cart/sync", response_model=CartSyncResponse)
    async def sync_cart(payload: CartSyncRequest):
        if not cfg.use_mock_mcp and not (payload.address_id or payload.addressId):
            raise HTTPException(
                status_code=400,
                detail="A real Swiggy addressId is required before syncing carts in live mode.",
            )
        try:
            return await sync_cart_per_item(payload, mcp_client=mcp_client)
        except MCPAuthRequiredError as exc:
            return JSONResponse(
                status_code=401,
                content={"detail": str(exc), "login_url": exc.login_url},
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    # Serve built React UI directly when ui/dist exists (avoids Vite HMR reload loops)
    ui_dist: Path = PROJECT_ROOT / "ui" / "dist"
    assets_dir = ui_dist / "assets"
    if assets_dir.exists():
        application.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @application.get("/manifest.json")
    async def serve_manifest():
        manifest_file = ui_dist / "manifest.json"
        if manifest_file.exists():
            return FileResponse(str(manifest_file), media_type="application/manifest+json")
        raise HTTPException(status_code=404, detail="manifest.json not found")

    @application.get("/")
    async def serve_root():
        index_file = ui_dist / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file), headers={"Cache-Control": "no-store"})
        return {"status": "ok", "message": "Swiggy Food for Thought 2.0 API. Build ui/ to serve frontend here."}

    return application


app = create_app()
