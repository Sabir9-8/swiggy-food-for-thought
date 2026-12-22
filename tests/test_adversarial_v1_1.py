"""Adversarial v1.1 test pack: shelf-life expiry, OOS core_anchor, 429 telemetry, veg+gluten, and live auth."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.bom_recovery import (
    effective_food_fallback_cost,
    find_food_fallback_for_slot,
    find_same_role_substitute,
)
from app.carryover import (
    CarryoverEntry,
    apply_carryover_to_bom,
    default_shelf_life_days,
    filter_expired_carryover,
    is_carryover_expired,
    simulate_4week_renewal,
)
from app.config import Settings
from app.main import create_app
from app.models import BOMItem, CatalogItem, MealSlotEntry, PlanItem, StudentIntake
from app.recipe_planner import _rebuild_carts_from_boms
from app.taxonomy import get_human_caps, matches_same_alias_group
from app.telemetry import compute_planner_metrics, parse_retry_after_ms, record_mcp_response


def test_shelf_life_defaults_and_expiry_filtering() -> None:
    # Short-lived perishables vs long-lived dry staples
    assert default_shelf_life_days("Fresh Coriander", "perishable") == 3
    assert default_shelf_life_days("Chicken Breast", "perishable") == 2
    assert default_shelf_life_days("Curd", "perishable") == 4
    assert default_shelf_life_days("Paneer", "perishable") == 4
    assert default_shelf_life_days("Eggs", "perishable") == 14
    assert default_shelf_life_days("Basmati Rice", "bulk_shelf_stable") == 180
    assert default_shelf_life_days("Cooking Oil", "pantry_essential") == 240

    carry_map = {
        "curd": CarryoverEntry(canonical_name="curd", remaining_grams=300.0, storage_kind="perishable", source_week=1),
        "paneer": CarryoverEntry(canonical_name="paneer", remaining_grams=200.0, storage_kind="perishable", source_week=1),
        "basmati rice": CarryoverEntry(canonical_name="basmati rice", remaining_grams=800.0, storage_kind="bulk_shelf_stable", source_week=1),
        "oats": CarryoverEntry(
            canonical_name="oats",
            remaining_grams=400.0,
            storage_kind="bulk_shelf_stable",
            source_week=1,
            remaining_shelf_days=5,
        ),
        "ragi flour": CarryoverEntry(
            canonical_name="ragi flour",
            remaining_grams=500.0,
            storage_kind="bulk_shelf_stable",
            source_week=1,
            expires_after_week=1,
        ),
    }
    active, expired = filter_expired_carryover(carry_map, current_week=2)
    assert "basmati rice" in active
    assert set(expired) == {"curd", "paneer", "oats", "ragi flour"}
    assert is_carryover_expired(carry_map["curd"], current_week=2) is True
    assert is_carryover_expired(carry_map["basmati rice"], current_week=2) is False


def test_expired_carryover_discarded_before_rebuild_and_renewal_conservation() -> None:
    carry_map = {
        "curd": CarryoverEntry(canonical_name="curd", remaining_grams=400.0, storage_kind="perishable", source_week=1),
        "basmati rice": CarryoverEntry(canonical_name="basmati rice", remaining_grams=750.0, storage_kind="bulk_shelf_stable", source_week=1),
    }
    curd_bom = BOMItem(
        bom_id="bom_curd",
        canonical_name="Curd",
        storage_kind="perishable",
        category_group="dairy",
        protein_bucket="dairy",
        required_grams=400.0,
        pack_grams=400.0,
        matched_sku=PlanItem(
            item_id="sku_curd",
            name="Amul Masti Dahi 400g",
            source="instamart",
            quantity=1,
            unit_price_inr=35.0,
            total_price_inr=35.0,
            pack_grams=400.0,
            storage_kind="perishable",
            protein_bucket="dairy",
            category_group="dairy",
        ),
    )
    rice_bom = BOMItem(
        bom_id="bom_rice",
        canonical_name="Basmati Rice",
        storage_kind="bulk_shelf_stable",
        category_group="grains",
        protein_bucket="plant_legume",
        required_grams=250.0,
        pack_grams=1000.0,
        matched_sku=PlanItem(
            item_id="sku_rice",
            name="India Gate Rice 1kg",
            source="instamart",
            quantity=1,
            unit_price_inr=120.0,
            total_price_inr=120.0,
            pack_grams=1000.0,
            storage_kind="bulk_shelf_stable",
            protein_bucket="plant_legume",
            category_group="grains",
        ),
    )

    wk_cart, _ = _rebuild_carts_from_boms([curd_bom, rice_bom], carryover_map=carry_map, current_week=2)
    # Expired curd MUST be re-bought (never treated as free Week 1 stock!)
    assert curd_bom.carryover_expired is True
    assert curd_bom.carryover_qty_grams == 0.0
    assert curd_bom.carryover_from_week is None
    assert curd_bom.weekly_packs == 1
    assert any(i.item_id == "sku_curd" for i in wk_cart)

    # Active bulk rice stays covered with 0 duplicate pack buy
    assert rice_bom.carryover_expired is False
    assert rice_bom.carryover_from_week == 1
    assert rice_bom.weekly_packs == 0
    assert all(i.item_id != "sku_rice" for i in wk_cart)

    # Simulate W1->W4 with expired initial perishable & verify cash vs amortized conservation
    ledger = simulate_4week_renewal(
        [
            {"canonical_name": "Basmati Rice", "bom_grams": 250.0, "pack_grams": 1000.0, "unit_price_inr": 120.0, "storage_kind": "bulk_shelf_stable"},
            {"canonical_name": "Curd", "bom_grams": 400.0, "pack_grams": 400.0, "unit_price_inr": 35.0, "storage_kind": "perishable"},
        ],
        monthly_budget_inr=10000.0,
        initial_carryover={"curd": CarryoverEntry(canonical_name="curd", remaining_grams=400.0, storage_kind="perishable", source_week=0)},
    )
    assert ledger.expired_carryover_count >= 1
    assert "curd" in ledger.expired_items
    assert ledger.total_cash_outflow_inr == ledger.total_amortized_cost_inr


def test_simultaneous_adversarial_veg_gluten_oos_429_and_live_401(tmp_path: Path) -> None:
    db = tmp_path / "adversarial.db"

    # (a) Word-boundary allergy/diet exclusion: no phantom egg match on Mixed Veggies
    assert matches_same_alias_group("Mixed Veggies Pack", "Egg") is False

    # (b) Shared human caps remain strictly keyword-only
    caps_w = get_human_caps(horizon_days=7)
    assert caps_w.eggs_units == 18.0 and caps_w.soya_grams == 250.0 and caps_w.meat_fish_grams == 1000.0

    # (c) Expired paneer carryover + OOS paneer on Instamart -> clean substitute or gated food_estimate
    intake = StudentIntake(
        weekly_budget_inr=2500.0,
        monthly_budget_inr=10000.0,
        diet="veg",
        allergies=["gluten"],
        pg_preset="breakfast_and_dinner",
        allow_food_topup=True,
    )
    paneer_bom = BOMItem(
        bom_id="bom_paneer",
        canonical_name="Paneer",
        storage_kind="perishable",
        category_group="dairy",
        protein_bucket="dairy",
        role="core_anchor",
        required_grams=200.0,
    )
    net_g, _, src_w = apply_carryover_to_bom(
        paneer_bom,
        {"paneer": CarryoverEntry(canonical_name="paneer", remaining_grams=200.0, storage_kind="perishable", source_week=1)},
        current_week=2,
    )
    assert paneer_bom.carryover_expired is True
    assert net_g == 200.0 and src_w is None

    catalog = [
        CatalogItem(item_id="im_paneer_oos", name="Paneer 200g", source="instamart", price_inr=90.0, in_stock=False, protein_bucket="dairy", category_group="dairy", diet_tags=["veg"]),
        CatalogItem(item_id="im_tofu_ok", name="Firm Tofu 200g", source="instamart", price_inr=75.0, pack_grams=200.0, protein_g=28.0, in_stock=True, protein_bucket="plant_legume", category_group="legumes", diet_tags=["veg", "vegan"]),
        CatalogItem(item_id="food_wheat_bad", name="Paneer Roti Combo", source="food", price_inr=140.0, protein_g=24.0, calories_kcal=500.0, diet_tags=["veg"], allergens=["gluten"]),
        CatalogItem(item_id="food_expensive", name="Luxury Paneer Platter", source="food", price_inr=790.0, protein_g=28.0, calories_kcal=520.0, diet_tags=["veg"]),
        CatalogItem(item_id="food_safe", name="Paneer Rice Bowl 250g", source="food", price_inr=160.0, protein_g=26.0, calories_kcal=500.0, diet_tags=["veg"]),
    ]
    sub = find_same_role_substitute(paneer_bom, "core_anchor", catalog, intake)
    assert sub is not None and sub.item_id == "im_tofu_ok"

    slot = MealSlotEntry(day="Wednesday", day_index=2, slot="lunch", recipe_id="r", title="Paneer Bowl", calories_kcal=500.0, protein_g=26.0)
    # Gluten dish excluded; ₹790 + ₹45 = ₹835 rejected against ₹700 (+10%) envelope; safe bowl kept
    assert effective_food_fallback_cost(790.0, delivery_buffer_inr=45.0) == 835.0
    fb = find_food_fallback_for_slot(slot, catalog, intake, remaining_budget_inr=700.0, delivery_buffer_inr=45.0)
    assert fb is not None
    assert fb.item_id == "food_safe"
    assert fb.source == "food"
    assert fb.nutrition_source == "food_estimate"

    # (d) MCP HTTP 429 + Retry-After + secret redaction in telemetry
    record_mcp_response(
        db,
        endpoint_url="https://mcp.swiggy.com/im",
        tool_name="search_products",
        status_code=429,
        latency_ms=112.0,
        retry_after_ms=parse_retry_after_ms("7"),
        reason="HTTP 429 Bearer FAKE_ADV_TOKEN_98765 sb_secret_FAKE_ADV_KEY_1234567890",
    )

    cfg = Settings(use_mock_mcp=True, nutrition_db_path=db, token_store_path=tmp_path / "no_tok.json")
    client = TestClient(create_app(cfg))
    pr = client.post("/plan/recipes", json=intake.model_dump())
    assert pr.status_code == 200
    metrics = client.get("/metrics/planner?window_hours=24").json()
    raw_metrics = json.dumps(metrics)
    assert metrics["mcp_429_count"] == 1
    assert "FAKE_ADV_TOKEN_98765" not in raw_metrics
    assert "sb_secret_FAKE_ADV_KEY_1234567890" not in raw_metrics
    assert "session_or_user_key" not in raw_metrics
    assert "address_id_hash" not in raw_metrics
    assert compute_planner_metrics(db, window_hours=24)["mcp_429_count"] == 1

    # (e) Live mode without session MUST return 401 + login_url and never auto-checkout
    live_cfg = Settings(use_mock_mcp=False, nutrition_db_path=db, token_store_path=tmp_path / "no_tok.json")
    live_client = TestClient(create_app(live_cfg))
    addr_resp = live_client.get("/addresses")
    assert addr_resp.status_code == 401
    assert "login_url" in addr_resp.json()
