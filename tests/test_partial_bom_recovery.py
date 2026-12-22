"""Unit tests for the resilient 5-tier partial-BOM fallback & targeted reroll pipeline."""

from __future__ import annotations

import asyncio

from app.bom_recovery import (
    classify_ingredient_role,
    find_alias_retry_sku,
    find_computable_reroll_recipe,
    find_same_role_substitute,
    is_anchor_protein_ingredient,
)
from app.cart_sync import sync_cart_per_item
from app.config import Settings
from app.mcp_client import SwiggyMCPClient
from app.models import (
    BOMItem,
    CartSyncRequest,
    CatalogItem,
    MealSlotEntry,
    RecipeIngredient,
    RecoveryEvent,
    StudentIntake,
)
from app.nutrition import NutritionResolver
from app.recipe_planner import (
    _apply_partial_bom_recovery,
    build_cart_preview,
    build_recipe_plan,
    resolve_recipe_plan_skus,
)
from app.taxonomy import matches_same_alias_group, matching_alias_groups, normalize_protein_bucket


def _sku(
    item_id: str,
    name: str,
    *,
    source: str = "instamart",
    price: float = 80.0,
    pack_g: float = 500.0,
    pack_text: str = "500g",
    in_stock: bool = True,
    bucket: str = "plant_legume",
    category_group: str = "staples",
    protein_g: float = 10.0,
    calories: float = 200.0,
    diet_tags: list[str] | None = None,
    allergens: list[str] | None = None,
    unit_count: int = 1,
    appliances: list[str] | None = None,
    cook_min: int = 10,
    restaurant_id: str | None = None,
    restaurant_name: str | None = None,
) -> CatalogItem:
    return CatalogItem(
        item_id=item_id,
        name=name,
        source=source,  # type: ignore[arg-type]
        price_inr=price,
        pack_size_text=pack_text,
        pack_grams=pack_g,
        in_stock=in_stock,
        protein_bucket=normalize_protein_bucket(bucket),
        category_group=category_group,
        protein_g=protein_g,
        calories_kcal=calories,
        diet_tags=diet_tags if diet_tags is not None else ["veg", "egg", "non_veg", "vegan"],
        allergens=allergens or [],
        unit_count=unit_count,
        required_appliances=appliances or [],
        active_cook_minutes=cook_min,
        restaurant_id=restaurant_id,
        restaurant_name=restaurant_name,
    )


def _mock_settings() -> Settings:
    return Settings(use_mock_mcp=True)


# --- 1. Role Classification & Canonical Buckets ---

def test_role_classification_and_canonical_buckets():
    assert classify_ingredient_role("Whole Eggs", category_group="eggs", protein_bucket="egg") == "core_anchor"
    assert classify_ingredient_role("Chicken Breast", category_group="poultry", protein_bucket="meat") == "core_anchor"
    assert classify_ingredient_role("Low Fat Paneer", category_group="dairy", protein_bucket="dairy") == "core_anchor"
    assert classify_ingredient_role("Yellow Moong Dal", category_group="legumes", protein_bucket="plant_legume") == "core_anchor"
    assert classify_ingredient_role("Whole Wheat Atta", category_group="grains", protein_bucket="plant_legume") == "core_anchor"
    assert classify_ingredient_role("Rolled Oats", category_group="grains", protein_bucket="plant_legume") == "core_anchor"

    assert classify_ingredient_role("Iodized Salt", is_essential=True, category_group="pantry_seasoning") == "functional_enabler"
    assert classify_ingredient_role("Cooking Oil", category_group="pantry_seasoning") == "functional_enabler"
    assert classify_ingredient_role("Salted Butter", category_group="pantry_seasoning") == "functional_enabler"
    assert classify_ingredient_role("Turmeric & Basic Masala", category_group="pantry_seasoning") == "functional_enabler"

    # Peanut butter is NOT a cooking oil/butter enabler
    assert classify_ingredient_role("Natural Peanut Butter", category_group="condiments", protein_bucket="plant_legume") != "functional_enabler"

    assert classify_ingredient_role("Fresh Coriander Garnish", category_group="vegetables") == "optional_swappable"
    assert classify_ingredient_role("Mixed Veggies", category_group="vegetables") == "optional_swappable"
    assert is_anchor_protein_ingredient("Low Fat Paneer", "dairy") is True
    assert is_anchor_protein_ingredient("Salted Butter", "dairy") is False

    # Canonical bucket consistency: no 'egg' vs 'eggs' split
    assert normalize_protein_bucket("egg") == "eggs"
    assert normalize_protein_bucket("eggs") == "eggs"


# --- 2. Tier 1 Alias Retry & Strict Word-Boundary Safety ---

def test_word_boundary_aliases_no_veggie_egg_collision():
    assert matches_same_alias_group("Spinach", "Fresh Palak Bunch 250g") is True
    assert matches_same_alias_group("Thick Curd", "Amul Masti Dahi 400g") is True
    assert matches_same_alias_group("Iodized Salt", "Tata Namak 1kg") is True
    assert matches_same_alias_group("Fresh Tomatoes", "Desi Tamatar 500g") is True
    assert matches_same_alias_group("Whole Eggs", "On-Day By Ovo Farm 12 Pieces") is True

    # Crucial safety: "veggies" must NEVER collide with "egg" or meat anchors!
    assert "egg" not in matching_alias_groups("Mixed Veggies Pack 500g")
    assert matches_same_alias_group("Mixed Veggies", "Fresh White Eggs 12 pcs") is False
    assert matches_same_alias_group("Mixed Veggies", "Fresh Chicken Breast") is False

    # "No Palm Oil" claim on chips must NEVER match cooking oil
    assert "oil" not in matching_alias_groups("Too Yumm Dahi Papdi Chaat Chips (No Palm Oil)")
    assert matches_same_alias_group("Cooking Oil", "Too Yumm Chips No Palm Oil") is False

    intake = StudentIntake(diet="non_veg", appliances=["pan", "fridge"], max_cook_minutes_per_day=25)
    bom = BOMItem(
        bom_id="bom_spinach",
        canonical_name="Fresh Spinach",
        storage_kind="perishable",
        category_group="vegetables",
        protein_bucket="plant_legume",
    )
    catalog = [
        _sku("im_palak", "Fresh Palak Leaves 250g", price=25.0, pack_g=250.0, category_group="vegetables"),
        _sku("im_eggs", "Farm Eggs 12 Pieces", price=96.0, pack_g=600.0, bucket="eggs", category_group="eggs", unit_count=12, diet_tags=["egg", "non_veg"]),
    ]
    hit = find_alias_retry_sku(bom, catalog, intake)
    assert hit is not None
    assert hit.item_id == "im_palak"


# --- 3. Tier 2 Same-Role Substitution (Hard Filters + Weekly Caps) ---

def test_same_role_substitution_respects_diet_allergies_and_caps():
    veg_intake = StudentIntake(
        diet="veg",
        allergies=["peanuts"],
        appliances=["induction", "pan", "fridge"],
        max_cook_minutes_per_day=20,
    )
    paneer_bom = BOMItem(
        bom_id="bom_paneer",
        canonical_name="Low Fat Paneer",
        storage_kind="perishable",
        category_group="dairy",
        protein_bucket="dairy",
        role="core_anchor",
    )
    catalog = [
        # Invalid: meat for veg
        _sku("im_chicken", "Chicken Breast 500g", bucket="meat", category_group="poultry", protein_g=100.0, diet_tags=["non_veg"]),
        # Invalid: exceeds soya cap (500g > 300g)
        _sku("im_soya_huge", "Soya Chunks Jumbo 500g", pack_g=500.0, bucket="plant_legume", category_group="legumes", protein_g=260.0),
        # Invalid: allergen
        _sku("im_peanut_tofu", "Peanut Spiced Tofu 200g", pack_g=200.0, bucket="plant_legume", category_group="legumes", protein_g=30.0, allergens=["peanut"]),
        # Valid: in-stock dairy protein anchor
        _sku("im_curd_hp", "High Protein Greek Curd 400g", pack_g=400.0, bucket="dairy", category_group="dairy", protein_g=32.0, price=95.0, diet_tags=["veg", "vegan"]),
    ]
    sub = find_same_role_substitute(paneer_bom, "core_anchor", catalog, veg_intake)
    assert sub is not None
    assert sub.item_id == "im_curd_hp"


# --- 4. Tier 3 Slot-Level Swiggy Food Fallback ---

def test_slot_level_food_fallback_routes_only_affected_slot():
    intake = StudentIntake(
        diet="non_veg",
        allow_food_topup=True,
        appliances=["induction", "pan", "fridge"],
        max_cook_minutes_per_day=25,
    )
    matrix = [
        MealSlotEntry(
            day="Monday",
            day_index=0,
            slot="lunch",
            recipe_id="ln_fish_rice",
            title="Fish Curry & Rice",
            calories_kcal=580.0,
            protein_g=34.0,
            fiber_g=5.0,
            est_cost_inr=120.0,
            ingredients=[
                RecipeIngredient(
                    canonical_name="Rohu Fish",
                    qty_grams=150.0,
                    storage_kind="perishable",
                    category_group="seafood",
                    protein_bucket="fish",
                ),
                RecipeIngredient(
                    canonical_name="Basmati Rice",
                    qty_grams=100.0,
                    storage_kind="bulk_shelf_stable",
                    category_group="grains",
                    protein_bucket="plant_legume",
                ),
            ],
        ),
        MealSlotEntry(
            day="Monday",
            day_index=0,
            slot="dinner",
            recipe_id="dn_dal_rice",
            title="Dal & Rice",
            calories_kcal=520.0,
            protein_g=20.0,
            fiber_g=7.0,
            est_cost_inr=70.0,
            ingredients=[
                RecipeIngredient(
                    canonical_name="Yellow Moong Dal",
                    qty_grams=100.0,
                    storage_kind="bulk_shelf_stable",
                    category_group="legumes",
                    protein_bucket="plant_legume",
                ),
                RecipeIngredient(
                    canonical_name="Basmati Rice",
                    qty_grams=100.0,
                    storage_kind="bulk_shelf_stable",
                    category_group="grains",
                    protein_bucket="plant_legume",
                ),
            ],
        ),
    ]
    # Rohu fish is missing AND no Instamart protein anchor substitute exists; rice/dal/essentials ARE in stock
    catalog = [
        _sku("im_rice", "Basmati Rice 1kg", pack_g=1000.0, category_group="grains", protein_g=70.0, calories=3500.0, price=120.0),
        _sku("im_dal", "Yellow Moong Dal 500g", pack_g=500.0, category_group="legumes", protein_g=110.0, calories=1700.0, price=85.0),
        _sku("im_salt", "Tata Salt 1kg", pack_g=1000.0, category_group="pantry_seasoning", protein_g=0.0, calories=0.0, price=28.0),
        _sku("im_oil", "Sunflower Oil 500ml", pack_g=500.0, category_group="pantry_seasoning", protein_g=0.0, calories=4400.0, price=92.0),
        _sku(
            "food_chicken_bowl",
            "Grilled Chicken Rice Bowl",
            source="food",
            price=189.0,
            pack_g=380.0,
            bucket="meat",
            category_group="food_meal",
            protein_g=34.0,
            calories=540.0,
            diet_tags=["non_veg"],
            restaurant_id="rest_99",
            restaurant_name="EatFit",
        ),
    ]
    resolver = NutritionResolver(_mock_settings())
    updated_matrix, bom_items, weekly_cart, _, events, summary, _ = _apply_partial_bom_recovery(
        matrix, catalog, intake, resolver
    )

    # ONLY Monday lunch was routed to Swiggy Food; Monday dinner stayed untouched!
    assert updated_matrix[0].recovery_status == "food_fallback"
    assert updated_matrix[0].title == "Grilled Chicken Rice Bowl"
    assert updated_matrix[1].recipe_id == "dn_dal_rice"
    assert updated_matrix[1].recovery_status is None
    assert any(ev.status == "food_fallback" and "Monday:lunch" in ev.affected_slots for ev in events)
    assert any(item.item_id == "food_chicken_bowl" for item in weekly_cart)
    assert summary["food_fallback"] >= 1


# --- 5. Tier 4 Targeted Recipe Reroll (Computable From Available SKUs) ---

def test_targeted_reroll_only_affects_missing_slot():
    intake = StudentIntake(
        diet="veg",
        allow_food_topup=False,
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_minutes_per_day=25,
    )
    entry = MealSlotEntry(
        day="Tuesday",
        day_index=1,
        slot="lunch",
        recipe_id="ln_paneer_rice",
        title="Paneer Rice",
        calories_kcal=560.0,
        protein_g=26.0,
        fiber_g=6.0,
        ingredients=[
            RecipeIngredient(canonical_name="Low Fat Paneer", qty_grams=100.0, category_group="dairy", protein_bucket="dairy"),
        ],
    )
    alt = find_computable_reroll_recipe(
        entry,
        available_names=["Yellow Moong Dal", "Basmati Rice", "Soya Chunks", "Mixed Vegetables"],
        missing_names=["Low Fat Paneer"],
        intake=intake,
        existing_matrix=[entry],
    )
    assert alt is not None
    assert alt.recipe_id != entry.recipe_id
    # Must NOT depend on still-missing paneer
    assert all("paneer" not in ing.canonical_name.lower() for ing in alt.ingredients)


# --- 6. Full 9-of-14 Partial Availability Scenario + Protected Essentials + Trim ---

def test_9_of_14_partial_availability_preserves_essentials_and_reports_honestly():
    intake = StudentIntake(
        weekly_budget_inr=1600.0,
        diet="non_veg",
        pg_preset="none",
        appliances=["kettle", "induction", "pan", "pot", "fridge"],
        max_cook_minutes_per_day=25,
        allow_food_topup=True,
    )
    cfg = _mock_settings()
    draft = build_recipe_plan(catalog=[], intake=intake, settings=cfg)

    # Simulate partial availability: keep ~9 of ~14 ingredients in stock, leave others missing/OOS
    all_boms = draft.bom_items
    assert len(all_boms) >= 6

    partial_catalog: list[CatalogItem] = []
    # Guarantee essentials (salt & oil) plus the first ~65% (~9/14) of BOM items are in stock
    target_in_stock = max(1, round(len(all_boms) * (9.0 / 14.0)))
    kept_non_essential = 0
    for idx, bom in enumerate(all_boms):
        should_keep = bom.is_essential or (kept_non_essential < target_in_stock)
        if should_keep:
            if not bom.is_essential:
                kept_non_essential += 1
            partial_catalog.append(
                _sku(
                    f"im_ok_{idx}",
                    f"Fresh {bom.canonical_name} Pack" if not bom.is_essential else bom.canonical_name,
                    price=max(25.0, bom.est_weekly_cost_inr / max(1, bom.weekly_packs)),
                    pack_g=bom.pack_grams,
                    pack_text=f"{int(bom.pack_grams)}g",
                    bucket=bom.protein_bucket,
                    category_group=bom.category_group,
                    protein_g=20.0 if bom.role == "core_anchor" else 2.0,
                    calories=450.0 if bom.role == "core_anchor" else 80.0,
                    in_stock=True,
                )
            )
        else:
            # Mark explicitly out of stock to trigger tiered recovery
            partial_catalog.append(
                _sku(
                    f"im_oos_{idx}",
                    bom.canonical_name,
                    price=max(25.0, bom.est_weekly_cost_inr / max(1, bom.weekly_packs)),
                    pack_g=bom.pack_grams,
                    bucket=bom.protein_bucket,
                    category_group=bom.category_group,
                    in_stock=False,
                )
            )

    # Provide a valid Food fallback item for Tier 3 anchor protein rescue
    partial_catalog.append(
        _sku(
            "food_rescue_bowl",
            "High Protein Chicken Meal Bowl",
            source="food",
            price=195.0,
            pack_g=380.0,
            bucket="meat",
            category_group="food_meal",
            protein_g=34.0,
            calories=520.0,
            diet_tags=["non_veg"],
            restaurant_id="rest_rescue",
            restaurant_name="EatFit",
            in_stock=True,
        )
    )

    recovered = resolve_recipe_plan_skus(draft, catalog=partial_catalog, settings=cfg)

    # Never fails, always returns in-stock cart items, protects cooking essentials
    assert len(recovered.cart_items) > 0
    assert all(item.in_stock for item in recovered.cart_items)
    assert recovered.weekly_budget_inr == 1600.0
    assert recovered.monthly_budget_inr == 6400.0

    # Essentials must remain present and NOT dropped
    essential_boms = [b for b in recovered.bom_items if b.is_essential]
    assert essential_boms
    for eb in essential_boms:
        assert eb.role == "functional_enabler"
        assert eb.recovery_status != "dropped"

    # Recovery summary must honestly account for statuses
    summary = recovered.recovery_summary
    for key in ("available", "substituted", "food_fallback", "rerolled", "dropped"):
        assert key in summary
    assert sum(summary.values()) >= len(recovered.bom_items)

    # Preview exposes inline recovery metadata & never places orders
    preview = build_cart_preview(recovered, horizon="weekly", address_id="mock_addr_1")
    assert preview.order_placed is False
    assert preview.recovery_summary == recovered.recovery_summary
    assert all(m.role in {"core_anchor", "functional_enabler", "optional_swappable"} for m in preview.mappings)
    assert all(m.recovery_status in {"available", "substituted", "food_fallback", "rerolled", "dropped"} for m in preview.mappings)


# --- 7. Honest Per-Item Cart Sync Reporting ---

def test_cart_sync_reports_per_item_recovery_statuses():
    cfg = _mock_settings()
    mcp_client = SwiggyMCPClient(cfg)
    intake = StudentIntake(diet="non_veg", allow_food_topup=True)
    # Explicit PlanItem construction for all 4 recovery statuses
    from app.models import PlanItem

    available_item = PlanItem(
        item_id="im_rice_1",
        name="Basmati Rice 1kg",
        source="instamart",
        quantity=1,
        unit_price_inr=120.0,
        total_price_inr=120.0,
        storage_kind="bulk_shelf_stable",
        protein_bucket="plant_legume",
        category_group="grains",
        in_stock=True,
    )
    sub_item = PlanItem(
        item_id="im_curd_sub",
        name="High Protein Greek Curd 400g",
        source="instamart",
        quantity=1,
        unit_price_inr=95.0,
        total_price_inr=95.0,
        storage_kind="perishable",
        protein_bucket="dairy",
        category_group="dairy",
        in_stock=True,
        reason="Substituted for 'Low Fat Paneer' (core_anchor)",
    )
    food_item = PlanItem(
        item_id="food_fb_1",
        name="Grilled Chicken Rice Bowl",
        source="food",
        quantity=1,
        unit_price_inr=189.0,
        total_price_inr=189.0,
        storage_kind="food_topup",
        protein_bucket="meat",
        category_group="food_meal",
        in_stock=True,
    )
    oos_item = PlanItem(
        item_id="im_garnish_oos",
        name="Fresh Coriander",
        source="instamart",
        quantity=1,
        unit_price_inr=15.0,
        total_price_inr=15.0,
        storage_kind="perishable",
        protein_bucket="plant_legume",
        category_group="vegetables",
        in_stock=False,
    )
    events = [
        RecoveryEvent(
            ingredient_name="Low Fat Paneer",
            role="core_anchor",
            status="substituted",
            tier="tier2_same_role_substitution",
            original_sku_or_recipe="Low Fat Paneer",
            replacement="High Protein Greek Curd 400g",
        ),
        RecoveryEvent(
            ingredient_name="Rohu Fish",
            role="core_anchor",
            status="food_fallback",
            tier="tier3_food_fallback",
            affected_slots=["Monday:lunch"],
            original_sku_or_recipe="Fish Curry & Rice",
            replacement="Grilled Chicken Rice Bowl",
        ),
        RecoveryEvent(
            ingredient_name="Fresh Parsley",
            role="optional_swappable",
            status="rerolled",
            tier="tier4_targeted_reroll",
            affected_slots=["Wednesday:dinner"],
            original_sku_or_recipe="Old Recipe",
            replacement="Dal Khichdi",
        ),
    ]
    req = CartSyncRequest(
        items=[available_item, sub_item, food_item, oos_item],
        addressId="mock_addr_pg_koramangala",
        recovery_events=events,
    )
    resp = asyncio.run(sync_cart_per_item(req, mcp_client))

    assert resp.order_placed is False
    assert resp.added_count == 3
    assert resp.skipped_stock_count == 1
    assert resp.failed_schema_count == 0

    by_id = {r.item_id: r for r in resp.results}
    assert by_id["im_rice_1"].recovery_status == "available"
    assert by_id["im_curd_sub"].recovery_status == "substituted"
    assert by_id["im_curd_sub"].original_ingredient == "Low Fat Paneer"
    assert by_id["food_fb_1"].recovery_status == "food_fallback"
    assert by_id["im_garnish_oos"].recovery_status == "dropped"
    assert resp.recovery_summary["available"] == 1
    assert resp.recovery_summary["substituted"] == 1
    assert resp.recovery_summary["food_fallback"] == 1
    assert resp.recovery_summary["rerolled"] == 1
    assert resp.recovery_summary["dropped"] == 1


def test_soya_chunks_never_matches_soy_milk_or_drink() -> None:
    from app.taxonomy import SOYA_ITEM_REGEX, matches_same_alias_group

    assert matches_same_alias_group("Soya Chunks", "Sofit Soya Drink Vanila") is False
    assert matches_same_alias_group("Soya Chunks", "So Good Soy Beverage Unsweetened") is False
    assert matches_same_alias_group("Soya Chunks", "Nutrela Soya Chunks 200g") is True
    assert matches_same_alias_group("Soy Milk", "Sofit Soya Drink Vanila") is True
    assert SOYA_ITEM_REGEX.search("Sofit Soya Drink Vanila") is None
    assert SOYA_ITEM_REGEX.search("Nutrela Soya Chunks 200g") is not None
