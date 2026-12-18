from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

import app.main as main_mod
from app.mcp_client import SwiggyMCPGateway
from app.models import CandidateItem, NutritionBreakdown, StudentIntake
from app.nutrition import compute_macro_targets
from app.optimizer import optimize_cart
from data.seed_nutrition import seed_database


def test_weekly_plan_excludes_monthly_essentials_when_flag_false(
    tmp_path: Path, monkeypatch
) -> None:
    db_file = tmp_path / "weekly_only.db"
    seed_database(db_file, force=True)
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    client = TestClient(main_mod.app)
    resp = client.post(
        "/plan",
        json={
            "height_cm": 175,
            "weight_kg": 72,
            "age": 21,
            "sex": "male",
            "activity_level": "moderate",
            "goal": "muscle_gain",
            "dietary_preference": "non_veg",
            "allergies": [],
            "appliances": ["kettle", "induction", "pan", "pot", "fridge"],
            "max_cook_time_min": 25,
            "weekly_budget_inr": 2000,
            "monthly_essentials_budget_inr": 400,
            "include_monthly_essentials": False,
            "channel_mode": "instamart_only",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["monthly_essentials"] == []
    assert data["monthly_essentials_cost_inr"] == 0.0
    assert data["monthly_essentials_budget_inr"] == 0.0
    assert data["within_budget_tolerance"] is True
    assert 1800.0 <= data["total_cost_inr"] <= 2200.0


def test_independent_monthly_essentials_plan_and_reroll(
    tmp_path: Path, monkeypatch
) -> None:
    db_file = tmp_path / "monthly_only.db"
    seed_database(db_file, force=True)
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    client = TestClient(main_mod.app)

    # 1. Cooking basics scope stays strictly <= monthly_budget_inr
    basics_resp = client.post(
        "/essentials/plan",
        json={
            "dietary_preference": "veg",
            "allergies": [],
            "appliances": ["induction", "pan", "pot", "fridge"],
            "max_cook_time_min": 20,
            "monthly_budget_inr": 250,
            "scope": "cooking_basics",
        },
    )
    assert basics_resp.status_code == 200
    basics = basics_resp.json()
    assert basics["scope"] == "cooking_basics"
    assert basics["within_budget"] is True
    assert 0 < basics["total_cost_inr"] <= 250.0
    assert basics["remaining_budget_inr"] == round(250.0 - basics["total_cost_inr"], 2)
    names = [p["item"]["name"].lower() for p in basics["items"]]
    assert any("salt" in n for n in names)
    assert any("oil" in n or "butter" in n for n in names)

    # 2. Pantry staples scope honors dairy allergy and budget cap
    pantry_resp = client.post(
        "/essentials/plan",
        json={
            "dietary_preference": "veg",
            "allergies": ["dairy"],
            "appliances": ["kettle", "induction", "pan"],
            "max_cook_time_min": 15,
            "monthly_budget_inr": 500,
            "scope": "pantry_staples",
        },
    )
    assert pantry_resp.status_code == 200
    pantry = pantry_resp.json()
    assert pantry["within_budget"] is True
    assert 0 < pantry["total_cost_inr"] <= 500.0
    assert len(pantry["items"]) >= 2
    for row in pantry["items"]:
        assert "dairy" not in row["item"]["allergens"]

    # 3. Reroll a cooking fat essential independently (without calling /plan)
    fat_row = next(
        row
        for row in pantry["items"]
        if any(k in row["item"]["name"].lower() for k in ("oil", "butter", "ghee"))
    )
    reroll_resp = client.post(
        "/essentials/reroll",
        json={
            "plan": pantry,
            "target_item_id": fat_row["item"]["item_id"],
            "excluded_item_ids": [fat_row["item"]["item_id"]],
        },
    )
    assert reroll_resp.status_code == 200
    rerolled = reroll_resp.json()
    assert rerolled["within_budget"] is True
    assert rerolled["total_cost_inr"] <= 500.0
    assert rerolled["reroll_message"]


def test_duplicate_egg_and_spread_lines_consolidated(tmp_path: Path) -> None:
    db_file = tmp_path / "dedupe_eggs_spreads.db"
    seed_database(db_file, force=True)
    gw = SwiggyMCPGateway(db_path=db_file, use_mock=True)
    base_candidates = asyncio.run(gw.fetch_candidates("instamart_only"))

    second_pb = CandidateItem(
        item_id="IM_PB_MYFITNESS_510",
        name="MyFitness Crispy Peanut Butter",
        channel="instamart",
        category="spreads",
        brand_or_restaurant="MyFitness",
        pack_or_portion="510 g",
        price_inr=235.0,
        diet_classification="jain",
        allergens=["peanut"],
        prep_time_min=0,
        appliance_options=[],
        requires_fridge=False,
        servings_per_unit=16,
        max_weekly_units=2,
        nutrition=NutritionBreakdown(
            calories_kcal=3000.0,
            protein_g=130.0,
            carbs_g=95.0,
            fat_g=240.0,
            source="structured_fallback",
            confidence=0.85,
        ),
    )
    pool = [*base_candidates, second_pb]

    intake = StudentIntake(
        height_cm=175,
        weight_kg=72,
        age=21,
        sex="male",
        activity_level="moderate",
        goal="muscle_gain",
        dietary_preference="eggetarian",
        appliances=["kettle", "induction", "pan", "fridge"],
        max_cook_time_min=20,
        weekly_budget_inr=2200,
        include_monthly_essentials=False,
        channel_mode="instamart_only",
    )
    targets = compute_macro_targets(intake)
    plan = optimize_cart(intake, pool, targets, mcp_mode="mock")

    egg_lines = [p for p in plan.items if "egg" in p.item.name.lower()]
    pb_lines = [p for p in plan.items if "peanut butter" in p.item.name.lower()]
    assert len(egg_lines) <= 1
    assert len(pb_lines) <= 1


def test_cart_sync_explicit_weekly_and_monthly_flags_and_separate_trims(
    tmp_path: Path, monkeypatch
) -> None:
    db_file = tmp_path / "sync_flags.db"
    seed_database(db_file, force=True)
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    client = TestClient(main_mod.app)

    weekly_items = [
        {
            "item_id": "IM_OATS_500",
            "name": "Gluten-Free Rolled Oats",
            "channel": "instamart",
            "quantity": 2,
            "unit_price_inr": 145.0,
            "protein_g": 66.0,
            "source_plan": "weekly",
        },
        {
            "item_id": "IM_MILK_1L",
            "name": "Toned Milk",
            "channel": "instamart",
            "quantity": 2,
            "unit_price_inr": 74.0,
            "protein_g": 31.0,
            "source_plan": "weekly",
        },
    ]
    monthly_items = [
        {
            "item_id": "IM_SALT_1KG",
            "name": "Tata Iodized Salt",
            "channel": "instamart",
            "quantity": 1,
            "unit_price_inr": 28.0,
            "protein_g": 0.0,
            "source_plan": "monthly",
        },
        {
            "item_id": "IM_OIL_500",
            "name": "Cold-Pressed Cooking Oil Pouch",
            "channel": "instamart",
            "quantity": 1,
            "unit_price_inr": 95.0,
            "protein_g": 0.0,
            "source_plan": "monthly",
        },
    ]

    # 1. Sync ONLY weekly
    w_only = client.post(
        "/cart/sync",
        json={
            "include_weekly": True,
            "include_monthly": False,
            "weekly_items": weekly_items,
            "monthly_items": monthly_items,
            "weekly_budget_inr": 500,
            "monthly_essentials_budget_inr": 150,
        },
    ).json()
    assert w_only["synced"] is True
    assert w_only["included_weekly"] is True
    assert w_only["included_monthly"] is False
    assert w_only["weekly_planned_total_inr"] == 438.0
    assert w_only["monthly_planned_total_inr"] == 0.0
    assert w_only["grand_verified_total_inr"] == 438.0

    # 2. Sync ONLY monthly
    m_only = client.post(
        "/cart/sync",
        json={
            "include_weekly": False,
            "include_monthly": True,
            "weekly_items": weekly_items,
            "monthly_items": monthly_items,
            "weekly_budget_inr": 500,
            "monthly_essentials_budget_inr": 150,
        },
    ).json()
    assert m_only["synced"] is True
    assert m_only["included_weekly"] is False
    assert m_only["included_monthly"] is True
    assert m_only["weekly_planned_total_inr"] == 0.0
    assert m_only["monthly_planned_total_inr"] == 123.0
    assert m_only["grand_verified_total_inr"] == 123.0

    # 3. Sync BOTH with delivery fees forcing trim -> separate trim attribution reported
    both_trim = client.post(
        "/cart/sync",
        json={
            "include_weekly": True,
            "include_monthly": True,
            "weekly_items": weekly_items,
            "monthly_items": monthly_items,
            "weekly_budget_inr": 400,  # +10% = 440
            "monthly_essentials_budget_inr": 130,  # combined cap = 570
            "fees_and_taxes_inr": 80,  # 438 + 123 + 80 = 641 > 570
        },
    ).json()
    assert both_trim["included_weekly"] is True
    assert both_trim["included_monthly"] is True
    assert both_trim["resynced"] is True
    assert len(both_trim["monthly_trimmed_items"]) >= 1
    assert both_trim["within_budget_tolerance"] is True
    assert both_trim["grand_verified_total_inr"] <= 570.0

    # 4. Neither included -> clean non-error empty response
    neither = client.post(
        "/cart/sync",
        json={
            "include_weekly": False,
            "include_monthly": False,
            "weekly_items": weekly_items,
            "monthly_items": monthly_items,
        },
    ).json()
    assert neither["synced"] is False
    assert neither["grand_verified_total_inr"] == 0.0
