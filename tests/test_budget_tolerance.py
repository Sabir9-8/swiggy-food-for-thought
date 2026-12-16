from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.mcp_client import SwiggyMCPGateway
from app.models import StudentIntake
from app.nutrition import compute_macro_targets
from app.optimizer import optimize_cart
from data.seed_nutrition import seed_database


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "budget_test.db"
    seed_database(db_file, force=True)
    return db_file


@pytest.mark.parametrize(
    "channel_mode,diet,budget_inr,allergies",
    [
        ("instamart_only", "veg", 900, []),
        ("instamart_only", "jain", 1500, ["gluten"]),
        ("instamart_only", "non_veg", 2400, []),
        ("food_only", "veg", 1400, ["gluten"]),
        ("food_only", "jain", 2200, []),
        ("food_only", "non_veg", 3000, []),
        ("hybrid", "veg", 1200, []),
        ("hybrid", "eggetarian", 2000, ["gluten"]),
        ("hybrid", "non_veg", 3200, ["peanut"]),
    ],
)
def test_weekly_spend_stays_within_plus_minus_10_percent(
    seeded_db: Path,
    channel_mode: str,
    diet: str,
    budget_inr: float,
    allergies: list[str],
) -> None:
    intake = StudentIntake(
        height_cm=174,
        weight_kg=68,
        age=20,
        sex="male",
        activity_level="moderate",
        goal="muscle_gain",
        dietary_preference=diet,  # type: ignore[arg-type]
        allergies=allergies,
        appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"],
        max_cook_time_min=20,
        weekly_budget_inr=budget_inr,
        channel_mode=channel_mode,  # type: ignore[arg-type]
    )
    targets = compute_macro_targets(intake)
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    candidates = asyncio.run(gateway.fetch_candidates(intake.channel_mode))
    plan = optimize_cart(intake=intake, candidates=candidates, targets=targets, mcp_mode="mock")

    assert targets.budget_min_inr == pytest.approx(0.90 * budget_inr, rel=1e-4)
    assert targets.budget_max_inr == pytest.approx(1.10 * budget_inr, rel=1e-4)
    assert plan.within_budget_tolerance is True
    assert targets.budget_min_inr <= plan.total_cost_inr <= targets.budget_max_inr
    assert plan.total_protein_g > 0
    assert plan.total_calories_kcal > 0


def test_impossible_budget_reports_warning(seeded_db: Path) -> None:
    intake = StudentIntake(
        height_cm=170,
        weight_kg=65,
        age=20,
        sex="female",
        activity_level="light",
        goal="maintenance",
        dietary_preference="veg",
        allergies=[],
        appliances=["kettle"],
        max_cook_time_min=10,
        weekly_budget_inr=10.0,
        channel_mode="instamart_only",
    )
    targets = compute_macro_targets(intake)
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    candidates = asyncio.run(gateway.fetch_candidates(intake.channel_mode))
    plan = optimize_cart(intake=intake, candidates=candidates, targets=targets)

    assert plan.within_budget_tolerance is False
    assert plan.total_cost_inr == 0.0
    assert len(plan.warnings) >= 1


@pytest.mark.parametrize(
    "channel_mode,budget_inr",
    [
        ("instamart_only", 450),
        ("instamart_only", 1500),
        ("instamart_only", 3600),
        ("food_only", 550),
        ("food_only", 1600),
        ("food_only", 3800),
        ("hybrid", 600),
        ("hybrid", 1800),
        ("hybrid", 3800),
    ],
)
def test_tight_normal_and_generous_budgets_across_modes(
    seeded_db: Path, channel_mode: str, budget_inr: float
) -> None:
    intake = StudentIntake(
        height_cm=175,
        weight_kg=70,
        age=21,
        sex="male",
        activity_level="moderate",
        goal="muscle_gain",
        dietary_preference="non_veg",
        allergies=[],
        appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"],
        max_cook_time_min=25,
        weekly_budget_inr=budget_inr,
        channel_mode=channel_mode,  # type: ignore[arg-type]
    )
    targets = compute_macro_targets(intake)
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    candidates = asyncio.run(gateway.fetch_candidates(intake.channel_mode))
    plan = optimize_cart(intake=intake, candidates=candidates, targets=targets)

    assert plan.total_cost_inr <= targets.budget_max_inr
    assert plan.within_budget_tolerance is True
    assert targets.budget_min_inr <= plan.total_cost_inr <= targets.budget_max_inr

    # On normal and generous budgets, item variety cap keeps basket diverse across multiple SKUs
    if budget_inr >= 1500:
        assert len(plan.items) >= 3
        max_share = max(it.line_total_inr / plan.total_cost_inr for it in plan.items)
        assert max_share <= 0.60


def test_sparse_pool_strict_filters_never_exceeds_upper_cap_and_warns(
    seeded_db: Path,
) -> None:
    # Food-only + Jain + dairy + soy leaves zero eligible food items -> must warn and stay <= budget_max
    intake = StudentIntake(
        height_cm=170,
        weight_kg=62,
        age=21,
        sex="female",
        activity_level="moderate",
        goal="maintenance",
        dietary_preference="jain",
        allergies=["dairy", "soy"],
        appliances=["kettle"],
        max_cook_time_min=10,
        weekly_budget_inr=1500,
        channel_mode="food_only",
    )
    targets = compute_macro_targets(intake)
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    candidates = asyncio.run(gateway.fetch_candidates("food_only"))
    plan = optimize_cart(intake=intake, candidates=candidates, targets=targets)

    assert plan.within_budget_tolerance is False
    assert plan.total_cost_inr == 0.0
    assert len(plan.warnings) >= 1

    # Instamart-only + Jain + gluten + dairy + soy + peanut + kettle<=10min leaves only Oats & Chana
    # With huge budget 5000, pool max spend is capped -> cannot reach 4500, must never exceed 5500, and must warn!
    sparse_im = StudentIntake(
        height_cm=170,
        weight_kg=62,
        age=21,
        sex="female",
        activity_level="moderate",
        goal="maintenance",
        dietary_preference="jain",
        allergies=["gluten", "dairy", "soy", "peanut"],
        appliances=["kettle"],
        max_cook_time_min=10,
        weekly_budget_inr=5000,
        channel_mode="instamart_only",
    )
    sparse_targets = compute_macro_targets(sparse_im)
    im_candidates = asyncio.run(gateway.fetch_candidates("instamart_only"))
    sparse_plan = optimize_cart(intake=sparse_im, candidates=im_candidates, targets=sparse_targets)

    assert sparse_plan.total_cost_inr <= sparse_targets.budget_max_inr
    assert sparse_plan.within_budget_tolerance is False
    assert len(sparse_plan.warnings) >= 1
