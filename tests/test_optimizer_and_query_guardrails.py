from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

import app.main as main_mod
from app.mcp_client import SwiggyMCPGateway
from app.models import CandidateItem, NutritionBreakdown, StudentIntake
from app.nutrition import compute_macro_targets
from app.optimizer import filter_candidates, optimize_cart
from data.seed_nutrition import seed_database


def test_dynamic_mcp_query_pruning_by_diet_allergies_and_appliances(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "query_prune.db"
    seed_database(db_file, force=True)
    gw = SwiggyMCPGateway(db_path=db_file, use_mock=True)

    # 1. Jain + kettle-only + no fridge + dairy allergy -> no chicken/eggs/butter/paneer/curd
    q_jain = gw.instamart._default_live_queries(
        dietary_preference="jain",
        allergies=["dairy"],
        appliances=["kettle"],
    )
    assert "chicken" not in q_jain
    assert "eggs" not in q_jain
    assert "butter" not in q_jain
    assert "paneer" not in q_jain
    assert "curd" not in q_jain
    assert any(q in q_jain for q in ("chana", "soya chunks", "oats"))
    assert "salt" in q_jain

    # 2. Veg + dairy allergy + stove/pan/fridge -> drops butter/paneer/curd, injects tofu + soya chunks + cooking oil
    q_veg_df = gw.instamart._default_live_queries(
        dietary_preference="veg",
        allergies=["dairy"],
        appliances=["induction", "pan", "fridge"],
    )
    assert "butter" not in q_veg_df
    assert "paneer" not in q_veg_df
    assert "curd" not in q_veg_df
    assert "tofu" in q_veg_df
    assert "soya chunks" in q_veg_df
    assert "cooking oil" in q_veg_df

    # 3. Eggetarian + dairy allergy + kettle -> keeps eggs, drops butter/paneer/chicken
    q_egg_df = gw.instamart._default_live_queries(
        dietary_preference="eggetarian",
        allergies=["dairy"],
        appliances=["kettle"],
    )
    assert "eggs" in q_egg_df
    assert "butter" not in q_egg_df
    assert "chicken" not in q_egg_df

    # 4. Veg + gluten allergy -> injects chana/dal dry staples AND still reserves salt + oil/butter
    q_veg_gf = gw.instamart._default_live_queries(
        dietary_preference="veg",
        allergies=["gluten"],
        appliances=["kettle", "induction", "pan", "fridge"],
    )
    assert "chana" in q_veg_gf
    assert "salt" in q_veg_gf
    assert "cooking oil" in q_veg_gf or "butter" in q_veg_gf

    # 5. Food queries respect allergies & diet
    f_veg_df = gw.food._default_live_queries(dietary_preference="veg", allergies=["dairy"])
    assert "paneer" not in f_veg_df
    assert any("tofu" in q or "dal" in q for q in f_veg_df)

    # 6. Live search_catalog still passes vegFilter=1 for veg/jain
    seen_food_calls: list[tuple[str, dict]] = []

    async def fake_food(tool: str, args: dict):
        seen_food_calls.append((tool, args))
        return {
            "ok": True,
            "data": {
                "items": [
                    {
                        "menu_item_id": "f_dal",
                        "name": "Jain Moong Dal Bowl",
                        "price": 160,
                        "isVeg": 1,
                        "inStock": 1,
                    }
                ]
            },
            "isError": False,
        }

    gw.food.use_mock = False
    gw.food.oauth.save_tokens("default", {"access_token": "tok_test"})
    gw.food._call_live_mcp = fake_food  # type: ignore[method-assign]
    gw.food._cached_default_address = (9e12, "addr_1")
    asyncio.run(
        gw.food.search_catalog(
            dietary_preference="jain",
            allergies=["dairy"],
            appliances=["kettle"],
        )
    )
    assert seen_food_calls
    assert all(call_args.get("vegFilter") == 1 for _, call_args in seen_food_calls)
    assert all("paneer" not in str(call_args.get("query", "")).lower() for _, call_args in seen_food_calls)


def test_raw_grocery_skus_survive_tight_cook_time_and_hidden_allergen_rules(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "raw_cook_time.db"
    seed_database(db_file, force=True)
    gw = SwiggyMCPGateway(db_path=db_file, use_mock=True)
    base_pool = asyncio.run(gw.fetch_candidates("hybrid"))

    # Add synthetic items with missing allergen tags + a >5 min Food meal
    hidden_gluten = CandidateItem(
        item_id="IM_HIDDEN_ROTI",
        name="Whole Wheat Chapati Pack",
        channel="instamart",
        category="bakery",
        pack_or_portion="400 g",
        price_inr=65.0,
        diet_classification="jain",
        allergens=[],  # intentionally missing tag!
        prep_time_min=2,
        appliance_options=[],
        requires_fridge=False,
    )
    hidden_dairy = CandidateItem(
        item_id="IM_HIDDEN_DAIRY",
        name="Fresh Malai Cheese Spread",
        channel="instamart",
        category="spreads",
        pack_or_portion="200 g",
        price_inr=95.0,
        diet_classification="veg",
        allergens=[],  # intentionally missing tag!
        prep_time_min=0,
        appliance_options=[],
        requires_fridge=False,
    )
    slow_food = CandidateItem(
        item_id="FD_REHEAT_20",
        name="Slow-Cooked Veg Biryani",
        channel="food",
        category="food_bowl",
        pack_or_portion="1 bowl",
        price_inr=210.0,
        diet_classification="veg",
        allergens=[],
        prep_time_min=20,
        appliance_options=[],
        requires_fridge=False,
    )
    pool = [*base_pool, hidden_gluten, hidden_dairy, slow_food]

    intake = StudentIntake(
        height_cm=170,
        weight_kg=64,
        age=20,
        dietary_preference="eggetarian",
        allergies=["gluten", "dairy"],
        appliances=["kettle"],
        max_cook_time_min=4,  # super tight cook time + kettle-only + no fridge
        weekly_budget_inr=1200,
        channel_mode="hybrid",
    )
    filtered = filter_candidates(pool, intake)
    ids = {it.item_id for it in filtered}

    # Raw grocery SKUs compatible with kettle + no fridge MUST survive despite prep_time_min > 4
    assert "IM_OATS_500" in ids      # prep_time 5 > 4
    assert "IM_SOYA_200" in ids      # prep_time 12 > 4
    assert "IM_MOONG_500" in ids     # prep_time 18 > 4
    assert "IM_EGGS_6" in ids        # prep_time 10 > 4

    # Hard fridge, appliance, cooked Food prep_time, and hidden allergen rules MUST reject
    assert "IM_PANEER_200" not in ids
    assert "IM_CHICKEN_500" not in ids
    assert "FD_REHEAT_20" not in ids
    assert "IM_HIDDEN_ROTI" not in ids
    assert "IM_HIDDEN_DAIRY" not in ids
    assert "IM_PB_350" in ids        # peanut butter must NOT trigger hidden dairy!


def test_hybrid_single_restaurant_compatibility_and_post_rebalance_band_flag() -> None:
    # 1. Restaurant A has only 1 expensive platter (₹750); Restaurant B has affordable ₹180 bowls
    # Under hybrid (₹1000 budget, ±10% [900, 1100]) + single_restaurant_food=True, optimizer must pick Restaurant B
    im_oats = CandidateItem(
        item_id="IM_OATS",
        name="Rolled Oats",
        channel="instamart",
        category="breakfast_grains",
        pack_or_portion="1 kg",
        price_inr=180.0,
        diet_classification="jain",
        allergens=[],
        prep_time_min=5,
        appliance_options=[["kettle"]],
        max_weekly_units=4,
        nutrition=NutritionBreakdown(
            calories_kcal=3700.0, protein_g=130.0, carbs_g=660.0, fat_g=65.0, source="ifct_indb_exact"
        ),
    )
    im_soya = CandidateItem(
        item_id="IM_SOYA",
        name="Soya Chunks",
        channel="instamart",
        category="pulses",
        pack_or_portion="200 g",
        price_inr=55.0,
        diet_classification="jain",
        allergens=["soy"],
        prep_time_min=10,
        appliance_options=[["kettle"]],
        max_weekly_units=4,
        nutrition=NutritionBreakdown(
            calories_kcal=690.0, protein_g=104.0, carbs_g=66.0, fat_g=1.0, source="ifct_indb_exact"
        ),
    )
    rest_expensive = CandidateItem(
        item_id="FD_EXP_PLATTER",
        name="Giant Feast Platter",
        channel="food",
        category="high_protein_meal",
        brand_or_restaurant="Expensive Bistro",
        restaurant_id="r_exp",
        pack_or_portion="1 platter",
        price_inr=750.0,
        diet_classification="veg",
        allergens=[],
        max_weekly_units=2,
        nutrition=NutritionBreakdown(
            calories_kcal=1400.0, protein_g=90.0, carbs_g=120.0, fat_g=50.0, source="structured_fallback"
        ),
    )
    rest_cheap_1 = CandidateItem(
        item_id="FD_BOWL_1",
        name="High Protein Paneer Rice Bowl",
        channel="food",
        category="high_protein_meal",
        brand_or_restaurant="Student Kitchen",
        restaurant_id="r_student",
        pack_or_portion="1 bowl",
        price_inr=180.0,
        diet_classification="veg",
        allergens=["dairy"],
        max_weekly_units=3,
        nutrition=NutritionBreakdown(
            calories_kcal=620.0, protein_g=35.0, carbs_g=65.0, fat_g=22.0, source="structured_fallback"
        ),
    )
    rest_cheap_2 = CandidateItem(
        item_id="FD_BOWL_2",
        name="Dal Khichdi Protein Bowl",
        channel="food",
        category="food_bowl",
        brand_or_restaurant="Student Kitchen",
        restaurant_id="r_student",
        pack_or_portion="1 bowl",
        price_inr=160.0,
        diet_classification="veg",
        allergens=[],
        max_weekly_units=3,
        nutrition=NutritionBreakdown(
            calories_kcal=580.0, protein_g=24.0, carbs_g=82.0, fat_g=16.0, source="structured_fallback"
        ),
    )

    intake = StudentIntake(
        height_cm=172,
        weight_kg=66,
        age=20,
        dietary_preference="veg",
        appliances=["kettle"],
        max_cook_time_min=15,
        weekly_budget_inr=1000,
        include_monthly_essentials=False,
        channel_mode="hybrid",
        single_restaurant_food=True,
    )
    targets = compute_macro_targets(intake)
    plan = optimize_cart(
        intake,
        [im_oats, im_soya, rest_expensive, rest_cheap_1, rest_cheap_2],
        targets,
        mcp_mode="mock",
    )
    assert plan.within_budget_tolerance is True
    assert plan.budget_status == "in_band"
    assert len(plan.instamart_items) > 0
    assert len(plan.food_items) > 0
    assert all(p.item.restaurant_id == "r_student" for p in plan.food_items)

    # 1b. Consolidate multiple pack-size variants of the same product family (1 kg / 500 g / 250 g)
    chana_1k = CandidateItem(
        item_id="CHANA_1K", name="Supreme Harvest Brown Chana", channel="instamart",
        category="pulses", pack_or_portion="1 kg", price_inr=119.0,
        diet_classification="jain", allergens=[], max_weekly_units=2,
        nutrition=NutritionBreakdown(calories_kcal=3600.0, protein_g=210.0, carbs_g=600.0, fat_g=50.0, source="ifct_indb_fuzzy"),
    )
    chana_500 = CandidateItem(
        item_id="CHANA_500", name="Supreme Harvest Brown Chana", channel="instamart",
        category="pulses", pack_or_portion="500 g", price_inr=62.0,
        diet_classification="jain", allergens=[], max_weekly_units=2,
        nutrition=NutritionBreakdown(calories_kcal=1800.0, protein_g=105.0, carbs_g=300.0, fat_g=25.0, source="ifct_indb_fuzzy"),
    )
    chana_250 = CandidateItem(
        item_id="CHANA_250", name="Supreme Harvest Brown Chana", channel="instamart",
        category="pulses", pack_or_portion="250 g", price_inr=43.0,
        diet_classification="jain", allergens=[], max_weekly_units=2,
        nutrition=NutritionBreakdown(calories_kcal=900.0, protein_g=52.5, carbs_g=150.0, fat_g=12.5, source="ifct_indb_fuzzy"),
    )
    dedupe_plan = optimize_cart(
        StudentIntake(
            height_cm=175, weight_kg=72, age=21, dietary_preference="veg",
            appliances=["kettle"], weekly_budget_inr=700, include_monthly_essentials=False,
            channel_mode="instamart_only",
        ),
        [chana_1k, chana_500, chana_250, im_oats, im_soya],
        compute_macro_targets(StudentIntake(height_cm=175, weight_kg=72, age=21, weekly_budget_inr=700)),
        mcp_mode="mock",
    )
    brown_chana_rows = [p for p in dedupe_plan.items if "brown chana" in p.item.name.lower()]
    assert len(brown_chana_rows) <= 1

    # 2. Verify below_band_after_rebalance flag when excess protein rebalance leaves spend below 0.90 * budget
    huge_protein_item = CandidateItem(
        item_id="IM_MEGA_WHEY",
        name="2kg Whey Isolate Tub",
        channel="instamart",
        category="supplements",
        pack_or_portion="2 kg",
        price_inr=1200.0,
        diet_classification="jain",
        allergens=["dairy"],
        max_weekly_units=1,
        nutrition=NutritionBreakdown(
            calories_kcal=7400.0, protein_g=1600.0, carbs_g=100.0, fat_g=30.0, source="structured_fallback"
        ),
    )
    rebalance_intake = StudentIntake(
        height_cm=170,
        weight_kg=60,
        age=21,
        dietary_preference="veg",
        appliances=["kettle"],
        weekly_budget_inr=2000,  # band [1800, 2200], target ~600g P -> mega whey jumps to 1600g > 108%
        include_monthly_essentials=False,
        channel_mode="instamart_only",
    )
    reb_targets = compute_macro_targets(rebalance_intake)
    reb_plan = optimize_cart(rebalance_intake, [huge_protein_item], reb_targets, mcp_mode="mock")
    assert reb_plan.budget_status == "below_band"
    assert reb_plan.within_budget_tolerance is False
    assert reb_plan.below_band_after_rebalance is True


def test_underweight_fat_loss_guardrail_and_tight_budget_macro_status(
    tmp_path: Path, monkeypatch
) -> None:
    db_file = tmp_path / "underweight_bmi.db"
    seed_database(db_file, force=True)
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    client = TestClient(main_mod.app)

    # BMI = 48 / (1.75^2) = 15.7 (< 18.5) with goal=fat_loss -> warning surfaced
    resp = client.post(
        "/plan",
        json={
            "height_cm": 175,
            "weight_kg": 48,
            "age": 20,
            "sex": "male",
            "activity_level": "moderate",
            "goal": "fat_loss",
            "dietary_preference": "veg",
            "allergies": [],
            "appliances": ["kettle"],
            "max_cook_time_min": 10,
            "weekly_budget_inr": 1000,
            "include_monthly_essentials": False,
            "channel_mode": "food_only",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["targets"]["bmi"] < 18.5
    assert data["targets"]["underweight_fat_loss_warning"]
    assert "maintenance" in data["targets"]["underweight_fat_loss_warning"].lower()
    assert any("underweight" in w.lower() for w in data["warnings"])
    assert data["budget_status"] in {"in_band", "below_band", "above_band"}
    assert "protein_met" in data["macro_status"]
    assert "calories_met" in data["macro_status"]
    if not data["macro_status"]["calories_met"]:
        assert data["macro_status"]["calorie_gap_reason"]


def test_weekly_plan_excludes_monthly_oils_ghee_spreads_and_salts_and_caps_families(
    tmp_path: Path,
) -> None:
    """Weekly Plan excludes cooking oils/ghee/butter/spreads/salts (including sendha/black salt)
    and consolidates repeated core grocery families (<=2 soya SKUs, <=2 curd SKUs, highest g/INR first)."""
    db_file = tmp_path / "weekly_staples_caps.db"
    seed_database(db_file, force=True)
    gw = SwiggyMCPGateway(db_path=db_file, use_mock=True)

    # 1. Weekly Plan live query list omits oil/butter/salt queries when include_monthly_essentials=False
    q_weekly = gw.instamart._default_live_queries(
        dietary_preference="veg",
        allergies=[],
        appliances=["kettle", "induction", "pan", "fridge"],
        include_monthly_essentials=False,
    )
    assert "salt" not in q_weekly
    assert "cooking oil" not in q_weekly
    assert "butter" not in q_weekly

    # 2. Optimizer excludes oil/ghee/butter/cheese spread/sendha namak/black salt from Weekly Plan
    def _mk_im(
        iid: str,
        name: str,
        cat: str,
        pack: str,
        price: float,
        protein: float,
        kcal: float,
        fat: float = 10.0,
        diet: str = "jain",
        fridge: bool = False,
        max_u: int = 3,
    ) -> CandidateItem:
        return CandidateItem(
            item_id=iid,
            name=name,
            channel="instamart",
            category=cat,
            pack_or_portion=pack,
            price_inr=price,
            diet_classification=diet,  # type: ignore[arg-type]
            allergens=[],
            requires_fridge=fridge,
            max_weekly_units=max_u,
            nutrition=NutritionBreakdown(
                calories_kcal=kcal,
                protein_g=protein,
                carbs_g=50.0,
                fat_g=fat,
                source="ifct_indb_fuzzy",
            ),
        )

    candidates = [
        # Monthly staples that MUST NOT enter Weekly Plan
        _mk_im("ESS_OIL", "Fortune Sunlite Refined Sunflower Oil", "oils", "500 ml", 82.0, 0.0, 4420.0, fat=500.0),
        _mk_im("ESS_GHEE", "Amul Pure Cow Ghee", "ghee", "500 ml", 310.0, 0.0, 4500.0, fat=500.0),
        _mk_im("ESS_SENDHA", "Catch Sendha Namak", "pulses", "1 kg", 45.0, 0.0, 0.0, fat=0.0),
        _mk_im("ESS_BLACK_SALT", "Keya Black Salt", "salt", "200 g", 35.0, 0.0, 0.0, fat=0.0),
        _mk_im("ESS_BUTTER", "Amul Pasteurised Butter", "dairy", "100 g", 58.0, 0.8, 717.0, fat=81.0, fridge=True),
        _mk_im("ESS_CHEESE_SPREAD", "Amul Cheese Spread", "spreads", "200 g", 99.0, 14.0, 520.0, fat=42.0, fridge=True),
        # 4 soya SKUs with different g/INR
        _mk_im("SOYA_BEST", "Nutrela Soya Chunks Value Pack", "pulses", "500 g", 95.0, 260.0, 1725.0, fat=2.5, max_u=1),   # 2.74 g/Rs
        _mk_im("SOYA_2", "Fortune Soya Chunks", "pulses", "200 g", 48.0, 104.0, 690.0, fat=1.0, max_u=1),                # 2.17 g/Rs
        _mk_im("SOYA_3", "Saffola Soya Mini Chunks", "pulses", "200 g", 75.0, 104.0, 690.0, fat=1.0, max_u=2),           # 1.39 g/Rs
        _mk_im("SOYA_4", "Urban Gourmet Soya Granules", "pulses", "200 g", 115.0, 104.0, 690.0, fat=1.0, max_u=2),       # 0.90 g/Rs
        # 3 curd/dahi SKUs with different g/INR
        _mk_im("CURD_BEST", "Amul High Protein Curd", "dairy", "400 g", 45.0, 32.0, 280.0, fat=2.0, fridge=True, max_u=2), # 0.71 g/Rs
        _mk_im("CURD_2", "Mother Dairy Classic Dahi", "dairy", "400 g", 38.0, 14.0, 240.0, fat=12.0, fridge=True, max_u=2), # 0.37 g/Rs
        _mk_im("CURD_3", "Epigamia Dessert Yogurt", "dairy", "90 g", 45.0, 3.6, 110.0, fat=3.5, fridge=True, max_u=2),     # 0.08 g/Rs
        # Other diverse staples
        _mk_im("OATS_1", "Quaker Rolled Oats", "breakfast_grains", "1 kg", 180.0, 132.0, 3790.0, fat=70.0, max_u=1),
        _mk_im("CHANA_1", "Roasted Brown Chana", "pulses", "500 g", 68.0, 105.0, 1800.0, fat=25.0, max_u=1),
        _mk_im("PANEER_1", "Amul Malai Paneer", "dairy", "200 g", 92.0, 36.6, 530.0, fat=42.0, fridge=True, max_u=2),
    ]
    intake = StudentIntake(
        height_cm=175,
        weight_kg=72,
        age=21,
        dietary_preference="veg",
        allergies=[],
        appliances=["kettle", "induction", "pan", "fridge"],
        max_cook_time_min=30,
        weekly_budget_inr=680,
        include_monthly_essentials=False,
        channel_mode="instamart_only",
    )
    targets = compute_macro_targets(intake)
    plan = optimize_cart(intake, candidates, targets, mcp_mode="mock")
    chosen_ids = {p.item.item_id for p in plan.items}

    assert chosen_ids.isdisjoint(
        {"ESS_OIL", "ESS_GHEE", "ESS_SENDHA", "ESS_BLACK_SALT", "ESS_BUTTER", "ESS_CHEESE_SPREAD"}
    )
    soya_rows = [p for p in plan.items if "soya" in p.item.name.lower()]
    curd_rows = [p for p in plan.items if any(w in p.item.name.lower() for w in ("curd", "dahi", "yogurt"))]
    assert len(soya_rows) <= 2
    assert len(curd_rows) <= 2
    assert any(p.item.item_id == "SOYA_BEST" for p in soya_rows)
    assert any(p.item.item_id == "CURD_BEST" for p in curd_rows)
    assert "SOYA_4" not in chosen_ids
    assert "CURD_3" not in chosen_ids


def test_pizza_gluten_exclusion_fried_gram_consolidation_and_jain_kettle_queries(
    tmp_path: Path,
) -> None:
    """Pizza/cheese burst triggers gluten exclusion, fried gram consolidates under pulses (<=2),
    and Jain + dairy/gluten/soy + kettle injects clean dry staples (roasted chana/peanut butter/poha)."""
    from app.mcp_client import BaseSwiggyMCPClient

    db_file = tmp_path / "e2e_regression.db"
    seed_database(db_file, force=True)
    gw = SwiggyMCPGateway(db_path=db_file, use_mock=True)

    # 1. Domino's Peppy Paneer Cheese Burst flagged with gluten even if Swiggy only reports dairy
    meta = BaseSwiggyMCPClient._infer_live_metadata(
        name="Peppy Paneer Cheese Burst",
        description="Hand tossed pizza loaded with paneer",
        category="pizza",
        channel="food",
        price_inr=371.0,
        weight_g=350.0,
        diet_cls="veg",
        brand_or_restaurant="Domino's Pizza",
    )
    assert "gluten" in meta["allergens"]

    pizza_item = CandidateItem(
        item_id="FD_PIZZA",
        name="Peppy Paneer Cheese Burst",
        channel="food",
        category="pizza",
        brand_or_restaurant="Domino's Pizza",
        pack_or_portion="1 regular",
        price_inr=371.0,
        diet_classification="veg",
        allergens=[],
        nutrition=NutritionBreakdown(calories_kcal=890.0, protein_g=33.0, carbs_g=108.0, fat_g=35.0, source="structured_fallback"),
    )
    filtered = filter_candidates(
        [pizza_item],
        StudentIntake(
            height_cm=170,
            weight_kg=65,
            age=21,
            dietary_preference="veg",
            allergies=["gluten"],
            weekly_budget_inr=1000,
        ),
    )
    assert filtered == []

    # 2. Strict Jain + dairy/gluten/soy + kettle injects chana/dal/peanut butter/poha & marks poha Jain
    q_strict_jain = gw.instamart._default_live_queries(
        dietary_preference="jain",
        allergies=["dairy", "gluten", "soy"],
        appliances=["kettle"],
        include_monthly_essentials=False,
    )
    assert "peanut butter" in q_strict_jain
    assert "poha" in q_strict_jain
    assert BaseSwiggyMCPClient._diet_from_row({"displayName": "Thick Rice Poha", "vegClassifier": "VEG"}) == "jain"

    # 3. Fried gram + roasted chana + brown chana + moong dal consolidate under pulses (<=2 SKUs)
    def _pulse(iid: str, name: str, price: float, protein: float) -> CandidateItem:
        return CandidateItem(
            item_id=iid, name=name, channel="instamart", category="pulses",
            pack_or_portion="500 g", price_inr=price, diet_classification="jain",
            allergens=[], max_weekly_units=2,
            nutrition=NutritionBreakdown(calories_kcal=1750.0, protein_g=protein, carbs_g=300.0, fat_g=25.0, source="ifct_indb_fuzzy"),
        )

    plan = optimize_cart(
        StudentIntake(height_cm=172, weight_kg=68, age=21, dietary_preference="veg", appliances=["kettle", "fridge"], weekly_budget_inr=700, include_monthly_essentials=False, channel_mode="instamart_only"),
        [
            _pulse("P1", "Supreme Harvest Brown Chana", 80.0, 110.0),
            _pulse("P2", "Bhagyalakshmi Fried Gram", 72.0, 105.0),
            _pulse("P3", "Udhaiyam Fried Grams", 85.0, 100.0),
            _pulse("P4", "Modern Kitchens Roasted Chana", 95.0, 98.0),
            CandidateItem(item_id="OATS", name="Quaker Rolled Oats", channel="instamart", category="breakfast_grains", pack_or_portion="1 kg", price_inr=180.0, diet_classification="jain", allergens=[], max_weekly_units=2, nutrition=NutritionBreakdown(calories_kcal=3790.0, protein_g=132.0, carbs_g=660.0, fat_g=70.0, source="ifct_indb_exact")),
            CandidateItem(item_id="CURD", name="Nandini Curd", channel="instamart", category="dairy", pack_or_portion="500 g", price_inr=33.0, diet_classification="jain", allergens=["dairy"], requires_fridge=True, max_weekly_units=3, nutrition=NutritionBreakdown(calories_kcal=300.0, protein_g=16.5, carbs_g=22.5, fat_g=15.5, source="ifct_indb_fuzzy")),
        ],
        compute_macro_targets(StudentIntake(height_cm=172, weight_kg=68, age=21, weekly_budget_inr=700)),
        mcp_mode="mock",
    )
    pulse_rows = [p for p in plan.items if any(w in p.item.name.lower() for w in ("chana", "gram"))]
    assert len(pulse_rows) <= 2


