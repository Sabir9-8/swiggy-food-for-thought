from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from app.mcp_client import SwiggyMCPGateway
from app.models import (
    CartPlan,
    CartSyncRequest,
    CartSyncResponse,
    MacroTargets,
    RecipeAllocationRequest,
    RecipeAllocationResponse,
    StudentIntake,
)
from app.nutrition import compute_macro_targets
from app.oauth import OAuth2PKCEClient, OAuthError
from app.optimizer import optimize_cart
from app.recipes import allocate_recipes
from data.seed_nutrition import DEFAULT_DB_PATH, seed_database

load_dotenv()


def _get_db_path() -> Path:
    return Path(os.getenv("DATABASE_PATH", str(DEFAULT_DB_PATH)))


def _get_oauth_client() -> OAuth2PKCEClient:
    return OAuth2PKCEClient()


def _get_gateway() -> SwiggyMCPGateway:
    return SwiggyMCPGateway(db_path=_get_db_path(), oauth_manager=_get_oauth_client())


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed_database(_get_db_path())
    yield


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
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    error_description: str | None = Query(default=None),
) -> JSONResponse:
    """Handle OAuth 2.1 callback, validate CSRF state, and exchange code + PKCE verifier."""
    if error:
        return JSONResponse(
            status_code=400,
            content={
                "authenticated": False,
                "error": error_description or error,
            },
        )
    if not code or not state:
        return JSONResponse(
            status_code=400,
            content={
                "authenticated": False,
                "error": "Missing authorization code or state parameter.",
            },
        )

    oauth = _get_oauth_client()
    try:
        result = await oauth.exchange_code(code=code, state=state)
    except OAuthError as exc:
        status = 400 if "state" in str(exc).lower() or "pending" in str(exc).lower() else 502
        return JSONResponse(
            status_code=status,
            content={"authenticated": False, "error": str(exc)},
        )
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
    return {"ok": True, "authenticated": False}


@app.post("/intake/targets", response_model=MacroTargets)
async def calculate_intake_targets(intake: StudentIntake) -> MacroTargets:
    """Step 1 intake endpoint: computes daily + 7-day macros and +/-10% budget bounds."""
    return compute_macro_targets(intake)


@app.post("/plan", response_model=CartPlan)
async def create_nutrition_plan(intake: StudentIntake) -> CartPlan:
    """Fetches /im and /food candidates, extracts nutrition, and optimizes +/-10% budget cart."""
    db_path = _get_db_path()
    targets = compute_macro_targets(intake)
    gateway = _get_gateway()
    candidates = await gateway.fetch_candidates(
        channel_mode=intake.channel_mode,
        city=intake.city,
    )
    return optimize_cart(
        intake=intake,
        candidates=candidates,
        targets=targets,
        mcp_mode=gateway.mode,
    )


@app.post("/cart/sync", response_model=CartSyncResponse)
async def sync_cart(request: CartSyncRequest) -> CartSyncResponse:
    """Syncs planned cart items to /im and/or /food MCP, trimming lowest protein/rupee if fees exceed +10%."""
    gateway = _get_gateway()
    working_items = [it.model_copy() for it in request.items]
    response = await gateway.sync_and_verify(
        items=working_items,
        verify_checkout=request.verify_checkout,
        fees_and_taxes_inr=request.fees_and_taxes_inr,
    )

    if request.weekly_budget_inr is None:
        return response

    budget_max = round(request.weekly_budget_inr * 1.10, 2)
    trimmed_items: list[str] = []

    while response.grand_verified_total_inr > budget_max and working_items:
        # Pick lowest protein-per-rupee unit to trim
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
        trimmed_items.append(target.name)
        if target.quantity > 1:
            target.quantity -= 1
        else:
            working_items.pop(worst_idx)

        response = await gateway.sync_and_verify(
            items=working_items,
            verify_checkout=request.verify_checkout,
            fees_and_taxes_inr=request.fees_and_taxes_inr,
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
