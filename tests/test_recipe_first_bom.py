"""Tests for Recipe-First -> Reverse-BOM -> Cart pipeline, PG 7x3 matrix, fiber floor, and cart preview."""

from __future__ import annotations

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.models import CatalogItem, StudentIntake
from app.pg_offsets import compute_pg_offsets
from app.recipe_planner import build_cart_preview, build_recipe_plan, reroll_recipe_slot
from app.taxonomy import has_egg_reference


def test_bmi_targets_include_fiber_floor_and_per_slot_pg_subtraction() -> None:
    intake = StudentIntake(
        weekly_budget_inr=1200,
        height_cm=175,
        weight_kg=70,
        age=21,
        sex="male",
        goal="maintenance",
        pg_preset="breakfast_and_dinner",
        pg_included_in_rent=True,
    )
    pg, bmi = compute_pg_offsets(intake)
    assert bmi.bmi is not None and 22.0 <= bmi.bmi <= 23.5
    assert pg.covered_slots == ["breakfast", "dinner"]
    assert pg.weekly_fee_deducted_inr == 0.0
    assert pg.daily_calories_kcal == 1150.0
    assert pg.daily_protein_g == 40.0
    assert pg.daily_fiber_g == 13.0
    assert 22.0 <= pg.target_daily_fiber_g <= 38.0
    assert pg.remaining_daily_calories_kcal == round(pg.target_daily_calories_kcal - 1150.0, 1)
    assert pg.remaining_daily_protein_g == round(pg.target_daily_protein_g - 40.0, 1)
    assert pg.remaining_daily_fiber_g == round(pg.target_daily_fiber_g - 13.0, 1)


def test_7x3_matrix_pg_coverage_zero_spend_and_essentials_kept(
    mock_catalog: list[CatalogItem],
    temp_settings: Settings,
) -> None:
    intake = StudentIntake(
        weekly_budget_inr=800,
        diet="non_veg",
        pg_preset="breakfast_and_dinner",
        pg_included_in_rent=True,
    )
    plan = build_recipe_plan(mock_catalog, intake, settings=temp_settings)

    assert len(plan.meal_matrix) == 21
    pg_slots = [e for e in plan.meal_matrix if e.is_pg_covered]
    non_pg_slots = [e for e in plan.meal_matrix if not e.is_pg_covered]

    assert len(pg_slots) == 14  # 7 breakfasts + 7 dinners
    assert len(non_pg_slots) == 7  # 7 lunches only
    assert all(e.pg_extra_cost_inr == 0.0 for e in pg_slots)
    assert all(e.slot == "lunch" for e in non_pg_slots)

    # Reverse-BOM splits bulk vs perishable & preserves cooking essentials
    assert len(plan.bulk_bom_items) > 0
    assert len(plan.perishable_bom_items) > 0
    bom_names = {b.canonical_name.lower() for b in plan.bom_items}
    assert any("salt" in n for n in bom_names)
    assert any("oil" in n or "butter" in n for n in bom_names)


def test_satiety_scoring_protein_band_and_diet_filters(
    mock_catalog: list[CatalogItem],
    temp_settings: Settings,
) -> None:
    for diet in ("veg", "jain", "vegan", "non_veg"):
        intake = StudentIntake(
            weekly_budget_inr=1000,
            diet=diet,
            height_cm=172,
            weight_kg=66,
            age=20,
            pg_preset="none",
        )
        plan = build_recipe_plan(mock_catalog, intake, settings=temp_settings)
        assert len(plan.meal_matrix) == 21
        if diet in ("veg", "jain", "vegan"):
            for e in plan.meal_matrix:
                assert not has_egg_reference(e.title)
                assert "chicken" not in e.title.lower()
                assert "fish" not in e.title.lower()
        # No wild protein overshoot (> 130%)
        assert plan.protein_pct <= 130.0
        # Reasonable calorie satiety coverage
        assert plan.calories_pct >= 65.0


def test_single_slot_reroll_and_rejects_pg_slot(
    mock_catalog: list[CatalogItem],
    temp_settings: Settings,
) -> None:
    intake = StudentIntake(
        weekly_budget_inr=900,
        diet="non_veg",
        pg_preset="breakfast_and_dinner",
        pg_included_in_rent=True,
    )
    initial = build_recipe_plan(mock_catalog, intake, settings=temp_settings)
    lunch_mon = next(e for e in initial.meal_matrix if e.day == "Monday" and e.slot == "lunch")

    updated = reroll_recipe_slot(initial, "Monday", "lunch", mock_catalog, settings=temp_settings)
    new_lunch = next(e for e in updated.meal_matrix if e.day == "Monday" and e.slot == "lunch")
    assert new_lunch.recipe_id != lunch_mon.recipe_id
    # PG slots remain untouched
    assert len([e for e in updated.meal_matrix if e.is_pg_covered]) == 14
    assert updated.swaps_performed == initial.swaps_performed + 1

    with pytest.raises(ValueError):
        reroll_recipe_slot(updated, "Monday", "breakfast", mock_catalog, settings=temp_settings)


def test_cart_preview_recipe_to_sku_mappings_and_oos_status(
    mock_catalog: list[CatalogItem],
    temp_settings: Settings,
) -> None:
    # Mark one SKU out-of-stock to verify preview flags/substitutes cleanly
    catalog = [
        item.model_copy(update={"in_stock": False}) if item.item_id == "im_eggs_12" else item
        for item in mock_catalog
    ]
    intake = StudentIntake(weekly_budget_inr=1000, diet="egg", pg_preset="none")
    plan = build_recipe_plan(catalog, intake, settings=temp_settings)
    preview = build_cart_preview(plan, horizon="weekly", address_id="mock_addr_1")

    assert preview.order_placed is False
    assert len(preview.mappings) == len(plan.bom_items)
    assert all(len(m.recipe_refs) >= 1 for m in preview.mappings)
    assert preview.in_stock_count + preview.substituted_count + preview.out_of_stock_count + preview.unmatched_count == len(preview.mappings)


async def test_recipe_api_endpoints_end_to_end(temp_settings: Settings) -> None:
    app = create_app(temp_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_plan = await client.post(
            "/plan/recipes",
            json={
                "weekly_budget_inr": 900,
                "diet": "non_veg",
                "pg_preset": "breakfast_and_dinner",
                "pg_included_in_rent": True,
                "height_cm": 175,
                "weight_kg": 68,
                "age": 21,
            },
        )
        assert r_plan.status_code == 200
        plan = r_plan.json()
        assert len(plan["meal_matrix"]) == 21
        assert len(plan["bom_items"]) > 0

        # Cannot reroll PG-covered breakfast
        r_bad = await client.post(
            "/plan/reroll-slot",
            json={"plan": plan, "day": "Monday", "slot": "breakfast"},
        )
        assert r_bad.status_code == 400

        # Can reroll non-PG lunch
        r_swap = await client.post(
            "/plan/reroll-slot",
            json={"plan": plan, "day": "Monday", "slot": "lunch"},
        )
        assert r_swap.status_code == 200
        swapped = r_swap.json()

        # Cart preview before cart sync
        r_prev = await client.post(
            "/plan/cart-preview",
            json={"plan": swapped, "horizon": "weekly", "addressId": "mock_addr_pg_koramangala"},
        )
        assert r_prev.status_code == 200
        prev = r_prev.json()
        assert prev["order_placed"] is False
        assert len(prev["mappings"]) > 0
        assert len(prev["items"]) > 0

        # Fill cart from recipes (never places an order)
        r_sync = await client.post(
            "/cart/sync",
            json={"items": prev["items"], "addressId": "mock_addr_pg_koramangala"},
        )
        assert r_sync.status_code == 200
        assert r_sync.json()["order_placed"] is False


def test_extract_bom_queries_uses_actual_recipe_ingredients_not_static_6() -> None:
    from app.recipe_planner import extract_bom_queries

    intake = StudentIntake(
        weekly_budget_inr=1200,
        diet="veg",
        pg_preset="none",
    )
    draft = build_recipe_plan(catalog=[], intake=intake)
    im_q, food_q = extract_bom_queries(draft)
    # Must include recipe-specific ingredients well beyond the old 6-query list
    assert len(im_q) > 6
    assert "salt" in im_q
    assert any("oil" in q or "butter" in q for q in im_q)
    # Every non-PG instamart ingredient's search_query must appear in im_q
    expected = {
        (ing.search_query or ing.canonical_name).strip().lower()
        for entry in draft.meal_matrix
        if not entry.is_pg_covered
        for ing in entry.ingredients
        if ing.storage_kind != "food_topup"
    }
    assert expected <= set(im_q)
    assert isinstance(food_q, list)
