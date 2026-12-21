"""Unit tests for optional Pantry Essentials (`qty=0` default, opt-in via `- / +`)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import CatalogItem, StudentIntake
from app.recipe_planner import build_cart_preview, build_recipe_plan, resolve_recipe_plan_skus


def _sku(
    item_id: str,
    name: str,
    price: float,
    *,
    pack_g: float = 500.0,
    category_group: str = "staples",
    bucket: str = "plant_legume",
    protein_g: float = 20.0,
    calories: float = 400.0,
) -> CatalogItem:
    return CatalogItem(
        item_id=item_id,
        name=name,
        source="instamart",
        price_inr=price,
        pack_size_text=f"{int(pack_g)}g",
        pack_grams=pack_g,
        in_stock=True,
        protein_bucket=bucket,  # type: ignore[arg-type]
        category_group=category_group,
        protein_g=protein_g,
        calories_kcal=calories,
        diet_tags=["veg", "egg", "non_veg", "vegan"],
    )


def _build_plan_with_catalog():
    cfg = Settings(use_mock_mcp=True)
    intake = StudentIntake(
        weekly_budget_inr=1200.0,
        monthly_budget_inr=4800.0,
        diet="non_veg",
        pg_preset="none",
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_minutes_per_day=25,
        allow_food_topup=False,
    )
    draft = build_recipe_plan(catalog=[], intake=intake, settings=cfg)
    catalog = [
        _sku(
            f"im_{idx}",
            bom.canonical_name,
            price=28.0 if "salt" in bom.canonical_name.lower() else (92.0 if "oil" in bom.canonical_name.lower() else 65.0),
            pack_g=bom.pack_grams,
            category_group=bom.category_group,
            bucket=bom.protein_bucket,
        )
        for idx, bom in enumerate(draft.bom_items)
    ]
    plan = resolve_recipe_plan_skus(draft, catalog=catalog, settings=cfg)
    return cfg, plan


def test_pantry_essentials_default_zero_excluded_from_cart_and_budget():
    _, plan = _build_plan_with_catalog()
    essentials = [b for b in plan.bom_items if b.is_essential]
    assert essentials

    ess_ids = {b.matched_sku.item_id for b in essentials if b.matched_sku is not None}
    assert ess_ids
    # Listed in BOM with matched SKUs, NEVER dropped
    for eb in essentials:
        assert eb.matched_sku is not None
        assert eb.recovery_status != "dropped"

    # Excluded from default weekly & monthly checkout carts
    assert all(i.item_id not in ess_ids for i in plan.cart_items)
    assert all(i.item_id not in ess_ids for i in plan.monthly_cart_items)

    preview = build_cart_preview(plan, horizon="weekly", address_id="mock_addr_1")
    assert all(i.item_id not in ess_ids for i in preview.items)
    ess_mappings = [m for m in preview.mappings if m.is_essential]
    assert ess_mappings
    for m in ess_mappings:
        assert m.sku is not None
        assert m.sku.quantity == 0
        assert m.sku.total_price_inr == 0.0
    assert preview.total_cost_inr == round(sum(i.total_price_inr for i in preview.items), 2)


def test_pantry_essentials_count_price_only_when_incremented():
    _, plan = _build_plan_with_catalog()
    essentials = [b for b in plan.bom_items if b.is_essential and b.matched_sku is not None]
    salt = next(b for b in essentials if "salt" in b.canonical_name.lower())
    oil = next(b for b in essentials if "oil" in b.canonical_name.lower())

    base_preview = build_cart_preview(plan, horizon="weekly", address_id="mock_addr_1")
    added_preview = build_cart_preview(
        plan,
        horizon="weekly",
        address_id="mock_addr_1",
        essential_quantities={salt.bom_id: 1, oil.bom_id: 2},
    )

    expected_delta = salt.matched_sku.unit_price_inr * 1 + oil.matched_sku.unit_price_inr * 2
    assert round(added_preview.total_cost_inr - base_preview.total_cost_inr, 2) == round(expected_delta, 2)
    by_id = {i.item_id: i for i in added_preview.items}
    assert by_id[salt.matched_sku.item_id].quantity == 1
    assert by_id[oil.matched_sku.item_id].quantity == 2


def test_cart_preview_endpoint_honors_essential_quantities():
    cfg, plan = _build_plan_with_catalog()
    salt = next(b for b in plan.bom_items if b.is_essential and "salt" in b.canonical_name.lower())
    app = create_app(cfg)
    with TestClient(app) as client:
        r0 = client.post("/plan/cart-preview", json={"plan": plan.model_dump(), "horizon": "weekly"})
        assert r0.status_code == 200
        d0 = r0.json()

        r1 = client.post(
            "/plan/cart-preview",
            json={
                "plan": plan.model_dump(),
                "horizon": "weekly",
                "essential_quantities": {salt.bom_id: 1},
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert round(d1["total_cost_inr"] - d0["total_cost_inr"], 2) == round(salt.matched_sku.unit_price_inr, 2)
