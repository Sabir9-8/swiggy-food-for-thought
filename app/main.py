"""FastAPI application for Swiggy Food for Thought 2.0."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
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
    RecipePlan,
    RerollRequest,
    SlotRerollRequest,
    StudentIntake,
)
from app.nutrition import NutritionResolver
from app.optimizer import optimize_cart, reroll_plan
from app.pg_offsets import PG_PRESETS, compute_pg_offsets
from app.recipe_planner import (
    build_cart_preview,
    build_recipe_plan,
    extract_bom_queries,
    reroll_recipe_slot,
    resolve_recipe_plan_skus,
)
from data.seed_nutrition import seed_database


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    seed_database(cfg.nutrition_db_path)

    oauth = SwiggyOAuthManager(cfg)
    nutrition = NutritionResolver(cfg)
    mcp_client = SwiggyMCPClient(cfg, oauth=oauth, nutrition=nutrition)

    application = FastAPI(
        title="Swiggy Food for Thought 2.0",
        version="2.0.0",
        description="Dual-horizon student meal planner powered by Swiggy MCP & IFCT/INDB nutrition.",
    )

    application.state.settings = cfg
    application.state.oauth = oauth
    application.state.nutrition = nutrition
    application.state.mcp_client = mcp_client

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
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
    async def auth_status() -> dict[str, object]:
        return {
            "use_mock_mcp": cfg.use_mock_mcp,
            **oauth.status(),
        }

    @application.get("/auth/login")
    async def auth_login() -> dict[str, str]:
        client_id = await oauth.ensure_registered_client()
        return oauth.build_authorization_url(client_id=client_id)

    @application.get("/auth/callback")
    async def auth_callback(
        code: str = Query(...),
        state: str = Query(...),
        fmt: str | None = Query(default=None, alias="format"),
    ):
        try:
            await oauth.exchange_code(code=code, state=state)
            if fmt == "json":
                return {"status": "authenticated", **oauth.status()}
            return RedirectResponse(url="/?auth=success", status_code=302)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except Exception as exc:
            raise HTTPException(status_code=502, detail=redact_secrets(str(exc))) from None

    @application.post("/auth/logout")
    async def auth_logout() -> dict[str, str]:
        oauth.clear_token()
        return {"status": "logged_out"}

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
                catalog, ai_used = await curate_catalog_with_gemini(catalog, settings=cfg)
            plan = optimize_cart(catalog=catalog, intake=intake, queries_used=queries_used)
            plan.ai_curated = ai_used
            plan.ai_provider = f"gemini:{cfg.gemini_model}" if ai_used else None
            if ai_used:
                plan.meal_schedule = await generate_meal_schedule_with_gemini(plan, intake, settings=cfg)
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
                catalog, ai_used = await curate_catalog_with_gemini(catalog, settings=cfg)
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
            # Step 1: Ground Gemini AI recipes in previously cached REAL Swiggy SKUs for this address
            # (0 extra live MCP calls; stops Gemini inventing uncached synonyms that trigger HTTP 429)
            ai_recipes = []
            ai_rec_used = False
            if not cfg.use_mock_mcp and cfg.gemini_api_key:
                pg_preview, _ = compute_pg_offsets(intake)
                cached_real_skus = mcp_client.get_cached_catalog_for_address(address_id or "")
                ai_recipes, ai_rec_used = await generate_ai_recipes_with_gemini(
                    intake,
                    pg_preview,
                    catalog=cached_real_skus or None,
                    settings=cfg,
                )
            # Step 2: Solve the 7x3 Recipe Matrix (AI recipes + static fallback, strict validation)
            draft = build_recipe_plan(
                catalog=[],
                intake=intake,
                settings=cfg,
                extra_recipes=ai_recipes,
                ai_curated=ai_rec_used,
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
                catalog, ai_sku_used = await curate_catalog_with_gemini(catalog, settings=cfg)
            # Step 5: Resolve real SKUs & 3-tier macros onto the Reverse-BOM
            return resolve_recipe_plan_skus(
                draft,
                catalog=catalog,
                settings=cfg,
                queries_used=queries_used,
                ai_curated=(ai_rec_used or ai_sku_used),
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
                catalog, ai_used = await curate_catalog_with_gemini(catalog, settings=cfg)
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
            return FileResponse(str(index_file))
        return {"status": "ok", "message": "Swiggy Food for Thought 2.0 API. Build ui/ to serve frontend here."}

    return application


app = create_app()
