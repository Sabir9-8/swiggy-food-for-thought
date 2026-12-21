"""Tests for macro-band Swiggy Food fallback matching, budget gating, and provenance tags."""

from __future__ import annotations

from app.bom_recovery import (
    effective_food_fallback_cost,
    estimate_variance_pct,
    find_food_fallback_for_slot,
    infer_portion_confidence,
    macro_range,
)
from app.models import CatalogItem, MealSlotEntry, StudentIntake


def _slot_entry(protein_g: float = 28.0, calories_kcal: float = 520.0) -> MealSlotEntry:
    return MealSlotEntry(
        day="Tuesday",
        day_index=1,
        slot="dinner",
        recipe_id="rec_test",
        title="Egg Curry Rice",
        calories_kcal=calories_kcal,
        protein_g=protein_g,
    )


def test_food_fallback_matches_protein_and_calorie_band_not_max_protein() -> None:
    intake = StudentIntake(diet="non_veg", allow_food_topup=True)
    entry = _slot_entry(protein_g=28.0, calories_kcal=500.0)
    catalog = [
        CatalogItem(
            item_id="food_huge",
            name="Giant Double Chicken Feast",
            source="food",
            price_inr=380.0,
            protein_g=68.0,
            calories_kcal=1250.0,
            diet_tags=["non_veg"],
        ),
        CatalogItem(
            item_id="food_fit",
            name="Grilled Chicken Bowl 250g",
            source="food",
            price_inr=165.0,
            protein_g=30.0,
            calories_kcal=510.0,
            diet_tags=["non_veg"],
        ),
    ]

    picked = find_food_fallback_for_slot(entry, catalog, intake)
    assert picked is not None
    assert picked.item_id == "food_fit"
    # Keeps source="food" for cart sync routing, tags nutrition_source="food_estimate"
    assert picked.source == "food"
    assert picked.nutrition_source == "food_estimate"


def test_food_fallback_budget_gates_with_delivery_buffer() -> None:
    intake = StudentIntake(diet="non_veg", allow_food_topup=True)
    entry = _slot_entry(protein_g=25.0, calories_kcal=480.0)
    catalog = [
        CatalogItem(
            item_id="food_over_budget",
            name="Paneer Tikka Bowl",
            source="food",
            price_inr=180.0,
            protein_g=26.0,
            calories_kcal=490.0,
            diet_tags=["veg", "non_veg"],
        ),
        CatalogItem(
            item_id="food_within_budget",
            name="Egg Bhurji 2 Roti Combo",
            source="food",
            price_inr=110.0,
            protein_g=22.0,
            calories_kcal=460.0,
            diet_tags=["egg", "non_veg"],
        ),
    ]

    # With ₹150 remaining budget (+10% = ₹165):
    # - food_over_budget: 180 + 45 = ₹225 -> rejected
    # - food_within_budget: 110 + 45 = ₹155 -> allowed!
    assert effective_food_fallback_cost(110.0, delivery_buffer_inr=45.0) == 155.0
    picked = find_food_fallback_for_slot(
        entry,
        catalog,
        intake,
        remaining_budget_inr=150.0,
        delivery_buffer_inr=45.0,
    )
    assert picked is not None
    assert picked.item_id == "food_within_budget"

    # With only ₹100 remaining (+10% = ₹110), BOTH breach the envelope -> returns None
    # so recovery prefers Instamart same-role substitute or donor-recipe repeat.
    rejected = find_food_fallback_for_slot(
        entry,
        catalog,
        intake,
        remaining_budget_inr=100.0,
        delivery_buffer_inr=45.0,
    )
    assert rejected is None


def test_portion_confidence_and_variance_band_helpers() -> None:
    high = infer_portion_confidence("Grilled Chicken 200g")
    med = infer_portion_confidence("Homestyle Dal Rice Bowl")
    low = infer_portion_confidence("Chef Special Masala")

    assert high == "high"
    assert med == "medium"
    assert low == "low"

    assert estimate_variance_pct(high) == 0.15
    assert estimate_variance_pct(med) == 0.22
    assert estimate_variance_pct(low) == 0.30

    assert macro_range(30.0, 0.20) == (24.0, 36.0)
    assert macro_range(500.0, 0.15) == (425.0, 575.0)
