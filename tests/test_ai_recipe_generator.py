"""Unit tests for validated Gemini dynamic recipe generation & budget alerts."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.ai_recipe_generator import _validate_ai_recipe, generate_ai_recipes_with_gemini
from app.config import Settings
from app.models import StudentIntake
from app.pg_offsets import compute_pg_offsets
from app.recipe_planner import build_recipe_plan


def _settings_with_key(tmp_path: Path, key: str = "fake-gemini-key") -> Settings:
    return Settings(
        use_mock_mcp=True,
        gemini_api_key=key,
        nutrition_db_path=tmp_path / "test_nutrition.db",
    )


def _ultra_saver_payload() -> dict:
    return {
        "recipes": [
            {
                "title": "Roasted Chana Sattu Drink",
                "slot": "breakfast",
                "description": "Quick ₹18 high-protein hostel breakfast.",
                "calories_kcal": 340,
                "protein_g": 18,
                "fiber_g": 6,
                "carbs_g": 48,
                "fat_g": 5,
                "est_cost_inr": 18,
                "active_cook_minutes": 2,
                "required_appliances": [],
                "allergens": [],
                "ingredients": [
                    {
                        "canonical_name": "Roasted Chana",
                        "qty_grams": 80,
                        "storage_kind": "bulk_shelf_stable",
                        "category_group": "legumes",
                        "protein_bucket": "plant_legume",
                        "is_essential": False,
                        "search_query": "roasted chana",
                        "pack_grams": 500,
                        "unit_price_est_inr": 75,
                    },
                    {
                        "canonical_name": "Iodized Salt",
                        "qty_grams": 2,
                        "storage_kind": "bulk_shelf_stable",
                        "category_group": "pantry_seasoning",
                        "protein_bucket": "plant_legume",
                        "is_essential": True,
                        "search_query": "salt",
                        "pack_grams": 1000,
                        "unit_price_est_inr": 28,
                    },
                ],
            },
            {
                "title": "Simple Dal Rice Bowl",
                "slot": "lunch",
                "description": "Budget moong dal & steamed rice.",
                "calories_kcal": 460,
                "protein_g": 19,
                "fiber_g": 6,
                "carbs_g": 78,
                "fat_g": 6,
                "est_cost_inr": 22,
                "active_cook_minutes": 15,
                "required_appliances": ["induction", "pot"],
                "allergens": [],
                "ingredients": [
                    {
                        "canonical_name": "Yellow Moong Dal",
                        "qty_grams": 70,
                        "storage_kind": "bulk_shelf_stable",
                        "category_group": "legumes",
                        "protein_bucket": "plant_legume",
                        "is_essential": False,
                        "search_query": "moong dal",
                        "pack_grams": 500,
                        "unit_price_est_inr": 80,
                    },
                    {
                        "canonical_name": "Basmati Rice",
                        "qty_grams": 80,
                        "storage_kind": "bulk_shelf_stable",
                        "category_group": "grains",
                        "protein_bucket": "plant_legume",
                        "is_essential": False,
                        "search_query": "rice",
                        "pack_grams": 1000,
                        "unit_price_est_inr": 85,
                    },
                ],
            },
            {
                "title": "Soya Rice Khichdi",
                "slot": "dinner",
                "description": "Cheap high-protein soya chunks rice.",
                "calories_kcal": 470,
                "protein_g": 26,
                "fiber_g": 7,
                "carbs_g": 68,
                "fat_g": 6,
                "est_cost_inr": 21,
                "active_cook_minutes": 15,
                "required_appliances": ["induction", "pot"],
                "allergens": ["soy"],
                "ingredients": [
                    {
                        "canonical_name": "Soya Chunks",
                        "qty_grams": 45,
                        "storage_kind": "bulk_shelf_stable",
                        "category_group": "legumes",
                        "protein_bucket": "plant_legume",
                        "is_essential": False,
                        "search_query": "soya chunks",
                        "pack_grams": 200,
                        "unit_price_est_inr": 50,
                    },
                    {
                        "canonical_name": "Basmati Rice",
                        "qty_grams": 80,
                        "storage_kind": "bulk_shelf_stable",
                        "category_group": "grains",
                        "protein_bucket": "plant_legume",
                        "is_essential": False,
                        "search_query": "rice",
                        "pack_grams": 1000,
                        "unit_price_est_inr": 85,
                    },
                ],
            },
        ]
    }


def test_ai_recipe_validator_rejects_diet_allergy_appliance_and_time_violations():
    allowed = {"breakfast", "lunch", "dinner"}

    # Meat in veg plan -> rejected
    veg = StudentIntake(diet="veg", appliances=["induction", "pot"], max_cook_minutes_per_day=20)
    bad_meat = {
        "title": "Chicken Pulao",
        "slot": "lunch",
        "active_cook_minutes": 15,
        "required_appliances": ["pot"],
        "ingredients": [{"canonical_name": "Chicken Breast", "qty_grams": 100}],
    }
    assert _validate_ai_recipe(bad_meat, 0, veg, allowed) is None

    # Dairy in vegan plan -> rejected
    vegan = StudentIntake(diet="vegan", appliances=["induction", "pot"], max_cook_minutes_per_day=20)
    bad_dairy = {
        "title": "Paneer Bhurji",
        "slot": "dinner",
        "active_cook_minutes": 10,
        "required_appliances": ["induction"],
        "ingredients": [{"canonical_name": "Malai Paneer", "qty_grams": 100}],
    }
    assert _validate_ai_recipe(bad_dairy, 1, vegan, allowed) is None

    # Onion/garlic in Jain plan -> rejected
    jain = StudentIntake(diet="jain", appliances=["induction", "pot"], max_cook_minutes_per_day=20)
    bad_jain = {
        "title": "Onion Dal Fry",
        "slot": "lunch",
        "active_cook_minutes": 15,
        "required_appliances": ["pot"],
        "ingredients": [{"canonical_name": "Onion", "qty_grams": 50}, {"canonical_name": "Moong Dal", "qty_grams": 60}],
    }
    assert _validate_ai_recipe(bad_jain, 2, jain, allowed) is None

    # Allergen (peanut) -> rejected
    allergic = StudentIntake(diet="veg", allergies=["peanuts"], appliances=["kettle"], max_cook_minutes_per_day=15)
    bad_allergy = {
        "title": "Peanut Poha",
        "slot": "breakfast",
        "active_cook_minutes": 10,
        "required_appliances": ["kettle"],
        "ingredients": [{"canonical_name": "Peanut Butter", "qty_grams": 25}],
    }
    assert _validate_ai_recipe(bad_allergy, 3, allergic, allowed) is None

    # Missing appliance / cook time too long -> rejected
    kettle_only = StudentIntake(diet="veg", appliances=["kettle"], max_cook_minutes_per_day=10)
    bad_app = {
        "title": "Baked Oats",
        "slot": "breakfast",
        "active_cook_minutes": 8,
        "required_appliances": ["oven"],
        "ingredients": [{"canonical_name": "Rolled Oats", "qty_grams": 60}],
    }
    assert _validate_ai_recipe(bad_app, 4, kettle_only, allowed) is None
    bad_time = {
        "title": "Slow Dal",
        "slot": "lunch",
        "active_cook_minutes": 35,
        "required_appliances": ["kettle"],
        "ingredients": [{"canonical_name": "Moong Dal", "qty_grams": 60}],
    }
    assert _validate_ai_recipe(bad_time, 5, kettle_only, allowed) is None


def test_gemini_recipe_generator_caches_and_lowers_500_budget_cost(tmp_path: Path):
    cfg = _settings_with_key(tmp_path)
    intake = StudentIntake(
        weekly_budget_inr=500.0,
        diet="veg",
        pg_preset="none",
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_minutes_per_day=20,
    )
    pg, _ = compute_pg_offsets(intake)
    mock_call = AsyncMock(return_value=_ultra_saver_payload())

    with patch("app.ai_recipe_generator._call_gemini_json", mock_call):
        recipes_1, used_1 = asyncio.run(generate_ai_recipes_with_gemini(intake, pg, settings=cfg))
        recipes_2, used_2 = asyncio.run(generate_ai_recipes_with_gemini(intake, pg, settings=cfg))

    assert used_1 is True
    assert used_2 is True
    assert len(recipes_1) == 3
    assert len(recipes_2) == 3
    # Second call MUST come from SQLite cache (only 1 Gemini call total!)
    assert mock_call.call_count == 1

    # Compare meal cost vs static-only library at ₹500/wk
    static_plan = build_recipe_plan([], intake, settings=cfg)
    ai_plan = build_recipe_plan([], intake, settings=cfg, extra_recipes=recipes_1, ai_curated=True)
    assert ai_plan.ai_curated is True
    assert ai_plan.weekly_recipe_cost_inr < static_plan.weekly_recipe_cost_inr
    assert any(e.recipe_id.startswith("ai_") for e in ai_plan.meal_matrix)


def test_gemini_recipe_generator_graceful_fallback_without_key_or_error(tmp_path: Path):
    intake = StudentIntake(weekly_budget_inr=500.0, diet="veg")
    pg, _ = compute_pg_offsets(intake)

    no_key_cfg = _settings_with_key(tmp_path, key="")
    r, used = asyncio.run(generate_ai_recipes_with_gemini(intake, pg, settings=no_key_cfg))
    assert r == [] and used is False

    bad_cfg = _settings_with_key(tmp_path, key="fake-key")
    with patch("app.ai_recipe_generator._call_gemini_json", AsyncMock(side_effect=RuntimeError("HTTP 500"))):
        r2, used2 = asyncio.run(generate_ai_recipes_with_gemini(intake, pg, settings=bad_cfg))
    assert r2 == [] and used2 is False


def test_500_weekly_budget_emits_minimum_viable_budget_alert(tmp_path: Path):
    cfg = _settings_with_key(tmp_path, key="")
    plan = build_recipe_plan(
        [],
        StudentIntake(
            weekly_budget_inr=500.0,
            diet="non_veg",
            pg_preset="none",
            appliances=["kettle", "induction", "pan", "pot", "fridge"],
            max_cook_minutes_per_day=25,
        ),
        settings=cfg,
    )
    assert plan.weekly_recipe_cost_inr > 550.0
    assert any("Minimum viable budget alert" in w for w in plan.warnings)
