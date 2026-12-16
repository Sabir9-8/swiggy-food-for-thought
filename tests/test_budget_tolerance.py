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
