"""Unit tests for value-aware SKU selection and retail-pack budget capping."""

from __future__ import annotations

from app.config import Settings
from app.models import BOMItem, CatalogItem, StudentIntake
from app.nutrition import NutritionResolver
from app.recipe_planner import (
    _match_sku_for_bom,
    build_cart_preview,
    build_recipe_plan,
    resolve_recipe_plan_skus,
)


def _sku(
    item_id: str,
    name: str,
    price: float,
    *,
    pack_g: float = 500.0,
    category_group: str = "staples",
    bucket: str = "plant_legume",
    protein_g: float = 20.0,
    calories: float = 500.0,
) -> CatalogItem:
    return CatalogItem(
        item_id=item_id,
        name=name,
        source="instamart",
        price_inr=price,
        pack_size_text=f"{int(pack_g)}g",
        pack_grams=pack_g,
        in_stock=True,
        protein_bucket=bucket,  # type: ignore[arg-type]
        category_group=category_group,
        protein_g=protein_g,
        calories_kcal=calories,
        diet_tags=["veg", "egg", "non_veg", "vegan"],
    )


def test_value_aware_sku_match_picks_cheaper_strong_match():
    intake = StudentIntake(diet="veg", appliances=["pan", "pot", "fridge"], max_cook_minutes_per_day=25)
    resolver = NutritionResolver(Settings(use_mock_mcp=True))
    bom = BOMItem(
        bom_id="bom_moong_dal",
        canonical_name="Yellow Moong Dal",
        storage_kind="bulk_shelf_stable",
        category_group="legumes",
        protein_bucket="plant_legume",
        required_grams=400.0,
        pack_grams=500.0,
    )
    # Expensive organic pack has exact title; value pack has slightly lower text score but same alias group
    catalog = [
        _sku("im_dal_expensive", "Yellow Moong Dal 500g", price=280.0, pack_g=500.0, category_group="legumes"),
        _sku("im_dal_value", "Tata Sampann Moong Dal 500g", price=85.0, pack_g=500.0, category_group="legumes"),
    ]
    plan_item, status, _, _ = _match_sku_for_bom(bom, catalog, intake, resolver)
    assert plan_item is not None
    assert status == "in_stock"
    assert plan_item.item_id == "im_dal_value"
    assert plan_item.unit_price_inr == 85.0


def test_retail_budget_cap_trims_optional_extras_keeps_essentials_and_caps_monthly():
    intake = StudentIntake(
        weekly_budget_inr=1000.0,
        monthly_budget_inr=4000.0,
        diet="non_veg",
        pg_preset="none",
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_minutes_per_day=25,
        allow_food_topup=False,
    )
    cfg = Settings(use_mock_mcp=True)
    draft = build_recipe_plan(catalog=[], intake=intake, settings=cfg)

    # Simulate realistic expensive retail packs (e.g., ₹180-₹280 packs) that would blow ₹1k/wk & ₹4k/mo without capping
    catalog: list[CatalogItem] = []
    for idx, bom in enumerate(draft.bom_items):
        price = 28.0 if "salt" in bom.canonical_name.lower() else (95.0 if bom.is_essential else 220.0)
        catalog.append(
            _sku(
                f"im_{idx}",
                bom.canonical_name,
                price=price,
                pack_g=bom.pack_grams,
                category_group=bom.category_group,
                bucket=bom.protein_bucket,
                protein_g=20.0 if bom.role == "core_anchor" else 2.0,
                calories=400.0 if bom.role == "core_anchor" else 80.0,
            )
        )

    plan = resolve_recipe_plan_skus(draft, catalog=catalog, settings=cfg)

    # Essentials must NEVER be dropped
    essentials = [b for b in plan.bom_items if b.is_essential]
    assert essentials
    for eb in essentials:
        assert eb.recovery_status != "dropped"
        assert eb.matched_sku is not None

    # Optional extras were trimmed under tight budget pressure with honest events
    budget_trims = [ev for ev in plan.recovery_events if ev.tier == "budget_cap_trim"]
    if any(b.role == "optional_swappable" for b in draft.bom_items):
        assert len(budget_trims) >= 1

    # Honest over-budget warning emitted whenever even core anchors + essentials exceed ±10%
    if plan.weekly_bom_cost_inr > 1100.0:
        assert any("Weekly retail packs" in w for w in plan.warnings)
    if plan.monthly_bom_cost_inr > 4400.0:
        assert any("Monthly retail packs" in w for w in plan.warnings)

    # Cart preview reports honest budget comparison for both horizons
    mo_preview = build_cart_preview(plan, horizon="monthly", address_id="mock_addr_1")
    assert mo_preview.budget_inr == 4000.0
    assert mo_preview.within_budget_tolerance == (3599.99 <= mo_preview.total_cost_inr <= 4400.01)
    assert mo_preview.order_placed is False


def test_live_price_grounding_has_no_hardcoded_ingredient_bias():
    from app.recipe_planner import _build_live_price_map, _effective_recipe_cost
    from app.recipes import RECIPE_LIBRARY

    tofu_recipe = next(r for r in RECIPE_LIBRARY if r.recipe_id == "lu_tofu_rice_veg")
    paneer_recipe = next(r for r in RECIPE_LIBRARY if r.recipe_id == "lu_paneer_rice_bowl")

    # Simulate a city/offer where tofu (₹45/200g) is MUCH cheaper than paneer (₹160/200g)
    sale_catalog = [
        _sku("im_tofu_sale", "Firm Tofu 200g", price=45.0, pack_g=200.0, category_group="legumes"),
        _sku("im_paneer_pricey", "High Protein Paneer 200g", price=160.0, pack_g=200.0, category_group="dairy", bucket="dairy"),
        _sku("im_rice", "Basmati Rice 1kg", price=110.0, pack_g=1000.0, category_group="grains"),
        _sku("im_veg", "Mixed Vegetables 500g", price=40.0, pack_g=500.0, category_group="vegetables"),
        _sku("im_palak", "Fresh Palak 250g", price=25.0, pack_g=250.0, category_group="vegetables"),
    ]
    price_map = _build_live_price_map(sale_catalog)
    tofu_cost = _effective_recipe_cost(tofu_recipe, price_map)
    paneer_cost = _effective_recipe_cost(paneer_recipe, price_map)
    # Pure live prices decide: tofu is cheaper here, so its P/₹ beats paneer naturally!
    assert tofu_cost < paneer_cost
    assert (tofu_recipe.protein_g / tofu_cost) > (paneer_recipe.protein_g / paneer_cost)


def test_marginal_pack_cost_swap_cuts_isolated_expensive_pack():
    from app.models import MealSlotEntry, RecipeIngredient
    from app.recipe_planner import _optimize_for_marginal_pack_cost, _rebuild_carts_from_boms

    intake = StudentIntake(
        weekly_budget_inr=600.0,
        diet="veg",
        pg_preset="none",
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_minutes_per_day=25,
        allow_food_topup=False,
    )
    cfg = Settings(use_mock_mcp=True)
    resolver = NutritionResolver(cfg)

    # 3 days reuse rice/dal; 1 lone lunch pulls in an expensive specialty pack (₹450!)
    shared_lunch = MealSlotEntry(
        day="Monday",
        day_index=0,
        slot="lunch",
        recipe_id="lu_soya_pulao_curd",
        title="Soya Pulao & Curd",
        calories_kcal=655.0,
        protein_g=32.0,
        fiber_g=6.0,
        est_cost_inr=44.0,
        ingredients=[
            RecipeIngredient(canonical_name="Soya Chunks", qty_grams=50.0, storage_kind="bulk_shelf_stable", category_group="legumes"),
            RecipeIngredient(canonical_name="Basmati Rice", qty_grams=80.0, storage_kind="bulk_shelf_stable", category_group="grains"),
            RecipeIngredient(canonical_name="Fresh Curd", qty_grams=100.0, storage_kind="perishable", category_group="dairy", bucket="dairy"),
        ],
    )
    lone_expensive_lunch = MealSlotEntry(
        day="Tuesday",
        day_index=1,
        slot="lunch",
        recipe_id="lu_paneer_rice_bowl",
        title="Paneer Rice Bowl",
        calories_kcal=680.0,
        protein_g=33.0,
        fiber_g=4.0,
        est_cost_inr=81.0,
        ingredients=[
            RecipeIngredient(canonical_name="High Protein Paneer", qty_grams=120.0, storage_kind="perishable", category_group="dairy", bucket="dairy"),
            RecipeIngredient(canonical_name="Basmati Rice", qty_grams=80.0, storage_kind="bulk_shelf_stable", category_group="grains"),
        ],
    )
    matrix = [shared_lunch, lone_expensive_lunch]
    catalog = [
        _sku("im_soya", "Soya Chunks 200g", price=55.0, pack_g=200.0, category_group="legumes"),
        _sku("im_rice", "Basmati Rice 1kg", price=110.0, pack_g=1000.0, category_group="grains"),
        _sku("im_curd", "Fresh Curd 400g", price=35.0, pack_g=400.0, category_group="dairy", bucket="dairy"),
        _sku("im_paneer_costly", "High Protein Paneer 200g", price=490.0, pack_g=200.0, category_group="dairy", bucket="dairy"),
        _sku("im_veg", "Mixed Vegetables 500g", price=45.0, pack_g=500.0, category_group="vegetables"),
        _sku("im_salt", "Tata Salt 1kg", price=28.0, pack_g=1000.0, category_group="pantry_seasoning"),
        _sku("im_oil", "Cooking Oil 500ml", price=90.0, pack_g=500.0, category_group="pantry_seasoning"),
    ]
    from app.recipe_planner import _aggregate_reverse_bom_raw

    raw_boms, _ = _aggregate_reverse_bom_raw(matrix, catalog, intake, resolver)
    wk_before, mo_before = _rebuild_carts_from_boms(raw_boms)
    cost_before = sum(i.total_price_inr for i in wk_before)

    new_matrix, _, new_wk, _, opt_events = _optimize_for_marginal_pack_cost(
        matrix, raw_boms, wk_before, mo_before, catalog, intake, resolver
    )
    cost_after = sum(i.total_price_inr for i in new_wk)
    assert cost_after < cost_before
    assert any(ev.tier == "marginal_pack_cost_swap" for ev in opt_events)
    assert new_matrix[0].recipe_id == "lu_soya_pulao_curd"  # shared slot untouched!


def test_tight_budget_dynamic_sku_cap_and_physical_floor_warning():
    cfg = Settings(use_mock_mcp=True)
    for diet in ("non_veg", "veg", "egg", "jain", "vegan"):
        plan = build_recipe_plan(
            catalog=[],
            intake=StudentIntake(
                weekly_budget_inr=1000.0,
                diet=diet,  # type: ignore[arg-type]
                pg_preset="none",
                appliances=["kettle", "induction", "pan", "pot", "fridge"],
                max_cook_minutes_per_day=25,
            ),
            settings=cfg,
        )
        assert plan.protein_pct >= 87.0, f"Expected >=87% protein for {diet}, got {plan.protein_pct}%"
        # Tight budget consolidates unique non-essential BOM items instead of exploding to 25-28 packs
        non_ess = [b for b in plan.bom_items if not b.is_essential]
        assert len(non_ess) <= 17, f"Too many unique SKUs for {diet}: {len(non_ess)}"

    # Heavy muscle-gain profile on ₹1,000/wk gets an honest physical-floor warning
    heavy = build_recipe_plan(
        catalog=[],
        intake=StudentIntake(
            weekly_budget_inr=1000.0,
            diet="non_veg",
            weight_kg=80.0,
            height_cm=180.0,
            age=21,
            goal="muscle_gain",
            pg_preset="none",
            appliances=["kettle", "induction", "pan", "pot", "fridge"],
            max_cook_minutes_per_day=25,
        ),
        settings=cfg,
    )
    assert any("Physical budget floor" in w for w in heavy.warnings)


def test_soft_repeat_cap_2_stays_varied_and_relaxes_on_stock_shortage():
    from collections import Counter

    from app.bom_recovery import find_computable_reroll_recipe
    from app.models import MealSlotEntry, RecipeIngredient

    cfg = Settings(use_mock_mcp=True)
    # Max 2 repeats/week enforced across ALL budgets when compatible options are available
    for budget in (1000.0, 1500.0, 2000.0):
        varied = build_recipe_plan(
            catalog=[],
            intake=StudentIntake(
                weekly_budget_inr=budget,
                diet="non_veg",
                pg_preset="none",
                appliances=["kettle", "induction", "pan", "pot", "fridge"],
                max_cook_minutes_per_day=25,
            ),
            settings=cfg,
        )
        counts = Counter(e.recipe_id for e in varied.meal_matrix if not e.is_pg_covered)
        assert max(counts.values()) <= 2, f"Budget ₹{budget} exceeded max 2 repeats: {counts}"

    # When other computable recipes are unavailable due to stock shortage, reroll relaxes past 2 -> 3
    intake = StudentIntake(
        diet="veg",
        allow_food_topup=False,
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_minutes_per_day=25,
    )
    missing_entry = MealSlotEntry(
        day="Wednesday",
        day_index=2,
        slot="lunch",
        recipe_id="lu_paneer_rice_bowl",
        title="Paneer Rice",
        calories_kcal=680.0,
        protein_g=33.0,
        fiber_g=4.0,
        ingredients=[RecipeIngredient(canonical_name="High Protein Paneer", qty_grams=100.0, category_group="dairy", protein_bucket="dairy")],
    )
    already_twice = [
        MealSlotEntry(
            day=d,
            day_index=i,
            slot="lunch",
            recipe_id="lu_kettle_soya_oats_khichdi",
            title="Soya Oats Khichdi",
            calories_kcal=525.0,
            protein_g=30.0,
            fiber_g=6.0,
            ingredients=[],
        )
        for i, d in enumerate(("Monday", "Tuesday"))
    ]
    alt = find_computable_reroll_recipe(
        missing_entry,
        available_names=["Soya Chunks", "Rolled Oats", "Fresh Tomatoes"],
        missing_names=["High Protein Paneer", "Basmati Rice", "Toor Dal", "Yellow Moong Dal", "Firm Tofu"],
        intake=intake,
        existing_matrix=[*already_twice, missing_entry],
    )
    assert alt is not None
    assert alt.recipe_id in {
        "lu_kettle_soya_oats_khichdi",
        "lu_kettle_moong_poha_bowl",
        "lu_kettle_soya_poha_tomato",
        "lu_kettle_poha_chana_curd",
    }


def test_non_veg_plans_include_diverse_protein_buckets_with_max_2_repeats():
    from collections import Counter

    cfg = Settings(use_mock_mcp=True)
    for pg in ("breakfast_and_dinner", "breakfast_only", "dinner_only", "none"):
        for budget in (1000.0, 1500.0):
            plan = build_recipe_plan(
                catalog=[],
                intake=StudentIntake(
                    weekly_budget_inr=budget,
                    diet="non_veg",
                    pg_preset=pg,  # type: ignore[arg-type]
                    appliances=["kettle", "induction", "pan", "pot", "fridge"],
                    max_cook_minutes_per_day=25,
                ),
                settings=cfg,
            )
            counts = Counter(e.recipe_id for e in plan.meal_matrix if not e.is_pg_covered)
            assert max(counts.values()) <= 2
            buckets = {
                i.protein_bucket
                for e in plan.meal_matrix
                if not e.is_pg_covered
                for i in e.ingredients
                if not i.is_essential
            }
            assert len(buckets) >= 4, f"Expected >=4 protein buckets for pg={pg}, budget={budget}, got {buckets}"
            assert "meat" in buckets
            assert "eggs" in buckets



