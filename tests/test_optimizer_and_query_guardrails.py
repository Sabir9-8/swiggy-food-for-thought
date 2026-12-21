"""Tests for root-cause bug fixes: horizon_days kw-only, word-boundary regex, 6-query tiers, floor-repair cap."""

from __future__ import annotations

import inspect
import pytest

from app.mcp_client import _default_live_queries
from app.models import CatalogItem, StudentIntake
from app.optimizer import _marginal_score, _solve_horizon
from app.taxonomy import has_egg_reference
from data.seed_nutrition import REFERENCE_FOODS


def test_horizon_days_is_required_keyword_only() -> None:
    ms_param = inspect.signature(_marginal_score).parameters["horizon_days"]
    sh_param = inspect.signature(_solve_horizon).parameters["horizon_days"]

    assert ms_param.kind == inspect.Parameter.KEYWORD_ONLY
    assert ms_param.default is inspect.Parameter.empty
    assert sh_param.kind == inspect.Parameter.KEYWORD_ONLY
    assert sh_param.default is inspect.Parameter.empty

    dummy = CatalogItem(
        item_id="x",
        name="Test Item",
        price_inr=50.0,
        protein_g=10.0,
        calories_kcal=100.0,
    )
    with pytest.raises(TypeError):
        _marginal_score(  # type: ignore[call-arg]
            dummy,
            current_protein=0.0,
            current_calories=0.0,
            target_protein=100.0,
            target_calories=2000.0,
            seen_buckets=set(),
            seen_categories=set(),
            current_qty=0,
            remaining_budget=500.0,
        )


def test_word_boundary_regex_ignores_veggies_and_seed_renamed() -> None:
    assert has_egg_reference("Mixed Veggies Pack") is False
    assert has_egg_reference("Fresh veggies combo") is False
    assert has_egg_reference("Mixed Vegetables Pack") is False
    assert has_egg_reference("Farm Fresh Eggs 12 pcs") is True
    assert has_egg_reference("Double Egg Omelette Box") is True
    assert has_egg_reference("Anda Curry") is True

    names = [f["canonical_name"] for f in REFERENCE_FOODS]
    assert "Mixed Vegetables Pack" in names
    assert "Mixed Veggies Pack" not in names
    veg_entry = next(f for f in REFERENCE_FOODS if f["canonical_name"] == "Mixed Vegetables Pack")
    assert "mixed veggies" in veg_entry["aliases"]


def test_six_query_cap_preserves_curd_and_salt_for_veg_gluten() -> None:
    intake = StudentIntake(
        diet="veg",
        allergies=["gluten"],
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_minutes_per_day=20,
    )
    queries = _default_live_queries(intake, max_queries=6)
    assert len(queries) <= 6
    assert "curd" in queries
    assert "salt" in queries
    # Tier 1/2 anchors must stay ahead of Tier 3 soya chunks
    assert queries.index("curd") < queries.index("soya chunks")
    assert queries.index("salt") < queries.index("soya chunks")


def test_six_query_cap_non_veg_includes_eggs_chicken_curd_salt() -> None:
    intake = StudentIntake(diet="non_veg", appliances=["induction", "pan", "pot", "fridge"])
    queries = _default_live_queries(intake, max_queries=6)
    assert len(queries) <= 6
    assert "eggs" in queries
    assert "chicken" in queries
    assert "curd" in queries
    assert "salt" in queries


def test_floor_repair_stops_cleanly_instead_of_overshooting_protein() -> None:
    # Catalog contains ONLY a high-protein item and NO zero/low-protein pantry fillers
    only_high_protein = [
        CatalogItem(
            item_id="chicken_only",
            name="Chicken Breast 500g",
            price_inr=200.0,
            pack_grams=500.0,
            storage_kind="perishable",
            protein_bucket="meat",
            category_group="poultry",
            required_appliances=["fridge", "pan"],
            active_cook_minutes=15,
            diet_tags=["non_veg"],
            protein_g=115.0,
            calories_kcal=600.0,
        )
    ]
    intake = StudentIntake(
        weekly_budget_inr=1500.0,
        diet="non_veg",
        target_daily_protein_g=50.0,  # 350g/wk
        target_daily_calories_kcal=2000.0,
    )
    sol = _solve_horizon(
        only_high_protein,
        intake,
        horizon_days=7,
        budget_inr=1500.0,
        target_protein_g=350.0,
        target_calories_kcal=14000.0,
    )
    # Must NOT force-feed chicken to fill budget once protein >= 105%
    assert sol.below_band_after_rebalance is True
    assert sol.total_cost_inr < 1500.0 * 0.90
    assert sol.total_protein_g <= 350.0 * 1.40


def test_global_dal_bread_oil_caps_and_junk_blocked() -> None:
    noisy_live_catalog = [
        CatalogItem(
            item_id=f"dal_{i}",
            name=f"Brand{i} Yellow Moong Dal",
            price_inr=120.0,
            pack_grams=1000.0,
            storage_kind="bulk_shelf_stable",
            protein_bucket="plant_legume",
            category_group="legumes",
            required_appliances=["pot"],
            active_cook_minutes=15,
            diet_tags=["veg", "vegan", "jain"],
            protein_g=240.0,
            calories_kcal=3480.0,
        )
        for i in range(6)
    ] + [
        CatalogItem(
            item_id=f"bread_{i}",
            name=f"Brand{i} White Bread",
            price_inr=45.0,
            pack_grams=400.0,
            storage_kind="perishable",
            protein_bucket="plant_legume",
            category_group="grains",
            diet_tags=["veg", "vegan"],
            protein_g=36.0,
            calories_kcal=1040.0,
        )
        for i in range(5)
    ] + [
        CatalogItem(
            item_id="chips_dahi",
            name="Too Yumm Dahi Papdi Chaat Multigrain Chips",
            price_inr=30.0,
            pack_grams=86.0,
            storage_kind="bulk_shelf_stable",
            protein_bucket="dairy",
            category_group="dairy",
            diet_tags=["veg"],
            protein_g=4.0,
            calories_kcal=380.0,
        ),
        CatalogItem(
            item_id="amrakhand",
            name="Amul Real Mango Amrakhand",
            price_inr=60.0,
            pack_grams=200.0,
            storage_kind="perishable",
            protein_bucket="dairy",
            category_group="dairy",
            diet_tags=["veg"],
            protein_g=8.0,
            calories_kcal=450.0,
        ),
    ]
    intake = StudentIntake(weekly_budget_inr=1500.0, diet="veg")
    sol = _solve_horizon(
        noisy_live_catalog,
        intake,
        horizon_days=28,
        budget_inr=6000.0,
        target_protein_g=2520.0,
        target_calories_kcal=58800.0,
    )
    dal_grams = sum(i.pack_grams * i.quantity for i in sol.items if "moong dal" in i.name.lower())
    bread_packs = sum(i.quantity for i in sol.items if "bread" in i.name.lower())
    names_lower = [i.name.lower() for i in sol.items]
    assert dal_grams <= 1500.0
    assert bread_packs <= 3
    assert all("chips" not in n and "amrakhand" not in n for n in names_lower)
