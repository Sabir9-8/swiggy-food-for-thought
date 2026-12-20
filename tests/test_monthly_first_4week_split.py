"""Tests for Monthly-First 28-day optimizer, 4-week shelf-life split, caps, and reroll sync."""

from __future__ import annotations

from collections import Counter

from app.models import CatalogItem, StudentIntake
from app.optimizer import optimize_cart, reroll_plan
from app.taxonomy import count_egg_units, has_egg_reference, SOYA_ITEM_REGEX


def test_4week_split_exact_conservation(mock_catalog: list[CatalogItem]) -> None:
    intake = StudentIntake(weekly_budget_inr=1500, diet="non_veg", pg_preset="breakfast_only")
    plan = optimize_cart(mock_catalog, intake)

    assert len(plan.weekly_splits) == 4
    assert plan.planner_mode == "monthly_first_4week_split"

    # Exact cost, protein, calorie conservation
    assert round(sum(w.total_cost_inr for w in plan.weekly_splits), 2) == plan.monthly_total_cost_inr
    assert round(sum(w.total_protein_g for w in plan.weekly_splits), 1) == plan.monthly_total_protein_g
    assert round(sum(w.total_calories_kcal for w in plan.weekly_splits), 1) == plan.monthly_total_calories_kcal
    assert round(sum(w.consumed_protein_g for w in plan.weekly_splits), 1) == plan.monthly_total_protein_g
    assert round(sum(w.consumed_calories_kcal for w in plan.weekly_splits), 1) == plan.monthly_total_calories_kcal

    # Exact item count conservation per SKU
    monthly_counts = {i.item_id: i.quantity for i in plan.monthly_items}
    split_counts: Counter[str] = Counter()
    for w in plan.weekly_splits:
        for item in w.items:
            split_counts[item.item_id] += item.quantity
    assert dict(split_counts) == monthly_counts

    # Bulk shelf-stable items MUST live strictly in Week 1
    for w in plan.weekly_splits[1:]:
        assert len(w.bulk_items) == 0, f"Week {w.week_number} unexpectedly has bulk items"


def test_monthly_egg_and_soya_caps(mock_catalog: list[CatalogItem]) -> None:
    intake = StudentIntake(weekly_budget_inr=2500, diet="non_veg", goal="muscle_gain")
    plan = optimize_cart(mock_catalog, intake)

    monthly_eggs = sum(
        count_egg_units(i.name, i.pack_size_text) * i.quantity
        for i in plan.monthly_items
        if i.source == "instamart" and (i.protein_bucket == "eggs" or has_egg_reference(i.name))
    )
    weekly_eggs = sum(
        count_egg_units(i.name, i.pack_size_text) * i.quantity
        for i in plan.items
        if i.source == "instamart" and (i.protein_bucket == "eggs" or has_egg_reference(i.name))
    )
    assert monthly_eggs <= 72
    assert weekly_eggs <= 18

    monthly_soya_g = sum(
        i.pack_grams * i.quantity for i in plan.monthly_items if SOYA_ITEM_REGEX.search(i.name)
    )
    weekly_soya_g = sum(
        i.pack_grams * i.quantity for i in plan.items if SOYA_ITEM_REGEX.search(i.name)
    )
    assert monthly_soya_g <= 1000.0
    assert weekly_soya_g <= 250.0


def test_veg_and_jain_have_zero_eggs(mock_catalog: list[CatalogItem]) -> None:
    for diet in ("veg", "jain"):
        intake = StudentIntake(weekly_budget_inr=1500, diet=diet)
        plan = optimize_cart(mock_catalog, intake)
        for item in (*plan.monthly_items, *plan.items):
            assert item.protein_bucket != "eggs", f"{diet} plan included eggs bucket: {item.name}"
            assert not has_egg_reference(item.name), f"{diet} plan included egg item: {item.name}"


def test_canonical_protein_bucket_normalization(mock_catalog: list[CatalogItem]) -> None:
    # MOCK_CATALOG intentionally has food_egg_omelette_box with legacy protein_bucket="egg"
    egg_box = next(i for i in mock_catalog if i.item_id == "food_egg_omelette_box")
    assert egg_box.protein_bucket == "eggs"


def test_reroll_syncs_both_horizons(mock_catalog: list[CatalogItem]) -> None:
    intake = StudentIntake(weekly_budget_inr=1500, diet="non_veg")
    initial = optimize_cart(mock_catalog, intake)
    assert initial.monthly_items
    target_id = initial.monthly_items[0].item_id

    updated = reroll_plan(initial, target_id, mock_catalog)
    assert target_id in updated.excluded_item_ids
    assert all(i.item_id != target_id for i in updated.monthly_items)
    assert all(i.item_id != target_id for i in updated.items)
    assert all(all(i.item_id != target_id for i in w.items) for w in updated.weekly_splits)
