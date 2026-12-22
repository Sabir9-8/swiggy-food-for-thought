"""Comprehensive tests for the capped 63-recipe rolling pool."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import app.recipe_pool as pool
from app.bom_recovery import find_food_fallback_for_slot
from app.carryover import CarryoverEntry, compute_net_needed
from app.config import Settings
from app.models import CatalogItem, MealSlotEntry, StudentIntake
from app.pg_offsets import compute_pg_offsets
from app.telemetry import compute_planner_metrics, hash_address_id


def _make_recipe(
    title: str,
    slot: str = "lunch",
    *,
    calories: float = 500.0,
    protein: float = 24.0,
    cook_min: int = 15,
    appliances: list[str] | None = None,
    allergens: list[str] | None = None,
    ingredients: list[dict[str, Any]] | None = None,
    nutrition_source: str = "reference_db",
) -> dict[str, Any]:
    return {
        "title": title,
        "slot": slot,
        "calories_kcal": calories,
        "protein_g": protein,
        "fiber_g": 8.0,
        "est_cost_inr": 35.0,
        "active_cook_minutes": cook_min,
        "required_appliances": appliances if appliances is not None else ["induction", "pot"],
        "allergens": allergens if allergens is not None else [],
        "nutrition_source": nutrition_source,
        "ingredients": ingredients
        if ingredients is not None
        else [{"canonical_name": "Moong Dal", "qty_grams": 70, "unit_count": 0}],
    }


def _scope(db_addr: str = "addr_1", diet: str = "veg", allergies: list[str] | None = None) -> str:
    return pool.build_pool_scope_key(
        user_or_cohort_key="phone:u1",
        address_id_hash=hash_address_id(db_addr, secret="test-secret"),
        diet=diet,
        allergies=allergies or [],
        pg_preset="none",
    )


def test_unique_deduplication_and_non_promotion_of_food_estimate(tmp_path: Path) -> None:
    db = tmp_path / "pool.db"
    scope = _scope()

    r1 = _make_recipe("Dal Chawal", "lunch")
    r_dup = _make_recipe("Dal   Chawal", "lunch")  # same normalized hash -> update, no dup
    r_food_est = _make_recipe("Swiggy Bowl Takeout", "dinner", nutrition_source="food_estimate")

    res = pool.upsert_pool_recipes(db, scope_key=scope, raw_recipes=[r1, r_dup, r_food_est])
    assert res["inserted"] == 1
    assert res["updated"] == 1
    assert res["skipped_food_estimate"] == 1
    counts = pool.pool_counts(db, scope_key=scope)
    assert counts["total"] == 1
    assert counts["lunch"] == 1
    assert counts["dinner"] == 0


def test_63_cap_slot_balance_eviction_order_and_pinned_protection(tmp_path: Path) -> None:
    db = tmp_path / "pool_cap.db"
    scope = _scope()

    # Insert 25 breakfast recipes (exceeds per-slot ceiling of 21!)
    many_bf = [_make_recipe(f"Breakfast Dish {i}", "breakfast") for i in range(25)]
    # Make Breakfast Dish 0 lowest stock_hit_rate and Dish 1 pinned with low stock_hit_rate
    pool.upsert_pool_recipes(db, scope_key=scope, raw_recipes=many_bf[:2], stock_hit_rate=0.1, last_used_week=1, verified_stock_at=10.0)
    h_dish_1 = pool.compute_meal_hash("breakfast", "Breakfast Dish 1", many_bf[1]["ingredients"])
    pool.set_pool_recipe_pinned(db, scope_key=scope, meal_hash=h_dish_1, pinned=True)
    pool.upsert_pool_recipes(db, scope_key=scope, raw_recipes=many_bf[2:], stock_hit_rate=0.95, last_used_week=3, verified_stock_at=100.0)

    counts = pool.pool_counts(db, scope_key=scope)
    assert counts["breakfast"] == 21
    assert counts["total"] == 21

    # Confirm pinned low-hit recipe survived while unpinned low-hit Dish 0 was evicted
    h_dish_0 = pool.compute_meal_hash("breakfast", "Breakfast Dish 0", many_bf[0]["ingredients"])
    with pool._connect(db) as conn:
        hashes = {r[0] for r in conn.execute("SELECT meal_hash FROM recipe_pool WHERE scope_key = ?", (scope,)).fetchall()}
    assert h_dish_1 in hashes
    assert h_dish_0 not in hashes

    # Fill lunch (21) and dinner (21) -> exact 63 cap
    pool.upsert_pool_recipes(db, scope_key=scope, raw_recipes=[_make_recipe(f"Lunch {i}", "lunch") for i in range(21)])
    pool.upsert_pool_recipes(db, scope_key=scope, raw_recipes=[_make_recipe(f"Dinner {i}", "dinner") for i in range(21)])
    counts_full = pool.pool_counts(db, scope_key=scope)
    assert counts_full == {"breakfast": 21, "lunch": 21, "dinner": 21, "total": 63}

    # Overflowing dinner by 3 evicts 3 dinner recipes (not breakfast/lunch!)
    overflow = pool.upsert_pool_recipes(db, scope_key=scope, raw_recipes=[_make_recipe(f"Dinner Extra {i}", "dinner") for i in range(3)])
    assert overflow["evicted"] == 3
    counts_after = pool.pool_counts(db, scope_key=scope)
    assert counts_after == {"breakfast": 21, "lunch": 21, "dinner": 21, "total": 63}


def test_revalidation_diversity_penalty_and_human_caps(tmp_path: Path) -> None:
    db = tmp_path / "pool_val.db"
    scope = _scope()

    pool.upsert_pool_recipes(
        db,
        scope_key=scope,
        raw_recipes=[
            _make_recipe("Peanut Poha", "breakfast", allergens=["peanut"]),
            _make_recipe("Oven Toast", "breakfast", appliances=["oven"]),
            _make_recipe("Slow Khichdi", "breakfast", cook_min=45),
            _make_recipe("Recent Oats", "breakfast"),
            _make_recipe("Fresh Daliya", "breakfast"),
            _make_recipe("Soya Overload A", "lunch", ingredients=[{"canonical_name": "Soya Chunks", "qty_grams": 200}]),
            _make_recipe("Soya Overload B", "lunch", ingredients=[{"canonical_name": "Soya Chunks", "qty_grams": 200}]),
        ],
    )
    h_recent = pool.compute_meal_hash("breakfast", "Recent Oats", [{"canonical_name": "Moong Dal"}])
    pool.mark_pool_recipes_used(db, scope_key=scope, meal_hashes=[h_recent], week_index=2)

    intake = StudentIntake(
        weekly_budget_inr=1200.0,
        diet="veg",
        allergies=["peanut"],
        appliances=["induction", "pot"],
        max_cook_minutes_per_day=20,
        pg_preset="none",
    )
    pg, _ = compute_pg_offsets(intake)
    sel = pool.select_pool_candidates(
        db,
        scope_key=scope,
        intake=intake,
        pg=pg,
        allowed_slots=["breakfast", "lunch"],
        current_week=2,
        min_per_slot=2,
    )
    assert sel.rejected_on_revalidation == 3
    bf_titles = [s.title for _, s, _ in sel.candidates_by_slot["breakfast"]]
    assert bf_titles == ["Fresh Daliya", "Recent Oats"]  # diversity penalty puts unused first!
    # Weekly soya cap (250g) prevents both 200g soya recipes from being selected together
    assert len(sel.candidates_by_slot["lunch"]) == 1


@pytest.mark.asyncio
async def test_delta_only_gemini_topup_and_telemetry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "pool_delta.db"
    scope = _scope()
    cfg = Settings(use_mock_mcp=True, nutrition_db_path=db, gemini_api_key="fake-test-key")
    intake = StudentIntake(weekly_budget_inr=1200.0, diet="veg", pg_preset="none")
    pg, _ = compute_pg_offsets(intake)

    # Pre-seed 3 valid breakfasts so breakfast is FULL (must NOT trigger top-up)
    pool.upsert_pool_recipes(
        db,
        scope_key=scope,
        raw_recipes=[_make_recipe(f"BF {i}", "breakfast") for i in range(3)],
    )

    prompts_seen: list[str] = []

    async def _mock_gemini(prompt: str, settings: Settings, http_client: Any = None, response_schema: Any = None) -> Any:
        prompts_seen.append(prompt)
        return {
            "recipes": [
                _make_recipe("Lunch Delta 1", "lunch"),
                _make_recipe("Lunch Delta 2", "lunch"),
                _make_recipe("Lunch Delta 3", "lunch"),
                _make_recipe("Restaurant Skip", "lunch", nutrition_source="food_estimate"),
            ]
        }

    monkeypatch.setattr(pool, "_call_gemini_json", _mock_gemini)
    sel, stats = await pool.topup_pool_for_missing_slots(
        intake=intake,
        pg=pg,
        scope_key=scope,
        allowed_slots=["breakfast", "lunch"],
        settings=cfg,
        current_week=2,
        min_per_slot=3,
    )
    assert len(prompts_seen) == 1
    assert "Slots needed: lunch" in prompts_seen[0]
    assert "breakfast" not in prompts_seen[0].split("Slots needed:")[1].splitlines()[0]
    assert stats["pool_topup_slots"] == 1
    assert stats["skipped_food_estimate"] == 1
    assert len(sel.candidates_by_slot["lunch"]) == 3

    metrics = compute_planner_metrics(db, window_hours=24)
    assert metrics["pool_hit_count"] > 0
    assert metrics["pool_topup_slots"] == 1
    raw = json.dumps(metrics)
    assert "phone:u1" not in raw
    assert "addr_1" not in raw


def test_carryover_and_food_estimate_gate_remain_intact() -> None:
    entry_carry = CarryoverEntry(
        canonical_name="basmati rice",
        remaining_grams=600.0,
        storage_kind="bulk_shelf_stable",
        source_week=1,
    )
    assert compute_net_needed(250.0, entry_carry.remaining_grams) == 0.0

    slot = MealSlotEntry(day="Tuesday", day_index=1, slot="dinner", recipe_id="r", title="T", calories_kcal=500, protein_g=28)
    intake = StudentIntake(diet="non_veg", allow_food_topup=True)
    fb = find_food_fallback_for_slot(
        slot,
        [CatalogItem(item_id="f1", name="Chicken Bowl 250g", source="food", price_inr=160, protein_g=29, calories_kcal=510, diet_tags=["non_veg"])],
        intake,
        remaining_budget_inr=250.0,
        delivery_buffer_inr=45.0,
    )
    assert fb is not None
    assert fb.source == "food"
    assert fb.nutrition_source == "food_estimate"
