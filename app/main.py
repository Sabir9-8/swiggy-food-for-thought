from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from typing import Any, Literal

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
    RecipeAllocationRequest,
    RecipeAllocationResponse,
    RerollItemRequest,
    StudentIntake,
)
from app.nutrition import NutritionExtractor, compute_macro_targets
from app.oauth import OAuth2PKCEClient, OAuthError
from app.optimizer import (
    filter_candidates,
    item_reroll_group,
    optimize_cart,
    reroll_cart_item,
)
from app.recipes import allocate_recipes
from data.seed_nutrition import DEFAULT_DB_PATH, seed_database

load_dotenv()


def _get_db_path() -> Path:
    return Path(os.getenv("DATABASE_PATH", str(DEFAULT_DB_PATH)))


def _get_oauth_client() -> OAuth2PKCEClient:
    return OAuth2PKCEClient()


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
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]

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
    }


@app.get("/oauth/status")
async def oauth_status() -> dict[str, Any]:
    """Return safe OAuth authentication status without exposing raw tokens."""
    gateway = _get_gateway()
    return {
        "mcp_mode": gateway.mode,
        "redirect_uri": gateway.oauth.redirect_uri,
        **gateway.oauth.status_summary(),
    }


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
        return RedirectResponse(url=f"{ui_url}/?auth=ok", status_code=302)
    return JSONResponse(status_code=200, content=result)


@app.post("/oauth/logout")
async def oauth_logout() -> dict[str, Any]:
    """Best-effort revoke Swiggy MCP token and clear local token store."""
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
    return {"ok": True, "authenticated": False}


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
            force_refresh=intake.force_refresh,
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
                # Fetch targeted live egg/fish alternatives only when cached chicken pool is exhausted
                for live_q in ("eggs", "fish"):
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


@app.post("/cart/sync", response_model=CartSyncResponse)
async def sync_cart(request: CartSyncRequest):
    """Syncs planned cart items to /im and/or /food MCP, trimming lowest protein/rupee if fees exceed +10%."""
    gateway = _get_gateway()
    working_items = [it.model_copy() for it in request.items]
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

    if request.weekly_budget_inr is None:
        return response

    budget_max = round(
        request.weekly_budget_inr * 1.10 + request.monthly_essentials_budget_inr, 2
    )
    trimmed_items: list[str] = []

    def _trim_one_lowest_value_unit() -> str | None:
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
        if target.quantity > 1:
            target.quantity -= 1
        else:
            working_items.pop(worst_idx)
        return name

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
            name = _trim_one_lowest_value_unit()
            if name:
                trimmed_items.append(name)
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

    if trimmed_items:
        response.resynced = True
        response.trimmed_items = trimmed_items
        response.details.append(
            f"Trimmed {len(trimmed_items)} unit(s) ({', '.join(trimmed_items)}) "
            f"to stay within +10% cap (INR {budget_max:.2f}) and re-synced."
        )

    response.within_budget_tolerance = response.grand_verified_total_inr <= budget_max
    if not response.within_budget_tolerance:
        response.checkout_ready = False
        response.details.append(
            f"Verified total INR {response.grand_verified_total_inr:.2f} still exceeds "
            f"+10% budget cap INR {budget_max:.2f} after trimming all items."
        )
    return response


@app.post("/recipes/allocate", response_model=RecipeAllocationResponse)
async def allocate_cart_recipes(
    request: RecipeAllocationRequest,
) -> RecipeAllocationResponse:
    """Future-scope endpoint: scores highest-resource-allocated recipes from cart items."""
    return allocate_recipes(request=request, db_path=_get_db_path())
