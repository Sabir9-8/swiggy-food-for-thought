from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.mcp_client import SwiggyMCPGateway
from app.models import StudentIntake
from app.nutrition import compute_macro_targets
from app.optimizer import filter_candidates, optimize_cart
from app.recipes import allocate_recipes
from app.models import RecipeAllocationRequest
from data.seed_nutrition import seed_database


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "test_planner.db"
    seed_database(db_file, force=True)
    return db_file


def _base_intake(**overrides) -> StudentIntake:
    defaults = dict(
        height_cm=175,
        weight_kg=70,
        age=21,
        sex="male",
        activity_level="moderate",
        goal="muscle_gain",
        dietary_preference="veg",
        allergies=[],
        appliances=["kettle", "fridge"],
        max_cook_time_min=15,
        weekly_budget_inr=1800,
        channel_mode="hybrid",
    )
    defaults.update(overrides)
    return StudentIntake(**defaults)


def test_dietary_hierarchy_filters(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("hybrid"))

    # Jain excludes non_veg, eggetarian, and non-jain veg items
    jain_items = filter_candidates(all_items, _base_intake(dietary_preference="jain", appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"], max_cook_time_min=30))
    assert jain_items
    assert all(it.diet_classification == "jain" for it in jain_items)

    # Veg excludes eggetarian and non_veg
    veg_items = filter_candidates(all_items, _base_intake(dietary_preference="veg", appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"], max_cook_time_min=30))
    assert all(it.diet_classification in {"jain", "veg"} for it in veg_items)
    assert any(it.diet_classification == "veg" for it in veg_items)

    # Eggetarian allows eggs but not meat
    egg_items = filter_candidates(all_items, _base_intake(dietary_preference="eggetarian", appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"], max_cook_time_min=30))
    assert any(it.diet_classification == "eggetarian" for it in egg_items)
    assert all(it.diet_classification != "non_veg" for it in egg_items)


def test_gluten_and_allergy_exclusion(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("hybrid"))

    gluten_free = filter_candidates(
        all_items,
        _base_intake(
            dietary_preference="veg",
            allergies=["Gluten", "peanut"],
            appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"],
            max_cook_time_min=30,
        ),
    )
    ids = {it.item_id for it in gluten_free}
    assert "IM_BREAD_400" not in ids
    assert "FD_PANEER_WRAP" not in ids
    assert "IM_PB_350" not in ids
    assert all("gluten" not in it.allergens and "peanut" not in it.allergens for it in gluten_free)


def test_appliance_fridge_and_cook_time_filters(seeded_db: Path) -> None:
    from app.models import CandidateItem

    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("hybrid"))

    # Add a prepared Food meal requiring 20 min prep/reheat to verify cooked-meal cook-time limit
    slow_food = CandidateItem(
        item_id="FD_SLOW_THALI",
        name="Slow-Heated Dal Meal",
        channel="food",
        category="food_thali",
        pack_or_portion="1 meal",
        price_inr=180.0,
        diet_classification="veg",
        allergens=[],
        prep_time_min=20,
        appliance_options=[],
        requires_fridge=False,
    )

    # Kettle-only without fridge and max 10 min cook time:
    # Raw grocery SKUs (oats, soya, moong dal, 6-egg pack) survive when kettle-compatible;
    # fridge/pan items (paneer, chicken) and >10m prepared Food meals are excluded.
    kettle_only = filter_candidates(
        [*all_items, slow_food],
        _base_intake(
            channel_mode="hybrid",
            dietary_preference="non_veg",
            appliances=["kettle"],
            max_cook_time_min=10,
        ),
    )
    ids = {it.item_id for it in kettle_only}
    assert "IM_OATS_500" in ids
    assert "IM_SOYA_200" in ids
    assert "IM_EGGS_6" in ids
    assert "IM_MOONG_500" in ids    # raw grocery lentil SKU survives despite SKU prep_time 18 > 10
    assert "IM_PANEER_200" not in ids  # needs fridge + pan/microwave
    assert "IM_CHICKEN_500" not in ids # needs fridge + pan/microwave
    assert "FD_SLOW_THALI" not in ids  # cooked Food meal prep_time 20 > 10 excluded


def test_three_channel_modes_and_api_end_to_end(seeded_db: Path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(seeded_db))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    from app.main import app

    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["mcp_mode"] == "mock"

    for mode in ("instamart_only", "food_only", "hybrid"):
        intake = _base_intake(
            channel_mode=mode,
            dietary_preference="eggetarian",
            appliances=["kettle", "induction", "pan", "fridge"],
            max_cook_time_min=20,
            weekly_budget_inr=1800,
        )
        resp = client.post("/plan", json=intake.model_dump())
        assert resp.status_code == 200
        plan = resp.json()
        assert plan["within_budget_tolerance"] is True
        if mode == "instamart_only":
            assert len(plan["instamart_items"]) > 0
            assert len(plan["food_items"]) == 0
        elif mode == "food_only":
            assert len(plan["food_items"]) > 0
            assert len(plan["instamart_items"]) == 0
        else:
            assert len(plan["instamart_items"]) > 0
            assert len(plan["food_items"]) > 0

        # Test /cart/sync
        sync_payload = {
            "plan_id": plan["plan_id"],
            "items": [
                {
                    "item_id": p["item"]["item_id"],
                    "name": p["item"]["name"],
                    "channel": p["item"]["channel"],
                    "quantity": p["quantity"],
                    "unit_price_inr": p["item"]["price_inr"],
                }
                for p in plan["items"]
            ],
            "verify_checkout": True,
        }
        sync_resp = client.post("/cart/sync", json=sync_payload)
        assert sync_resp.status_code == 200
        sync_data = sync_resp.json()
        assert sync_data["synced"] is True
        assert sync_data["grand_verified_total_inr"] == pytest.approx(plan["total_cost_inr"], abs=0.05)

    # Test future-scope /recipes/allocate endpoint
    hybrid_plan = client.post("/plan", json=_base_intake(channel_mode="hybrid").model_dump()).json()
    rec_req = RecipeAllocationRequest(
        cart_items=hybrid_plan["items"],
        appliances=["kettle", "fridge"],
        max_cook_time_min=15,
        dietary_preference="veg",
        allergies=[],
        top_k=3,
    )
    rec_resp = client.post("/recipes/allocate", json=rec_req.model_dump(mode="json"))
    assert rec_resp.status_code == 200
    rec_data = rec_resp.json()
    assert len(rec_data["recipes"]) >= 1
    assert rec_data["recipes"][0]["resource_allocation_score"] > 0


def test_live_mcp_two_tuple_unpack(seeded_db: Path, tmp_path: Path, monkeypatch) -> None:
    """Verify _call_live_mcp unpacks the 2-tuple (read_stream, write_stream) from mcp>=2 streamable_http_client."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    import app.mcp_client as mcp_mod

    token_file = tmp_path / "tokens.json"
    oauth = mcp_mod.PKCEOAuthManager(token_path=token_file)
    oauth.save_tokens("instamart", {"access_token": "test_token_123"})

    @asynccontextmanager
    async def fake_streamable_http_client(url: str, *, http_client=None, **_kwargs):
        assert url == "https://mcp.swiggy.com/im"
        assert http_client is not None
        yield ("read_stream_stub", "write_stream_stub")

    class FakeClientSession:
        def __init__(self, read_stream, write_stream):
            assert read_stream == "read_stream_stub"
            assert write_stream == "write_stream_stub"

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def initialize(self):
            return None

        async def call_tool(self, tool_name, arguments):
            assert tool_name == "search_instamart_products"
            return SimpleNamespace(
                content=[SimpleNamespace(text='{"items": []}')],
                isError=False,
            )

    monkeypatch.setattr(mcp_mod, "streamable_http_client", fake_streamable_http_client)
    monkeypatch.setattr(mcp_mod, "ClientSession", FakeClientSession)

    client = mcp_mod.SwiggyInstamartClient(db_path=seeded_db, use_mock=False, oauth_manager=oauth)
    result = asyncio.run(client._call_live_mcp("search_instamart_products", {"query": "oats"}))
    assert result == {
        "ok": True,
        "data": {"items": []},
        "content": ['{"items": []}'],
        "isError": False,
    }


def test_combined_diet_and_multi_allergen_exclusions(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("hybrid"))

    # Strict Jain + gluten + dairy + soy + peanut
    strict_jain = filter_candidates(
        all_items,
        _base_intake(
            dietary_preference="jain",
            allergies=["gluten", "dairy", "soy", "peanut"],
            appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"],
            max_cook_time_min=30,
        ),
    )
    assert len(strict_jain) >= 4
    blocked = {"gluten", "dairy", "soy", "peanut", "egg"}
    for it in strict_jain:
        assert it.diet_classification == "jain"
        assert not (set(it.allergens) & blocked)
    strict_ids = {it.item_id for it in strict_jain}
    assert "IM_OATS_500" in strict_ids
    assert "IM_MOONG_500" in strict_ids
    assert "IM_CHANA_200" in strict_ids
    assert "IM_PANEER_200" not in strict_ids
    assert "IM_SOYA_200" not in strict_ids
    assert "FD_JAIN_KHICHDI" not in strict_ids
    assert "FD_JAIN_TOFU_SALAD" not in strict_ids

    # Veg + gluten exclusion keeps dairy/soy veg items, blocks wheat bread & paneer wrap
    veg_gf = filter_candidates(
        all_items,
        _base_intake(
            dietary_preference="veg",
            allergies=["gluten"],
            appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"],
            max_cook_time_min=30,
        ),
    )
    veg_gf_ids = {it.item_id for it in veg_gf}
    assert "IM_BREAD_400" not in veg_gf_ids
    assert "FD_PANEER_WRAP" not in veg_gf_ids
    assert "FD_PANEER_BOWL" in veg_gf_ids
    assert "FD_RAJMA_THALI" in veg_gf_ids


def test_hostel_appliance_upgrade_unlocks_items(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("instamart_only"))

    kettle_no_fridge = filter_candidates(
        all_items,
        _base_intake(
            channel_mode="instamart_only",
            dietary_preference="non_veg",
            appliances=["kettle"],
            max_cook_time_min=10,
        ),
    )
    induction_pan_fridge = filter_candidates(
        all_items,
        _base_intake(
            channel_mode="instamart_only",
            dietary_preference="non_veg",
            appliances=["induction", "pan", "pot", "fridge"],
            max_cook_time_min=20,
        ),
    )
    kettle_ids = {it.item_id for it in kettle_no_fridge}
    full_ids = {it.item_id for it in induction_pan_fridge}

    assert "IM_PANEER_200" not in kettle_ids
    assert "IM_CHICKEN_500" not in kettle_ids
    assert "IM_BESAN_500" not in kettle_ids
    assert {"IM_PANEER_200", "IM_CHICKEN_500", "IM_BESAN_500", "IM_EGGS_12"}.issubset(full_ids)
    assert len(full_ids) > len(kettle_ids)


def test_cart_sync_trims_lowest_protein_per_rupee_when_fees_exceed_cap(
    seeded_db: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(seeded_db))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    from app.main import app

    client = TestClient(app)
    # Subtotal = 2*55 (Soya, ~0.95 g/INR) + 1*145 (Oats, ~0.46 g/INR) + 1*165 (PB, ~0.53 g/INR) = 420 INR
    # Weekly budget = 400 -> +10% cap = 440 INR.
    # Add fees_and_taxes_inr = 60 -> initial verified total = 480 INR > 440 INR.
    # Lowest protein/rupee item is Oats (66g / 145 = 0.455 g/INR), so Oats should be trimmed first.
    sync_payload = {
        "plan_id": "plan_trim_test",
        "items": [
            {
                "item_id": "IM_SOYA_200",
                "name": "Nutrela High-Protein Soya Chunks",
                "channel": "instamart",
                "quantity": 2,
                "unit_price_inr": 55.0,
                "protein_g": 104.0,
            },
            {
                "item_id": "IM_OATS_500",
                "name": "Gluten-Free Rolled Oats",
                "channel": "instamart",
                "quantity": 1,
                "unit_price_inr": 145.0,
                "protein_g": 66.0,
            },
            {
                "item_id": "IM_PB_350",
                "name": "Natural Unsweetened Peanut Butter",
                "channel": "instamart",
                "quantity": 1,
                "unit_price_inr": 165.0,
                "protein_g": 87.5,
            },
        ],
        "verify_checkout": True,
        "weekly_budget_inr": 400.0,
        "fees_and_taxes_inr": 60.0,
    }
    resp = client.post("/cart/sync", json=sync_payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["resynced"] is True
    assert data["within_budget_tolerance"] is True
    assert data["checkout_ready"] is True
    assert data["trimmed_items"] == ["Gluten-Free Rolled Oats"]
    assert data["grand_verified_total_inr"] == pytest.approx(335.0, abs=0.05)
    assert data["grand_verified_total_inr"] <= 440.0


def test_dynamic_profile_targets_and_protein_no_overshoot(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    candidates = asyncio.run(gateway.fetch_candidates("hybrid"))

    # Distinct Step 1 profiles must produce distinct dynamic protein & calorie targets
    light_female = _base_intake(
        height_cm=162, weight_kg=55, age=19, sex="female",
        activity_level="light", goal="maintenance",
        dietary_preference="veg", appliances=["kettle", "induction", "pan", "fridge"],
        max_cook_time_min=20, weekly_budget_inr=1600, channel_mode="instamart_only",
    )
    active_male = _base_intake(
        height_cm=176, weight_kg=74, age=21, sex="male",
        activity_level="moderate", goal="muscle_gain",
        dietary_preference="non_veg", appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_time_min=25, weekly_budget_inr=2200, channel_mode="instamart_only",
    )
    high_bmi = _base_intake(
        height_cm=170, weight_kg=100, age=22, sex="male",
        activity_level="sedentary", goal="fat_loss",
        dietary_preference="veg", weekly_budget_inr=1800,
    )

    t_light = compute_macro_targets(light_female)
    t_male = compute_macro_targets(active_male)
    t_high_bmi = compute_macro_targets(high_bmi)
    assert t_light.daily_protein_g < t_male.daily_protein_g
    # High-BMI target scales sensibly rather than inflating linearly with total body weight
    assert t_high_bmi.daily_protein_g < 100 * 1.8

    plan = optimize_cart(active_male, candidates, t_male, mcp_mode="mock")
    assert plan.within_budget_tolerance is True
    assert 90.0 <= plan.protein_attainment_pct <= 108.0


def test_chicken_fish_eggs_prioritized_when_allowed(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    candidates = asyncio.run(gateway.fetch_candidates("instamart_only"))

    non_veg_intake = _base_intake(
        weight_kg=74,
        dietary_preference="non_veg",
        allergies=[],
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_time_min=25,
        weekly_budget_inr=2200,
        channel_mode="instamart_only",
    )
    targets = compute_macro_targets(non_veg_intake)
    plan = optimize_cart(non_veg_intake, candidates, targets, mcp_mode="mock")
    ids = {p.item.item_id for p in plan.items}
    assert bool(ids & {"IM_CHICKEN_500", "IM_CHICKEN_THIGH_500"})
    assert "IM_FISH_500" in ids
    assert bool(ids & {"IM_EGGS_6", "IM_EGGS_12"})

    # Fish allergy must exclude fish while retaining chicken & eggs
    no_fish = non_veg_intake.model_copy(update={"allergies": ["fish"]})
    no_fish_plan = optimize_cart(no_fish, candidates, targets, mcp_mode="mock")
    no_fish_ids = {p.item.item_id for p in no_fish_plan.items}
    assert "IM_FISH_500" not in no_fish_ids
    assert bool(no_fish_ids & {"IM_CHICKEN_500", "IM_CHICKEN_THIGH_500"})


def test_cooking_essentials_and_cook_time_filtering(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    candidates = asyncio.run(gateway.fetch_candidates("instamart_only"))

    # With stove + pan + fridge and 25 min cook time, essentials (salt + oil/butter) are included within +/-10%
    cook_intake = _base_intake(
        weight_kg=70,
        dietary_preference="non_veg",
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_time_min=25,
        weekly_budget_inr=2000,
        channel_mode="instamart_only",
    )
    targets = compute_macro_targets(cook_intake)
    plan = optimize_cart(cook_intake, candidates, targets, mcp_mode="mock")
    weekly_ids = {p.item.item_id for p in plan.items}
    ess_ids = {p.item.item_id for p in plan.monthly_essentials}
    assert plan.within_budget_tolerance is True
    assert "IM_SALT_1KG" not in weekly_ids
    assert "IM_SALT_1KG" in ess_ids
    assert bool(ess_ids & {"IM_OIL_500", "IM_BUTTER_100"})
    assert 0 < plan.monthly_essentials_cost_inr <= cook_intake.monthly_essentials_budget_inr

    # Tight cook time (8 min) does NOT reject raw Instamart groceries, while recipe ranking enforces <= 8 min
    from app.models import RecipeAllocationRequest
    from app.recipes import allocate_recipes

    fast_intake = cook_intake.model_copy(update={"max_cook_time_min": 8})
    fast_plan = optimize_cart(fast_intake, candidates, targets, mcp_mode="mock")
    assert fast_plan.within_budget_tolerance is True
    assert len(fast_plan.items) >= 3

    rec_resp = allocate_recipes(
        RecipeAllocationRequest(
            cart_items=fast_plan.items,
            appliances=fast_intake.appliances,
            max_cook_time_min=8,
            dietary_preference=fast_intake.dietary_preference,
            allergies=fast_intake.allergies,
        ),
        db_path=seeded_db,
    )
    assert all(r.prep_time_min <= 8 for r in rec_resp.recipes)


def test_reroll_item_stays_strictly_in_chicken_egg_fish_line(
    seeded_db: Path, monkeypatch
) -> None:
    from app.models import CandidateItem, NutritionBreakdown
    from app.optimizer import item_reroll_group, reroll_cart_item

    monkeypatch.setenv("DATABASE_PATH", str(seeded_db))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    candidates = asyncio.run(gateway.fetch_candidates("instamart_only"))

    # Add a synthetic "Chicken Gizzard" item that the user dislikes
    gizzard = CandidateItem(
        item_id="IM_GIZZARD_500",
        name="Fresh Chicken Gizzard",
        channel="instamart",
        category="meat",
        brand_or_restaurant="Licious",
        pack_or_portion="500 g",
        price_inr=160.0,
        diet_classification="non_veg",
        allergens=[],
        prep_time_min=18,
        appliance_options=[["induction", "pan"], ["gas_stove", "pan"]],
        requires_fridge=True,
        servings_per_unit=3,
        max_weekly_units=2,
        nutrition=NutritionBreakdown(
            calories_kcal=470.0,
            protein_g=88.0,
            carbs_g=0.0,
            fat_g=10.5,
            source="structured_fallback",
            confidence=0.8,
        ),
    )
    pool = [gizzard, *candidates]

    intake = _base_intake(
        weight_kg=74,
        dietary_preference="non_veg",
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_time_min=25,
        weekly_budget_inr=2200,
        channel_mode="instamart_only",
    )
    targets = compute_macro_targets(intake)
    plan = optimize_cart(intake, pool, targets, mcp_mode="mock")

    # Ensure gizzard is in plan (or swap it in for test clarity)
    if not any(p.item.item_id == "IM_GIZZARD_500" for p in plan.items):
        # Reroll chicken breast -> may pick thigh/gizzard, or force gizzard as initial anchor
        plan = optimize_cart(
            intake.model_copy(update={"excluded_item_ids": ["IM_CHICKEN_500", "IM_CHICKEN_THIGH_500"]}),
            pool,
            targets,
            mcp_mode="mock",
        )
    assert any(p.item.item_id == "IM_GIZZARD_500" for p in plan.items)

    # Reroll ONLY Chicken Gizzard -> must get another item strictly in the chicken/egg/fish line
    rerolled = reroll_cart_item(
        plan=plan,
        target_item_id="IM_GIZZARD_500",
        candidates=pool,
        excluded_item_ids=["IM_GIZZARD_500"],
    )
    new_ids = {p.item.item_id for p in rerolled.items}
    assert "IM_GIZZARD_500" not in new_ids
    assert rerolled.within_budget_tolerance is True
    assert "chicken / egg / fish" in (rerolled.reroll_message or "").lower()

    # Check every added/updated animal_protein item is strictly in chicken/egg/fish line (not oats/bread/soya)
    old_map = {p.item.item_id: p.quantity for p in plan.items}
    added_items = [
        p.item
        for p in rerolled.items
        if p.item.item_id not in old_map or p.quantity > old_map[p.item.item_id]
    ]
    assert added_items
    assert all(item_reroll_group(it) == "animal_protein_instamart" for it in added_items)

    # Also verify POST /plan/reroll HTTP endpoint never substitutes oats/carbs if all chicken/egg/fish exhausted
    from app.main import app

    client = TestClient(app)
    no_alt_resp = client.post(
        "/plan/reroll",
        json={
            "plan": rerolled.model_dump(mode="json"),
            "target_item_id": added_items[0].item_id,
            "excluded_item_ids": [
                "IM_GIZZARD_500",
                "IM_CHICKEN_500",
                "IM_CHICKEN_THIGH_500",
                "IM_FISH_500",
                "IM_EGGS_6",
                "IM_EGGS_12",
            ],
        },
    )
    assert no_alt_resp.status_code == 200
    no_alt_data = no_alt_resp.json()
    assert "no other eligible replacement" in (no_alt_data.get("reroll_message") or "").lower()
    # Must NOT have added oats/bread/soya as a replacement
    assert [p["item"]["item_id"] for p in no_alt_data["items"]] == [
        p.item.item_id for p in rerolled.items
    ]


def test_reroll_preserves_overall_protein(seeded_db: Path) -> None:
    """Rerolling a chicken/fish/egg item stays in the same line AND does not tank weekly protein."""
    from app.optimizer import item_reroll_group, reroll_cart_item

    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    intake = _base_intake(
        dietary_preference="non_veg",
        appliances=["induction", "pan", "pot", "fridge", "kettle"],
        max_cook_time_min=20,
        weekly_budget_inr=2200,
        channel_mode="instamart_only",
    )
    targets = compute_macro_targets(intake)
    pool = asyncio.run(gateway.fetch_candidates("instamart_only"))
    plan = optimize_cart(intake=intake, candidates=pool, targets=targets, mcp_mode="mock")

    chicken_rows = [
        p for p in plan.items
        if p.item.channel == "instamart" and "chicken" in p.item.name.lower()
    ]
    assert chicken_rows, "Expected a chicken anchor item in non-veg instamart plan"
    target_row = max(chicken_rows, key=lambda r: r.total_protein_g)

    rerolled = reroll_cart_item(
        plan=plan,
        target_item_id=target_row.item.item_id,
        candidates=pool,
        excluded_item_ids=[target_row.item.item_id],
    )
    assert target_row.item.item_id not in {p.item.item_id for p in rerolled.items}
    assert rerolled.within_budget_tolerance is True
    desired_floor = min(plan.total_protein_g, targets.weekly_protein_g * 0.95)
    assert rerolled.total_protein_g >= desired_floor - 1.0, (
        f"Reroll dropped protein too far: {rerolled.total_protein_g}g < floor {desired_floor:.1f}g"
    )
    old_map = {p.item.item_id: p.quantity for p in plan.items}
    added = [
        p.item for p in rerolled.items
        if p.item.item_id not in old_map or p.quantity > old_map[p.item.item_id]
    ]
    assert any(item_reroll_group(it) == "animal_protein_instamart" for it in added)


def test_live_cooking_essentials_inferred_and_included(seeded_db: Path) -> None:
    """Live Swiggy items like Tata Salt & Amul Butter infer as cooking essentials and enter cookable carts."""
    from app.mcp_client import BaseSwiggyMCPClient

    salt_meta = BaseSwiggyMCPClient._infer_live_metadata(
        name="Tata Salt Iodized 1 kg",
        description="Vacuum evaporated iodized cooking salt",
        category="Salt, Sugar & Jaggery",
        channel="instamart",
        price_inr=28.0,
        weight_g=1000.0,
        diet_cls="veg",
    )
    butter_meta = BaseSwiggyMCPClient._infer_live_metadata(
        name="Amul Pasteurized Butter 100 g",
        description="Salted pasteurized dairy butter",
        category="Dairy, Bread & Eggs",
        channel="instamart",
        price_inr=60.0,
        weight_g=100.0,
        diet_cls="veg",
    )
    pb_meta = BaseSwiggyMCPClient._infer_live_metadata(
        name="Pintola Unsweetened Peanut Butter 350 g",
        description="Roasted peanut spread 30g protein per 100g",
        category="Spreads",
        channel="instamart",
        price_inr=160.0,
        weight_g=350.0,
        diet_cls="veg",
    )
    assert salt_meta.get("is_essential") is True
    assert butter_meta.get("is_essential") is True
    assert butter_meta.get("requires_fridge") is True
    assert pb_meta.get("is_essential") is not True
    assert "dairy" not in pb_meta.get("allergens", [])

    # Also verify Instamart optimizer puts salt + cooking fat in 1-month essentials (not draining weekly protein)
    # and does NOT misclassify soya sauce as high-protein soya chunks
    from app.nutrition import NutritionExtractor

    extractor = NutritionExtractor(db_path=seeded_db)
    sauce_macros = extractor.extract(
        name="Winn Dark Soya Sauce",
        pack_or_portion="500 ml",
        description="Dark soya sauce for stir fry",
    )
    assert sauce_macros.protein_g < 15.0

    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    intake = _base_intake(
        dietary_preference="non_veg",
        appliances=["induction", "pan", "pot", "fridge", "kettle"],
        max_cook_time_min=20,
        weekly_budget_inr=2000,
        monthly_essentials_budget_inr=300,
        channel_mode="instamart_only",
    )
    targets = compute_macro_targets(intake)
    pool = asyncio.run(gateway.fetch_candidates("instamart_only"))
    plan = optimize_cart(intake=intake, candidates=pool, targets=targets, mcp_mode="mock")
    ess_names = [p.item.name.lower() for p in plan.monthly_essentials]
    assert any("salt" in n for n in ess_names)
    assert any("butter" in n or "oil" in n for n in ess_names)
    assert plan.monthly_essentials_cost_inr <= 300.0
    assert plan.total_protein_g >= targets.weekly_protein_g * 0.90


def test_recipe_first_utensil_and_cook_time_instamart_selection(seeded_db: Path) -> None:
    """Recipe compatibility filters by utensils + cook time and steers Instamart + recipe allocation."""
    from app.optimizer import get_compatible_recipe_ingredients

    quick_kettle = _base_intake(
        dietary_preference="eggetarian",
        appliances=["kettle", "fridge"],
        max_cook_time_min=10,
        weekly_budget_inr=1800,
        channel_mode="instamart_only",
    )
    quick_ings = [ing for rec in get_compatible_recipe_ingredients(quick_kettle) for ing in rec]
    # Pan-only chicken/fish recipes must NOT appear for kettle + 10m eggetarian
    assert "chicken" not in quick_ings
    assert "fish" not in quick_ings
    assert "eggs" in quick_ings or "oats" in quick_ings

    pan_nonveg = _base_intake(
        dietary_preference="non_veg",
        appliances=["induction", "pan", "pot", "fridge", "kettle"],
        max_cook_time_min=20,
        weekly_budget_inr=2200,
        channel_mode="instamart_only",
    )
    pan_ings = [ing for rec in get_compatible_recipe_ingredients(pan_nonveg) for ing in rec]
    assert "fish" in pan_ings
    assert "butter" in pan_ings

    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    pool = asyncio.run(gateway.fetch_candidates("instamart_only"))
    targets = compute_macro_targets(pan_nonveg)
    plan = optimize_cart(intake=pan_nonveg, candidates=pool, targets=targets, mcp_mode="mock")
    alloc = allocate_recipes(
        RecipeAllocationRequest(
            cart_items=plan.items,
            appliances=pan_nonveg.appliances,
            max_cook_time_min=pan_nonveg.max_cook_time_min,
            dietary_preference=pan_nonveg.dietary_preference,
            allergies=pan_nonveg.allergies,
        ),
        db_path=seeded_db,
    )
    assert len(alloc.recipes) >= 1
    assert all(r.prep_time_min <= pan_nonveg.max_cook_time_min for r in alloc.recipes)



