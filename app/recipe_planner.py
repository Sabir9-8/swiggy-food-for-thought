"""Recipe-First -> Reverse-BOM -> Cart planner.

Pipeline:
1. Compute BMI-calibrated daily targets (calories, protein, supporting fiber floor).
2. Subtract per-slot PG meal baselines (`₹0` extra spend when rent-included).
3. Fill the 7x3 (Mon–Sun x Breakfast/Lunch/Dinner) meal matrix scoring primarily on
   calorie closeness + protein target band (~95–105%) + budget fit (±10%), with fiber
   as a supporting floor and realistic carb volume + cooking essentials + human caps.
4. Aggregate non-PG recipe ingredients into a unified Reverse-BOM (bulk vs perishable).
5. Resolve live/mock Instamart & Food SKUs + 3-tier SQLite nutrition lookup.
6. Rebalance weekly budget within ±10% via recipe swaps (NEVER dropping cooking essentials).
7. Expose single-slot reroll and /plan/cart-preview recipe -> SKU mapping before cart sync.
"""

from __future__ import annotations

import math
import re
import uuid
from collections import defaultdict
from typing import Literal

try:
    from rapidfuzz import fuzz
except ImportError:  # pragma: no cover
    fuzz = None

from app.bom_recovery import (
    classify_ingredient_role,
    find_alias_retry_sku,
    find_computable_reroll_recipe,
    find_food_fallback_for_slot,
    find_same_role_substitute,
    is_anchor_protein_ingredient,
    summarize_recovery,
)
from app.carryover import CarryoverEntry, apply_carryover_to_bom
from app.config import Settings
from app.mcp_client import _has_cooking_capability
from app.models import (
    BOMItem,
    CartPreviewResponse,
    CatalogItem,
    MealSlot,
    MealSlotEntry,
    PGBaselineMacros,
    PlanItem,
    RecipeIngredient,
    RecipePlan,
    RecipeSKUMapping,
    RecoveryEvent,
    RecoveryStatus,
    SKUStockStatus,
    StudentIntake,
)
from app.nutrition import NutritionResolver
from app.pg_offsets import compute_pg_offsets
from app.recipes import RECIPE_LIBRARY, RecipeSpec
from app.taxonomy import (
    DAIRY_REGEX,
    EGG_REGEX,
    FISH_REGEX,
    JAIN_FORBIDDEN_REGEX,
    MEAT_REGEX,
    NON_FOOD_REGEX,
    get_human_caps,
    has_egg_reference,
    matches_same_alias_group,
    matching_alias_groups,
    normalize_protein_bucket,
    text_matches_allergen,
)

DAYS: tuple[str, ...] = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
SLOTS: tuple[MealSlot, ...] = ("breakfast", "lunch", "dinner")

PROTEIN_BAND_LOW = 0.95
PROTEIN_BAND_HIGH = 1.05
BUDGET_LOW = 0.90
BUDGET_HIGH = 1.10


def _recipe_text(recipe: RecipeSpec) -> str:
    ing_text = " ".join(i.canonical_name for i in recipe.ingredients)
    return f"{recipe.title} {recipe.description} {ing_text}"


def _recipe_compatible(
    recipe: RecipeSpec,
    intake: StudentIntake,
    excluded_ids: set[str] | None = None,
) -> bool:
    if excluded_ids and recipe.recipe_id in excluded_ids:
        return False
    is_food_recipe = all(i.storage_kind == "food_topup" for i in recipe.ingredients)
    if is_food_recipe and not intake.allow_food_topup:
        return False

    combined = _recipe_text(recipe)
    tags = {t.lower() for t in recipe.diet_tags}
    diet = intake.diet
    if diet == "veg":
        if EGG_REGEX.search(combined) or MEAT_REGEX.search(combined) or FISH_REGEX.search(combined):
            return False
        if "veg" not in tags:
            return False
    elif diet == "jain":
        if JAIN_FORBIDDEN_REGEX.search(combined):
            return False
        if "jain" not in tags:
            return False
    elif diet == "vegan":
        if (
            EGG_REGEX.search(combined)
            or MEAT_REGEX.search(combined)
            or FISH_REGEX.search(combined)
            or DAIRY_REGEX.search(combined)
        ):
            return False
        if "vegan" not in tags:
            return False
    elif diet == "egg":
        if MEAT_REGEX.search(combined) or FISH_REGEX.search(combined):
            return False
        if "egg" not in tags:
            return False

    # Allergies (explicit tags + word-boundary regexes)
    r_allergens = {a.lower() for a in recipe.allergens}
    for al in intake.allergies:
        key = al.strip().lower()
        if not key:
            continue
        if key in r_allergens:
            return False
        if key in {"lactose", "milk"} and "dairy" in r_allergens:
            return False
        if key == "eggs" and "egg" in r_allergens:
            return False
        if key == "egg" and "eggs" in r_allergens:
            return False
        if key == "soya" and "soy" in r_allergens:
            return False
        if key == "peanuts" and "peanut" in r_allergens:
            return False
        if key == "wheat" and "gluten" in r_allergens:
            return False
        if key == "seafood" and ("fish" in r_allergens or "shellfish" in r_allergens):
            return False
        if text_matches_allergen(combined, key):
            return False

    # Appliances
    avail = {a.lower() for a in intake.appliances}
    for req in recipe.required_appliances:
        if req.lower() not in avail:
            return False

    # Per-meal active cook time
    if recipe.active_cook_minutes > intake.max_cook_minutes_per_day:
        return False

    return True


def _max_unique_non_essential_skus(intake: StudentIntake, total_non_pg_slots: int) -> int:
    """Dynamic cap on unique non-essential retail SKUs bought per week based on budget."""
    budget = intake.effective_weekly_budget
    if budget <= 1050.0:
        base = 10
    elif budget <= 1400.0:
        base = 13
    elif budget <= 1850.0:
        base = 16
    else:
        base = 22
    slot_scale = max(0.55, min(1.0, total_non_pg_slots / 21.0))
    return max(6, round(base * slot_scale))


def _build_live_price_map(catalog: list[CatalogItem]) -> dict[str, tuple[float, float]]:
    """Map canonical alias group -> (cheapest_price_inr, pack_grams) from live in-stock SKUs."""
    price_map: dict[str, tuple[float, float]] = {}
    for sku in catalog:
        if not sku.in_stock or sku.source != "instamart" or sku.price_inr <= 0:
            continue
        pack_g = sku.pack_grams if sku.pack_grams > 0 else 500.0
        for group in matching_alias_groups(sku.name):
            prev = price_map.get(group)
            if prev is None or (sku.price_inr / pack_g) < (prev[0] / prev[1]):
                price_map[group] = (sku.price_inr, pack_g)
    return price_map


def _effective_recipe_cost(
    recipe: RecipeSpec,
    live_price_map: dict[str, tuple[float, float]] | None = None,
) -> float:
    """Compute portion cost grounded in live Swiggy SKU prices when available."""
    if not live_price_map:
        return recipe.est_cost_inr
    total = 0.0
    matched_any = False
    for ing in recipe.ingredients:
        if ing.is_essential:
            continue
        if ing.storage_kind == "food_topup":
            total += ing.unit_price_est_inr * max(1.0, ing.unit_count or 1.0)
            continue
        hit = None
        for grp in matching_alias_groups(ing.canonical_name):
            if grp in live_price_map:
                hit = live_price_map[grp]
                break
        if hit is not None:
            matched_any = True
            price_inr, pack_g = hit
            total += price_inr * (ing.qty_grams / max(pack_g, 1.0))
        else:
            total += ing.unit_price_est_inr * (ing.qty_grams / max(ing.pack_grams, 1.0))
    return total if matched_any and total > 1.0 else recipe.est_cost_inr


def _check_ingredient_caps(
    recipe: RecipeSpec,
    ing_totals_g: dict[str, float],
    ing_totals_units: dict[str, float],
    *,
    tight_budget: bool = False,
) -> bool:
    """Enforce realistic human weekly caps across aggregated recipe ingredients."""
    caps = get_human_caps(horizon_days=7, tight_budget=tight_budget)
    egg_cap = caps.eggs_units
    soya_cap = caps.soya_grams
    dal_cap = caps.dal_grams
    paneer_cap = caps.paneer_tofu_grams
    meat_fish_cap = caps.meat_fish_grams
    bread_cap = caps.bread_units
    for ing in recipe.ingredients:
        key = ing.canonical_name.lower()
        if ing.is_essential:
            continue
        if has_egg_reference(key) and ing.storage_kind != "food_topup":
            if ing_totals_units[key] + ing.unit_count > egg_cap:
                return False
        if "soya" in key:
            if ing_totals_g[key] + ing.qty_grams > soya_cap:
                return False
        if any(t in key for t in ("moong dal", "toor dal")) and ing.storage_kind != "food_topup":
            if ing_totals_g[key] + ing.qty_grams > dal_cap:
                return False
        if "bread" in key:
            if ing_totals_units[key] + ing.unit_count > bread_cap:
                return False
        if any(t in key for t in ("chicken", "fish", "rohu")) and ing.storage_kind != "food_topup":
            if ing_totals_g[key] + ing.qty_grams > meat_fish_cap:
                return False
        if "paneer" in key or "tofu" in key:
            if ing_totals_g[key] + ing.qty_grams > paneer_cap:
                return False
    return True


def _recipe_score(
    recipe: RecipeSpec,
    *,
    per_slot_cal_target: float,
    per_slot_prot_target: float,
    per_slot_cost_target: float,
    remaining_fiber_gap: float,
    remaining_slots: int,
    cum_protein: float,
    target_weekly_protein: float,
    cum_calories: float,
    target_weekly_calories: float,
    used_counts: dict[str, int],
    seen_buckets: set[str],
    bucket_counts: dict[str, int] | None = None,
    seen_ingredients: set[str] | None = None,
    max_unique_skus: int | None = None,
    live_price_map: dict[str, tuple[float, float]] | None = None,
    relaxed: bool = False,
) -> float:
    """Data-driven satiety & pack-utilization scoring (zero hardcoded ingredient favorites):
    - PRIMARY: calorie closeness + protein target-band (~95-105%) + budget fit (±10%)
    - EFFICIENCY: live protein-per-rupee & calorie-per-rupee ratios
    - CONSOLIDATION: dynamic unique-SKU cap + pack-utilization / shared-staple bonus
    - SUPPORTING FLOOR: fiber floor (not primary objective)
    """
    eff_cost = _effective_recipe_cost(recipe, live_price_map)

    # 1. Calorie closeness (primary satiety driver)
    cal_diff = abs(recipe.calories_kcal - per_slot_cal_target) / max(per_slot_cal_target, 100.0)
    cal_score = max(0.0, 1.0 - cal_diff * 1.15) * 40.0

    # Projected cumulative balance correction
    proj_cal = cum_calories + recipe.calories_kcal
    rem_after = max(0, remaining_slots - 1)
    if target_weekly_calories > 0 and rem_after == 0:
        final_cal_err = abs(proj_cal - target_weekly_calories) / target_weekly_calories
        cal_score += max(-15.0, (0.15 - final_cal_err) * 60.0)

    # 2. Protein target-band matching (~95-105%, steep penalty for uncapped overshoot!)
    prot_diff = abs(recipe.protein_g - per_slot_prot_target) / max(per_slot_prot_target, 10.0)
    prot_score = max(0.0, 1.0 - prot_diff * 1.1) * 35.0
    if target_weekly_protein > 0:
        cur_ratio = cum_protein / target_weekly_protein
        proj_ratio = (cum_protein + recipe.protein_g) / target_weekly_protein
        if proj_ratio > PROTEIN_BAND_HIGH:
            overshoot = proj_ratio - max(cur_ratio, PROTEIN_BAND_HIGH)
            prot_score -= overshoot * 95.0
        elif cur_ratio < PROTEIN_BAND_LOW and recipe.protein_g >= per_slot_prot_target * 0.85:
            prot_score += 8.0

    # 3. Asymmetric budget fit (NEVER punish cheap meals; evaluate cost relative to protein share!)
    if eff_cost <= per_slot_cost_target:
        # Under-budget meals save money for higher-protein anchors elsewhere in the week
        budget_score = 20.0
    else:
        prot_share = (recipe.protein_g / max(per_slot_prot_target, 10.0)) if per_slot_prot_target > 0 else 1.0
        # A 42g P meal doing ~2 slots of protein work shouldn't be punished like a low-P expensive dish
        protein_adjusted_cost = eff_cost / max(0.75, min(2.0, prot_share))
        cost_over = (protein_adjusted_cost - per_slot_cost_target) / max(per_slot_cost_target, 20.0)
        budget_score = max(0.0, 1.0 - max(0.0, cost_over) * 0.9) * 20.0
        if protein_adjusted_cost > per_slot_cost_target * 1.55:
            budget_score -= 10.0

    # 4. Fiber floor (SUPPORTING floor — capped boost so it never hijacks kcal/protein!)
    fiber_score = 0.0
    if remaining_fiber_gap > 0 and remaining_slots > 0:
        needed_per_slot = remaining_fiber_gap / remaining_slots
        fiber_score = min(1.0, recipe.fiber_g / max(needed_per_slot, 3.0)) * 9.0
    else:
        fiber_score = 2.0  # floor met; flat tiny credit

    # 5. Carb satiety & cooking-essentials bonus (prefer real meals over bare powders)
    satiety_bonus = 3.0 if recipe.carbs_g >= 45.0 else 0.0
    essentials_bonus = 2.0 if any(i.is_essential for i in recipe.ingredients) else 0.0

    # 6. Variety, protein-bucket diversity (zero hardcoded favorites!), live P/₹ efficiency
    uses = used_counts.get(recipe.recipe_id, 0)
    tight_budget = per_slot_cost_target < 75.0
    repeat_penalty = uses * ((5.0 if tight_budget else 12.0) if not relaxed else 4.0)
    buckets = {normalize_protein_bucket(i.protein_bucket) for i in recipe.ingredients if not i.is_essential}
    # Reward introducing unseen eligible protein buckets (meat/fish/eggs/dairy/plant_legume)
    # and gently dampen over-represented single buckets so plans include varied protein sources!
    unseen_buckets = buckets - seen_buckets
    if unseen_buckets:
        diversity_bonus = 20.0 * len(unseen_buckets) if not tight_budget else 16.0 * len(unseen_buckets)
    elif bucket_counts:
        low_rep = any(bucket_counts.get(b, 0) <= 1 for b in buckets)
        if low_rep:
            diversity_bonus = 8.0
        else:
            # Mildly dampen when a recipe uses ONLY already-heavy buckets (e.g. >4x while others unused)
            anchor_buckets = [b for b in buckets if b in {"meat", "fish", "eggs", "dairy", "plant_legume"}]
            max_cnt = max((bucket_counts.get(b, 0) for b in anchor_buckets), default=0)
            diversity_bonus = -min(6.0, max(0, max_cnt - 5) * 1.2)
    else:
        diversity_bonus = 0.0

    cur_prot_ratio = (cum_protein / target_weekly_protein) if target_weekly_protein > 0 else 1.0
    p_per_rs = recipe.protein_g / max(eff_cost, 10.0)
    kcal_per_rs = recipe.calories_kcal / max(eff_cost, 10.0)
    high_prot_mode = per_slot_prot_target >= 32.0
    efficiency_bonus = 0.0
    if tight_budget or high_prot_mode or cur_prot_ratio < PROTEIN_BAND_LOW:
        mult = 28.0 if tight_budget else (24.0 if high_prot_mode else 15.0)
        efficiency_bonus = min(24.0, p_per_rs * mult + min(4.0, kcal_per_rs * 0.25))

    # Penalize low-efficiency ready-to-eat food bowls when protein is behind target
    # (saves budget for home-cooked whole-food protein anchors with 2-3x better P/₹)
    is_food_bowl = bool(recipe.ingredients) and all(i.storage_kind == "food_topup" for i in recipe.ingredients)
    if is_food_bowl and cur_prot_ratio < PROTEIN_BAND_LOW and p_per_rs < 0.25:
        budget_score -= 38.0 if high_prot_mode else 22.0
    staple_reuse_bonus = 0.0
    if seen_ingredients is not None:
        non_ess = [i.canonical_name.strip().lower() for i in recipe.ingredients if not i.is_essential]
        shared = sum(1 for n in non_ess if n in seen_ingredients)
        new_unique = len(non_ess) - shared
        sku_cap_active = max_unique_skus is not None and len(seen_ingredients) >= max_unique_skus
        if tight_budget or sku_cap_active:
            staple_reuse_bonus = min(14.0, shared * 4.0) - new_unique * (7.5 if sku_cap_active else 3.5)

    return (
        cal_score
        + prot_score
        + budget_score
        + fiber_score
        + satiety_bonus
        + essentials_bonus
        + diversity_bonus
        + efficiency_bonus
        + staple_reuse_bonus
        - repeat_penalty
    )


def _make_pg_entry(day: str, day_idx: int, slot: MealSlot, pg: PGBaselineMacros) -> MealSlotEntry:
    n_covered = max(1, len(pg.covered_slots))
    # Weight dinner slightly higher than breakfast if both covered
    weights: dict[MealSlot, float] = {
        "breakfast": 0.38 if "dinner" in pg.covered_slots else 1.0 / n_covered,
        "lunch": 0.50 if len(pg.covered_slots) >= 2 else 1.0 / n_covered,
        "dinner": 0.62 if "breakfast" in pg.covered_slots else 1.0 / n_covered,
    }
    w_sum = sum(weights[s] for s in pg.covered_slots) or 1.0
    share = weights[slot] / w_sum

    extra_cost = 0.0 if pg.included_in_rent else round((pg.weekly_fee_deducted_inr / 7.0) * share, 2)
    return MealSlotEntry(
        day=day,
        day_index=day_idx,
        slot=slot,
        is_pg_covered=True,
        pg_extra_cost_inr=extra_cost,
        recipe_id=f"pg_{slot}",
        title=f"PG {slot.title()} (Included)" if pg.included_in_rent else f"PG {slot.title()}",
        description=pg.notes or "Covered by your hostel/PG meal plan.",
        calories_kcal=round(pg.daily_calories_kcal * share, 1),
        protein_g=round(pg.daily_protein_g * share, 1),
        fiber_g=round(pg.daily_fiber_g * share, 1),
        carbs_g=0.0,
        fat_g=0.0,
        est_cost_inr=extra_cost,
        active_cook_minutes=0,
        required_appliances=[],
        diet_tags=[],
        allergens=[],
        ingredients=[],
    )


def _recipe_to_entry(day: str, day_idx: int, slot: MealSlot, recipe: RecipeSpec) -> MealSlotEntry:
    return MealSlotEntry(
        day=day,
        day_index=day_idx,
        slot=slot,
        is_pg_covered=False,
        pg_extra_cost_inr=0.0,
        recipe_id=recipe.recipe_id,
        title=recipe.title,
        description=recipe.description,
        calories_kcal=recipe.calories_kcal,
        protein_g=recipe.protein_g,
        fiber_g=recipe.fiber_g,
        carbs_g=recipe.carbs_g,
        fat_g=recipe.fat_g,
        est_cost_inr=recipe.est_cost_inr,
        active_cook_minutes=recipe.active_cook_minutes,
        required_appliances=list(recipe.required_appliances),
        diet_tags=list(recipe.diet_tags),
        allergens=list(recipe.allergens),
        ingredients=list(recipe.ingredients),
    )


def _build_plan_item_for_bom(
    bom: BOMItem,
    sku: CatalogItem,
    resolver: NutritionResolver,
    *,
    reason_override: str | None = None,
) -> tuple[PlanItem, str]:
    """Construct a PlanItem from a matched/substituted CatalogItem using 3-tier macro lookup."""
    target_name = bom.canonical_name.lower()
    p_g, c_kcal, carbs_g, fat_g, src = (
        sku.protein_g,
        sku.calories_kcal,
        sku.carbs_g,
        sku.fat_g,
        sku.nutrition_source,
    )
    if p_g <= 0 and c_kcal <= 0 and "salt" not in target_name:
        est = resolver.resolve(sku.name, sku.pack_size_text)
        p_g, c_kcal, carbs_g, fat_g, src = est.protein_g, est.calories_kcal, est.carbs_g, est.fat_g, est.source

    pack_g = sku.pack_grams if sku.pack_grams > 0 else bom.pack_grams
    if bom.is_essential:
        qty = 1
    elif bom.storage_kind == "food_topup" or sku.source == "food":
        qty = max(1, int(round(bom.required_units or bom.slot_count or 1)))
    elif has_egg_reference(target_name) and sku.unit_count > 1:
        qty = max(1, min(3, math.ceil((bom.required_units or 6) / sku.unit_count)))
    else:
        qty = max(1, min(3, math.ceil(bom.required_grams / max(pack_g, 1.0))))

    reason = reason_override or (
        f"For: {', '.join(bom.recipe_refs[:2])}" + (f" +{len(bom.recipe_refs) - 2}" if len(bom.recipe_refs) > 2 else "")
    )
    plan_item = PlanItem(
        item_id=sku.item_id,
        name=sku.name,
        source=sku.source,
        quantity=qty,
        unit_price_inr=round(sku.price_inr, 2),
        total_price_inr=round(sku.price_inr * qty, 2),
        pack_size_text=sku.pack_size_text,
        pack_grams=pack_g,
        storage_kind="food_topup" if sku.source == "food" else bom.storage_kind,
        protein_bucket=normalize_protein_bucket(sku.protein_bucket),
        category_group=bom.category_group,
        active_cook_minutes=sku.active_cook_minutes,
        in_stock=sku.in_stock,
        step_multiple=max(1, sku.step_multiple),
        restaurant_name=sku.restaurant_name,
        protein_g_per_unit=round(p_g, 2),
        calories_kcal_per_unit=round(c_kcal, 2),
        carbs_g_per_unit=round(carbs_g, 2),
        fat_g_per_unit=round(fat_g, 2),
        total_protein_g=round(p_g * qty, 1),
        total_calories_kcal=round(c_kcal * qty, 1),
        nutrition_source=src,
        reason=reason,
        spin_id=sku.spin_id,
        sku_id=sku.sku_id,
        menu_item_id=sku.menu_item_id,
        restaurant_id=sku.restaurant_id,
        image_url=sku.image_url,
        mrp_inr=sku.mrp_inr,
        rating=sku.rating,
        delivery_time=sku.delivery_time,
    )
    return plan_item, src


def _match_sku_for_bom(
    bom: BOMItem,
    catalog: list[CatalogItem],
    intake: StudentIntake,
    resolver: NutritionResolver,
) -> tuple[PlanItem | None, SKUStockStatus, str | None, str]:
    """Match a BOM ingredient to the best real/mock Instamart or Food SKU with Tier 1 alias retry."""
    def _compatible_sku(sku: CatalogItem) -> bool:
        if sku.source == "instamart" and NON_FOOD_REGEX.search(sku.name):
            return False
        if bom.storage_kind == "food_topup" and sku.source != "food":
            return False
        if bom.storage_kind != "food_topup" and sku.source == "food":
            return False
        low = f"{sku.name} {sku.brand}".lower()
        t_low = bom.canonical_name.lower()
        # Hard anti-confusion guards: never swap soy/plant milk for dairy milk or peanut butter for butter!
        is_plant_milk_sku = bool(re.search(r"\b(?:soy|soya|almond|oat|sofit|coconut)\s*(?:milk|drink|beverage)\b", low))
        is_plant_milk_target = bool(re.search(r"\b(?:soy|soya|almond|oat|sofit|coconut)\s*(?:milk|drink|beverage)\b", t_low))
        if "milk" in t_low and not is_plant_milk_target and is_plant_milk_sku:
            return False
        if is_plant_milk_target and not is_plant_milk_sku:
            return False
        is_nut_butter_sku = bool(re.search(r"\b(?:peanut|almond|cashew|hazelnut|walnut|seed)\s+butter\b", low))
        is_nut_butter_target = bool(re.search(r"\b(?:peanut|almond|cashew|hazelnut|walnut|seed)\s+butter\b", t_low))
        if "butter" in t_low and not is_nut_butter_target and is_nut_butter_sku:
            return False
        if is_nut_butter_target and not is_nut_butter_sku:
            return False
        tags = {t.lower() for t in sku.diet_tags}
        if intake.diet == "veg":
            if EGG_REGEX.search(low) or MEAT_REGEX.search(low) or FISH_REGEX.search(low):
                return False
            if tags and "veg" not in tags:
                return False
        elif intake.diet == "jain":
            if JAIN_FORBIDDEN_REGEX.search(low):
                return False
            if tags and "jain" not in tags:
                return False
        elif intake.diet == "vegan":
            if EGG_REGEX.search(low) or MEAT_REGEX.search(low) or FISH_REGEX.search(low) or DAIRY_REGEX.search(low):
                return False
            if tags and "vegan" not in tags:
                return False
        elif intake.diet == "egg":
            if MEAT_REGEX.search(low) or FISH_REGEX.search(low):
                return False
            if tags and "egg" not in tags:
                return False
        for al in intake.allergies:
            if al.lower() in {a.lower() for a in sku.allergens} or text_matches_allergen(low, al):
                return False
        return True

    _STOP_WORDS = {
        "fresh", "pure", "organic", "premium", "classic", "high", "protein", "low", "fat",
        "unsweetened", "raw", "whole", "thick", "yellow", "desi", "pack", "basic", "farm",
        "natural", "homestyle", "firm", "malai", "toned", "roasted", "boiled", "grilled",
        "smoked", "spiced", "golden", "iodized", "salted", "medium", "large", "small",
        "leaf", "leaves", "herb", "herbs", "soppu",
    }

    def _core_tokens(text: str) -> set[str]:
        return {
            tok
            for tok in re.findall(r"[a-z]+", text.lower())
            if len(tok) >= 3 and tok not in _STOP_WORDS
        }

    _PRIMARY_ANCHORS = {
        "oats", "poha", "dalia", "rice", "dal", "chana", "rajma", "paneer",
        "tofu", "soya", "chicken", "egg", "eggs", "milk", "curd", "dahi", "bread",
    }
    target_name = bom.canonical_name.lower()
    target_core = _core_tokens(target_name)
    required_anchors = {tok for tok in target_core if tok in _PRIMARY_ANCHORS}
    # Normalize egg/eggs anchor equivalence
    if "eggs" in required_anchors or "egg" in required_anchors:
        required_anchors.update({"egg", "eggs"})
    if "curd" in required_anchors or "dahi" in required_anchors:
        required_anchors.update({"curd", "dahi"})
    scored: list[tuple[float, CatalogItem]] = []
    for sku in catalog:
        if not _compatible_sku(sku):
            continue
        sku_name = sku.name.lower()
        sku_core = _core_tokens(sku_name)
        if required_anchors and not (required_anchors & sku_core):
            continue
        # Never match solely on generic adjectives like "fresh" (prevents Fresh Tomatoes -> Fresh Paneer!)
        core_target_str = " ".join(sorted(target_core)) or target_name
        core_sku_str = " ".join(sorted(sku_core)) or sku_name
        has_noun_overlap = bool(target_core & sku_core) or any(
            (t in s or s in t) for t in target_core for s in sku_core if min(len(t), len(s)) >= 4
        )
        # Strict word-boundary alias group match (guarantees 'veggies' never hits 'egg' or meat!)
        if not has_noun_overlap and not matches_same_alias_group(target_name, sku_name):
            continue
        if fuzz is not None:
            score = float(fuzz.token_set_ratio(core_target_str, core_sku_str))
        else:  # pragma: no cover
            score = 90.0 if core_target_str in core_sku_str else 0.0
        # Keyword bonus for exact essential staples & strict word-boundary aliases
        if matches_same_alias_group(target_name, sku_name):
            score = max(score, 89.0)
        if "salt" in target_name and ("salt" in sku_name or "namak" in sku_name):
            score = max(score, 95.0)
        if "cooking oil" in target_name and "oil" in sku_name and "no palm oil" not in sku_name:
            score = max(score, 92.0)
        if "butter" in target_name and "butter" in sku_name and "peanut" not in sku_name:
            score = max(score, 94.0)
        if has_egg_reference(target_name) and EGG_REGEX.search(sku_name) and "omelette" not in sku_name:
            score = max(score, 90.0)
        if "curd" in target_name and ("curd" in sku_name or "dahi" in sku_name) and "chips" not in sku_name:
            score = max(score, 90.0)
        if (bom.is_essential or not required_anchors) and ("spices" in target_name or "masala" in target_name):
            if any(w in sku_name for w in ("masala", "turmeric", "haldi", "spice", "pepper", "jeera")):
                score = max(score, 88.0)
        if "paneer" in target_name and ("paneer" in sku_name or "panner" in sku_name):
            score = max(score, 92.0)
        if not (required_anchors & {"oats", "poha", "dalia", "rice", "dal"}) and "tomato" in target_name and "tomato" in sku_name:
            score = max(score, 92.0)
        if "oats" in target_core and "oats" in sku_core:
            score = max(score, 90.0)
        if score >= 58.0:
            scored.append((score, sku))

    if not scored:
        # Tier 1: Query/alias retry using strict word-boundary alias groups
        alias_sku = find_alias_retry_sku(bom, catalog, intake)
        if alias_sku is not None:
            plan_item, src = _build_plan_item_for_bom(bom, alias_sku, resolver)
            return plan_item, "in_stock", f"Alias match: '{alias_sku.name}'", src
        return None, "unmatched", f"Search Swiggy for '{bom.canonical_name}'", "No matching SKU found in catalog"

    def _sku_sort_key(pair: tuple[float, CatalogItem]) -> tuple[int, int, float, float]:
        score, sku = pair
        in_stk = 1 if sku.in_stock else 0
        # All solid matches (>= 78) share the top relevance tier so we pick the best-VALUE pack!
        rel_tier = 2 if score >= 78.0 else (1 if score >= 68.0 else 0)
        if bom.is_essential:
            est_cost = sku.price_inr
        elif has_egg_reference(target_name) and sku.unit_count > 1:
            est_qty = max(1, min(3, math.ceil((bom.required_units or 6) / sku.unit_count)))
            est_cost = sku.price_inr * est_qty
        else:
            est_qty = max(1, min(3, math.ceil(bom.required_grams / max(sku.pack_grams or bom.pack_grams, 1.0))))
            est_cost = sku.price_inr * est_qty
        return (in_stk, rel_tier, -est_cost, score)

    scored.sort(key=_sku_sort_key, reverse=True)
    best_score, best_sku = scored[0]

    status: SKUStockStatus
    swap_suggestion: str | None = None
    if not best_sku.in_stock:
        alt = next((s for _, s in scored[1:] if s.in_stock), None)
        if alt:
            best_sku = alt
            status = "substituted"
            swap_suggestion = f"Auto-substituted with in-stock '{alt.name}'"
        else:
            # Tier 1: Alias retry before declaring out_of_stock
            alias_sku = find_alias_retry_sku(bom, catalog, intake)
            if alias_sku is not None:
                best_sku = alias_sku
                status = "in_stock"
                swap_suggestion = f"Alias match: '{alias_sku.name}'"
            else:
                status = "out_of_stock"
                swap_suggestion = f"Try another pack/brand of '{bom.canonical_name}'"
    elif best_score < 72.0:
        status = "substituted"
        swap_suggestion = f"Closest match: '{best_sku.name}'"
    else:
        status = "in_stock"

    plan_item, src = _build_plan_item_for_bom(bom, best_sku, resolver)
    return plan_item, status, swap_suggestion, src


def _rebuild_carts_from_boms(
    bom_items: list[BOMItem],
    essential_quantities: dict[str, int] | None = None,
    carryover_map: dict[str, CarryoverEntry] | dict[str, dict] | None = None,
    *,
    current_week: int = 1,
    pg_provided_staples: list[str] | set[str] | None = None,
) -> tuple[list[PlanItem], list[PlanItem]]:
    """Build merged weekly & monthly cart item lists containing ONLY in-stock recoverable SKUs.

    Cooking essentials (`bom.is_essential`) stay listed in `bom_items` with matched SKUs,
    but default to qty=0 ("already in pantry") so they don't eat into the weekly food budget
    until the student explicitly increments them via `essential_quantities`.

    When `carryover_map` is provided, computes `net_needed_qty = max(0, bom_qty - carryover_qty)`
    BEFORE sizing packs, separating `cash_outflow_inr` from `amortized_cost_inr`.
    """
    ess_qty_map = essential_quantities or {}
    weekly_cart_map: dict[str, PlanItem] = {}
    monthly_cart_map: dict[str, PlanItem] = {}

    pg_staple_set = {str(s).strip().lower().replace("_", " ") for s in (pg_provided_staples or ()) if str(s).strip()}

    def _matches_pg_staple(canonical_name: str) -> bool:
        low_c = (canonical_name or "").strip().lower()
        for st in pg_staple_set:
            if matches_same_alias_group(low_c, st):
                return True
            if len(st) >= 3 and re.search(rf"\b{re.escape(st)}\b", low_c):
                return True
        return False

    for bom in bom_items:
        sku = bom.matched_sku
        if sku is None or not sku.in_stock or bom.recovery_status == "dropped":
            continue
        if pg_staple_set and not bom.is_essential and _matches_pg_staple(bom.canonical_name):
            bom.weekly_packs = 0
            bom.monthly_packs = 0
            bom.est_weekly_cost_inr = 0.0
            bom.est_monthly_cost_inr = 0.0
            bom.cash_outflow_inr = 0.0
            bom.recovery_note = "Provided by PG menu — skipped duplicate buy"
            continue
        net_g, net_u, src_week = apply_carryover_to_bom(
            bom,
            carryover_map,
            current_week=current_week,
        )
        pack_g = max(sku.pack_grams or bom.pack_grams, 1.0)
        amort_wk = round((bom.required_grams / pack_g) * sku.unit_price_inr, 2) if bom.required_grams > 0 else sku.unit_price_inr
        if bom.is_essential:
            requested_qty = int(ess_qty_map.get(bom.bom_id, 0) or 0)
            bom.weekly_packs = 1
            bom.est_weekly_cost_inr = sku.unit_price_inr
            bom.monthly_packs = 1
            bom.est_monthly_cost_inr = sku.unit_price_inr
            bom.amortized_cost_inr = amort_wk
            bom.cash_outflow_inr = round(sku.unit_price_inr * requested_qty, 2) if requested_qty > 0 else 0.0
            if requested_qty <= 0:
                continue
            wk_item = sku.model_copy(
                update={
                    "quantity": requested_qty,
                    "total_price_inr": round(sku.unit_price_inr * requested_qty, 2),
                    "total_protein_g": round(sku.protein_g_per_unit * requested_qty, 1),
                    "total_calories_kcal": round(sku.calories_kcal_per_unit * requested_qty, 1),
                    "cash_outflow_inr": round(sku.unit_price_inr * requested_qty, 2),
                    "amortized_cost_inr": amort_wk,
                    "carryover_from_week": src_week,
                    "carryover_qty_grams": bom.carryover_qty_grams,
                    "carryover_qty_units": bom.carryover_qty_units,
                }
            )
            weekly_cart_map[sku.item_id] = wk_item
            monthly_cart_map[sku.item_id] = wk_item
            continue
        if bom.storage_kind == "food_topup" or sku.source == "food":
            wk_qty = sku.quantity
            mo_qty = sku.quantity * 4
        else:
            if carryover_map is not None:
                if bom.required_units > 0 and net_u <= 0:
                    wk_qty = 0
                elif bom.required_grams > 0 and net_g <= 0:
                    wk_qty = 0
                else:
                    wk_qty = max(1, math.ceil(net_g / pack_g)) if net_g > 0 else sku.quantity
                monthly_net_g = max(0.0, (bom.required_grams * 4.0) - bom.carryover_qty_grams)
                mo_qty = (
                    0
                    if (bom.required_grams > 0 and monthly_net_g <= 0)
                    else max(wk_qty, min(6, math.ceil(monthly_net_g / pack_g)))
                )
            else:
                wk_qty = sku.quantity
                mo_qty = max(
                    sku.quantity,
                    min(6, math.ceil((bom.required_grams * 4.0) / pack_g)),
                )
        bom.weekly_packs = wk_qty
        bom.est_weekly_cost_inr = round(sku.unit_price_inr * wk_qty, 2)
        bom.monthly_packs = mo_qty
        bom.est_monthly_cost_inr = round(sku.unit_price_inr * mo_qty, 2)
        bom.cash_outflow_inr = bom.est_weekly_cost_inr
        bom.amortized_cost_inr = amort_wk
        if wk_qty <= 0:
            continue
        if wk_qty != sku.quantity or carryover_map is not None:
            sku = sku.model_copy(
                update={
                    "quantity": wk_qty,
                    "total_price_inr": bom.est_weekly_cost_inr,
                    "total_protein_g": round(sku.protein_g_per_unit * wk_qty, 1),
                    "total_calories_kcal": round(sku.calories_kcal_per_unit * wk_qty, 1),
                    "cash_outflow_inr": bom.cash_outflow_inr,
                    "amortized_cost_inr": amort_wk,
                    "carryover_from_week": src_week,
                    "carryover_qty_grams": bom.carryover_qty_grams,
                    "carryover_qty_units": bom.carryover_qty_units,
                }
            )

        if sku.item_id in weekly_cart_map:
            prev = weekly_cart_map[sku.item_id]
            merged_qty = prev.quantity + sku.quantity
            weekly_cart_map[sku.item_id] = prev.model_copy(
                update={
                    "quantity": merged_qty,
                    "total_price_inr": round(prev.unit_price_inr * merged_qty, 2),
                    "total_protein_g": round(prev.protein_g_per_unit * merged_qty, 1),
                    "total_calories_kcal": round(prev.calories_kcal_per_unit * merged_qty, 1),
                }
            )
        else:
            weekly_cart_map[sku.item_id] = sku

        if mo_qty > 0:
            mo_item = sku.model_copy(
                update={
                    "quantity": mo_qty,
                    "total_price_inr": round(sku.unit_price_inr * mo_qty, 2),
                    "total_protein_g": round(sku.protein_g_per_unit * mo_qty, 1),
                    "total_calories_kcal": round(sku.calories_kcal_per_unit * mo_qty, 1),
                }
            )
            if sku.item_id in monthly_cart_map:
                prev_m = monthly_cart_map[sku.item_id]
                merged_m = prev_m.quantity + mo_qty
                monthly_cart_map[sku.item_id] = prev_m.model_copy(
                    update={
                        "quantity": merged_m,
                        "total_price_inr": round(prev_m.unit_price_inr * merged_m, 2),
                        "total_protein_g": round(prev_m.protein_g_per_unit * merged_m, 1),
                        "total_calories_kcal": round(prev_m.calories_kcal_per_unit * merged_m, 1),
                    }
                )
            else:
                monthly_cart_map[sku.item_id] = mo_item

    return list(weekly_cart_map.values()), list(monthly_cart_map.values())


def _canonical_bom_group_key(ing: RecipeIngredient) -> tuple[str, str]:
    """Consolidate brand-prefixed AI staple names while keeping exact canonical names for core library items."""
    raw_name = ing.canonical_name.strip()
    low = raw_name.lower()
    if ing.is_essential or ing.category_group == "pantry_seasoning":
        if "salt" in low or "namak" in low:
            return ("iodized salt", "Iodized Salt")
        if ("oil" in low or "sunflower" in low or "mustard" in low) and "butter" not in low and "no palm oil" not in low:
            return ("cooking oil", "Cooking Oil")
        if any(w in low for w in ("turmeric", "haldi", "masala", "spice", "jeera", "cumin")):
            return ("turmeric & basic masala", "Turmeric & Basic Masala")
    if ing.storage_kind != "food_topup" and not ing.is_essential:
        if "milk" in low and not re.search(r"\b(?:soy|soya|almond|oat|sofit|coconut)\s*(?:milk|drink)\b", low):
            return ("toned milk", "Toned Milk")
        if re.search(r"\b(?:rolled|masala|high\s+protein|instant|steel\s+cut)\s+oats\b|\boats\b", low):
            return ("rolled oats", "Rolled Oats")
        if "tomato" in low:
            return ("fresh tomatoes", "Fresh Tomatoes")
        if "spinach" in low or "palak" in low:
            return ("fresh spinach", "Fresh Spinach")
    return (low, raw_name)


def _aggregate_reverse_bom_raw(
    matrix: list[MealSlotEntry],
    catalog: list[CatalogItem],
    intake: StudentIntake,
    resolver: NutritionResolver,
) -> tuple[list[BOMItem], dict[str, list[int]]]:
    """Roll up all non-PG recipe ingredients into a classified Reverse-BOM with Tier 1 alias matching."""
    grouped: dict[str, dict] = {}
    for idx, entry in enumerate(matrix):
        if entry.is_pg_covered:
            continue
        for ing in entry.ingredients:
            key, display_name = _canonical_bom_group_key(ing)
            if key not in grouped:
                norm_ing = ing if ing.canonical_name == display_name else ing.model_copy(update={"canonical_name": display_name})
                grouped[key] = {
                    "ing": norm_ing,
                    "qty_g": 0.0,
                    "units": 0.0,
                    "recipes": [],
                    "slot_count": 0,
                    "slot_indices": [],
                }
            grouped[key]["qty_g"] += ing.qty_grams
            grouped[key]["units"] += ing.unit_count
            grouped[key]["slot_count"] += 1
            if idx not in grouped[key]["slot_indices"]:
                grouped[key]["slot_indices"].append(idx)
            if entry.title not in grouped[key]["recipes"]:
                grouped[key]["recipes"].append(entry.title)

    # Guarantee cooking essentials exist when cooking is enabled
    if _has_cooking_capability(intake.appliances, intake.max_cook_minutes_per_day):
        has_salt = any("salt" in k for k in grouped)
        has_fat = any(("oil" in k or "butter" in k or "ghee" in k) for k in grouped)
        if not has_salt:
            salt_ing = RecipeIngredient(
                canonical_name="Iodized Salt",
                qty_grams=15.0,
                storage_kind="bulk_shelf_stable",
                category_group="pantry_seasoning",
                protein_bucket="plant_legume",
                is_essential=True,
                search_query="salt",
                pack_grams=1000.0,
                unit_price_est_inr=28.0,
            )
            grouped["iodized salt"] = {
                "ing": salt_ing,
                "qty_g": 15.0,
                "units": 0.0,
                "recipes": ["Kitchen Essential"],
                "slot_count": 1,
                "slot_indices": [],
            }
        if not has_fat:
            fat_ing = RecipeIngredient(
                canonical_name="Cooking Oil",
                qty_grams=40.0,
                storage_kind="bulk_shelf_stable",
                category_group="pantry_seasoning",
                protein_bucket="plant_legume",
                is_essential=True,
                search_query="cooking oil",
                pack_grams=500.0,
                unit_price_est_inr=92.0,
            )
            grouped["cooking oil"] = {
                "ing": fat_ing,
                "qty_g": 40.0,
                "units": 0.0,
                "recipes": ["Kitchen Essential"],
                "slot_count": 1,
                "slot_indices": [],
            }

    bom_items: list[BOMItem] = []
    slot_indices_by_bom_id: dict[str, list[int]] = {}

    for key, data in sorted(
        grouped.items(),
        key=lambda kv: (0 if kv[1]["ing"].is_essential else 1, kv[1]["ing"].storage_kind, kv[0]),
    ):
        ing: RecipeIngredient = data["ing"]
        total_g = round(data["qty_g"], 1)
        total_u = round(data["units"], 1)
        if ing.is_essential:
            wk_packs = 1
            mo_packs = 1
        elif ing.storage_kind == "food_topup":
            wk_packs = max(1, int(round(total_u or data["slot_count"])))
            mo_packs = wk_packs * 4
        elif has_egg_reference(key) and total_u > 0:
            eggs_per_pack = 12.0 if ing.pack_grams >= 550 else 6.0
            wk_packs = max(1, min(3, math.ceil(total_u / eggs_per_pack)))
            mo_packs = max(wk_packs, min(6, math.ceil((total_u * 4.0) / eggs_per_pack)))
        else:
            wk_packs = max(1, min(3, math.ceil(total_g / max(ing.pack_grams, 1.0))))
            mo_packs = max(wk_packs, min(6, math.ceil((total_g * 4.0) / max(ing.pack_grams, 1.0))))

        bom_id = "bom_" + re.sub(r"[^a-z0-9]+", "_", key).strip("_")
        bucket = normalize_protein_bucket(ing.protein_bucket)
        role = classify_ingredient_role(
            ing.canonical_name,
            is_essential=ing.is_essential,
            category_group=ing.category_group,
            protein_bucket=bucket,
        )
        bom = BOMItem(
            bom_id=bom_id,
            canonical_name=ing.canonical_name,
            storage_kind=ing.storage_kind,
            category_group=ing.category_group,
            protein_bucket=bucket,
            is_essential=ing.is_essential,
            role=role,
            recovery_status="available",
            required_grams=total_g,
            required_units=total_u,
            weekly_packs=wk_packs,
            monthly_packs=mo_packs,
            pack_grams=ing.pack_grams,
            recipe_refs=list(data["recipes"]),
            slot_count=data["slot_count"],
            est_weekly_cost_inr=round(wk_packs * ing.unit_price_est_inr, 2),
            est_monthly_cost_inr=round(mo_packs * ing.unit_price_est_inr, 2),
        )

        sku, status, swap_hint, src = _match_sku_for_bom(bom, catalog, intake, resolver)
        bom.matched_sku = sku
        bom.stock_status = status
        bom.swap_suggestion = swap_hint
        bom.nutrition_source = src
        if sku is not None and status == "substituted":
            bom.recovery_status = "substituted"
            bom.original_ingredient = bom.canonical_name
            bom.recovery_note = swap_hint
        elif sku is not None and swap_hint and swap_hint.startswith("Alias match:"):
            bom.recovery_status = "available"
            bom.recovery_note = swap_hint

        slot_indices_by_bom_id[bom_id] = list(data["slot_indices"])
        bom_items.append(bom)

    return bom_items, slot_indices_by_bom_id


def _apply_partial_bom_recovery(
    matrix: list[MealSlotEntry],
    catalog: list[CatalogItem],
    intake: StudentIntake,
    resolver: NutritionResolver,
    excluded_by_slot: dict[str, list[str]] | None = None,
    pg_provided_staples: list[str] | set[str] | None = None,
) -> tuple[
    list[MealSlotEntry],
    list[BOMItem],
    list[PlanItem],
    list[PlanItem],
    list[RecoveryEvent],
    dict[str, int],
    list[str],
]:
    """Run the 5-tier partial-BOM recovery pipeline when catalog SKUs are incomplete.

    Order:
      Tier 1: Query/alias retry (strict word-boundary, inside _match_sku_for_bom)
      Tier 2: Same-role in-stock substitution (respects diet/allergies/appliances/caps)
      Tier 3: Slot-level Swiggy Food fallback (ONLY slots losing a core protein anchor)
      Tier 4: Targeted recipe reroll (ONLY affected slots -> computable from available SKUs)
      Tier 5: Last-resort trim (drop optional extras first; protect cooking essentials)
    """
    updated_matrix = list(matrix)
    bom_items, slot_map = _aggregate_reverse_bom_raw(updated_matrix, catalog, intake, resolver)
    events: list[RecoveryEvent] = []
    recovery_warnings: list[str] = []

    if not catalog:
        # Honest status: never label unmatched BOM items as 'available' when live catalog is empty (e.g., HTTP 429)
        if queries_used_empty := (not intake.address_id and not intake.addressId):
            _ = queries_used_empty
        else:
            recovery_warnings.append(
                "Swiggy MCP returned 0 live SKUs (likely temporary HTTP 429 rate limit). "
                "Wait ~30 seconds and click Rebuild Plan to match real Instamart products."
            )
        weekly_cart, monthly_cart = _rebuild_carts_from_boms(
            bom_items,
            pg_provided_staples=pg_provided_staples,
        )
        return updated_matrix, bom_items, weekly_cart, monthly_cart, events, summarize_recovery(bom_items, events), recovery_warnings

    cooking_enabled = _has_cooking_capability(intake.appliances, intake.max_cook_minutes_per_day)

    def _is_unresolved(bom: BOMItem) -> bool:
        return (
            bom.matched_sku is None
            or not bom.matched_sku.in_stock
            or bom.stock_status in {"out_of_stock", "unmatched"}
        )

    role_priority = {"core_anchor": 0, "functional_enabler": 1, "optional_swappable": 2}
    used_sku_ids: set[str] = {
        b.matched_sku.item_id
        for b in bom_items
        if b.matched_sku is not None and b.matched_sku.in_stock
    }
    available_names: list[str] = [
        b.canonical_name for b in bom_items if not _is_unresolved(b)
    ] + [
        s.name for s in catalog if s.in_stock and s.source == "instamart"
    ]

    # Track food fallback & rerolled slots so unaffected slots remain 100% untouched
    slot_status_overrides: dict[int, tuple[RecoveryStatus, str]] = {}
    did_tier4_reroll = False

    # Pass 1: Tier 2 (same-role substitute), Tier 3 (slot-level Food fallback), Tier 4 (targeted reroll)
    ordered_unresolved = sorted(
        [b for b in bom_items if _is_unresolved(b)],
        key=lambda b: (role_priority.get(b.role, 2), b.canonical_name.lower()),
    )

    still_missing_names: list[str] = [b.canonical_name for b in ordered_unresolved if not b.is_essential]

    for bom in ordered_unresolved:
        affected_indices = [i for i in slot_map.get(bom.bom_id, []) if i not in slot_status_overrides and not updated_matrix[i].is_pg_covered]
        affected_slot_labels = [f"{updated_matrix[i].day}:{updated_matrix[i].slot}" for i in affected_indices]

        # Tier 2: Same-role in-stock substitution
        sub_sku = find_same_role_substitute(bom, bom.role, catalog, intake, used_sku_ids)
        if sub_sku is not None:
            sub_item, src = _build_plan_item_for_bom(
                bom,
                sub_sku,
                resolver,
                reason_override=f"Substituted for '{bom.canonical_name}' ({bom.role})",
            )
            bom.matched_sku = sub_item
            bom.stock_status = "substituted"
            bom.recovery_status = "substituted"
            bom.original_ingredient = bom.canonical_name
            bom.swap_suggestion = f"Substituted with '{sub_sku.name}'"
            bom.recovery_note = f"Tier 2 same-role {bom.role} substitute"
            bom.nutrition_source = src
            used_sku_ids.add(sub_sku.item_id)
            available_names.append(sub_sku.name)
            events.append(
                RecoveryEvent(
                    ingredient_name=bom.canonical_name,
                    role=bom.role,
                    status="substituted",
                    tier="tier2_same_role_substitution",
                    affected_slots=affected_slot_labels,
                    original_sku_or_recipe=bom.canonical_name,
                    replacement=sub_sku.name,
                    reason=f"Unavailable at address; swapped to in-stock {bom.role.replace('_', ' ')} substitute '{sub_sku.name}'.",
                )
            )
            continue

        # Tier 3: Slot-level Swiggy Food fallback ONLY when a meal loses a core protein anchor
        if bom.role == "core_anchor" and is_anchor_protein_ingredient(bom.canonical_name, bom.protein_bucket) and affected_indices:
            routed_any = False
            routed_all = True
            last_food_name = None
            for idx in affected_indices:
                entry = updated_matrix[idx]
                food_sku = find_food_fallback_for_slot(entry, catalog, intake, resolver=resolver)
                if food_sku is None:
                    routed_all = False
                    continue
                food_ing = RecipeIngredient(
                    canonical_name=food_sku.name,
                    qty_grams=food_sku.pack_grams or 350.0,
                    unit_count=1.0,
                    storage_kind="food_topup",
                    category_group="food_meal",
                    protein_bucket=normalize_protein_bucket(food_sku.protein_bucket),
                    is_essential=False,
                    search_query=food_sku.name.lower(),
                    pack_grams=food_sku.pack_grams or 350.0,
                    unit_price_est_inr=max(1.0, food_sku.price_inr),
                )
                note = f"Anchor '{bom.canonical_name}' unavailable; routed slot to Swiggy Food '{food_sku.name}'"
                updated_matrix[idx] = entry.model_copy(
                    update={
                        "recipe_id": f"food_fb_{food_sku.item_id}",
                        "title": food_sku.name,
                        "description": f"Swiggy Food fallback from {food_sku.restaurant_name or 'restaurant'}",
                        "calories_kcal": round(food_sku.calories_kcal or entry.calories_kcal, 1),
                        "protein_g": round(food_sku.protein_g or entry.protein_g, 1),
                        "fiber_g": round(entry.fiber_g * 0.85, 1),
                        "carbs_g": round(food_sku.carbs_g or entry.carbs_g, 1),
                        "fat_g": round(food_sku.fat_g or entry.fat_g, 1),
                        "est_cost_inr": round(food_sku.price_inr, 2),
                        "active_cook_minutes": 0,
                        "required_appliances": [],
                        "ingredients": [food_ing],
                        "recovery_status": "food_fallback",
                        "recovery_note": note,
                    }
                )
                slot_status_overrides[idx] = ("food_fallback", note)
                used_sku_ids.add(food_sku.item_id)
                last_food_name = food_sku.name
                routed_any = True
                events.append(
                    RecoveryEvent(
                        ingredient_name=bom.canonical_name,
                        role=bom.role,
                        status="food_fallback",
                        tier="tier3_food_fallback",
                        affected_slots=[f"{entry.day}:{entry.slot}"],
                        original_sku_or_recipe=entry.title,
                        replacement=food_sku.name,
                        reason=note,
                    )
                )
            if routed_any and routed_all:
                bom.recovery_status = "food_fallback"
                bom.swap_suggestion = f"Routed affected slot(s) to Swiggy Food '{last_food_name}'"
                did_tier4_reroll = True
                continue

        # Tier 4: Targeted recipe reroll (ONLY affected slots toward computable available recipes)
        if not (bom.role == "functional_enabler" and cooking_enabled) and affected_indices:
            rerolled_any = False
            for idx in list(affected_indices):
                if idx in slot_status_overrides:
                    continue
                entry = updated_matrix[idx]
                alt_recipe = find_computable_reroll_recipe(
                    entry,
                    available_names=available_names,
                    missing_names=still_missing_names,
                    intake=intake,
                    existing_matrix=updated_matrix,
                    excluded_ids={entry.recipe_id},
                )
                if alt_recipe is None:
                    continue
                note = f"Rerolled from '{entry.title}' because '{bom.canonical_name}' was unavailable"
                updated_matrix[idx] = _recipe_to_entry(entry.day, entry.day_index, entry.slot, alt_recipe).model_copy(
                    update={
                        "recovery_status": "rerolled",
                        "recovery_note": note,
                    }
                )
                slot_status_overrides[idx] = ("rerolled", note)
                did_tier4_reroll = True
                rerolled_any = True
                events.append(
                    RecoveryEvent(
                        ingredient_name=bom.canonical_name,
                        role=bom.role,
                        status="rerolled",
                        tier="tier4_targeted_reroll",
                        affected_slots=[f"{entry.day}:{entry.slot}"],
                        original_sku_or_recipe=entry.title,
                        replacement=alt_recipe.title,
                        reason=note,
                    )
                )
            if rerolled_any:
                bom.recovery_status = "rerolled"
                bom.recovery_note = f"Rerolled affected slot(s) away from unavailable '{bom.canonical_name}'"
                continue

    # If Tier 3 or Tier 4 changed any slots, re-aggregate BOM so new recipes / food fallbacks become real cart items!
    if did_tier4_reroll:
        prev_subs = {
            b.bom_id: b
            for b in bom_items
            if b.recovery_status == "substituted" and b.matched_sku is not None and b.matched_sku.in_stock
        }
        bom_items, slot_map = _aggregate_reverse_bom_raw(updated_matrix, catalog, intake, resolver)
        # Re-apply any prior Tier 2 substitutions & mark Food fallback BOMs cleanly
        food_fallback_ids = {
            updated_matrix[idx].recipe_id.removeprefix("food_fb_")
            for idx, (st, _) in slot_status_overrides.items()
            if st == "food_fallback"
        }
        for bom in bom_items:
            if bom.bom_id in prev_subs and _is_unresolved(bom):
                prev = prev_subs[bom.bom_id]
                bom.matched_sku = prev.matched_sku
                bom.stock_status = "substituted"
                bom.recovery_status = "substituted"
                bom.original_ingredient = prev.original_ingredient or bom.canonical_name
                bom.swap_suggestion = prev.swap_suggestion
                bom.recovery_note = prev.recovery_note
                bom.nutrition_source = prev.nutrition_source
            elif bom.matched_sku is not None and bom.matched_sku.item_id in food_fallback_ids:
                bom.recovery_status = "food_fallback"
                bom.recovery_note = "Swiggy Food slot fallback for unavailable core protein"
            elif _is_unresolved(bom):
                # One more quick Tier 2 pass for any ingredient introduced by a rerolled recipe
                sub_sku = find_same_role_substitute(bom, bom.role, catalog, intake, used_sku_ids)
                if sub_sku is not None:
                    sub_item, src = _build_plan_item_for_bom(
                        bom,
                        sub_sku,
                        resolver,
                        reason_override=f"Substituted for '{bom.canonical_name}' ({bom.role})",
                    )
                    bom.matched_sku = sub_item
                    bom.stock_status = "substituted"
                    bom.recovery_status = "substituted"
                    bom.original_ingredient = bom.canonical_name
                    bom.swap_suggestion = f"Substituted with '{sub_sku.name}'"
                    bom.recovery_note = f"Tier 2 same-role {bom.role} substitute"
                    bom.nutrition_source = src
                    used_sku_ids.add(sub_sku.item_id)

    # Tier 5: Last-resort trim (drop optional extras first; NEVER silently drop protected cooking essentials)
    trim_candidates = sorted(
        [b for b in bom_items if _is_unresolved(b)],
        key=lambda b: (0 if b.role == "optional_swappable" else 1 if b.role == "core_anchor" else 2),
    )
    for bom in trim_candidates:
        affected_slot_labels = [
            f"{updated_matrix[i].day}:{updated_matrix[i].slot}"
            for i in slot_map.get(bom.bom_id, [])
            if i < len(updated_matrix)
        ]
        if bom.role == "functional_enabler" and cooking_enabled:
            # Protect cooking essentials when cooking is enabled — flag honestly, do NOT drop from BOM
            note = f"Protected cooking essential '{bom.canonical_name}' is unavailable at this address; add manually or keep from pantry."
            bom.recovery_status = "dropped"
            bom.recovery_note = note
            bom.swap_suggestion = f"Essential missing: check Swiggy for '{bom.canonical_name}'"
            recovery_warnings.append(note)
            events.append(
                RecoveryEvent(
                    ingredient_name=bom.canonical_name,
                    role=bom.role,
                    status="dropped",
                    tier="tier5_protected_essential_missing",
                    affected_slots=affected_slot_labels,
                    original_sku_or_recipe=bom.canonical_name,
                    replacement=None,
                    reason=note,
                )
            )
            continue

        note = f"Trimmed unavailable {bom.role.replace('_', ' ')} '{bom.canonical_name}' after exhausting Tiers 1–4."
        bom.recovery_status = "dropped"
        bom.recovery_note = note
        bom.matched_sku = None
        events.append(
            RecoveryEvent(
                ingredient_name=bom.canonical_name,
                role=bom.role,
                status="dropped",
                tier="tier5_last_resort_trim",
                affected_slots=affected_slot_labels,
                original_sku_or_recipe=bom.canonical_name,
                replacement=None,
                reason=note,
            )
        )

    weekly_cart, monthly_cart = _rebuild_carts_from_boms(
        bom_items,
        pg_provided_staples=pg_provided_staples,
    )
    # 2-pass marginal pack-cost optimization: when real whole-pack checkout exceeds +10% budget,
    # swap isolated specialty slots toward already-owned staple recipes to cut redundant retail packs!
    updated_matrix, bom_items, weekly_cart, monthly_cart, opt_events = _optimize_for_marginal_pack_cost(
        updated_matrix,
        bom_items,
        weekly_cart,
        monthly_cart,
        catalog,
        intake,
        resolver,
        excluded_by_slot=excluded_by_slot,
    )
    events.extend(opt_events)

    weekly_cart, monthly_cart, cap_warnings = _enforce_retail_budget_cap(
        bom_items, weekly_cart, monthly_cart, intake, events
    )
    if pg_provided_staples:
        weekly_cart, monthly_cart = _rebuild_carts_from_boms(
            bom_items,
            pg_provided_staples=pg_provided_staples,
        )
    recovery_warnings.extend(cap_warnings)
    summary = summarize_recovery(bom_items, events)
    return updated_matrix, bom_items, weekly_cart, monthly_cart, events, summary, recovery_warnings


def _achievable_protein_warning(
    intake: StudentIntake,
    pg: PGBaselineMacros,
    compatible_by_slot: dict[MealSlot, list[RecipeSpec]],
    totals: dict,
    live_price_map: dict[str, tuple[float, float]] | None = None,
) -> str | None:
    """Honest physical-floor readout when protein target exceeds what the weekly budget can buy."""
    prot_pct = totals.get("protein_pct", 100.0)
    target_prot = totals.get("target_weekly_protein_g", 0.0)
    budget = intake.effective_weekly_budget
    if prot_pct >= 90.0 or target_prot <= 0 or budget <= 0:
        return None
    all_recipes = [r for slot_list in compatible_by_slot.values() for r in slot_list]
    if not all_recipes:
        return None
    best_p_per_rs = max(
        r.protein_g / max(_effective_recipe_cost(r, live_price_map), 10.0)
        for r in all_recipes
    )
    # Realistic mixed-diet ceiling (~82% of theoretical single-ingredient maximum)
    realistic_p_per_rs = max(0.35, best_p_per_rs * 0.82)
    achievable_prot = min(target_prot, pg.weekly_protein_g + realistic_p_per_rs * (budget * BUDGET_HIGH))
    remaining_gap = max(0.0, target_prot - pg.weekly_protein_g)
    suggested_budget = round((remaining_gap / max(realistic_p_per_rs, 0.25)) / 50.0) * 50.0
    if suggested_budget <= budget * 1.12:
        return None
    return (
        f"Physical budget floor: at ₹{round(budget)}/wk, max achievable whole-food protein is "
        f"~{round(achievable_prot)}g ({round(achievable_prot / target_prot * 100)}% of {round(target_prot)}g). "
        f"To hit your target, raise weekly budget to ~₹{int(suggested_budget)} or cover 1–2 PG meals."
    )


def _optimize_for_marginal_pack_cost(
    matrix: list[MealSlotEntry],
    bom_items: list[BOMItem],
    weekly_cart: list[PlanItem],
    monthly_cart: list[PlanItem],
    catalog: list[CatalogItem],
    intake: StudentIntake,
    resolver: NutritionResolver,
    *,
    excluded_by_slot: dict[str, list[str]] | None = None,
) -> tuple[list[MealSlotEntry], list[BOMItem], list[PlanItem], list[PlanItem], list[RecoveryEvent]]:
    """Greedily swap isolated meals whose marginal whole-pack retail cost pushes cart over +10% budget.

    Purely data-driven: inspects real Swiggy SKU pack prices and swaps only when another compatible
    recipe lowers the *actual whole-pack weekly checkout total* without collapsing protein.
    """
    opt_events: list[RecoveryEvent] = []
    wk_budget = intake.effective_weekly_budget
    wk_cap = wk_budget * BUDGET_HIGH
    if not catalog or wk_budget <= 0:
        return matrix, bom_items, weekly_cart, monthly_cart, opt_events

    cur_cost = sum(i.total_price_inr for i in weekly_cart)
    if cur_cost <= wk_cap + 1.0:
        return matrix, bom_items, weekly_cart, monthly_cart, opt_events

    updated_matrix = list(matrix)
    cur_boms = bom_items
    cur_wk = weekly_cart
    cur_mo = monthly_cart
    live_price_map = _build_live_price_map(catalog)
    max_swaps = 5

    for _ in range(max_swaps):
        if cur_cost <= wk_cap + 1.0:
            break

        # Find non-PG slots ordered by how many unique single-slot non-essential BOM packs they pull in
        bom_by_name = {b.canonical_name.strip().lower(): b for b in cur_boms}
        slot_candidates: list[tuple[float, int]] = []
        for idx, entry in enumerate(updated_matrix):
            if entry.is_pg_covered or entry.recovery_status == "food_fallback":
                continue
            lone_pack_cost = 0.0
            for ing in entry.ingredients:
                if ing.is_essential:
                    continue
                b = bom_by_name.get(ing.canonical_name.strip().lower())
                if b is not None and b.slot_count <= 1 and b.matched_sku is not None and b.matched_sku.in_stock:
                    lone_pack_cost += b.matched_sku.total_price_inr
            if lone_pack_cost > 0:
                slot_candidates.append((lone_pack_cost, idx))

        if not slot_candidates:
            break

        slot_candidates.sort(reverse=True)
        improved = False

        # Candidate pool sorted by live protein-per-rupee efficiency
        excl_map = excluded_by_slot or {}
        used_counts: dict[str, int] = defaultdict(int)
        for e in updated_matrix:
            if not e.is_pg_covered:
                used_counts[e.recipe_id] += 1
        for _, idx in slot_candidates[:4]:
            entry = updated_matrix[idx]
            slot_excl = set(excl_map.get(f"{entry.day}:{entry.slot}", []))
            if slot_excl:
                # Never undo a slot the user explicitly rerolled!
                continue
            alts = [
                r
                for r in RECIPE_LIBRARY
                if r.slot == entry.slot
                and r.recipe_id != entry.recipe_id
                and r.recipe_id not in slot_excl
                and used_counts[r.recipe_id] < 2
                and _recipe_compatible(r, intake)
            ]
            if not alts:
                continue

            owned_names = {
                b.canonical_name.strip().lower()
                for b in cur_boms
                if b.matched_sku is not None and b.matched_sku.in_stock and not b.is_essential
            }
            # Prioritize alternatives reusing owned staples + strong live protein efficiency
            alts.sort(
                key=lambda r: (
                    -sum(
                        1
                        for i in r.ingredients
                        if not i.is_essential and i.canonical_name.strip().lower() in owned_names
                    ),
                    -(r.protein_g / max(_effective_recipe_cost(r, live_price_map), 10.0)),
                )
            )

            best_swap = None
            best_cost = cur_cost
            for alt in alts[:5]:
                # Keep protein reasonably strong (never drop > 10g/slot for a tiny savings)
                if alt.protein_g < entry.protein_g - 10.0:
                    continue
                trial_matrix = list(updated_matrix)
                trial_matrix[idx] = _recipe_to_entry(entry.day, entry.day_index, entry.slot, alt).model_copy(
                    update={
                        "recovery_status": "rerolled",
                        "recovery_note": f"Swapped from '{entry.title}' to cut redundant retail packs.",
                    }
                )
                trial_boms, _ = _aggregate_reverse_bom_raw(trial_matrix, catalog, intake, resolver)
                trial_wk, trial_mo = _rebuild_carts_from_boms(trial_boms)
                trial_cost = sum(i.total_price_inr for i in trial_wk)
                if trial_cost < best_cost - 15.0:
                    best_cost = trial_cost
                    best_swap = (trial_matrix, trial_boms, trial_wk, trial_mo, alt)

            if best_swap is not None:
                savings = round(cur_cost - best_cost)
                updated_matrix, cur_boms, cur_wk, cur_mo, chosen_alt = best_swap
                cur_cost = best_cost
                opt_events.append(
                    RecoveryEvent(
                        ingredient_name=entry.title,
                        role="optional_swappable",
                        status="rerolled",
                        tier="marginal_pack_cost_swap",
                        affected_slots=[f"{entry.day}:{entry.slot}"],
                        original_sku_or_recipe=entry.title,
                        replacement=chosen_alt.title,
                        reason=f"Saved ₹{savings} in whole-pack retail cost by reusing existing pantry staples.",
                    )
                )
                improved = True
                break

        if not improved:
            break

    return updated_matrix, cur_boms, cur_wk, cur_mo, opt_events


def _enforce_retail_budget_cap(
    bom_items: list[BOMItem],
    weekly_cart: list[PlanItem],
    monthly_cart: list[PlanItem],
    intake: StudentIntake,
    events: list[RecoveryEvent],
) -> tuple[list[PlanItem], list[PlanItem], list[str]]:
    """Enforce realistic retail-pack budget ceilings (±10%) without dropping cooking essentials.

    - Consumed recipe cost (`est_cost_inr`) can be ₹1,000/wk while 28 whole Instamart packs cost
      ₹2,000+/wk (and ₹6,000+/mo). This pass:
      1. Trims extra multi-pack counts above 1 when weekly cart > +10% budget.
      2. Drops highest-cost `optional_swappable` extras first (never cooking essentials!).
      3. Scales back `monthly_packs` above weekly pack counts when monthly cart > +10% budget.
      4. Emits an honest warning if core anchors + essentials alone still exceed the budget.
    """
    warnings: list[str] = []
    wk_budget = intake.effective_weekly_budget
    mo_budget = intake.effective_monthly_budget
    wk_cap = wk_budget * BUDGET_HIGH
    mo_cap = mo_budget * BUDGET_HIGH

    if wk_budget <= 0:
        return weekly_cart, monthly_cart, warnings

    def _wk_total() -> float:
        # Pantry essentials default to qty=0 (not counted in budget unless explicitly added)
        return sum(
            b.matched_sku.total_price_inr
            for b in bom_items
            if not b.is_essential
            and b.matched_sku is not None
            and b.matched_sku.in_stock
            and b.recovery_status != "dropped"
        )

    def _mo_total() -> float:
        return sum(
            b.matched_sku.unit_price_inr * b.monthly_packs
            for b in bom_items
            if not b.is_essential
            and b.matched_sku is not None
            and b.matched_sku.in_stock
            and b.recovery_status != "dropped"
        )

    changed = False

    # Pass 1: Reduce extra weekly packs (qty > 1 -> 1) on non-essential optional items, then core anchors
    if _wk_total() > wk_cap:
        for role_target in ("optional_swappable", "core_anchor"):
            cands = [
                b
                for b in bom_items
                if b.role == role_target
                and not b.is_essential
                and b.matched_sku is not None
                and b.matched_sku.in_stock
                and b.recovery_status != "dropped"
                and b.matched_sku.quantity > 1
            ]
            cands.sort(key=lambda b: b.matched_sku.unit_price_inr if b.matched_sku else 0.0, reverse=True)
            for bom in cands:
                while _wk_total() > wk_cap and bom.matched_sku is not None and bom.matched_sku.quantity > 1:
                    new_qty = bom.matched_sku.quantity - 1
                    bom.matched_sku = bom.matched_sku.model_copy(
                        update={
                            "quantity": new_qty,
                            "total_price_inr": round(bom.matched_sku.unit_price_inr * new_qty, 2),
                            "total_protein_g": round(bom.matched_sku.protein_g_per_unit * new_qty, 1),
                            "total_calories_kcal": round(bom.matched_sku.calories_kcal_per_unit * new_qty, 1),
                        }
                    )
                    bom.weekly_packs = new_qty
                    bom.est_weekly_cost_inr = bom.matched_sku.total_price_inr
                    changed = True

    # Pass 2: Drop highest-cost optional_swappable items if STILL above +10% weekly retail budget
    # (NEVER drop functional_enabler salt/oil/butter/spices!)
    if _wk_total() > wk_cap:
        optional_cands = [
            b
            for b in bom_items
            if b.role == "optional_swappable"
            and not b.is_essential
            and b.matched_sku is not None
            and b.matched_sku.in_stock
            and b.recovery_status != "dropped"
        ]
        optional_cands.sort(key=lambda b: b.matched_sku.total_price_inr if b.matched_sku else 0.0, reverse=True)
        for bom in optional_cands:
            if _wk_total() <= wk_cap:
                break
            dropped_name = bom.matched_sku.name if bom.matched_sku else bom.canonical_name
            dropped_price = bom.matched_sku.total_price_inr if bom.matched_sku else 0.0
            note = f"Trimmed ₹{round(dropped_price)} optional item to fit ₹{round(wk_budget)}/wk retail pack budget."
            bom.recovery_status = "dropped"
            bom.recovery_note = note
            bom.swap_suggestion = "Removed to stay within budget"
            bom.matched_sku = None
            changed = True
            events.append(
                RecoveryEvent(
                    ingredient_name=bom.canonical_name,
                    role=bom.role,
                    status="dropped",
                    tier="budget_cap_trim",
                    original_sku_or_recipe=dropped_name,
                    replacement=None,
                    reason=note,
                )
            )

    if changed:
        weekly_cart, monthly_cart = _rebuild_carts_from_boms(bom_items)

    # Pass 3: Trim monthly pack multipliers (mo_qty -> min 1/wk_qty) if monthly cart > +10% monthly budget
    if mo_budget > 0 and _mo_total() > mo_cap:
        mo_cands = [
            b
            for b in bom_items
            if not b.is_essential
            and b.matched_sku is not None
            and b.matched_sku.in_stock
            and b.recovery_status != "dropped"
            and b.monthly_packs > 1
        ]
        mo_cands.sort(
            key=lambda b: (0 if b.role == "optional_swappable" else 1, -(b.matched_sku.unit_price_inr if b.matched_sku else 0.0))
        )
        mo_changed = False
        for bom in mo_cands:
            while _mo_total() > mo_cap and bom.monthly_packs > max(1, bom.weekly_packs):
                bom.monthly_packs -= 1
                if bom.matched_sku is not None:
                    bom.est_monthly_cost_inr = round(bom.matched_sku.unit_price_inr * bom.monthly_packs, 2)
                mo_changed = True
        if mo_changed:
            # Rebuild monthly_cart_items respecting tightened bom.monthly_packs (essentials stay optional at qty=0)
            monthly_map: dict[str, PlanItem] = {}
            for bom in bom_items:
                sku = bom.matched_sku
                if bom.is_essential or sku is None or not sku.in_stock or bom.recovery_status == "dropped":
                    continue
                mq = max(1, bom.monthly_packs)
                mo_item = sku.model_copy(
                    update={
                        "quantity": mq,
                        "total_price_inr": round(sku.unit_price_inr * mq, 2),
                        "total_protein_g": round(sku.protein_g_per_unit * mq, 1),
                        "total_calories_kcal": round(sku.calories_kcal_per_unit * mq, 1),
                    }
                )
                if sku.item_id in monthly_map:
                    prev_m = monthly_map[sku.item_id]
                    merged_m = prev_m.quantity + mq
                    monthly_map[sku.item_id] = prev_m.model_copy(
                        update={
                            "quantity": merged_m,
                            "total_price_inr": round(prev_m.unit_price_inr * merged_m, 2),
                            "total_protein_g": round(prev_m.protein_g_per_unit * merged_m, 1),
                            "total_calories_kcal": round(prev_m.calories_kcal_per_unit * merged_m, 1),
                        }
                    )
                else:
                    monthly_map[sku.item_id] = mo_item
            monthly_cart = list(monthly_map.values())

    wk_final = round(sum(i.total_price_inr for i in weekly_cart), 2)
    mo_final = round(sum(i.total_price_inr for i in monthly_cart), 2)
    if wk_final > wk_cap + 1.0:
        warnings.append(
            f"Weekly retail packs total ₹{round(wk_final)} vs ₹{round(wk_budget)} budget (+{round((wk_final / wk_budget - 1) * 100)}%). "
            "Swiggy sells full packs (not fractional grams); try fewer unique meals or a higher budget."
        )
    if mo_budget > 0 and mo_final > mo_cap + 1.0:
        warnings.append(
            f"Monthly retail packs total ₹{round(mo_final)} vs ₹{round(mo_budget)} budget (+{round((mo_final / mo_budget - 1) * 100)}%). "
            "Switch to Weekly Pack List or raise your monthly budget."
        )
    return weekly_cart, monthly_cart, warnings


def _aggregate_reverse_bom(
    matrix: list[MealSlotEntry],
    catalog: list[CatalogItem],
    intake: StudentIntake,
    resolver: NutritionResolver,
) -> tuple[list[BOMItem], list[PlanItem], list[PlanItem]]:
    """Backward-compatible wrapper returning (bom_items, weekly_cart, monthly_cart)."""
    _, bom_items, weekly_cart, monthly_cart, _, _, _ = _apply_partial_bom_recovery(
        matrix, catalog, intake, resolver
    )
    return bom_items, weekly_cart, monthly_cart


def _recompute_totals(
    matrix: list[MealSlotEntry],
    pg: PGBaselineMacros,
    intake: StudentIntake,
    bom_items: list[BOMItem],
    weekly_cart: list[PlanItem],
    monthly_cart: list[PlanItem],
) -> dict:
    rec_cal = round(sum(e.calories_kcal for e in matrix if not e.is_pg_covered), 1)
    rec_prot = round(sum(e.protein_g for e in matrix if not e.is_pg_covered), 1)
    rec_fib = round(sum(e.fiber_g for e in matrix if not e.is_pg_covered), 1)
    rec_cost = round(sum(e.est_cost_inr for e in matrix if not e.is_pg_covered), 2)

    tot_cal = round(rec_cal + pg.weekly_calories_kcal, 1)
    tot_prot = round(rec_prot + pg.weekly_protein_g, 1)
    tot_fib = round(rec_fib + pg.weekly_fiber_g, 1)

    target_cal = round(pg.target_daily_calories_kcal * 7.0, 1)
    target_prot = round(pg.target_daily_protein_g * 7.0, 1)
    target_fib = round(pg.target_daily_fiber_g * 7.0, 1)

    cal_pct = round((tot_cal / target_cal) * 100.0, 1) if target_cal > 0 else 100.0
    prot_pct = round((tot_prot / target_prot) * 100.0, 1) if target_prot > 0 else 100.0
    fib_pct = round((tot_fib / target_fib) * 100.0, 1) if target_fib > 0 else 100.0

    wk_bom_cost = round(sum(i.total_price_inr for i in weekly_cart), 2) if weekly_cart else round(
        sum(b.est_weekly_cost_inr for b in bom_items if not b.is_essential), 2
    )
    mo_bom_cost = round(sum(i.total_price_inr for i in monthly_cart), 2) if monthly_cart else round(
        sum(b.est_monthly_cost_inr for b in bom_items if not b.is_essential), 2
    )
    budget = intake.effective_weekly_budget
    within = (budget * BUDGET_LOW - 0.01) <= rec_cost <= (budget * BUDGET_HIGH + 0.01)

    return {
        "weekly_recipe_cost_inr": rec_cost,
        "weekly_bom_cost_inr": wk_bom_cost,
        "monthly_bom_cost_inr": mo_bom_cost,
        "within_budget_tolerance": within,
        "recipe_weekly_calories_kcal": rec_cal,
        "recipe_weekly_protein_g": rec_prot,
        "recipe_weekly_fiber_g": rec_fib,
        "total_weekly_calories_kcal": tot_cal,
        "total_weekly_protein_g": tot_prot,
        "total_weekly_fiber_g": tot_fib,
        "target_weekly_calories_kcal": target_cal,
        "target_weekly_protein_g": target_prot,
        "target_weekly_fiber_g": target_fib,
        "calories_pct": cal_pct,
        "protein_pct": prot_pct,
        "fiber_pct": fib_pct,
        "protein_in_band": 90.0 <= prot_pct <= 108.0,
        "fiber_floor_met": tot_fib >= target_fib * 0.90,
    }


def _rebalance_budget_by_swapping(
    matrix: list[MealSlotEntry],
    compatible_by_slot: dict[MealSlot, list[RecipeSpec]],
    intake: StudentIntake,
    pg: PGBaselineMacros,
) -> tuple[list[MealSlotEntry], int, str]:
    """Swap non-PG recipes to fit ±10% weekly recipe spend WITHOUT dropping cooking essentials."""
    budget = intake.effective_weekly_budget
    low = budget * BUDGET_LOW
    high = budget * BUDGET_HIGH
    swaps = 0
    if budget <= 0:
        return matrix, 0, "balanced"

    recipe_map = {r.recipe_id: r for slot_list in compatible_by_slot.values() for r in slot_list}

    for _ in range(18):
        rec_cost = sum(e.est_cost_inr for e in matrix if not e.is_pg_covered)
        cur_prot = sum(e.protein_g for e in matrix if not e.is_pg_covered)
        target_p = pg.remaining_weekly_protein_g

        if low <= rec_cost <= high:
            return matrix, swaps, "balanced"

        non_pg_indices = [idx for idx, e in enumerate(matrix) if not e.is_pg_covered]
        if not non_pg_indices:
            return matrix, swaps, "pg_only"

        if rec_cost > high:
            # Swap most expensive non-PG slot to cheaper alternative preserving essentials & protein band
            non_pg_indices.sort(key=lambda idx: matrix[idx].est_cost_inr, reverse=True)
            swapped = False
            for idx in non_pg_indices:
                entry = matrix[idx]
                alts = [
                    r
                    for r in compatible_by_slot.get(entry.slot, [])
                    if r.recipe_id != entry.recipe_id and r.est_cost_inr < entry.est_cost_inr - 1.0
                ]
                if not alts:
                    continue
                # Prefer swaps keeping essentials and staying close to target protein & calories
                alts.sort(
                    key=lambda r: (
                        0 if any(i.is_essential for i in r.ingredients) else 1,
                        abs((cur_prot - entry.protein_g + r.protein_g) - target_p),
                        r.est_cost_inr,
                    )
                )
                chosen = alts[0]
                matrix[idx] = _recipe_to_entry(entry.day, entry.day_index, entry.slot, chosen)
                swaps += 1
                swapped = True
                break
            if not swapped:
                return matrix, swaps, "above_band_no_cheaper_swap"
        else:
            # Below budget floor: upgrade slot ONLY if protein won't overshoot 105%
            non_pg_indices.sort(key=lambda idx: matrix[idx].est_cost_inr)
            swapped = False
            for idx in non_pg_indices:
                entry = matrix[idx]
                cur_uses: dict[str, int] = defaultdict(int)
                for e in matrix:
                    if not e.is_pg_covered:
                        cur_uses[e.recipe_id] += 1
                # Soft cap 2 first; auto-relax to 3 -> 4 only when pool is narrow
                alts = []
                for cap in (2, 3, 4):
                    alts = [
                        r
                        for r in compatible_by_slot.get(entry.slot, [])
                        if r.recipe_id != entry.recipe_id
                        and r.est_cost_inr > entry.est_cost_inr + 1.0
                        and cur_uses[r.recipe_id] < cap
                    ]
                    if alts:
                        break
                if target_p > 0:
                    alts = [
                        r
                        for r in alts
                        if (cur_prot - entry.protein_g + r.protein_g) <= target_p * PROTEIN_BAND_HIGH + 12.0
                    ]
                if not alts:
                    continue
                alts.sort(
                    key=lambda r: (
                        abs((cur_prot - entry.protein_g + r.protein_g) - target_p),
                        -r.calories_kcal,
                    )
                )
                chosen = alts[0]
                matrix[idx] = _recipe_to_entry(entry.day, entry.day_index, entry.slot, chosen)
                swaps += 1
                swapped = True
                break
            if not swapped:
                return matrix, swaps, "below_band_no_upgrade_without_overshoot"

    rec_cost = sum(e.est_cost_inr for e in matrix if not e.is_pg_covered)
    status = "balanced" if low <= rec_cost <= high else ("above_band" if rec_cost > high else "below_band")
    return matrix, swaps, status


def build_recipe_plan(
    catalog: list[CatalogItem],
    intake: StudentIntake,
    *,
    settings: Settings | None = None,
    queries_used: list[str] | None = None,
    excluded_by_slot: dict[str, list[str]] | None = None,
    ai_curated: bool = False,
    extra_recipes: list[RecipeSpec] | None = None,
    pg_override: PGBaselineMacros | None = None,
) -> RecipePlan:
    """Solve the full Recipe-First -> Reverse-BOM -> Cart plan."""
    pg, bmi_info = compute_pg_offsets(intake)
    if pg_override is not None:
        pg = pg_override
    resolver = NutritionResolver(settings)
    warnings: list[str] = []
    if bmi_info.warning:
        warnings.append(bmi_info.warning)

    covered_set = set(pg.covered_slots)
    non_pg_slots_per_day = [s for s in SLOTS if s not in covered_set]
    total_non_pg_slots = len(non_pg_slots_per_day) * 7

    # Merge validated Gemini AI recipes ahead of the static library so dynamic
    # budget-adaptive meals (e.g., ultra-saver ₹500/wk) seamlessly join the solver!
    recipe_pool: list[RecipeSpec] = [*(extra_recipes or []), *RECIPE_LIBRARY]

    # Filter compatible recipes per slot (fallback to relaxed cook-time if strict empties a slot)
    compatible_by_slot: dict[MealSlot, list[RecipeSpec]] = {}
    for slot in SLOTS:
        cands = [r for r in recipe_pool if r.slot == slot and _recipe_compatible(r, intake)]
        if not cands:
            # Soft fallback: allow zero-cook compatible recipes from any slot if strictly empty
            cands = [r for r in recipe_pool if _recipe_compatible(r, intake)]
            if cands:
                warnings.append(f"Limited {slot} options for your strict filters; broadened recipe pool.")
        compatible_by_slot[slot] = cands

    per_slot_cal = pg.remaining_weekly_calories_kcal / max(1, total_non_pg_slots)
    per_slot_prot = pg.remaining_weekly_protein_g / max(1, total_non_pg_slots)
    per_slot_cost = intake.effective_weekly_budget / max(1, total_non_pg_slots)
    max_unique_skus = _max_unique_non_essential_skus(intake, total_non_pg_slots)
    live_price_map = _build_live_price_map(catalog) if catalog else None

    matrix: list[MealSlotEntry] = []
    used_counts: dict[str, int] = defaultdict(int)
    ing_totals_g: dict[str, float] = defaultdict(float)
    ing_totals_units: dict[str, float] = defaultdict(float)
    seen_buckets: set[str] = set()
    bucket_counts: dict[str, int] = defaultdict(int)
    seen_ingredients: set[str] = set()
    cum_cal = 0.0
    cum_prot = 0.0
    cum_fib = 0.0
    remaining_slots = total_non_pg_slots
    excl_map = excluded_by_slot or {}

    for day_idx, day in enumerate(DAYS):
        for slot in SLOTS:
            if slot in covered_set:
                matrix.append(_make_pg_entry(day, day_idx, slot, pg))
                continue

            slot_excl = set(excl_map.get(f"{day}:{slot}", []))
            pool = [r for r in compatible_by_slot.get(slot, []) if r.recipe_id not in slot_excl]
            if not pool:
                pool = compatible_by_slot.get(slot, [])

            if not pool:
                warnings.append(f"No compatible recipe found for {day} {slot}.")
                remaining_slots = max(0, remaining_slots - 1)
                continue

            # Strict max 2 repeats/week whenever compatible options exist.
            # Auto-relax to 3 -> 4 ONLY in the special case where no affordable/in-stock <2 option is available
            # (e.g. stock shortage, strict diet/allergies/appliances, human caps exhausted, or only overpriced Food bowls left).
            tight_budget = per_slot_cost < 75.0
            strict_pool: list[RecipeSpec] = []
            relaxed = False
            for cap in (2, 3, 4):
                cand = [
                    r
                    for r in pool
                    if used_counts[r.recipe_id] < cap
                    and _check_ingredient_caps(r, ing_totals_g, ing_totals_units, tight_budget=tight_budget)
                ]
                if cap == 2 and cand:
                    # Don't force a >2x-budget restaurant Food bowl just to avoid repeating a home-cooked meal
                    non_overpriced = [
                        r
                        for r in cand
                        if not (
                            all(i.storage_kind == "food_topup" for i in r.ingredients)
                            and r.est_cost_inr > per_slot_cost * 2.0
                        )
                    ]
                    if not non_overpriced:
                        relaxed = True
                        continue
                    cand = non_overpriced
                if cand:
                    strict_pool = cand
                    relaxed = cap > 2
                    break
            if not strict_pool:
                strict_pool = [
                    r for r in pool if _check_ingredient_caps(r, ing_totals_g, ing_totals_units, tight_budget=tight_budget)
                ]
                relaxed = True
            if not strict_pool:
                strict_pool = pool
                relaxed = True

            rem_fib_gap = max(0.0, pg.remaining_weekly_fiber_g - cum_fib)
            best = max(
                strict_pool,
                key=lambda r: _recipe_score(
                    r,
                    per_slot_cal_target=per_slot_cal,
                    per_slot_prot_target=per_slot_prot,
                    per_slot_cost_target=per_slot_cost,
                    remaining_fiber_gap=rem_fib_gap,
                    remaining_slots=remaining_slots,
                    cum_protein=cum_prot,
                    target_weekly_protein=pg.remaining_weekly_protein_g,
                    cum_calories=cum_cal,
                    target_weekly_calories=pg.remaining_weekly_calories_kcal,
                    used_counts=used_counts,
                    seen_buckets=seen_buckets,
                    bucket_counts=bucket_counts,
                    seen_ingredients=seen_ingredients,
                    max_unique_skus=max_unique_skus,
                    live_price_map=live_price_map,
                    relaxed=relaxed,
                ),
            )
            matrix.append(_recipe_to_entry(day, day_idx, slot, best))
            used_counts[best.recipe_id] += 1
            cum_cal += best.calories_kcal
            cum_prot += best.protein_g
            cum_fib += best.fiber_g
            remaining_slots = max(0, remaining_slots - 1)
            meal_buckets: set[str] = set()
            for ing in best.ingredients:
                k = ing.canonical_name.lower()
                ing_totals_g[k] += ing.qty_grams
                ing_totals_units[k] += ing.unit_count
                if not ing.is_essential:
                    bkt = normalize_protein_bucket(ing.protein_bucket)
                    seen_buckets.add(bkt)
                    meal_buckets.add(bkt)
                    seen_ingredients.add(k)
            for bkt in meal_buckets:
                bucket_counts[bkt] += 1

    # Step A: BMI-calibrated portion scaling FIRST so satiety & protein hit target band
    # with efficient home-cooked meals before budget rebalancing swaps to pricier items!
    non_pg_cookable_indices = [
        idx
        for idx, e in enumerate(matrix)
        if not e.is_pg_covered and not all(i.storage_kind == "food_topup" for i in e.ingredients)
    ]
    if non_pg_cookable_indices and pg.remaining_weekly_calories_kcal > 0:
        cur_cal = sum(e.calories_kcal for e in matrix if not e.is_pg_covered)
        cur_prot = sum(e.protein_g for e in matrix if not e.is_pg_covered)
        scalable_cost = sum(matrix[i].est_cost_inr for i in non_pg_cookable_indices)
        fixed_cost = sum(
            e.est_cost_inr for i, e in enumerate(matrix) if not e.is_pg_covered and i not in non_pg_cookable_indices
        )
        if cur_cal > 0 and (
            cur_cal < pg.remaining_weekly_calories_kcal * 0.92
            or (pg.remaining_weekly_protein_g > 0 and cur_prot < pg.remaining_weekly_protein_g * 0.95)
        ):
            desired_cal_scale = pg.remaining_weekly_calories_kcal / cur_cal
            # Keep protein inside target band (<= 105%) AND stay inside +10% weekly budget ceiling!
            max_prot_scale = (
                (pg.remaining_weekly_protein_g * PROTEIN_BAND_HIGH) / cur_prot
                if cur_prot > 0 and pg.remaining_weekly_protein_g > 0
                else 1.75
            )
            max_budget_scale = (
                ((intake.effective_weekly_budget * BUDGET_HIGH) - fixed_cost) / scalable_cost
                if scalable_cost > 0 and intake.effective_weekly_budget > 0
                else 1.75
            )
            desired_prot_scale = (
                (pg.remaining_weekly_protein_g * 1.0) / cur_prot
                if cur_prot > 0 and pg.remaining_weekly_protein_g > 0
                else 1.0
            )
            target_scale = max(desired_cal_scale, desired_prot_scale)
            # Enforce shared 250g/wk soya chunks cap during portion scaling
            cur_soya_g = sum(
                ing.qty_grams
                for idx in non_pg_cookable_indices
                for ing in matrix[idx].ingredients
                if not ing.is_essential and "soya" in ing.canonical_name.lower()
            )
            max_soya_scale = (250.0 / cur_soya_g) if cur_soya_g > 0 else 1.75
            scale_base = max(1.0, min(1.75, target_scale, max_prot_scale, max_budget_scale))
            scale_soya = max(1.0, min(scale_base, max_soya_scale))
            if scale_base > 1.03:
                for idx in non_pg_cookable_indices:
                    e = matrix[idx]
                    has_soya = any(
                        not ing.is_essential and "soya" in ing.canonical_name.lower()
                        for ing in e.ingredients
                    )
                    item_scale = scale_soya if has_soya else scale_base
                    if item_scale <= 1.03:
                        continue
                    scaled_ings = [
                        ing
                        if ing.is_essential
                        else ing.model_copy(
                            update={
                                "qty_grams": round(ing.qty_grams * item_scale, 1),
                                "unit_count": round(ing.unit_count * item_scale, 1) if ing.unit_count > 0 else 0.0,
                            }
                        )
                        for ing in e.ingredients
                    ]
                    matrix[idx] = e.model_copy(
                        update={
                            "calories_kcal": round(e.calories_kcal * item_scale, 1),
                            "protein_g": round(e.protein_g * item_scale, 1),
                            "fiber_g": round(e.fiber_g * item_scale, 1),
                            "carbs_g": round(e.carbs_g * item_scale, 1),
                            "fat_g": round(e.fat_g * item_scale, 1),
                            "est_cost_inr": round(e.est_cost_inr * item_scale, 2),
                            "ingredients": scaled_ings,
                        }
                    )
            # Show actual soya grams per meal in title (never hardcoded)
            for idx, e in enumerate(matrix):
                if e.is_pg_covered:
                    continue
                soya_meal_g = sum(
                    ing.qty_grams
                    for ing in e.ingredients
                    if not ing.is_essential and "soya" in ing.canonical_name.lower()
                )
                if soya_meal_g > 0 and "soya)" not in e.title.lower():
                    matrix[idx] = e.model_copy(
                        update={"title": f"{e.title} ({int(round(soya_meal_g))}g soya)"}
                    )

    # Step B: Rebalance weekly budget ±10% via recipe swaps ONLY if still over/under budget
    # (Skip forced "upgrade to waste money" when protein is already inside 95-105%!)
    post_scale_prot = sum(e.protein_g for e in matrix if not e.is_pg_covered)
    post_scale_cost = sum(e.est_cost_inr for e in matrix if not e.is_pg_covered)
    prot_already_met = (
        pg.remaining_weekly_protein_g > 0
        and post_scale_prot >= pg.remaining_weekly_protein_g * 0.94
        and post_scale_cost <= intake.effective_weekly_budget * BUDGET_HIGH
    )
    if prot_already_met:
        swaps_done = 0
        rebalance_status = (
            "balanced"
            if post_scale_cost >= intake.effective_weekly_budget * BUDGET_LOW
            else "below_band_protein_met"
        )
    else:
        matrix, swaps_done, rebalance_status = _rebalance_budget_by_swapping(
            matrix, compatible_by_slot, intake, pg
        )

    # Reverse-BOM aggregation + 5-tier partial-BOM recovery + live/mock SKU mapping + 3-tier macros
    matrix, bom_items, weekly_cart, monthly_cart, recovery_events, recovery_summary, rec_warnings = (
        _apply_partial_bom_recovery(matrix, catalog, intake, resolver)
    )
    warnings.extend(rec_warnings)
    bulk_bom = [b for b in bom_items if b.storage_kind == "bulk_shelf_stable"]
    perish_bom = [b for b in bom_items if b.storage_kind != "bulk_shelf_stable"]

    totals = _recompute_totals(matrix, pg, intake, bom_items, weekly_cart, monthly_cart)

    if not totals["fiber_floor_met"]:
        warnings.append(
            f"Fiber is {totals['total_weekly_fiber_g']:.0f}g/wk vs {totals['target_weekly_fiber_g']:.0f}g floor. "
            "Try swapping a meal for oats, ragi, sprouts, or dal khichdi."
        )

    floor_warning = _achievable_protein_warning(intake, pg, compatible_by_slot, totals, live_price_map)
    if floor_warning:
        warnings.append(floor_warning)

    wk_budget = intake.effective_weekly_budget
    rec_cost = totals["weekly_recipe_cost_inr"]
    if wk_budget > 0 and rec_cost > wk_budget * BUDGET_HIGH + 1.0:
        over_pct = round((rec_cost / wk_budget - 1.0) * 100)
        suggested_min = int(round(rec_cost / 50.0) * 50)
        warnings.append(
            f"Minimum viable budget alert: {total_non_pg_slots} meals cost ₹{round(rec_cost)}/wk meal value "
            f"vs your ₹{round(wk_budget)}/wk budget (+{over_pct}% over). "
            f"For full weekly coverage, raise budget to ~₹{suggested_min}/wk or mark Breakfast/Dinner as PG-covered."
        )

    return RecipePlan(
        plan_id=f"rplan_{uuid.uuid4().hex[:10]}",
        intake=intake,
        bmi_info=bmi_info,
        pg_baseline_macros=pg,
        meal_matrix=matrix,
        bom_items=bom_items,
        bulk_bom_items=bulk_bom,
        perishable_bom_items=perish_bom,
        cart_items=weekly_cart,
        monthly_cart_items=monthly_cart,
        weekly_budget_inr=intake.effective_weekly_budget,
        monthly_budget_inr=intake.effective_monthly_budget,
        rebalance_status=rebalance_status,
        swaps_performed=swaps_done,
        excluded_recipe_ids_by_slot=excl_map,
        recovery_events=recovery_events,
        recovery_summary=recovery_summary,
        queries_used=list(queries_used or []),
        ai_curated=ai_curated,
        warnings=warnings,
        **totals,
    )


def reroll_recipe_slot(
    existing_plan: RecipePlan,
    day: str,
    slot: MealSlot,
    catalog: list[CatalogItem],
    *,
    exclude_recipe_id: str | None = None,
    settings: Settings | None = None,
) -> RecipePlan:
    """Reroll a single non-PG (day, slot) cell and recompute the Reverse-BOM and totals."""
    target_idx = next(
        (i for i, e in enumerate(existing_plan.meal_matrix) if e.day.lower() == day.lower() and e.slot == slot),
        None,
    )
    if target_idx is None:
        raise ValueError(f"Slot '{day} {slot}' not found in meal matrix.")

    current = existing_plan.meal_matrix[target_idx]
    if current.is_pg_covered:
        raise ValueError(f"Cannot reroll PG-covered slot '{day} {slot}'.")

    slot_key = f"{current.day}:{slot}"
    excl_map = {k: list(v) for k, v in existing_plan.excluded_recipe_ids_by_slot.items()}
    excl_list = excl_map.get(slot_key, [])
    drop_id = exclude_recipe_id or current.recipe_id
    if drop_id not in excl_list:
        excl_list.append(drop_id)
    excl_map[slot_key] = excl_list

    pool = [r for r in RECIPE_LIBRARY if r.slot == slot and _recipe_compatible(r, existing_plan.intake)]
    candidates = [r for r in pool if r.recipe_id not in excl_list]
    if not candidates:
        # Reset cycle when all alternatives tried
        excl_map[slot_key] = [current.recipe_id]
        candidates = [r for r in pool if r.recipe_id != current.recipe_id] or pool

    if not candidates:
        return existing_plan

    pg = existing_plan.pg_baseline_macros
    non_pg_slots = sum(1 for e in existing_plan.meal_matrix if not e.is_pg_covered)
    chosen = max(
        candidates,
        key=lambda r: _recipe_score(
            r,
            per_slot_cal_target=pg.remaining_weekly_calories_kcal / max(1, non_pg_slots),
            per_slot_prot_target=pg.remaining_weekly_protein_g / max(1, non_pg_slots),
            per_slot_cost_target=existing_plan.weekly_budget_inr / max(1, non_pg_slots),
            remaining_fiber_gap=max(0.0, existing_plan.target_weekly_fiber_g - existing_plan.total_weekly_fiber_g + current.fiber_g),
            remaining_slots=1,
            cum_protein=max(0.0, existing_plan.recipe_weekly_protein_g - current.protein_g),
            target_weekly_protein=pg.remaining_weekly_protein_g,
            cum_calories=max(0.0, existing_plan.recipe_weekly_calories_kcal - current.calories_kcal),
            target_weekly_calories=pg.remaining_weekly_calories_kcal,
            used_counts={e.recipe_id: 1 for e in existing_plan.meal_matrix if not e.is_pg_covered},
            seen_buckets=set(),
        ),
    )

    updated_matrix = list(existing_plan.meal_matrix)
    updated_matrix[target_idx] = _recipe_to_entry(current.day, current.day_index, slot, chosen)

    resolver = NutritionResolver(settings)
    updated_matrix, bom_items, weekly_cart, monthly_cart, recovery_events, recovery_summary, rec_warnings = (
        _apply_partial_bom_recovery(
            updated_matrix,
            catalog,
            existing_plan.intake,
            resolver,
            excluded_by_slot=excl_map,
            pg_provided_staples=pg.provided_staples,
        )
    )
    totals = _recompute_totals(updated_matrix, pg, existing_plan.intake, bom_items, weekly_cart, monthly_cart)

    return existing_plan.model_copy(
        update={
            "plan_id": f"rplan_{uuid.uuid4().hex[:10]}",
            "meal_matrix": updated_matrix,
            "bom_items": bom_items,
            "bulk_bom_items": [b for b in bom_items if b.storage_kind == "bulk_shelf_stable"],
            "perishable_bom_items": [b for b in bom_items if b.storage_kind != "bulk_shelf_stable"],
            "cart_items": weekly_cart,
            "monthly_cart_items": monthly_cart,
            "excluded_recipe_ids_by_slot": excl_map,
            "recovery_events": recovery_events,
            "recovery_summary": recovery_summary,
            "warnings": [*existing_plan.warnings, *rec_warnings],
            "swaps_performed": existing_plan.swaps_performed + 1,
            **totals,
        }
    )


def extract_bom_queries(plan: RecipePlan) -> tuple[list[str], list[str]]:
    """Extract the exact unique Instamart and Food live MCP search queries needed by a RecipePlan."""
    im_queries: list[str] = []
    food_queries: list[str] = []
    seen_im: set[str] = set()
    seen_food: set[str] = set()

    for entry in plan.meal_matrix:
        if entry.is_pg_covered:
            continue
        for ing in entry.ingredients:
            q = (ing.search_query or ing.canonical_name).strip().lower()
            if not q:
                continue
            if ing.storage_kind == "food_topup":
                if q not in seen_food:
                    seen_food.add(q)
                    food_queries.append(q)
            else:
                if q not in seen_im:
                    seen_im.add(q)
                    im_queries.append(q)

    # Guarantee essentials are queried whenever cooking is enabled
    if _has_cooking_capability(plan.intake.appliances, plan.intake.max_cook_minutes_per_day):
        for essential_q in ("salt", "cooking oil"):
            if not any(essential_q in q for q in seen_im):
                seen_im.add(essential_q)
                im_queries.append(essential_q)

    return im_queries, food_queries


def resolve_recipe_plan_skus(
    plan: RecipePlan,
    catalog: list[CatalogItem],
    *,
    settings: Settings | None = None,
    queries_used: list[str] | None = None,
    ai_curated: bool = False,
) -> RecipePlan:
    """Resolve live/mock Instamart & Food SKUs with 5-tier partial-BOM recovery."""
    resolver = NutritionResolver(settings)
    updated_matrix, bom_items, weekly_cart, monthly_cart, recovery_events, recovery_summary, rec_warnings = (
        _apply_partial_bom_recovery(
            plan.meal_matrix,
            catalog,
            plan.intake,
            resolver,
            excluded_by_slot=plan.excluded_recipe_ids_by_slot,
            pg_provided_staples=plan.pg_baseline_macros.provided_staples,
        )
    )
    totals = _recompute_totals(
        updated_matrix, plan.pg_baseline_macros, plan.intake, bom_items, weekly_cart, monthly_cart
    )
    _RECALC_ALWAYS_PREFIXES = (
        "You need at home: ",
        "PG nutrition is an assumption",
        "Protein is ",
        "Calories are ",
        "Fiber is ",
        "Real cart total ",
        "Already provided by PG ",
        "Custom PG plan: ",
    )
    _RECALC_WITH_CATALOG_PREFIXES = (
        "Swiggy MCP returned 0 live SKUs",
        "Protected cooking essential",
        *_RECALC_ALWAYS_PREFIXES,
    )
    active_strip_prefixes = _RECALC_WITH_CATALOG_PREFIXES if catalog else _RECALC_ALWAYS_PREFIXES
    prior_warnings = [
        w
        for w in plan.warnings
        if not any(w.startswith(prefix) for prefix in active_strip_prefixes)
    ]
    filtered_rec_warnings = [
        w for w in rec_warnings if "Protected cooking essential" not in w
    ]
    # Demo & safety guardrails: warn if protein/calories/fiber < threshold or cart > hard budget
    extra_warnings: list[str] = []
    if any(b.is_essential for b in bom_items):
        extra_warnings.append("You need at home: salt, oil, turmeric/masala")
    if plan.pg_baseline_macros.preset == "breakfast_and_dinner":
        extra_warnings.append(
            "PG nutrition is an assumption (about 40 g protein and 1,150 kcal a day)."
        )
    prot_pct = float(totals.get("protein_pct") or 0.0)
    cal_pct = float(totals.get("calories_pct") or 0.0)
    if prot_pct < 90.0:
        extra_warnings.append(f"Protein is {prot_pct:.1f}% of target (below 90% floor).")
    if cal_pct < 90.0:
        extra_warnings.append(f"Calories are {cal_pct:.1f}% of target (below 90% floor).")
    if not totals.get("fiber_floor_met", True) and float(totals.get("target_weekly_fiber_g") or 0.0) > 0:
        extra_warnings.append(
            f"Fiber is {totals['total_weekly_fiber_g']:.0f}g/wk vs {totals['target_weekly_fiber_g']:.0f}g floor. "
            "Try swapping a meal for oats, ragi, sprouts, or dal khichdi."
        )
    wk_cart_total = round(sum(i.total_price_inr for i in weekly_cart), 2)
    if plan.weekly_budget_inr > 0 and wk_cart_total > plan.weekly_budget_inr + 0.01:
        extra_warnings.append(
            f"Real cart total ₹{wk_cart_total:.0f} exceeds ₹{plan.weekly_budget_inr:.0f} hard budget cap."
        )
    pg_skipped = [
        b.canonical_name
        for b in bom_items
        if "Provided by PG menu" in (b.recovery_note or "")
    ]
    if pg_skipped:
        extra_warnings.append(
            f"Already provided by PG (skipped in cart): {', '.join(pg_skipped)}."
        )
    elif plan.pg_baseline_macros.preset == "custom" and (plan.pg_baseline_macros.notes or "").strip():
        extra_warnings.append(
            f"Custom PG plan: {plan.pg_baseline_macros.notes.strip()}"
        )
    merged_warnings = list(dict.fromkeys([*prior_warnings, *filtered_rec_warnings, *extra_warnings]))
    return plan.model_copy(
        update={
            "meal_matrix": updated_matrix,
            "bom_items": bom_items,
            "bulk_bom_items": [b for b in bom_items if b.storage_kind == "bulk_shelf_stable"],
            "perishable_bom_items": [b for b in bom_items if b.storage_kind != "bulk_shelf_stable"],
            "cart_items": weekly_cart,
            "monthly_cart_items": monthly_cart,
            "recovery_events": recovery_events,
            "recovery_summary": recovery_summary,
            "warnings": merged_warnings,
            "queries_used": list(queries_used if queries_used is not None else plan.queries_used),
            "ai_curated": ai_curated,
            **totals,
        }
    )


def build_cart_preview(
    plan: RecipePlan,
    *,
    horizon: Literal["weekly", "monthly"] = "weekly",
    address_id: str | None = None,
    essential_quantities: dict[str, int] | None = None,
) -> CartPreviewResponse:
    """Build recipe -> SKU mapping preview with optional pantry essentials (`qty=0` by default)."""
    ess_qty_map = essential_quantities or {}
    base_items = plan.monthly_cart_items if horizon == "monthly" else plan.cart_items
    budget = plan.monthly_budget_inr if horizon == "monthly" else plan.weekly_budget_inr

    # Exclude any essential from base_items first so caller's essential_quantities is authoritative
    essential_sku_ids = {
        b.matched_sku.item_id for b in plan.bom_items if b.is_essential and b.matched_sku is not None
    }
    items: list[PlanItem] = [i for i in base_items if i.item_id not in essential_sku_ids]

    mappings: list[RecipeSKUMapping] = []
    in_stock = 0
    substituted = 0
    out_of_stock = 0
    unmatched = 0

    for bom in plan.bom_items:
        sku_for_horizon = bom.matched_sku
        if bom.is_essential:
            req_qty = max(0, int(ess_qty_map.get(bom.bom_id, 0) or 0))
            if sku_for_horizon and req_qty > 0 and sku_for_horizon.in_stock:
                sku_for_horizon = sku_for_horizon.model_copy(
                    update={
                        "quantity": req_qty,
                        "total_price_inr": round(sku_for_horizon.unit_price_inr * req_qty, 2),
                        "total_protein_g": round(sku_for_horizon.protein_g_per_unit * req_qty, 1),
                        "total_calories_kcal": round(sku_for_horizon.calories_kcal_per_unit * req_qty, 1),
                    }
                )
                items.append(sku_for_horizon)
            elif sku_for_horizon:
                # Keep SKU preview data with quantity=0 ("in pantry, not counted in budget")
                sku_for_horizon = sku_for_horizon.model_copy(
                    update={
                        "quantity": 0,
                        "total_price_inr": 0.0,
                        "total_protein_g": 0.0,
                        "total_calories_kcal": 0.0,
                    }
                )
        elif sku_for_horizon and horizon == "monthly":
            sku_for_horizon = sku_for_horizon.model_copy(
                update={
                    "quantity": bom.monthly_packs,
                    "total_price_inr": round(sku_for_horizon.unit_price_inr * bom.monthly_packs, 2),
                    "total_protein_g": round(sku_for_horizon.protein_g_per_unit * bom.monthly_packs, 1),
                    "total_calories_kcal": round(sku_for_horizon.calories_kcal_per_unit * bom.monthly_packs, 1),
                }
            )
        if bom.stock_status == "in_stock":
            in_stock += 1
        elif bom.stock_status == "substituted":
            substituted += 1
        elif bom.stock_status == "out_of_stock":
            out_of_stock += 1
        else:
            unmatched += 1

        reason = (
            "Optional pantry essential (tap + to include in cart & budget)"
            if bom.is_essential
            else f"Used in {len(bom.recipe_refs)} recipe(s)"
        )
        mappings.append(
            RecipeSKUMapping(
                bom_id=bom.bom_id,
                ingredient_name=bom.canonical_name,
                recipe_refs=bom.recipe_refs,
                storage_kind=bom.storage_kind,
                is_essential=bom.is_essential,
                role=bom.role,
                recovery_status=bom.recovery_status,
                original_ingredient=bom.original_ingredient,
                stock_status=bom.stock_status,
                sku=sku_for_horizon,
                swap_suggestion=bom.swap_suggestion,
                reason=reason,
            )
        )

    total_cost = round(sum(i.total_price_inr for i in items), 2)
    return CartPreviewResponse(
        plan_id=plan.plan_id,
        address_id=address_id or plan.intake.address_id or plan.intake.addressId,
        horizon=horizon,
        mappings=mappings,
        items=items,
        total_cost_inr=total_cost,
        budget_inr=budget,
        within_budget_tolerance=(budget * BUDGET_LOW - 0.01) <= total_cost <= (budget * BUDGET_HIGH + 0.01),
        instamart_count=sum(1 for i in items if i.source == "instamart"),
        food_count=sum(1 for i in items if i.source == "food"),
        in_stock_count=in_stock,
        substituted_count=substituted,
        out_of_stock_count=out_of_stock,
        unmatched_count=unmatched,
        recovery_summary=dict(plan.recovery_summary) if plan.recovery_summary else summarize_recovery(plan.bom_items, plan.recovery_events),
        recovery_events=list(plan.recovery_events),
        order_placed=False,
    )
