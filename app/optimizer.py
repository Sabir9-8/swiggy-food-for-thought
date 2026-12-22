"""Dual-horizon (28-day monthly-first -> 4-week split + 7-day legacy) cart optimizer."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field

from app.mcp_client import _has_cooking_capability
from app.models import (
    CartPlan,
    CatalogItem,
    CategoryDiversity,
    PlanItem,
    StudentIntake,
    WeeklyOrderSlice,
)
from app.pg_offsets import compute_pg_offsets
from app.taxonomy import (
    DAIRY_REGEX,
    EGG_REGEX,
    FISH_REGEX,
    FRUIT_REGEX,
    GRAIN_REGEX,
    JAIN_FORBIDDEN_REGEX,
    MEAT_REGEX,
    NON_FOOD_REGEX,
    OIL_FREE_CLAIM_REGEX,
    PANTRY_SEASONING_REGEX,
    RAW_MEAT_FISH_REGEX,
    SOYA_ITEM_REGEX,
    SPREAD_NUT_REGEX,
    VEGGIE_REGEX,
    count_egg_units,
    get_human_caps,
    has_egg_reference,
    normalize_protein_bucket,
    text_matches_allergen,
)

# Protein target bands
MONTHLY_PROTEIN_LOW = 0.95
MONTHLY_PROTEIN_HIGH = 1.05
WEEKLY_PROTEIN_LOW = 0.90
WEEKLY_PROTEIN_HIGH = 1.08

# Budget tolerance band
BUDGET_LOW_FACTOR = 0.90
BUDGET_HIGH_FACTOR = 1.10

# Diversity multipliers
NEW_PROTEIN_BUCKET_BOOST = 1.45
NEW_CATEGORY_GROUP_BOOST = 1.28


@dataclass(slots=True)
class HorizonSolution:
    horizon_days: int
    items: list[PlanItem]
    total_cost_inr: float
    budget_inr: float
    within_budget_tolerance: bool
    below_band_after_rebalance: bool
    total_protein_g: float
    total_calories_kcal: float
    protein_target_g: float
    calories_target_kcal: float
    protein_pct: float
    calories_pct: float
    macro_status: str
    warnings: list[str] = field(default_factory=list)


def _is_egg_sku(item: CatalogItem) -> bool:
    return (
        item.source == "instamart"
        and (item.protein_bucket == "eggs" or has_egg_reference(item.name))
    )


def _egg_units_per_pack(item: CatalogItem) -> int:
    if not has_egg_reference(f"{item.name} {item.pack_size_text}"):
        return 0
    if item.unit_count > 1:
        return item.unit_count
    return max(1, count_egg_units(item.name, item.pack_size_text))


def _is_soya_sku(item: CatalogItem) -> bool:
    return bool(SOYA_ITEM_REGEX.search(item.name))


def _is_raw_meat_fish(item: CatalogItem) -> bool:
    return item.is_raw_sku and bool(RAW_MEAT_FISH_REGEX.search(item.name))


def _is_spread_or_nut(item: CatalogItem) -> bool:
    return item.category_group == "spreads" or bool(SPREAD_NUT_REGEX.search(item.name))


def _is_pantry_seasoning(item: CatalogItem) -> bool:
    return item.category_group == "pantry_seasoning" or bool(PANTRY_SEASONING_REGEX.search(item.name))


def _is_salt(item: CatalogItem) -> bool:
    low = item.name.lower()
    return ("salt" in low or "namak" in low) and _is_pantry_seasoning(item)


def _is_cooking_fat(item: CatalogItem) -> bool:
    # Strip claims like "No Palm Oil" so chips/snacks NEVER match as cooking oil!
    cleaned = OIL_FREE_CLAIM_REGEX.sub(" ", item.name or "").lower()
    if _is_dairy_dessert_or_junk(item):
        return False
    return (
        any(
            tok in cleaned
            for tok in (
                "cooking oil",
                "sunflower oil",
                "mustard oil",
                "olive oil",
                "soyabean oil",
                "soybean oil",
                "groundnut oil",
                "rice bran oil",
                "refined oil",
                "kachi ghani",
                "oil",
                "butter",
                "ghee",
            )
        )
        and _is_pantry_seasoning(item)
    )


def _is_dal_or_pulse(item: CatalogItem) -> bool:
    low = item.name.lower()
    return any(tok in low for tok in ("dal", "lentil", "rajma", "chole", "kabuli", "moong", "toor", "arhar", "urad", "masoor", "chana")) and not any(tok in low for tok in ("roasted chana", "bhuna chana", "khichdi", "besan", "chips", "mixture", "namkeen"))


def _is_bread(item: CatalogItem) -> bool:
    low = item.name.lower()
    return any(tok in low for tok in ("bread", "pav", "bun", "toast", "rusk")) and item.source == "instamart"


def _is_rice_or_grain(item: CatalogItem) -> bool:
    low = item.name.lower()
    return item.category_group == "grains" and not _is_bread(item)


def _is_processed_meat(item: CatalogItem) -> bool:
    low = item.name.lower()
    return any(tok in low for tok in ("nugget", "sausage", "salami", "burger", "patty", "popcorn", "seekh", "momos", "strip", "wing"))


def _is_dairy_dessert_or_junk(item: CatalogItem) -> bool:
    low = item.name.lower()
    return any(tok in low for tok in ("chips", "namkeen", "bhujia", "mixture", "amrakhand", "shrikhand", "ice cream", "dessert", "sweet", "candy", "chocolate", "cookie", "biscuit", "cake", "pastry", "fruit yogurt", "flavoured", "flavored", "lassi"))


def _is_milk_or_curd(item: CatalogItem) -> bool:
    low = item.name.lower()
    return item.category_group == "dairy" and any(tok in low for tok in ("milk", "curd", "dahi", "yogurt", "yoghurt")) and not _is_dairy_dessert_or_junk(item)


def _is_paneer_or_tofu(item: CatalogItem) -> bool:
    low = item.name.lower()
    return ("paneer" in low or "tofu" in low) and item.source == "instamart"


def _is_low_protein_filler(item: CatalogItem) -> bool:
    """True for zero/low-protein pantry fillers eligible during high-protein budget floor repair."""
    if item.protein_bucket in {"eggs", "meat", "fish", "supplement"}:
        return False
    if _is_soya_sku(item):
        return False
    if item.protein_g <= 0.1:
        return True
    # Strict filter: vegetables, fruits, seasonings, low-protein snacks, or low protein-per-calorie grains
    protein_per_100kcal = (item.protein_g / max(item.calories_kcal, 1.0)) * 100.0
    is_filler_category = (
        item.category_group in {"vegetables", "fruits", "pantry_seasoning", "grains", "snacks"}
        or bool(VEGGIE_REGEX.search(item.name))
        or bool(FRUIT_REGEX.search(item.name))
        or bool(GRAIN_REGEX.search(item.name))
    )
    return is_filler_category and (item.protein_g <= 20.0 and protein_per_100kcal <= 6.5)


def _item_compatible(item: CatalogItem, intake: StudentIntake, excluded_ids: set[str]) -> bool:
    if not item.in_stock:
        return False
    if item.item_id in excluded_ids:
        return False
    if item.source == "food" and not intake.allow_food_topup:
        return False
    # Never include non-food kitchenware (e.g., "Hung Curd Maker Strainer")
    if item.source == "instamart" and NON_FOOD_REGEX.search(item.name):
        return False
    # Never include junk snacks/chips/desserts
    if _is_dairy_dessert_or_junk(item):
        return False

    combined_text = f"{item.name} {item.brand} {' '.join(item.aliases)}".strip()

    # Diet hard filters (strictly word-boundary regexes + diet_tags)
    diet = intake.diet
    tags = {t.lower() for t in item.diet_tags}
    if diet == "veg":
        if EGG_REGEX.search(combined_text) or MEAT_REGEX.search(combined_text) or FISH_REGEX.search(combined_text):
            return False
        if tags and "veg" not in tags:
            return False
    elif diet == "jain":
        if JAIN_FORBIDDEN_REGEX.search(combined_text):
            return False
        if tags and "jain" not in tags:
            return False
    elif diet == "vegan":
        if (
            EGG_REGEX.search(combined_text)
            or MEAT_REGEX.search(combined_text)
            or FISH_REGEX.search(combined_text)
            or DAIRY_REGEX.search(combined_text)
        ):
            return False
        if tags and "vegan" not in tags:
            return False
    elif diet == "egg":
        if MEAT_REGEX.search(combined_text) or FISH_REGEX.search(combined_text):
            return False
        if tags and "egg" not in tags:
            return False

    # Allergy hard filters (explicit allergens + word-boundary regexes)
    item_allergens = {a.lower() for a in item.allergens}
    for allergy in intake.allergies:
        al = allergy.strip().lower()
        if not al:
            continue
        if al in item_allergens:
            return False
        if al in {"lactose", "milk"} and "dairy" in item_allergens:
            return False
        if al == "eggs" and "egg" in item_allergens:
            return False
        if al == "egg" and "eggs" in item_allergens:
            return False
        if al == "soya" and "soy" in item_allergens:
            return False
        if al == "peanuts" and "peanut" in item_allergens:
            return False
        if al == "wheat" and "gluten" in item_allergens:
            return False
        if al == "seafood" and ("fish" in item_allergens or "shellfish" in item_allergens):
            return False
        if text_matches_allergen(combined_text, al):
            return False

    # Appliance hard filter
    available = {a.lower() for a in intake.appliances}
    # If user has induction/stove/gas, also treat pan/pot as usable ONLY if actually listed
    for req in item.required_appliances:
        if req.lower() not in available:
            return False

    # Cook-time hard filter (decoupled per-meal active cook minutes)
    if item.active_cook_minutes > intake.max_cook_minutes_per_day:
        return False

    return True


def _item_max_qty(item: CatalogItem, *, horizon_days: int) -> int:
    is_monthly = horizon_days >= 28
    caps = get_human_caps(horizon_days=horizon_days)
    if _is_pantry_seasoning(item):
        return 1
    if _is_dairy_dessert_or_junk(item):
        return 1
    if _is_egg_sku(item):
        units = max(1, _egg_units_per_pack(item))
        return max(1, int(caps.eggs_units) // units)
    if _is_soya_sku(item):
        grams = item.pack_grams if item.pack_grams > 0 else 200.0
        return max(1, min(caps.soya_packs, int(caps.soya_grams // grams)))
    if _is_dal_or_pulse(item):
        grams = item.pack_grams if item.pack_grams > 0 else 500.0
        return max(1, min(caps.dal_packs, int(caps.dal_grams // grams)))
    if _is_bread(item):
        return 3 if is_monthly else 1
    if _is_rice_or_grain(item):
        grams = item.pack_grams if item.pack_grams > 0 else 500.0
        gram_cap = 3000.0 if is_monthly else 1000.0
        pack_cap = 3 if is_monthly else 1
        return max(1, min(pack_cap, int(gram_cap // grams)))
    if _is_processed_meat(item):
        return 2 if is_monthly else 1
    if _is_raw_meat_fish(item):
        if is_monthly:
            return 4 if item.pack_grams >= 900 else 6
        return 2 if item.pack_grams >= 400 else 3
    if _is_spread_or_nut(item):
        if is_monthly:
            return 2 if item.pack_grams >= 300 else 4
        return 1
    if item.protein_bucket == "supplement":
        return 2 if is_monthly else 1
    if item.source == "food":
        return 8 if is_monthly else 2
    if item.category_group in {"vegetables", "fruits", "dairy"}:
        return 6 if is_monthly else 2
    return 4 if is_monthly else 2


def _global_cap_ok(
    item: CatalogItem,
    counts: dict[str, int],
    catalog_map: dict[str, CatalogItem],
    *,
    horizon_days: int,
) -> bool:
    is_monthly = horizon_days >= 28
    # Never allow non-food kitchenware or junk snacks/chips/amrakhand in any horizon
    if item.source == "instamart" and NON_FOOD_REGEX.search(item.name):
        return False
    if _is_dairy_dessert_or_junk(item):
        return False
    caps = get_human_caps(horizon_days=horizon_days)
    if _is_egg_sku(item):
        max_eggs = int(caps.eggs_units)
        current_eggs = sum(
            _egg_units_per_pack(catalog_map[iid]) * qty
            for iid, qty in counts.items()
            if _is_egg_sku(catalog_map[iid])
        )
        if current_eggs + _egg_units_per_pack(item) > max_eggs:
            return False
    if _is_soya_sku(item):
        max_grams = caps.soya_grams
        max_packs = caps.soya_packs
        current_packs = sum(qty for iid, qty in counts.items() if _is_soya_sku(catalog_map[iid]))
        current_grams = sum(
            (catalog_map[iid].pack_grams or 200.0) * qty
            for iid, qty in counts.items()
            if _is_soya_sku(catalog_map[iid])
        )
        add_grams = item.pack_grams or 200.0
        if current_packs + 1 > max_packs or current_grams + add_grams > max_grams + 1e-6:
            return False
    if _is_raw_meat_fish(item):
        current_meat_grams = sum(
            (catalog_map[iid].pack_grams or 500.0) * qty
            for iid, qty in counts.items()
            if _is_raw_meat_fish(catalog_map[iid])
        )
        add_grams = item.pack_grams or 500.0
        if current_meat_grams + add_grams > caps.meat_fish_grams + 1e-6:
            return False
    if _is_dal_or_pulse(item):
        # Global cap across ALL brands of dal/pulses (never 14 kg of moong dal!)
        max_grams = caps.dal_grams
        max_packs = caps.dal_packs
        current_packs = sum(qty for iid, qty in counts.items() if _is_dal_or_pulse(catalog_map[iid]))
        current_grams = sum(
            (catalog_map[iid].pack_grams or 500.0) * qty
            for iid, qty in counts.items()
            if _is_dal_or_pulse(catalog_map[iid])
        )
        add_grams = item.pack_grams or 500.0
        if current_packs + 1 > max_packs or current_grams + add_grams > max_grams + 1e-6:
            return False
    if _is_bread(item):
        # Global cap across ALL brands of bread (never 11 loaves!)
        max_packs = 3 if is_monthly else 1
        current_packs = sum(qty for iid, qty in counts.items() if _is_bread(catalog_map[iid]))
        if current_packs + 1 > max_packs:
            return False
    if _is_rice_or_grain(item):
        max_grams = 3000.0 if is_monthly else 1000.0
        current_grams = sum(
            (catalog_map[iid].pack_grams or 500.0) * qty
            for iid, qty in counts.items()
            if _is_rice_or_grain(catalog_map[iid])
        )
        add_grams = item.pack_grams or 500.0
        if current_grams + add_grams > max_grams + 1e-6:
            return False
    if _is_processed_meat(item):
        max_packs = 2 if is_monthly else 1
        current_packs = sum(qty for iid, qty in counts.items() if _is_processed_meat(catalog_map[iid]))
        if current_packs + 1 > max_packs:
            return False
    if _is_raw_meat_fish(item) and not _is_processed_meat(item):
        max_grams = 3000.0 if is_monthly else 1000.0
        current_grams = sum(
            (catalog_map[iid].pack_grams or 500.0) * qty
            for iid, qty in counts.items()
            if _is_raw_meat_fish(catalog_map[iid]) and not _is_processed_meat(catalog_map[iid])
        )
        add_grams = item.pack_grams or 500.0
        if current_grams + add_grams > max_grams + 1e-6:
            return False
    if _is_paneer_or_tofu(item):
        max_grams = 1600.0 if is_monthly else 400.0
        current_grams = sum(
            (catalog_map[iid].pack_grams or 200.0) * qty
            for iid, qty in counts.items()
            if _is_paneer_or_tofu(catalog_map[iid])
        )
        add_grams = item.pack_grams or 200.0
        if current_grams + add_grams > max_grams + 1e-6:
            return False
    if _is_milk_or_curd(item):
        max_grams = 6000.0 if is_monthly else 1500.0
        current_grams = sum(
            (catalog_map[iid].pack_grams or 500.0) * qty
            for iid, qty in counts.items()
            if _is_milk_or_curd(catalog_map[iid])
        )
        add_grams = item.pack_grams or 500.0
        if current_grams + add_grams > max_grams + 1e-6:
            return False
    if _is_salt(item):
        if any(_is_salt(catalog_map[iid]) and qty > 0 for iid, qty in counts.items()):
            return False
    if _is_cooking_fat(item):
        # Allow at most 1 cooking oil/ghee/butter SKU globally (never 15 litres of oil!)
        if any(_is_cooking_fat(catalog_map[iid]) and qty > 0 for iid, qty in counts.items()):
            return False
    return True


def _marginal_score(
    item: CatalogItem,
    *,
    horizon_days: int,
    current_protein: float,
    current_calories: float,
    target_protein: float,
    target_calories: float,
    seen_buckets: set[str],
    seen_categories: set[str],
    current_qty: int,
    remaining_budget: float,
) -> float:
    """Compute marginal value-per-rupee score for adding 1 pack of `item`.

    NOTE: `horizon_days` is a REQUIRED keyword-only argument (never defaults to 28!).
    """
    if horizon_days <= 0:
        raise ValueError("horizon_days must be positive.")
    if item.price_inr <= 0 or item.price_inr > remaining_budget + 1e-6:
        return -1.0

    # Horizon-specific protein band ceiling
    band_high = MONTHLY_PROTEIN_HIGH if horizon_days >= 28 else WEEKLY_PROTEIN_HIGH
    safe_target_p = max(target_protein, 1.0)
    safe_target_c = max(target_calories, 1.0)

    p_ratio = current_protein / safe_target_p
    c_ratio = current_calories / safe_target_c

    # Protein gain with steep diminishing returns above 105% (or band_high)
    p_gap = max(0.0, safe_target_p - current_protein)
    c_gap = max(0.0, safe_target_c - current_calories)

    if p_ratio < 0.95:
        p_weight = 3.2
    elif p_ratio < band_high:
        p_weight = 1.6
    else:
        # Steep overshoot penalty above 105%
        p_weight = 0.08

    # Prefer items that help fill remaining protein gap without huge overshoot
    projected_p_ratio = (current_protein + item.protein_g) / safe_target_p
    overshoot_penalty = 1.0
    if item.protein_g > 5.0 and projected_p_ratio > band_high:
        excess = projected_p_ratio - max(p_ratio, band_high)
        overshoot_penalty = max(0.08, 1.0 - excess * 4.0)

    p_contrib = (min(item.protein_g, p_gap + 0.08 * safe_target_p) / safe_target_p) * 100.0 * p_weight
    c_contrib = (min(item.calories_kcal, c_gap + 0.15 * safe_target_c) / safe_target_c) * 100.0 * (
        1.1 if c_ratio < 0.95 else 0.25
    )

    # Small nutritional/produce baseline bonus so vegetables & fruits earn a slot for real students
    variety_bonus = 0.0
    if item.category_group in {"vegetables", "fruits"} and current_qty == 0:
        variety_bonus = 6.0 if p_ratio >= 0.75 else 2.2
    elif item.category_group == "grains" and current_qty == 0 and c_ratio < 0.90:
        variety_bonus = 3.5

    raw_score = (p_contrib + c_contrib + variety_bonus) * overshoot_penalty

    # Diversity boosts
    bucket = normalize_protein_bucket(item.protein_bucket)
    if bucket not in seen_buckets and item.protein_g >= 8.0:
        raw_score *= NEW_PROTEIN_BUCKET_BOOST
    if item.category_group not in seen_categories:
        raw_score *= NEW_CATEGORY_GROUP_BOOST

    # Mild repeat dampening so baskets stay varied
    repeat_damp = 1.0 / (1.0 + 0.35 * current_qty)
    # Slight preference for shelf-stable staples during monthly planning
    horizon_factor = 1.08 if (horizon_days >= 28 and item.storage_kind == "bulk_shelf_stable") else 1.0
    # Slight preference for Instamart cost efficiency over food topups unless variety needed
    source_factor = 0.85 if (item.source == "food" and p_ratio >= 0.80) else 1.0

    return (raw_score * repeat_damp * horizon_factor * source_factor) / item.price_inr


def _to_plan_item(item: CatalogItem, qty: int, reason: str = "") -> PlanItem:
    return PlanItem(
        item_id=item.item_id,
        name=item.name,
        source=item.source,
        quantity=qty,
        unit_price_inr=round(item.price_inr, 2),
        total_price_inr=round(item.price_inr * qty, 2),
        pack_size_text=item.pack_size_text,
        pack_grams=item.pack_grams,
        storage_kind=item.storage_kind,
        protein_bucket=normalize_protein_bucket(item.protein_bucket),
        category_group=item.category_group,
        active_cook_minutes=item.active_cook_minutes,
        in_stock=item.in_stock,
        step_multiple=max(1, item.step_multiple),
        restaurant_name=item.restaurant_name,
        protein_g_per_unit=round(item.protein_g, 2),
        calories_kcal_per_unit=round(item.calories_kcal, 2),
        carbs_g_per_unit=round(item.carbs_g, 2),
        fat_g_per_unit=round(item.fat_g, 2),
        total_protein_g=round(item.protein_g * qty, 1),
        total_calories_kcal=round(item.calories_kcal * qty, 1),
        nutrition_source=item.nutrition_source,
        reason=reason,
        spin_id=item.spin_id,
        sku_id=item.sku_id,
        menu_item_id=item.menu_item_id,
        restaurant_id=item.restaurant_id,
        image_url=item.image_url,
        mrp_inr=item.mrp_inr,
        rating=item.rating,
        delivery_time=item.delivery_time,
    )


def _solve_horizon(
    candidates: list[CatalogItem],
    intake: StudentIntake,
    *,
    horizon_days: int,
    budget_inr: float,
    target_protein_g: float,
    target_calories_kcal: float,
) -> HorizonSolution:
    """Solve one horizon (28-day monthly or 7-day weekly). `horizon_days` is REQUIRED keyword-only."""
    warnings: list[str] = []
    if budget_inr <= 0 or not candidates:
        return HorizonSolution(
            horizon_days=horizon_days,
            items=[],
            total_cost_inr=0.0,
            budget_inr=round(budget_inr, 2),
            within_budget_tolerance=budget_inr <= 0,
            below_band_after_rebalance=budget_inr > 0,
            total_protein_g=0.0,
            total_calories_kcal=0.0,
            protein_target_g=round(target_protein_g, 1),
            calories_target_kcal=round(target_calories_kcal, 1),
            protein_pct=0.0,
            calories_pct=0.0,
            macro_status="under_target",
            warnings=["No compatible in-stock items available for this profile."],
        )

    catalog_map = {c.item_id: c for c in candidates}
    budget_min = budget_inr * BUDGET_LOW_FACTOR
    budget_max = budget_inr * BUDGET_HIGH_FACTOR
    protein_band_low = MONTHLY_PROTEIN_LOW if horizon_days >= 28 else WEEKLY_PROTEIN_LOW
    protein_band_high = MONTHLY_PROTEIN_HIGH if horizon_days >= 28 else WEEKLY_PROTEIN_HIGH

    counts: dict[str, int] = {}
    reasons: dict[str, str] = {}
    total_cost = 0.0
    total_protein = 0.0
    total_calories = 0.0
    seen_buckets: set[str] = set()
    seen_categories: set[str] = set()

    def _add(item: CatalogItem, reason: str) -> None:
        nonlocal total_cost, total_protein, total_calories
        counts[item.item_id] = counts.get(item.item_id, 0) + 1
        reasons.setdefault(item.item_id, reason)
        total_cost += item.price_inr
        total_protein += item.protein_g
        total_calories += item.calories_kcal
        seen_buckets.add(normalize_protein_bucket(item.protein_bucket))
        seen_categories.add(item.category_group)

    def _remove(item: CatalogItem) -> None:
        nonlocal total_cost, total_protein, total_calories
        if counts.get(item.item_id, 0) <= 0:
            return
        counts[item.item_id] -= 1
        if counts[item.item_id] == 0:
            del counts[item.item_id]
        total_cost = max(0.0, total_cost - item.price_inr)
        total_protein = max(0.0, total_protein - item.protein_g)
        total_calories = max(0.0, total_calories - item.calories_kcal)

    # Phase 0: Reserve core seasoning (salt + 1 cooking fat) when cooking enabled
    if _has_cooking_capability(intake.appliances, intake.max_cook_minutes_per_day):
        salt_item = next(
            (c for c in candidates if _is_salt(c) and not _is_dairy_dessert_or_junk(c) and c.price_inr <= budget_max),
            None,
        )
        if salt_item and salt_item.price_inr + total_cost <= budget_max:
            _add(salt_item, "Reserved cooking essential (salt)")
        fat_item = next(
            (
                c
                for c in sorted(candidates, key=lambda x: (0 if "oil" in x.name.lower() else 1, x.price_inr))
                if _is_cooking_fat(c)
                and not _is_dairy_dessert_or_junk(c)
                and c.price_inr + total_cost <= budget_max
            ),
            None,
        )
        if fat_item:
            _add(fat_item, "Reserved cooking essential (oil/butter)")

    # Phase 1: Greedy marginal-utility selection up to target protein / budget
    max_iters = 160 if horizon_days >= 28 else 60
    for _ in range(max_iters):
        remaining_budget = budget_max - total_cost
        if remaining_budget <= 1.0:
            break
        # Stop greedy protein packing if we're already inside budget band AND inside protein band
        p_ratio = total_protein / max(target_protein_g, 1.0)
        if total_cost >= budget_inr and p_ratio >= protein_band_low:
            break

        best_item: CatalogItem | None = None
        best_score = 0.0
        for item in candidates:
            cur_qty = counts.get(item.item_id, 0)
            if cur_qty >= _item_max_qty(item, horizon_days=horizon_days):
                continue
            if not _global_cap_ok(item, counts, catalog_map, horizon_days=horizon_days):
                continue
            score = _marginal_score(
                item,
                horizon_days=horizon_days,
                current_protein=total_protein,
                current_calories=total_calories,
                target_protein=target_protein_g,
                target_calories=target_calories_kcal,
                seen_buckets=seen_buckets,
                seen_categories=seen_categories,
                current_qty=cur_qty,
                remaining_budget=remaining_budget,
            )
            if score > best_score:
                best_score = score
                best_item = item

        if best_item is None or best_score <= 0.0:
            break

        # If adding best_item would push protein past band ceiling when already near/at target, let Phase 3 use low-protein fillers
        if target_protein_g > 0 and p_ratio >= protein_band_low:
            if (total_protein + best_item.protein_g) / target_protein_g > protein_band_high and not _is_low_protein_filler(best_item):
                break
        if target_protein_g > 0 and p_ratio >= protein_band_high and not _is_low_protein_filler(best_item):
            break

        reason = (
            "Core protein anchor"
            if best_item.protein_g >= 25.0 and best_item.item_id not in counts
            else ("Balanced produce/staple" if _is_low_protein_filler(best_item) else "Macro & variety boost")
        )
        _add(best_item, reason)

    # Phase 2: Trim if over budget_max
    trim_guard = 0
    while total_cost > budget_max + 1e-6 and counts and trim_guard < 100:
        trim_guard += 1
        removable = [
            catalog_map[iid]
            for iid in counts
            if not _is_salt(catalog_map[iid]) and not _is_cooking_fat(catalog_map[iid])
        ]
        if not removable:
            removable = [catalog_map[iid] for iid in counts]
        # Prefer trimming item with highest excess protein (if over target) or lowest protein/rupee
        if target_protein_g > 0 and (total_protein / target_protein_g) > protein_band_high:
            victim = max(removable, key=lambda x: (x.protein_g / max(x.price_inr, 1.0), x.price_inr))
        else:
            victim = min(removable, key=lambda x: (x.protein_g / max(x.price_inr, 1.0), -x.price_inr))
        _remove(victim)

    # Phase 3: Budget floor repair (MANDATORY Fix #4!)
    # When below budget_min AND protein >= 105%, repair STRICTLY with zero/low-protein fillers.
    # If none remain, stop cleanly and flag below_band_after_rebalance=True.
    below_band_after_rebalance = False
    repair_guard = 0
    while total_cost < budget_min - 1e-6 and repair_guard < 100:
        repair_guard += 1
        remaining = budget_max - total_cost
        p_ratio = total_protein / max(target_protein_g, 1.0) if target_protein_g > 0 else 1.0
        high_protein_capped = target_protein_g > 0 and p_ratio >= 1.00

        eligible: list[CatalogItem] = []
        for item in candidates:
            if item.price_inr > remaining + 1e-6:
                continue
            cur_qty = counts.get(item.item_id, 0)
            if cur_qty >= _item_max_qty(item, horizon_days=horizon_days):
                continue
            if not _global_cap_ok(item, counts, catalog_map, horizon_days=horizon_days):
                continue
            if high_protein_capped:
                if not _is_low_protein_filler(item):
                    continue
                # Keep protein strictly within the band ceiling (allow zero/tiny-protein items like salt/oil/apples)
                projected_ratio = (total_protein + item.protein_g) / max(target_protein_g, 1.0)
                if projected_ratio > protein_band_high and item.protein_g > 2.0:
                    continue
            eligible.append(item)

        if not eligible:
            below_band_after_rebalance = True
            if high_protein_capped:
                warnings.append(
                    f"Stopped budget floor repair at ₹{total_cost:.0f} to avoid overshooting protein "
                    f"({p_ratio * 100:.1f}% of target); no low-protein pantry fillers remained within caps."
                )
            break

        # Pick best filler (prefer variety, low repeat count, and helpful calories)
        if high_protein_capped:
            chosen = max(
                eligible,
                key=lambda x: (
                    1 if x.category_group in {"vegetables", "fruits"} else 0,
                    -counts.get(x.item_id, 0),
                    -x.protein_g,
                    x.price_inr,
                ),
            )
            _add(chosen, "Low-protein pantry filler (budget balance)")
        else:
            chosen = max(
                eligible,
                key=lambda x: (
                    (x.protein_g * 2.0 + x.calories_kcal * 0.03) / max(x.price_inr, 1.0)
                    * (1.0 / (1.0 + 0.5 * counts.get(x.item_id, 0)))
                ),
            )
            _add(chosen, "Budget-band macro balance")

    if total_cost < budget_min - 1e-6:
        below_band_after_rebalance = True

    items = [
        _to_plan_item(catalog_map[iid], qty, reasons.get(iid, ""))
        for iid, qty in counts.items()
    ]
    items.sort(key=lambda x: (0 if x.storage_kind == "bulk_shelf_stable" else 1, -x.total_protein_g, x.name))

    total_cost_r = round(sum(i.total_price_inr for i in items), 2)
    total_protein_r = round(sum(i.total_protein_g for i in items), 1)
    total_calories_r = round(sum(i.total_calories_kcal for i in items), 1)
    protein_pct = round((total_protein_r / target_protein_g) * 100.0, 1) if target_protein_g > 0 else 100.0
    calories_pct = round((total_calories_r / target_calories_kcal) * 100.0, 1) if target_calories_kcal > 0 else 100.0

    within_budget = (budget_min - 0.01) <= total_cost_r <= (budget_max + 0.01)
    if protein_pct < protein_band_low * 100.0:
        macro_status = "under_target"
    elif protein_pct > protein_band_high * 100.0:
        macro_status = "above_target"
    else:
        macro_status = "on_target"

    return HorizonSolution(
        horizon_days=horizon_days,
        items=items,
        total_cost_inr=total_cost_r,
        budget_inr=round(budget_inr, 2),
        within_budget_tolerance=within_budget,
        below_band_after_rebalance=below_band_after_rebalance,
        total_protein_g=total_protein_r,
        total_calories_kcal=total_calories_r,
        protein_target_g=round(target_protein_g, 1),
        calories_target_kcal=round(target_calories_kcal, 1),
        protein_pct=protein_pct,
        calories_pct=calories_pct,
        macro_status=macro_status,
        warnings=warnings,
    )


def _slice_plan_item(src: PlanItem, qty: int) -> PlanItem:
    return src.model_copy(
        update={
            "quantity": qty,
            "total_price_inr": round(src.unit_price_inr * qty, 2),
            "total_protein_g": round(src.protein_g_per_unit * qty, 1),
            "total_calories_kcal": round(src.calories_kcal_per_unit * qty, 1),
        }
    )


def _build_weekly_splits(
    monthly_items: list[PlanItem],
    weekly_protein_target_g: float,
) -> list[WeeklyOrderSlice]:
    """Split 28-day monthly basket into 4 shelf-life-aware weekly slices with EXACT conservation.

    - `bulk_shelf_stable` -> 100% ordered in Week 1 (`bulk_items`); macros burned down 1/4 per week.
    - `perishable` & `food_topup` -> base `q // 4`, remainder `q % 4` assigned to the week with
      lowest `(consumed_protein_g, order_cost_inr, week_index)`.
    - Week 4 absorbs any rounding residuals so sum(W1..W4) == monthly totals exactly.
    """
    week_items: list[list[PlanItem]] = [[], [], [], []]
    order_cost = [0.0, 0.0, 0.0, 0.0]
    consumed_protein = [0.0, 0.0, 0.0, 0.0]
    consumed_calories = [0.0, 0.0, 0.0, 0.0]

    # Step 1: Place 100% of bulk shelf-stable items in Week 1; share macros 1/4 per week
    bulk_items = [i for i in monthly_items if i.storage_kind == "bulk_shelf_stable"]
    perishable_items = [i for i in monthly_items if i.storage_kind != "bulk_shelf_stable"]

    for item in bulk_items:
        week_items[0].append(_slice_plan_item(item, item.quantity))
        order_cost[0] += item.total_price_inr
        share_p = item.total_protein_g / 4.0
        share_c = item.total_calories_kcal / 4.0
        for w in range(4):
            consumed_protein[w] += share_p
            consumed_calories[w] += share_c

    # Step 2: Split perishables & food top-ups evenly, assigning remainders greedily
    perishable_alloc: dict[str, list[int]] = {}
    for item in sorted(perishable_items, key=lambda x: (-x.protein_g_per_unit, -x.unit_price_inr, x.item_id)):
        base = item.quantity // 4
        rem = item.quantity % 4
        alloc = [base, base, base, base]
        for w in range(4):
            if base > 0:
                order_cost[w] += base * item.unit_price_inr
                consumed_protein[w] += base * item.protein_g_per_unit
                consumed_calories[w] += base * item.calories_kcal_per_unit
        for _ in range(rem):
            target_w = min(range(4), key=lambda w: (consumed_protein[w], order_cost[w], w))
            alloc[target_w] += 1
            order_cost[target_w] += item.unit_price_inr
            consumed_protein[target_w] += item.protein_g_per_unit
            consumed_calories[target_w] += item.calories_kcal_per_unit
        perishable_alloc[item.item_id] = alloc

    for item in perishable_items:
        alloc = perishable_alloc[item.item_id]
        for w in range(4):
            if alloc[w] > 0:
                week_items[w].append(_slice_plan_item(item, alloc[w]))

    # Step 3: Build WeeklyOrderSlice objects with exact conservation (W4 absorbs rounding residual)
    monthly_total_cost = round(sum(i.total_price_inr for i in monthly_items), 2)
    monthly_total_protein = round(sum(i.total_protein_g for i in monthly_items), 1)
    monthly_total_calories = round(sum(i.total_calories_kcal for i in monthly_items), 1)

    labels = [
        "Week 1 (Monthly Bulk + Fresh)",
        "Week 2 (Fresh Refill)",
        "Week 3 (Fresh Refill)",
        "Week 4 (Fresh Refill)",
    ]

    slices: list[WeeklyOrderSlice] = []
    sum_order_cost = 0.0
    sum_amortized_cost = 0.0
    sum_order_p = 0.0
    sum_order_c = 0.0
    sum_cons_p = 0.0
    sum_cons_c = 0.0
    total_bulk_cost = round(sum(i.total_price_inr for i in week_items[0] if i.storage_kind == "bulk_shelf_stable"), 2)
    has_w1_bulk_carryover = total_bulk_cost > 0

    for w in range(4):
        items_w = week_items[w]
        bulk_w = [i for i in items_w if i.storage_kind == "bulk_shelf_stable"]
        perish_w = [i for i in items_w if i.storage_kind != "bulk_shelf_stable"]
        im_w = [i for i in items_w if i.source == "instamart"]
        food_w = [i for i in items_w if i.source == "food"]

        bulk_cost = round(sum(i.total_price_inr for i in bulk_w), 2)
        perish_cost = round(sum(i.total_price_inr for i in perish_w), 2)
        if w < 3:
            w_cost = round(sum(i.total_price_inr for i in items_w), 2)
            w_amortized = round(perish_cost + (total_bulk_cost / 4.0), 2)
            w_order_p = round(sum(i.total_protein_g for i in items_w), 1)
            w_order_c = round(sum(i.total_calories_kcal for i in items_w), 1)
            w_cons_p = round(consumed_protein[w], 1)
            w_cons_c = round(consumed_calories[w], 1)
            sum_order_cost += w_cost
            sum_amortized_cost += w_amortized
            sum_order_p += w_order_p
            sum_order_c += w_order_c
            sum_cons_p += w_cons_p
            sum_cons_c += w_cons_c
        else:
            w_cost = round(monthly_total_cost - sum_order_cost, 2)
            w_amortized = round(monthly_total_cost - sum_amortized_cost, 2)
            w_order_p = round(monthly_total_protein - sum_order_p, 1)
            w_order_c = round(monthly_total_calories - sum_order_c, 1)
            w_cons_p = round(monthly_total_protein - sum_cons_p, 1)
            w_cons_c = round(monthly_total_calories - sum_cons_c, 1)

        carry_weeks = [1] if (w > 0 and has_w1_bulk_carryover) else []
        wk_pct = (
            round((w_cons_p / weekly_protein_target_g) * 100.0, 1)
            if weekly_protein_target_g > 0
            else 100.0
        )

        slices.append(
            WeeklyOrderSlice(
                week_number=w + 1,
                label=labels[w],
                items=items_w,
                bulk_items=bulk_w,
                perishable_items=perish_w,
                instamart_items=im_w,
                food_items=food_w,
                total_cost_inr=w_cost,
                bulk_cost_inr=bulk_cost,
                perishable_cost_inr=perish_cost,
                total_protein_g=w_order_p,
                total_calories_kcal=w_order_c,
                consumed_protein_g=w_cons_p,
                consumed_calories_kcal=w_cons_c,
                weekly_protein_pct=wk_pct,
                cash_outflow_inr=w_cost,
                amortized_cost_inr=w_amortized,
                carryover_from_weeks=carry_weeks,
            )
        )
    return slices


def _compute_diversity(items: list[PlanItem]) -> CategoryDiversity:
    buckets: dict[str, int] = {}
    groups: dict[str, int] = {}
    for item in items:
        b = normalize_protein_bucket(item.protein_bucket)
        buckets[b] = buckets.get(b, 0) + item.quantity
        groups[item.category_group] = groups.get(item.category_group, 0) + item.quantity
    return CategoryDiversity(
        protein_buckets=buckets,
        category_groups=groups,
        unique_protein_buckets=len(buckets),
        unique_category_groups=len(groups),
    )


def optimize_cart(
    catalog: list[CatalogItem],
    intake: StudentIntake,
    excluded_item_ids: list[str] | None = None,
    queries_used: list[str] | None = None,
) -> CartPlan:
    """Dual-horizon optimizer: solves 28-day monthly + 4-week split AND 7-day legacy plan."""
    excluded = set(excluded_item_ids or [])
    pg_macros, bmi_info = compute_pg_offsets(intake)
    candidates = [item for item in catalog if _item_compatible(item, intake, excluded)]

    # Call 1: 28-day Monthly-First solve (explicit horizon_days=28)
    monthly_sol = _solve_horizon(
        candidates,
        intake,
        horizon_days=28,
        budget_inr=intake.effective_monthly_budget,
        target_protein_g=pg_macros.remaining_monthly_protein_g,
        target_calories_kcal=pg_macros.remaining_monthly_calories_kcal,
    )
    weekly_splits = _build_weekly_splits(
        monthly_sol.items,
        weekly_protein_target_g=pg_macros.remaining_weekly_protein_g,
    )

    # Call 2: 7-day Weekly legacy solve (explicit horizon_days=7)
    weekly_sol = _solve_horizon(
        candidates,
        intake,
        horizon_days=7,
        budget_inr=intake.effective_weekly_budget,
        target_protein_g=pg_macros.remaining_weekly_protein_g,
        target_calories_kcal=pg_macros.remaining_weekly_calories_kcal,
    )

    warnings = list(dict.fromkeys([*monthly_sol.warnings, *weekly_sol.warnings]))
    if bmi_info.warning:
        warnings.insert(0, bmi_info.warning)

    return CartPlan(
        plan_id=f"plan_{uuid.uuid4().hex[:10]}",
        horizon_days=28 if intake.planner_mode == "monthly_first_4week_split" else 7,
        planner_mode=intake.planner_mode,
        # Legacy 7-day fields
        items=weekly_sol.items,
        total_cost_inr=weekly_sol.total_cost_inr,
        weekly_budget_inr=weekly_sol.budget_inr,
        within_budget_tolerance=weekly_sol.within_budget_tolerance,
        below_band_after_rebalance=weekly_sol.below_band_after_rebalance,
        total_protein_g=weekly_sol.total_protein_g,
        total_calories_kcal=weekly_sol.total_calories_kcal,
        protein_target_g=weekly_sol.protein_target_g,
        calories_target_kcal=weekly_sol.calories_target_kcal,
        protein_pct=weekly_sol.protein_pct,
        calories_pct=weekly_sol.calories_pct,
        macro_status=weekly_sol.macro_status,
        # 28-day Monthly-First fields
        monthly_items=monthly_sol.items,
        monthly_budget_inr=monthly_sol.budget_inr,
        monthly_total_cost_inr=monthly_sol.total_cost_inr,
        monthly_within_budget_tolerance=monthly_sol.within_budget_tolerance,
        monthly_below_band_after_rebalance=monthly_sol.below_band_after_rebalance,
        monthly_total_protein_g=monthly_sol.total_protein_g,
        monthly_total_calories_kcal=monthly_sol.total_calories_kcal,
        monthly_protein_target_g=monthly_sol.protein_target_g,
        monthly_calories_target_kcal=monthly_sol.calories_target_kcal,
        monthly_protein_pct=monthly_sol.protein_pct,
        monthly_calories_pct=monthly_sol.calories_pct,
        monthly_macro_status=monthly_sol.macro_status,
        weekly_splits=weekly_splits,
        pg_baseline_macros=pg_macros,
        category_diversity=_compute_diversity(monthly_sol.items),
        bmi_info=bmi_info,
        excluded_item_ids=sorted(excluded),
        warnings=warnings,
        queries_used=list(queries_used or []),
        intake=intake,
    )


def reroll_plan(
    existing_plan: CartPlan,
    exclude_item_id: str,
    catalog: list[CatalogItem],
) -> CartPlan:
    """Exclude an item and re-optimize so BOTH monthly/weekly splits and legacy 7-day items stay synced."""
    updated_excluded = sorted({*existing_plan.excluded_item_ids, exclude_item_id})
    return optimize_cart(
        catalog=catalog,
        intake=existing_plan.intake,
        excluded_item_ids=updated_excluded,
        queries_used=existing_plan.queries_used,
    )
