"""Tests for hard filters (allergies, appliances, cook time), BMI warnings, and 3-tier nutrition."""

from __future__ import annotations

from app.config import Settings
from app.models import CatalogItem, StudentIntake
from app.nutrition import NutritionResolver
from app.optimizer import optimize_cart
from app.pg_offsets import compute_bmi_info


def test_allergy_and_appliance_hard_filters(mock_catalog: list[CatalogItem]) -> None:
    intake = StudentIntake(
        weekly_budget_inr=1400,
        diet="veg",
        allergies=["dairy", "soy", "gluten", "peanut"],
        appliances=["kettle"],  # No fridge, no pan, no pot
        max_cook_minutes_per_day=10,
        allow_food_topup=True,
    )
    plan = optimize_cart(mock_catalog, intake)
    for item in (*plan.monthly_items, *plan.items):
        lower = item.name.lower()
        assert "paneer" not in lower
        assert "curd" not in lower
        assert "milk" not in lower
        assert "soya" not in lower
        assert "tofu" not in lower
        assert "peanut" not in lower
        assert "bread" not in lower
        assert "oats" not in lower
        assert item.active_cook_minutes <= 10


def test_bmi_underweight_guardrail_warning() -> None:
    intake = StudentIntake(height_cm=178, weight_kg=52, age=20, goal="fat_loss")
    info = compute_bmi_info(intake)
    assert info.bmi is not None and info.bmi < 18.5
    assert info.category == "underweight"
    assert info.warning is not None


def test_nutrition_3tier_and_cache(temp_settings: Settings) -> None:
    resolver = NutritionResolver(temp_settings)

    first = resolver.resolve("Fresho Farm Eggs", "12 pcs")
    assert first.source.startswith("reference_db:")
    assert first.protein_g > 70.0

    second = resolver.resolve("Fresho Farm Eggs", "12 pcs")
    assert second.source.startswith("cache:")
    assert second.protein_g == first.protein_g
