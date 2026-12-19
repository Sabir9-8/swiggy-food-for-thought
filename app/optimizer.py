from __future__ import annotations

import re
import uuid
from typing import Iterable

from app.models import (
    Appliance,
    BudgetStatus,
    CandidateItem,
    CartPlan,
    DietClassification,
    MacroTargets,
    MonthlyEssentialsPlan,
    MonthlyEssentialsRequest,
    PlannedCartItem,
    StudentIntake,
)
from app.nutrition import evaluate_macro_status


ALLOWED_DIETS: dict[str, set[DietClassification]] = {
    "jain": {"jain"},
    "veg": {"jain", "veg"},
    "eggetarian": {"jain", "veg", "eggetarian"},
    "non_veg": {"jain", "veg", "eggetarian", "non_veg"},
}

COOKING_APPLIANCES: set[Appliance] = {
    "kettle",
    "induction",
    "gas_stove",
    "pan",
    "pot",
    "microwave",
}


def is_diet_compatible(
    item_diet: DietClassification, preference: str
) -> bool:
    return item_diet in ALLOWED_DIETS.get(preference, {"jain", "veg"})


_HIDDEN_ALLERGEN_PATTERNS: dict[str, tuple[str, ...]] = {
    "gluten": (
        "wheat",
        "atta",
        "maida",
        "roti",
        "naan",
        "paratha",
        "chapati",
        "kulcha",
        "bread",
        "pasta",
        "noodle",
        "biscuit",
        "sooji",
        "rava",
        "semolina",
        "dalia",
        "barley",
        "rye",
        "seitan",
        "gluten",
        "pizza",
        "cheese burst",
        "thin crust",
        "crust",
        "calzone",
        "garlic bread",
        "subwich",
        "croissant",
        "muffin",
        "brownie",
        "cake",
        "waffle",
        "puff",
        "samosa",
        "kachori",
        "domino's",
        "dominos",
        "pizza hut",
    ),
    "dairy": (
        "milk",
        "paneer",
        "butter",
        "ghee",
        "curd",
        "dahi",
        "yogurt",
        "yoghurt",
        "cheese",
        "whey",
        "cream",
        "malai",
        "khoya",
        "lassi",
        "buttermilk",
        "casein",
        "dairy",
    ),
    "peanut": ("peanut", "moongphali", "groundnut"),
    "soy": ("soy", "soya", "tofu", "edamame", "tempeh"),
    "egg": ("egg", "eggs", "omelette", "omelet", "bhurji", "anda", "mayo", "mayonnaise"),
    "fish": ("fish", "rohu", "basa", "salmon", "tuna", "prawn", "shrimp"),
}


def _scrub_safe_claims(text: str) -> str:
    cleaned = text.lower()
    for safe_phrase in (
        "gluten-free",
        "gluten free",
        "dairy-free",
        "dairy free",
        "lactose-free",
        "lactose free",
        "eggless",
        "peanut butter",
        "almond butter",
        "cashew butter",
        "nut butter",
        "cocoa butter",
        "coconut milk",
        "soy milk",
        "soya milk",
        "almond milk",
        "oat milk",
        "buttermilk",
        "butterscotch",
    ):
        cleaned = cleaned.replace(safe_phrase, " ")
    return cleaned


def is_allergy_safe(
    item_allergens: Iterable[str],
    user_allergies: Iterable[str],
    item_text: str = "",
) -> bool:
    item_set = {a.strip().lower() for a in item_allergens if a.strip()}
    user_set = {a.strip().lower() for a in user_allergies if a.strip()}
    if item_set & user_set:
        return False
    if not item_text or not user_set:
        return True
    scrubbed = _scrub_safe_claims(item_text)
    for allergen in user_set:
        patterns = _HIDDEN_ALLERGEN_PATTERNS.get(allergen)
        if patterns:
            for pat in patterns:
                if re.search(rf"\b{re.escape(pat)}\b", scrubbed):
                    return False
        elif re.search(rf"\b{re.escape(allergen)}\b", scrubbed):
            return False
    return True


def is_appliance_compatible(
    appliance_options: list[list[Appliance]],
    requires_fridge: bool,
    available_appliances: Iterable[Appliance],
) -> bool:
    avail = set(available_appliances)
    if requires_fridge and "fridge" not in avail:
        return False
    if not appliance_options:
        return True
    return any(set(combo).issubset(avail) for combo in appliance_options)


def filter_candidates(
    candidates: list[CandidateItem], intake: StudentIntake
) -> list[CandidateItem]:
    """
    Apply channel mode, diet, allergy (including hidden gluten/dairy rules),
    appliance/fridge checks, and cooked-meal prep-time limits.
    Raw grocery SKUs (channel == 'instamart') are NOT rejected solely for SKU prep_time_min;
    cook time applies to prepared Food meals and recipe ranking.
    """
    excluded = {eid.strip() for eid in intake.excluded_item_ids if eid.strip()}
    eligible: list[CandidateItem] = []
    for item in candidates:
        if item.item_id in excluded:
            continue
        if intake.channel_mode == "instamart_only" and item.channel != "instamart":
            continue
        if intake.channel_mode == "food_only" and item.channel != "food":
            continue
        if not is_diet_compatible(item.diet_classification, intake.dietary_preference):
            continue
        if not is_allergy_safe(
            item.allergens,
            intake.allergies,
            item_text=f"{item.name} {item.category} {item.description}",
        ):
            continue
        if item.channel == "food" and item.prep_time_min > intake.max_cook_time_min:
            continue
        if not is_appliance_compatible(
            item.appliance_options, item.requires_fridge, intake.appliances
        ):
            continue
        eligible.append(item)
    return eligible


def _item_macros(item: CandidateItem) -> tuple[float, float, float, float]:
    if item.nutrition is None:
        return 0.0, 0.0, 0.0, 0.0
    return (
        item.nutrition.protein_g,
        item.nutrition.calories_kcal,
        item.nutrition.carbs_g,
        item.nutrition.fat_g,
    )


def _product_family_key(item: CandidateItem) -> str:
    """Normalize SKU name ignoring pack-size suffixes so 1kg/500g/250g variants consolidate."""
    name_l = item.name.lower()
    stripped = re.sub(
        r"\b\d+(?:\.\d+)?\s*(kg|kgs|g|gm|gms|grams|l|ltr|ltrs|litre|liter|ml|pcs|pc|pieces|eggs|egg|pack|packs)\b",
        " ",
        name_l,
    )
    cleaned = re.sub(r"[^a-z0-9\s]", " ", stripped)
    return re.sub(r"\s+", " ", cleaned).strip()


def _anchor_type(item: CandidateItem) -> str | None:
    """Identify core whole-food protein anchors: eggs, chicken, or fish."""
    text = f"{item.name} {item.category}".lower()
    cat = item.category.lower()
    if cat == "eggs" or any(w in text for w in ("egg", "eggs", "omelette", "bhurji")):
        if "eggless" not in text:
            return "egg"
    if cat == "fish" or any(w in text for w in ("fish", "rohu", "basa", "salmon", "tuna", "prawn", "shrimp")):
        return "fish"
    if cat == "meat" or any(w in text for w in ("chicken", "gizzard", "liver", "mutton", "keema")):
        return "chicken"
    return None


def item_reroll_group(item: CandidateItem) -> str:
    """
    Classify an item into its culinary/nutritional line so rerolling an item
    stays strictly within the same line (e.g. chicken/egg/fish stays chicken/egg/fish).
    """
    if _anchor_type(item) in {"chicken", "fish", "egg"}:
        return "animal_protein_food" if item.channel == "food" else "animal_protein_instamart"
    if _is_cooking_essential(item):
        return "cooking_essential"
    if item.channel == "food":
        return "prepared_meal_food"
    if _is_carb_or_meal_staple(item):
        return "carb_staple_instamart"
    return "veg_protein_instamart"


_NON_DAIRY_BUTTERS = (
    "peanut butter",
    "almond butter",
    "cashew butter",
    "nut butter",
    "cocoa butter",
)
_FALSE_FAT_DISHES = ("buttermilk", "butter chicken", "butter paneer", "butter masala", "butterscotch")


def _is_salt_essential(item: CandidateItem) -> bool:
    name_l = item.name.lower()
    if any(
        w in name_l
        for w in (
            "salted",
            "chana",
            "peanut",
            "almond",
            "cashew",
            "chips",
            "popcorn",
            "butter",
            "namkeen",
            "biscuit",
            "cracker",
            "lassi",
            "buttermilk",
        )
    ):
        return False
    return (
        re.search(
            r"\b(salt|sendha\s+namak|kala\s+namak|black\s+salt|rock\s+salt|pink\s+salt|sea\s+salt|iodized\s+salt|namak)\b",
            name_l,
        )
        is not None
    )


def _is_fat_essential(item: CandidateItem) -> bool:
    name_l = item.name.lower()
    if any(w in name_l for w in (*_NON_DAIRY_BUTTERS, *_FALSE_FAT_DISHES)):
        return False
    return (
        re.search(
            r"\b(butter|fat spread|margarine|table spread|cheese spread|chocolate spread|hazelnut spread|mayonnaise|cooking oil|sunflower oil|mustard oil|olive oil|groundnut oil|rice bran oil|soyabean oil|soybean oil|canola oil|coconut oil|sesame oil|gingelly oil|til oil|corn oil|vegetable oil|refined oil|edible oil|palmolein|vanaspati|ghee)\b",
            name_l,
        )
        is not None
    )


def _is_cooking_essential(item: CandidateItem) -> bool:
    cat_l = item.category.lower()
    name_l = item.name.lower()
    if cat_l in {"cooking_essential", "oils", "ghee", "salt"}:
        return True
    if cat_l == "spreads" and not any(nb in name_l for nb in _NON_DAIRY_BUTTERS):
        return True
    return _is_salt_essential(item) or _is_fat_essential(item)


def _grocery_family(item: CandidateItem) -> str | None:
    """Group core Instamart grocery SKUs into culinary families for SKU-count consolidation."""
    if item.channel != "instamart" or _is_cooking_essential(item):
        return None
    name_l = re.sub(r"[_-]+", " ", f"{item.name} {item.category}".lower())
    if any(w in name_l for w in ("oats", "oatmeal", "muesli", "granola")):
        return "oats_cereal"
    if any(
        w in name_l
        for w in ("soya chunk", "soya mini", "soya granule", "soy chunk", "meal maker")
    ) or (
        re.search(r"\bsoy[a]?\b", name_l) is not None
        and not any(x in name_l for x in ("sauce", "milk", "tofu"))
    ):
        return "soya"
    if any(w in name_l for w in ("curd", "dahi", "yogurt", "yoghurt")):
        return "curd_yogurt"
    if "paneer" in name_l and "tofu" not in name_l:
        return "paneer"
    if "tofu" in name_l:
        return "tofu"
    if any(w in name_l for w in ("lassi", "buttermilk", "chaas")) or re.search(r"\bmilk\b", name_l):
        return "dairy_drink"
    if any(
        w in name_l
        for w in (
            "chana",
            "chickpea",
            "besan",
            "dal",
            "moong",
            "masoor",
            "toor",
            "urad",
            "rajma",
            "chole",
            "lentil",
            "fried gram",
            "fried grams",
            "roasted gram",
            "bengal gram",
            "green gram",
            "black gram",
            "sattu",
        )
    ):
        return "pulses"
    if any(
        w in name_l
        for w in ("bread", "poha", "rice", "quinoa", "pasta", "vermicelli", "atta", "flour")
    ):
        return "grains"
    return None


def _is_spread_item(item: CandidateItem) -> bool:
    if _is_fat_essential(item):
        return True
    if item.category.lower() == "spreads":
        return True
    name_l = item.name.lower()
    return any(
        kw in name_l
        for kw in (
            *_NON_DAIRY_BUTTERS,
            "cheese spread",
            "chocolate spread",
            "hazelnut spread",
            "mayonnaise",
            "spread",
        )
    )


def get_compatible_recipe_ingredients(intake: StudentIntake) -> list[list[str]]:
    """Return ingredient lists for starter recipes matching the student's utensils, cook time, diet, and allergies."""
    from data.seed_nutrition import STARTER_RECIPES

    compatible: list[list[str]] = []
    for rec in STARTER_RECIPES:
        if not is_diet_compatible(rec["diet_classification"], intake.dietary_preference):
            continue
        if not is_allergy_safe(rec["allergens"], intake.allergies):
            continue
        if int(rec["prep_time_min"]) > intake.max_cook_time_min:
            continue
        if not is_appliance_compatible(rec["appliance_options"], False, intake.appliances):
            continue
        ings = [str(ing).lower() for ing in rec["ingredients"]]
        if ings:
            compatible.append(ings)
    return compatible


def _is_carb_or_meal_staple(item: CandidateItem) -> bool:
    cat = item.category.lower()
    if cat in {
        "grains",
        "breakfast_grains",
        "pulses",
        "bakery",
        "flour",
        "budget_meal",
        "food_thali",
        "food_bowl",
        "food_wrap",
        "high_protein_meal",
        "jain_meal",
        "wrap",
    }:
        return True
    text = item.name.lower()
    return any(
        w in text
        for w in ("oats", "poha", "bread", "rice", "quinoa", "dal", "khichdi", "thali", "bowl", "wrap", "besan")
    )


def _has_cooking_appliances(appliances: Iterable[Appliance]) -> bool:
    return bool(set(appliances) & COOKING_APPLIANCES)


def _effective_max_units(item: CandidateItem) -> int:
    """Apply realistic weekly pack caps on raw anchors and cooking essentials."""
    if _is_cooking_essential(item):
        return 1
    anchor = _anchor_type(item)
    if item.channel == "instamart" and anchor in {"chicken", "fish", "egg"}:
        return min(item.max_weekly_units, 3)
    return item.max_weekly_units


def _recipe_synergy_bonus(
    item: CandidateItem,
    compatible_recipes: list[list[str]],
    cart_corpus: str,
) -> float:
    """Boost Instamart items that match utensils/cook-time compatible recipes, especially completing meals."""
    if item.channel != "instamart" or not compatible_recipes:
        return 1.0
    item_text = f"{item.name} {item.category} {item.description}".lower()
    best_bonus = 1.0
    for recipe_ings in compatible_recipes:
        matched_this_item = any(ing in item_text for ing in recipe_ings)
        if not matched_this_item:
            continue
        already_in_cart = sum(1 for ing in recipe_ings if ing in cart_corpus)
        bonus = 1.42 if already_in_cart >= 1 else 1.20
        if bonus > best_bonus:
            best_bonus = bonus
    return best_bonus


def _marginal_score(
    item: CandidateItem,
    current_qty: int,
    targets: MacroTargets,
    current_protein: float,
    current_calories: float,
    intake: StudentIntake,
    instamart_cost: float,
    food_cost: float,
    anchor_counts: dict[str, int],
    compatible_recipes: list[list[str]] | None = None,
    cart_corpus: str = "",
) -> float:
    protein, calories, carbs, _ = _item_macros(item)
    protein_target = max(1.0, targets.weekly_protein_g)
    calorie_target = max(1.0, targets.weekly_calories_kcal)

    projected_protein = current_protein + protein
    projected_calories = current_calories + calories

    # 1. Target-matched protein utility with diminishing returns and overshoot penalty
    if current_protein < protein_target * 0.92:
        needed_p = min(protein, max(0.0, protein_target - current_protein))
        soft_room = max(0.0, protein_target * 1.05 - current_protein)
        tail_p = max(0.0, min(protein, soft_room) - needed_p)
        protein_utility = (needed_p / protein_target) * 3.0 + (tail_p / protein_target) * 0.15
    elif current_protein < protein_target * 0.98:
        needed_p = min(protein, max(0.0, protein_target - current_protein))
        soft_room = max(0.0, protein_target * 1.05 - current_protein)
        tail_p = max(0.0, min(protein, soft_room) - needed_p)
        protein_utility = (needed_p / protein_target) * 1.8 + (tail_p / protein_target) * 0.15
    elif current_protein <= protein_target * 1.05:
        soft_room = max(0.0, protein_target * 1.05 - current_protein)
        protein_utility = (min(protein, soft_room) / protein_target) * 0.25
    else:
        protein_utility = 0.0

    over_protein_penalty = 0.0
    if projected_protein > protein_target * 1.05 and protein > 0:
        mild_over = (projected_protein - protein_target * 1.05) / protein_target
        severe_over = max(0.0, projected_protein - protein_target * 1.08) / protein_target
        over_protein_penalty = mild_over * 2.4 + severe_over * 5.0
        if calories < protein * 15.0:
            # Strongly deter piling on lean dairy/protein snacks once weekly protein exceeds 105%
            over_protein_penalty = max(over_protein_penalty * 3.0, 2.5 if projected_protein > protein_target * 1.08 else 1.0)
        elif current_calories < calorie_target * 0.92 and calories >= protein * 18.0:
            # When calories are still needed, avoid letting excess-protein penalty crush high-kcal staples (oats/quinoa/poha)
            over_protein_penalty *= 0.45

    # 2. Calorie & balanced carb/meal utility (aligned with protein & calorie needs)
    cal_need = max(0.0, calorie_target - current_calories)
    calorie_utility = (min(calories, cal_need) / calorie_target) * 1.35

    over_cal_penalty = 0.0
    if projected_calories > calorie_target * 1.12 and calories > 0:
        over_cal_penalty = ((projected_calories - calorie_target * 1.12) / calorie_target) * 1.5

    carb_balance_bonus = 0.0
    if (
        _is_carb_or_meal_staple(item)
        and current_protein >= protein_target * 0.78
        and cal_need > 0
        and projected_calories <= calorie_target * 1.12
    ):
        carb_balance_bonus = min(
            0.16 if item.channel == "food" else 0.14,
            calorie_utility * 0.35,
        )

    positive_utility = max(0.015, protein_utility + calorie_utility + carb_balance_bonus)
    damped_utility = positive_utility / (1.0 + over_protein_penalty + over_cal_penalty)
    value_per_rupee = damped_utility / max(1.0, item.price_inr)

    # 3. Prioritize eggs, chicken, and fish naturally as core protein anchors
    anchor_bonus = 1.0
    anchor = _anchor_type(item)
    if anchor in {"egg", "chicken", "fish"} and current_protein < protein_target * 0.96:
        seen_anchor = anchor_counts.get(anchor, 0)
        if seen_anchor == 0:
            anchor_bonus = 1.65
        elif seen_anchor == 1:
            anchor_bonus = 1.25

    # 4. Cook-time-aware ranking based on max_cook_time_min
    cook_time_factor = 1.0
    if intake.max_cook_time_min <= 10:
        if item.prep_time_min <= 5:
            cook_time_factor = 1.22
        elif item.prep_time_min >= 8:
            cook_time_factor = 0.85
    elif intake.max_cook_time_min >= 20:
        if item.prep_time_min >= 10:
            cook_time_factor = 1.22
        elif item.channel == "instamart" and item.prep_time_min == 0 and not _is_cooking_essential(item):
            cook_time_factor = 0.92

    # 5. Variety damping so optimizer builds a realistic multi-item weekly basket
    diversity_factor = 1.0 / (1.0 + 0.50 * current_qty)

    # 6. In hybrid mode, encourage mixing Instamart groceries and Swiggy Food meals
    channel_bonus = 1.0
    if intake.channel_mode == "hybrid":
        total_so_far = instamart_cost + food_cost
        if total_so_far > 0:
            im_share = instamart_cost / total_so_far
            fd_share = food_cost / total_so_far
            if item.channel == "food" and fd_share < 0.25:
                channel_bonus = 1.35
            elif item.channel == "instamart" and im_share < 0.45:
                channel_bonus = 1.25

    recipe_bonus = _recipe_synergy_bonus(item, compatible_recipes or [], cart_corpus)
    family_efficiency_bonus = 1.0
    if current_qty == 0 and _grocery_family(item) is not None:
        g_per_rs = protein / max(1.0, item.price_inr)
        family_efficiency_bonus = 1.0 + min(0.18, 0.08 * g_per_rs)

    return (
        value_per_rupee
        * anchor_bonus
        * cook_time_factor
        * diversity_factor
        * channel_bonus
        * recipe_bonus
        * family_efficiency_bonus
    )


def _build_planned_item(item: CandidateItem, qty: int) -> PlannedCartItem:
    protein, calories, carbs, fat = _item_macros(item)
    line_total = round(item.price_inr * qty, 2)
    return PlannedCartItem(
        item=item,
        quantity=qty,
        line_total_inr=line_total,
        total_protein_g=round(protein * qty, 1),
        total_calories_kcal=round(calories * qty, 1),
        total_carbs_g=round(carbs * qty, 1),
        total_fat_g=round(fat * qty, 1),
        protein_per_rupee=round(protein / max(1.0, item.price_inr), 3),
    )


def _select_salt_and_fat_essentials(
    budget: float,
    appliances: Iterable[Appliance],
    allergies: Iterable[str],
    all_eligible: list[CandidateItem],
) -> list[PlannedCartItem]:
    """Select at most 1 cooking salt and 1 cooking fat/oil within `budget`."""
    if budget <= 0:
        return []
    chosen: list[PlannedCartItem] = []
    spent = 0.0

    salt_pool = sorted(
        (it for it in all_eligible if _is_salt_essential(it) and it.price_inr <= budget),
        key=lambda it: it.price_inr,
    )
    if salt_pool:
        salt_item = salt_pool[0]
        chosen.append(_build_planned_item(salt_item, 1))
        spent = round(spent + salt_item.price_inr, 2)

    remaining = round(budget - spent, 2)
    avail = set(appliances)
    stove_pan = bool(avail & {"induction", "gas_stove"}) and bool(avail & {"pan", "pot"})
    dairy_allergic = "dairy" in {a.lower() for a in allergies}

    def _fat_rank(it: CandidateItem) -> tuple[int, int, float]:
        nl = it.name.lower()
        is_niche_vegan = (
            any(k in nl for k in ("vegan", "plant based", "plant-based", "avocado", "buttery spread"))
            and not dairy_allergic
        )
        prefers_oil = stove_pan and "oil" in nl
        return (0 if is_niche_vegan else 1, 1 if prefers_oil else 0, -it.price_inr)

    fat_pool = [
        it for it in all_eligible if _is_fat_essential(it) and it.price_inr <= remaining
    ]
    if fat_pool:
        fat_item = max(fat_pool, key=_fat_rank)
        chosen.append(_build_planned_item(fat_item, 1))

    return chosen


def _allocate_monthly_essentials(
    intake: StudentIntake,
    all_eligible: list[CandidateItem],
) -> list[PlannedCartItem]:
    """
    Build a separate 1-month cooking essentials list (salt, butter/oil/ghee)
    within intake.monthly_essentials_budget_inr without consuming weekly protein budget.
    """
    budget = round(float(intake.monthly_essentials_budget_inr or 0.0), 2)
    if budget <= 0 or intake.channel_mode not in {"instamart_only", "hybrid"}:
        return []
    if not _has_cooking_appliances(intake.appliances):
        return []
    has_cookable_groceries = any(
        it.channel == "instamart" and it.prep_time_min > 0 and not _is_cooking_essential(it)
        for it in all_eligible
    )
    if not has_cookable_groceries:
        return []
    return _select_salt_and_fat_essentials(
        budget=budget,
        appliances=intake.appliances,
        allergies=intake.allergies,
        all_eligible=all_eligible,
    )


def optimize_cart(
    intake: StudentIntake,
    candidates: list[CandidateItem],
    targets: MacroTargets,
    mcp_mode: str = "mock",
) -> CartPlan:
    """Select item quantities within [0.90 * budget, 1.10 * budget] targeting computed user macros."""
    all_eligible = filter_candidates(candidates, intake)
    non_essentials = [it for it in all_eligible if not _is_cooking_essential(it)]
    eligible = (
        non_essentials
        if not intake.include_monthly_essentials
        else (non_essentials or all_eligible)
    )
    budget_min = targets.budget_min_inr
    budget_max = targets.budget_max_inr
    warnings: list[str] = []

    if intake.single_restaurant_food and intake.channel_mode in {"food_only", "hybrid"}:
        food_pool = [it for it in eligible if it.channel == "food"]
        if food_pool:
            by_rest: dict[str, list[CandidateItem]] = {}
            for it in food_pool:
                key = it.restaurant_id or it.brand_or_restaurant or "default"
                by_rest.setdefault(key, []).append(it)
            if len(by_rest) > 1:
                def _rest_score(key: str) -> tuple[int, int, float, int, float]:
                    items_r = by_rest[key]
                    max_cap = sum(x.price_inr * x.max_weekly_units for x in items_r)
                    can_reach_floor = 1 if (intake.channel_mode != "food_only" or max_cap >= budget_min) else 0
                    hybrid_affordable = 1 if (
                        intake.channel_mode != "hybrid"
                        or any(x.price_inr <= budget_max * 0.55 for x in items_r)
                    ) else 0
                    total_protein_cap = sum(
                        _item_macros(x)[0] * x.max_weekly_units for x in items_r
                    )
                    efficiency = sum(
                        _item_macros(x)[0] / max(1.0, x.price_inr) for x in items_r
                    )
                    return (
                        hybrid_affordable,
                        can_reach_floor,
                        min(total_protein_cap, targets.weekly_protein_g),
                        len(items_r),
                        efficiency,
                    )

                best_rest = max(by_rest, key=_rest_score)
                eligible = [
                    it
                    for it in eligible
                    if it.channel != "food"
                    or (it.restaurant_id or it.brand_or_restaurant or "default") == best_rest
                ]

    if targets.underweight_fat_loss_warning:
        warnings.append(targets.underweight_fat_loss_warning)

    if not eligible:
        warnings.append(
            "No catalog items matched all dietary, allergy, and appliance constraints."
        )
        macro_status = evaluate_macro_status(
            targets=targets,
            total_protein_g=0.0,
            total_calories_kcal=0.0,
            total_cost_inr=0.0,
            channel_mode=intake.channel_mode,
            eligible_count=0,
        )
        return CartPlan(
            plan_id=f"plan_{uuid.uuid4().hex[:10]}",
            intake=intake,
            targets=targets,
            items=[],
            instamart_items=[],
            food_items=[],
            total_cost_inr=0.0,
            instamart_cost_inr=0.0,
            food_cost_inr=0.0,
            budget_min_inr=budget_min,
            budget_max_inr=budget_max,
            within_budget_tolerance=False,
            budget_status="below_band",
            below_band_after_rebalance=False,
            budget_delta_pct=-100.0,
            total_protein_g=0.0,
            total_calories_kcal=0.0,
            total_carbs_g=0.0,
            total_fat_g=0.0,
            protein_attainment_pct=0.0,
            calorie_attainment_pct=0.0,
            macro_status=macro_status,
            monthly_essentials=[],
            monthly_essentials_cost_inr=0.0,
            monthly_essentials_budget_inr=(
                round(float(intake.monthly_essentials_budget_inr), 2)
                if intake.include_monthly_essentials
                else 0.0
            ),
            warnings=warnings,
            mcp_mode=mcp_mode,  # type: ignore[arg-type]
        )

    by_id: dict[str, CandidateItem] = {it.item_id: it for it in eligible}
    counts: dict[str, int] = {it.item_id: 0 for it in eligible}
    anchor_counts: dict[str, int] = {"egg": 0, "chicken": 0, "fish": 0}
    compatible_recipes = get_compatible_recipe_ingredients(intake)

    def _current_cart_corpus() -> str:
        return " ".join(
            f"{by_id[iid].name} {by_id[iid].category}".lower()
            for iid, q in counts.items()
            if q > 0
        )

    total_cost = 0.0
    im_cost = 0.0
    fd_cost = 0.0
    total_protein = 0.0
    total_calories = 0.0

    def add_unit(item: CandidateItem) -> None:
        nonlocal total_cost, im_cost, fd_cost, total_protein, total_calories
        p, c, _, _ = _item_macros(item)
        counts[item.item_id] += 1
        total_cost = round(total_cost + item.price_inr, 2)
        if item.channel == "instamart":
            im_cost = round(im_cost + item.price_inr, 2)
        else:
            fd_cost = round(fd_cost + item.price_inr, 2)
        total_protein += p
        total_calories += c
        anchor = _anchor_type(item)
        if anchor in anchor_counts:
            anchor_counts[anchor] += 1

    def remove_unit(item: CandidateItem) -> None:
        nonlocal total_cost, im_cost, fd_cost, total_protein, total_calories
        p, c, _, _ = _item_macros(item)
        counts[item.item_id] -= 1
        total_cost = round(total_cost - item.price_inr, 2)
        if item.channel == "instamart":
            im_cost = round(im_cost - item.price_inr, 2)
        else:
            fd_cost = round(fd_cost - item.price_inr, 2)
        total_protein -= p
        total_calories -= c
        anchor = _anchor_type(item)
        if anchor in anchor_counts and anchor_counts[anchor] > 0:
            anchor_counts[anchor] -= 1

    # Phase 1: Hybrid seed — ensure both channels fit cleanly without single_restaurant conflict
    if intake.channel_mode == "hybrid":
        im_items = [
            it
            for it in eligible
            if it.channel == "instamart"
            and not _is_cooking_essential(it)
            and it.price_inr <= budget_max
        ]
        fd_items = [it for it in eligible if it.channel == "food" and it.price_inr <= budget_max]
        if im_items and fd_items:
            best_im = max(
                im_items,
                key=lambda x: _marginal_score(
                    x, 0, targets, total_protein, total_calories, intake, im_cost, fd_cost, anchor_counts
                ),
            )
            fd_pool = [it for it in fd_items if it.price_inr <= budget_max * 0.65] or fd_items
            best_fd = max(
                fd_pool,
                key=lambda x: _marginal_score(
                    x, 0, targets, total_protein, total_calories, intake, im_cost, fd_cost, anchor_counts
                ),
            )
            if total_cost + best_im.price_inr + best_fd.price_inr <= budget_max:
                add_unit(best_im)
                add_unit(best_fd)
            else:
                # Pick highest-scoring affordable pair so single_restaurant Food isn't crowded out
                best_pair: tuple[float, CandidateItem, CandidateItem] | None = None
                for im_c in sorted(im_items, key=lambda x: x.price_inr)[:8]:
                    for fd_c in sorted(fd_items, key=lambda x: x.price_inr)[:6]:
                        if round(im_c.price_inr + fd_c.price_inr, 2) <= budget_max:
                            sc = _marginal_score(
                                im_c, 0, targets, total_protein, total_calories, intake, im_cost, fd_cost, anchor_counts
                            ) + _marginal_score(
                                fd_c, 0, targets, total_protein, total_calories, intake, im_cost, fd_cost, anchor_counts
                            )
                            if best_pair is None or sc > best_pair[0]:
                                best_pair = (sc, im_c, fd_c)
                if best_pair is not None:
                    add_unit(best_pair[1])
                    add_unit(best_pair[2])
                elif total_cost + best_im.price_inr <= budget_max:
                    add_unit(best_im)

    # Phase 1.2: Seed core protein anchors (eggs, chicken, fish) when diet/allergies/budget allow
    if targets.weekly_budget_inr >= 900:
        for anchor_name in ("egg", "chicken", "fish"):
            if anchor_counts.get(anchor_name, 0) > 0:
                continue
            if total_protein >= targets.weekly_protein_g * 0.92:
                break
            anchor_pool = [
                it
                for it in eligible
                if _anchor_type(it) == anchor_name
                and counts[it.item_id] < _effective_max_units(it)
                and round(total_cost + it.price_inr, 2) <= targets.weekly_budget_inr * 0.95
            ]
            if not anchor_pool:
                continue
            # Prefer Instamart anchor in instamart_only/hybrid when budget allows, else best protein/rupee
            best_anchor = max(
                anchor_pool,
                key=lambda it: (
                    1 if (intake.channel_mode != "food_only" and it.channel == "instamart") else 0,
                    _item_macros(it)[0] / max(1.0, it.price_inr),
                ),
            )
            add_unit(best_anchor)

    # Phase 2: Two-stage greedy fill (Pass A: variety-capped, Pass B: sparse-pool / floor top-up)
    aim_budget = targets.weekly_budget_inr
    non_essential_eligible = [it for it in eligible if not _is_cooking_essential(it)]
    n_eligible = len(non_essential_eligible) or len(eligible)
    distinct_families = len(
        {
            _grocery_family(it) or _product_family_key(it)
            for it in non_essential_eligible
        }
    )

    if n_eligible >= 4:
        max_spend_share_inr = round(targets.weekly_budget_inr * 0.35, 2)
        max_protein_share_g = round(targets.weekly_protein_g * 0.45, 2)
    elif n_eligible == 3:
        max_spend_share_inr = round(targets.weekly_budget_inr * 0.45, 2)
        max_protein_share_g = round(targets.weekly_protein_g * 0.55, 2)
    elif n_eligible == 2:
        max_spend_share_inr = round(targets.weekly_budget_inr * 0.60, 2)
        max_protein_share_g = float("inf")
    else:
        max_spend_share_inr = budget_max
        max_protein_share_g = float("inf")

    def _soft_qty_cap(item: CandidateItem) -> int:
        eff_max = _effective_max_units(item)
        if n_eligible >= 4:
            return min(eff_max, 4, max(2, (eff_max + 1) // 2))
        return eff_max

    def _has_selected_family_sibling(item: CandidateItem) -> bool:
        """True when an Instamart item shares a product family with another SKU already in the cart."""
        if n_eligible < 4 or item.channel != "instamart" or counts[item.item_id] > 0:
            return False
        fam = _product_family_key(item)
        return any(
            counts[x.item_id] > 0
            and x.item_id != item.item_id
            and x.channel == "instamart"
            and _product_family_key(x) == fam
            for x in eligible
        )

    def _has_reached_grocery_family_cap(item: CandidateItem, max_skus: int = 2) -> bool:
        """Limit distinct Instamart SKUs per core grocery family when multiple families exist."""
        if (
            n_eligible < 4
            or distinct_families < 3
            or item.channel != "instamart"
            or counts[item.item_id] > 0
        ):
            return False
        gfam = _grocery_family(item)
        if gfam is None:
            return False
        selected_in_fam = sum(
            1
            for x in eligible
            if counts[x.item_id] > 0 and _grocery_family(x) == gfam
        )
        return selected_in_fam >= max_skus

    def _passes_variety_cap(item: CandidateItem) -> bool:
        qty = counts[item.item_id]
        if _is_cooking_essential(item):
            # Avoid selecting duplicate fats if one cooking fat is already included
            if _is_fat_essential(item) and any(
                counts[x.item_id] > 0 for x in eligible if _is_fat_essential(x)
            ):
                return False
            return qty == 0
        if qty == 0:
            # Consolidate whole eggs into a single Instamart egg SKU (scale quantity instead of duplicate lines)
            if (
                n_eligible >= 4
                and item.channel == "instamart"
                and _anchor_type(item) == "egg"
                and any(
                    counts[x.item_id] > 0 and x.item_id != item.item_id
                    for x in eligible
                    if x.channel == "instamart" and _anchor_type(x) == "egg"
                )
            ):
                return False
            # Consolidate Instamart spreads (peanut/nut butter, cheese/fat spreads) to 1 SKU
            if (
                n_eligible >= 4
                and item.channel == "instamart"
                and _is_spread_item(item)
                and any(
                    counts[x.item_id] > 0 and x.item_id != item.item_id
                    for x in eligible
                    if x.channel == "instamart" and _is_spread_item(x)
                )
            ):
                return False
            # Consolidate pack-size duplicates of the same Instamart product (e.g. Brown Chana 1kg / 500g / 250g)
            if _has_selected_family_sibling(item):
                return False
            # Cap distinct SKUs per core grocery family (soya, curd/dahi, paneer, oats, pulses, etc.)
            if _has_reached_grocery_family_cap(item, max_skus=2):
                return False
            # Cap saturated ingredient families (e.g. multiple nearly identical Oats SKUs)
            # during Pass A when diverse alternatives exist so carts aren't all-oats.
            if n_eligible >= 6 and item.channel == "instamart" and any(
                w in item.name.lower() for w in ("oats", "oatmeal", "muesli", "granola")
            ):
                oats_in_cart = [
                    x for x in eligible
                    if counts[x.item_id] > 0
                    and x.channel == "instamart"
                    and any(w in x.name.lower() for w in ("oats", "oatmeal", "muesli", "granola"))
                ]
                oats_spend = sum(counts[x.item_id] * x.price_inr for x in oats_in_cart)
                if len(oats_in_cart) >= 2 or (oats_spend + item.price_inr) > targets.weekly_budget_inr * 0.35:
                    return False
            return True
        if qty >= _soft_qty_cap(item):
            return False
        next_spend = round((qty + 1) * item.price_inr, 2)
        if next_spend > max_spend_share_inr:
            return False
        item_p, _, _, _ = _item_macros(item)
        if (qty + 1) * item_p > max_protein_share_g:
            return False
        return True

    def _greedy_fill(enforce_variety: bool) -> None:
        while True:
            need_macros = (
                total_protein < targets.weekly_protein_g * 0.95
                or total_calories < targets.weekly_calories_kcal * 0.92
            )
            cap = budget_max if (total_cost < budget_min or need_macros) else aim_budget

            affordable = [
                it
                for it in eligible
                if counts[it.item_id] < _effective_max_units(it)
                and round(total_cost + it.price_inr, 2) <= cap
                and (not enforce_variety or _passes_variety_cap(it))
            ]
            if not affordable and total_cost < budget_min:
                affordable = [
                    it
                    for it in eligible
                    if counts[it.item_id] < _effective_max_units(it)
                    and round(total_cost + it.price_inr, 2) <= budget_max
                    and (not enforce_variety or _passes_variety_cap(it))
                ]
            if not affordable:
                break

            # Prefer non-essential foods while macros/floor are being filled
            food_or_macro_candidates = [it for it in affordable if not _is_cooking_essential(it)]
            pool = food_or_macro_candidates if food_or_macro_candidates else affordable

            # Avoid adding pack-size duplicates or >2 distinct SKUs per core grocery family
            if not enforce_variety and n_eligible >= 4:
                non_dup_or_over_fam = [
                    it
                    for it in pool
                    if not _has_selected_family_sibling(it)
                    and not _has_reached_grocery_family_cap(it, max_skus=2)
                ]
                if non_dup_or_over_fam:
                    pool = non_dup_or_over_fam
                elif total_cost >= budget_min:
                    break
                else:
                    non_dup_pack = [
                        it for it in pool if not _has_selected_family_sibling(it)
                    ]
                    if non_dup_pack:
                        pool = non_dup_pack

            # Once weekly protein is near/at 100%, avoid crossing the 108% protein ceiling while topping up budget/calories
            if total_protein >= targets.weekly_protein_g * 0.96:
                non_overshoot = [
                    it
                    for it in pool
                    if (total_protein + _item_macros(it)[0]) <= targets.weekly_protein_g * 1.08
                ]
                if non_overshoot:
                    pool = non_overshoot

            corpus = _current_cart_corpus()
            best_item = max(
                pool,
                key=lambda it: _marginal_score(
                    it,
                    counts[it.item_id],
                    targets,
                    total_protein,
                    total_calories,
                    intake,
                    im_cost,
                    fd_cost,
                    anchor_counts,
                    compatible_recipes,
                    corpus,
                ),
            )
            add_unit(best_item)

    # Pass A: Build a varied basket respecting soft per-item spend/protein/qty caps
    _greedy_fill(enforce_variety=True)

    # Pass B: Only top up past soft variety caps if budget floor or macro targets remain unmet
    if (
        total_cost < budget_min
        or total_protein < targets.weekly_protein_g * 0.90
        or total_calories < targets.weekly_calories_kcal * 0.88
    ):
        _greedy_fill(enforce_variety=False)

    def _repair_budget_floor(respect_protein_cap: bool = False) -> None:
        if total_cost >= budget_min:
            return
        for _ in range(25):
            if total_cost >= budget_min:
                break
            in_cart = [by_id[iid] for iid, qty in counts.items() if qty > 0]
            candidates_up = [
                it
                for it in eligible
                if counts[it.item_id] < _effective_max_units(it)
                and not _has_selected_family_sibling(it)
                and not _has_reached_grocery_family_cap(it, max_skus=2)
            ]
            best_swap: tuple[float, CandidateItem, CandidateItem] | None = None
            for rem in in_cart:
                if _is_cooking_essential(rem):
                    continue
                for add in candidates_up:
                    if rem.item_id == add.item_id or _is_cooking_essential(add):
                        continue
                    new_cost = round(total_cost - rem.price_inr + add.price_inr, 2)
                    if total_cost < new_cost <= budget_max:
                        add_p, add_c, _, _ = _item_macros(add)
                        rem_p, rem_c, _, _ = _item_macros(rem)
                        projected_p = total_protein - rem_p + add_p
                        if respect_protein_cap and projected_p > targets.weekly_protein_g * 1.08:
                            continue
                        # Avoid creating protein overshoot when repairing budget floor
                        p_gain = (
                            (add_p - rem_p) * 0.5
                            if projected_p <= targets.weekly_protein_g * 1.08
                            else -abs(projected_p - targets.weekly_protein_g) * 0.4
                        )
                        c_gain = (add_c - rem_c) * 0.03 if total_calories < targets.weekly_calories_kcal else 0.0
                        gain = (new_cost - total_cost) * 0.15 + p_gain + c_gain
                        if best_swap is None or gain > best_swap[0]:
                            best_swap = (gain, rem, add)
            if best_swap is None:
                break
            _, rem_item, add_item = best_swap
            remove_unit(rem_item)
            add_unit(add_item)

    # Phase 3: Initial budget floor repair — try staying <=108% protein first, then relax if needed
    _repair_budget_floor(respect_protein_cap=True)
    if total_cost < budget_min:
        _repair_budget_floor(respect_protein_cap=False)

    # Phase 3.5: Rebalance excess protein (>108% of target) toward balanced carbs/meals inside ±10% budget
    protein_upper = targets.weekly_protein_g * 1.08
    protein_floor = targets.weekly_protein_g * 0.90
    rebalance_ran = False
    cost_before_rebalance = total_cost
    if total_protein > protein_upper:
        rebalance_ran = True
        for _ in range(15):
            if total_protein <= protein_upper:
                break
            in_cart = [
                by_id[iid]
                for iid, qty in counts.items()
                if qty > 0 and not _is_cooking_essential(by_id[iid])
            ]
            # Prefer replacing high-protein items that are not the sole unit of chicken/fish/egg anchor
            candidates_add = [
                it
                for it in eligible
                if counts[it.item_id] < _effective_max_units(it)
                and not _is_cooking_essential(it)
                and not _has_selected_family_sibling(it)
                and not _has_reached_grocery_family_cap(it, max_skus=2)
            ]
            best_rebalance: tuple[float, CandidateItem, CandidateItem | None] | None = None
            for rem in in_cart:
                rem_p, rem_c, _, _ = _item_macros(rem)
                if rem_p <= 8.0:
                    continue
                rem_anchor = _anchor_type(rem)
                is_sole_anchor = bool(rem_anchor) and anchor_counts.get(rem_anchor, 0) <= 1
                # Option A: Swap excess-protein unit for a balanced lower-protein staple/meal (or leaner same-anchor cut)
                for add in candidates_add:
                    if add.item_id == rem.item_id:
                        continue
                    if is_sole_anchor and _anchor_type(add) != rem_anchor:
                        continue
                    add_p, add_c, _, _ = _item_macros(add)
                    if add_p >= rem_p:
                        continue
                    new_p = total_protein - rem_p + add_p
                    new_cost = round(total_cost - rem.price_inr + add.price_inr, 2)
                    new_cals = total_calories - rem_c + add_c
                    if new_p < protein_floor or not (budget_min <= new_cost <= budget_max):
                        continue
                    if total_calories >= targets.weekly_calories_kcal * 0.90 and new_cals < targets.weekly_calories_kcal * 0.90:
                        continue
                    # Score how close new_p gets to target (100%) while preserving >=90% calories
                    dist_before = abs(total_protein - targets.weekly_protein_g)
                    dist_after = abs(new_p - targets.weekly_protein_g)
                    cal_penalty = 0.02 * max(0.0, targets.weekly_calories_kcal * 0.92 - new_cals)
                    improvement = (dist_before - dist_after) - cal_penalty
                    if improvement > 0 and (best_rebalance is None or improvement > best_rebalance[0]):
                        best_rebalance = (improvement, rem, add)

                # Option B: Trim excess unit if budget floor and protein floor remain intact
                if is_sole_anchor:
                    continue
                trim_p = total_protein - rem_p
                trim_cost = round(total_cost - rem.price_inr, 2)
                trim_cals = total_calories - rem_c
                if (
                    trim_p >= targets.weekly_protein_g * 0.92
                    and trim_cost >= budget_min
                    and trim_cals >= targets.weekly_calories_kcal * 0.86
                ):
                    dist_before = abs(total_protein - targets.weekly_protein_g)
                    dist_after = abs(trim_p - targets.weekly_protein_g)
                    improvement = dist_before - dist_after
                    if improvement > 0 and (best_rebalance is None or improvement > best_rebalance[0]):
                        best_rebalance = (improvement, rem, None)

            if best_rebalance is not None:
                _, rem_item, add_item = best_rebalance
                remove_unit(rem_item)
                if add_item is not None:
                    add_unit(add_item)
                continue

            # Option C: 2-for-1 consolidation swap when 1-for-1 hits budget_min / unit ceilings
            best_pair_rebalance: tuple[float, CandidateItem, CandidateItem, CandidateItem] | None = None
            non_sole_rems = [
                it
                for it in in_cart
                if _item_macros(it)[0] > 8.0
                and not (bool(_anchor_type(it)) and anchor_counts.get(_anchor_type(it) or "", 0) <= 1)
            ]
            # Expand pairs cleanly across up to 8 candidate items in cart
            rems_expanded: list[CandidateItem] = []
            for it in non_sole_rems[:8]:
                for _ in range(min(2, counts[it.item_id])):
                    rems_expanded.append(it)
            for idx_a in range(len(rems_expanded)):
                for idx_b in range(idx_a + 1, len(rems_expanded)):
                    r1 = rems_expanded[idx_a]
                    r2 = rems_expanded[idx_b]
                    if r1.item_id == r2.item_id and counts[r1.item_id] < 2:
                        continue
                    r_p = _item_macros(r1)[0] + _item_macros(r2)[0]
                    r_c = _item_macros(r1)[1] + _item_macros(r2)[1]
                    r_cost = r1.price_inr + r2.price_inr
                    for add in candidates_add:
                        if add.item_id in {r1.item_id, r2.item_id}:
                            continue
                        add_p, add_c, _, _ = _item_macros(add)
                        if add_p >= r_p:
                            continue
                        new_p = total_protein - r_p + add_p
                        new_cost = round(total_cost - r_cost + add.price_inr, 2)
                        new_cals = total_calories - r_c + add_c
                        if new_p < protein_floor or not (budget_min <= new_cost <= budget_max):
                            continue
                        if new_cals < targets.weekly_calories_kcal * 0.86:
                            continue
                        imp = (abs(total_protein - targets.weekly_protein_g) - abs(new_p - targets.weekly_protein_g))
                        if imp > 0 and (best_pair_rebalance is None or imp > best_pair_rebalance[0]):
                            best_pair_rebalance = (imp, r1, r2, add)
            if best_pair_rebalance is None:
                break
            _, r1_item, r2_item, add_item = best_pair_rebalance
            remove_unit(r1_item)
            remove_unit(r2_item)
            add_unit(add_item)

    # Single unified post-rebalance ±10% band check & guardrail
    if total_cost < budget_min:
        _repair_budget_floor(respect_protein_cap=True)
        # If still below floor after capped repair, try non-overshooting low-protein fill within budget_max
        if total_cost < budget_min:
            while True:
                fill_opts = [
                    it
                    for it in eligible
                    if not _is_cooking_essential(it)
                    and counts[it.item_id] < _effective_max_units(it)
                    and round(total_cost + it.price_inr, 2) <= budget_max
                    and (total_protein + _item_macros(it)[0]) <= protein_upper
                ]
                if not fill_opts:
                    break
                best_fill = max(
                    fill_opts,
                    key=lambda it: (
                        _item_macros(it)[1] / max(1.0, it.price_inr),
                        it.price_inr,
                    ),
                )
                add_unit(best_fill)
                if total_cost >= budget_min:
                    break

    while total_cost > budget_max and any(q > 0 for q in counts.values()):
        removable = [by_id[iid] for iid, qty in counts.items() if qty > 0]
        worst = min(
            removable,
            key=lambda it: (
                _item_macros(it)[0] / max(1.0, it.price_inr),
                _item_macros(it)[0],
                -counts[it.item_id],
            ),
        )
        remove_unit(worst)

    below_band_after_rebalance = bool(total_cost < budget_min and rebalance_ran)

    # Separate 1-month cooking essentials allocation only when explicitly enabled on /plan
    if intake.include_monthly_essentials:
        monthly_essentials = _allocate_monthly_essentials(intake, all_eligible)
        monthly_essentials_cost = round(sum(p.line_total_inr for p in monthly_essentials), 2)
        monthly_essentials_budget = round(float(intake.monthly_essentials_budget_inr), 2)
    else:
        monthly_essentials = []
        monthly_essentials_cost = 0.0
        monthly_essentials_budget = 0.0

    # Phase 4: Build final response
    planned_items: list[PlannedCartItem] = []
    for item in eligible:
        qty = counts[item.item_id]
        if qty > 0:
            planned_items.append(_build_planned_item(item, qty))

    planned_items.sort(key=lambda p: (p.item.channel, -p.line_total_inr))
    instamart_items = [p for p in planned_items if p.item.channel == "instamart"]
    food_items = [p for p in planned_items if p.item.channel == "food"]

    total_carbs = round(sum(p.total_carbs_g for p in planned_items), 1)
    total_fat = round(sum(p.total_fat_g for p in planned_items), 1)
    total_protein = round(sum(p.total_protein_g for p in planned_items), 1)
    total_calories = round(sum(p.total_calories_kcal for p in planned_items), 1)

    within_tol = budget_min <= total_cost <= budget_max
    budget_status: BudgetStatus = (
        "below_band" if total_cost < budget_min else "above_band" if total_cost > budget_max else "in_band"
    )
    delta_pct = round(
        ((total_cost - targets.weekly_budget_inr) / targets.weekly_budget_inr) * 100.0,
        2,
    )

    if not within_tol:
        if below_band_after_rebalance:
            warnings.append(
                f"Spend fell below -10% floor (INR {total_cost:.2f} < INR {budget_min:.2f}) after protein rebalance under current constraints."
            )
        else:
            warnings.append(
                f"Total spend INR {total_cost:.2f} is outside the +/-10% band "
                f"[INR {budget_min:.2f}, INR {budget_max:.2f}] under current catalog & constraint limits."
            )

    if intake.channel_mode == "hybrid" and (not instamart_items or not food_items):
        warnings.append(
            "Hybrid mode requested, but constraints/budget favored a single channel."
        )

    protein_pct = round(
        (total_protein / max(1.0, targets.weekly_protein_g)) * 100.0, 1
    )
    cal_pct = round(
        (total_calories / max(1.0, targets.weekly_calories_kcal)) * 100.0, 1
    )
    macro_status = evaluate_macro_status(
        targets=targets,
        total_protein_g=total_protein,
        total_calories_kcal=total_calories,
        total_cost_inr=total_cost,
        channel_mode=intake.channel_mode,
        eligible_count=len(eligible),
    )

    if planned_items and (protein_pct < 60.0 or cal_pct < 50.0):
        gap_note = macro_status.get("calorie_gap_reason")
        if gap_note:
            warnings.append(gap_note)
        else:
            warnings.append(
                f"Macro attainment is partial ({protein_pct}% protein, {cal_pct}% calories) "
                f"under this budget/channel — consider increasing weekly budget or mixing Instamart groceries."
            )

    return CartPlan(
        plan_id=f"plan_{uuid.uuid4().hex[:10]}",
        intake=intake,
        targets=targets,
        items=planned_items,
        instamart_items=instamart_items,
        food_items=food_items,
        total_cost_inr=round(total_cost, 2),
        instamart_cost_inr=round(im_cost, 2),
        food_cost_inr=round(fd_cost, 2),
        budget_min_inr=budget_min,
        budget_max_inr=budget_max,
        within_budget_tolerance=within_tol,
        budget_status=budget_status,
        below_band_after_rebalance=below_band_after_rebalance,
        budget_delta_pct=delta_pct,
        total_protein_g=total_protein,
        total_calories_kcal=total_calories,
        total_carbs_g=total_carbs,
        total_fat_g=total_fat,
        protein_attainment_pct=protein_pct,
        calorie_attainment_pct=cal_pct,
        macro_status=macro_status,
        monthly_essentials=monthly_essentials,
        monthly_essentials_cost_inr=monthly_essentials_cost,
        monthly_essentials_budget_inr=monthly_essentials_budget,
        warnings=warnings,
        mcp_mode=mcp_mode,  # type: ignore[arg-type]
    )


def reroll_cart_item(
    plan: CartPlan,
    target_item_id: str,
    candidates: list[CandidateItem],
    excluded_item_ids: list[str] | None = None,
) -> CartPlan:
    """
    Replace a single disliked item strictly within its same nutritional/culinary line
    (e.g., chicken/egg/fish -> only chicken/egg/fish, never oats/soya/bread),
    keeping the weekly cart inside the ±10% budget band and near target protein.
    """
    intake = plan.intake
    targets = plan.targets
    budget_min = targets.budget_min_inr
    budget_max = targets.budget_max_inr

    target_row = next((p for p in plan.items if p.item.item_id == target_item_id), None)
    essential_row = next(
        (p for p in plan.monthly_essentials if p.item.item_id == target_item_id), None
    )
    if target_row is None and essential_row is None:
        updated = plan.model_copy(deep=True)
        updated.reroll_message = "Selected item was not found in the current plan."
        return updated

    merged_excluded = sorted(
        {
            *(eid.strip() for eid in intake.excluded_item_ids if eid.strip()),
            *(eid.strip() for eid in (excluded_item_ids or []) if eid.strip()),
            target_item_id,
        }
    )
    updated_intake = intake.model_copy(update={"excluded_item_ids": merged_excluded})
    all_eligible = filter_candidates(candidates, updated_intake)

    if essential_row is not None:
        ess_item = essential_row.item
        other_ess = [p for p in plan.monthly_essentials if p.item.item_id != target_item_id]
        spent_other = round(sum(p.line_total_inr for p in other_ess), 2)
        ess_budget = round(float(intake.monthly_essentials_budget_inr or 300.0), 2)
        remaining_ess = round(max(0.0, ess_budget - spent_other), 2)
        same_salt = _is_salt_essential(ess_item)
        ess_candidates = [
            it
            for it in all_eligible
            if _is_cooking_essential(it)
            and (_is_salt_essential(it) == same_salt)
            and it.price_inr <= remaining_ess
        ]
        if not ess_candidates:
            kept = plan.model_copy(deep=True)
            kept.intake = updated_intake
            kind_lbl = "salt" if same_salt else "cooking fat/oil"
            kept.reroll_message = (
                f"No other {kind_lbl} essential fits inside your ₹{ess_budget:.0f} 1-month essentials budget."
            )
            return kept
        replacement = min(ess_candidates, key=lambda it: it.price_inr)
        new_essentials = [*other_ess, _build_planned_item(replacement, 1)]
        updated = plan.model_copy(deep=True)
        updated.intake = updated_intake
        updated.monthly_essentials = new_essentials
        updated.monthly_essentials_cost_inr = round(
            sum(p.line_total_inr for p in new_essentials), 2
        )
        updated.monthly_essentials_budget_inr = ess_budget
        updated.reroll_message = (
            f"Swapped 1-month essential {ess_item.name} → 1x {replacement.name}."
        )
        return updated

    assert target_row is not None
    target_item = target_row.item
    target_group = item_reroll_group(target_item)
    non_ess_reroll = [it for it in all_eligible if not _is_cooking_essential(it)]
    eligible = (
        non_ess_reroll
        if not updated_intake.include_monthly_essentials
        else (non_ess_reroll or all_eligible)
    )
    if updated_intake.single_restaurant_food and target_item.channel == "food":
        rest_key = target_item.restaurant_id or target_item.brand_or_restaurant
        if rest_key:
            eligible = [
                it
                for it in eligible
                if it.channel != "food"
                or (it.restaurant_id or it.brand_or_restaurant) == rest_key
            ]

    # Strict category-line lock: only items in the exact same reroll group
    group_candidates = [it for it in eligible if item_reroll_group(it) == target_group]
    # In hybrid mode, if an animal_protein channel line runs out of fresh items, allow the other animal_protein channel
    if not group_candidates and target_group.startswith("animal_protein_") and updated_intake.channel_mode == "hybrid":
        group_candidates = [
            it for it in eligible if item_reroll_group(it).startswith("animal_protein_")
        ]

    remaining_rows = [p for p in plan.items if p.item.item_id != target_item_id]
    base_cost = round(sum(p.line_total_inr for p in remaining_rows), 2)
    base_protein = round(sum(p.total_protein_g for p in remaining_rows), 1)
    base_calories = round(sum(p.total_calories_kcal for p in remaining_rows), 1)

    in_cart_counts = {p.item.item_id: p.quantity for p in remaining_rows}

    desired_min_protein = min(plan.total_protein_g, targets.weekly_protein_g * 0.95)
    best_choice: tuple[tuple[int, int, int, int, float, float], CandidateItem, int] | None = None
    for cand in group_candidates:
        existing_qty = in_cart_counts.get(cand.item_id, 0)
        eff_max = _effective_max_units(cand)
        max_add = eff_max - existing_qty
        if max_add <= 0:
            continue

        cand_p, cand_c, _, _ = _item_macros(cand)
        is_fresh = 1 if existing_qty == 0 else 0

        for add_qty in range(1, max_add + 1):
            new_cost = round(base_cost + cand.price_inr * add_qty, 2)
            if new_cost > budget_max:
                continue
            within_band = 1 if new_cost >= budget_min else 0
            new_protein = base_protein + cand_p * add_qty
            new_calories = base_calories + cand_c * add_qty

            keeps_min_protein = 1 if new_protein >= desired_min_protein else 0
            protein_in_band = (
                1
                if targets.weekly_protein_g * 0.95 <= new_protein <= targets.weekly_protein_g * 1.08
                else 0
            )
            protein_dist = abs(new_protein - targets.weekly_protein_g)
            cost_dist = abs(new_cost - plan.total_cost_inr)
            cal_dist = abs(new_calories - targets.weekly_calories_kcal)

            score_key = (
                within_band,
                keeps_min_protein,
                protein_in_band,
                is_fresh,
                -protein_dist - (0.04 * cost_dist) - (0.01 * cal_dist),
                -abs(cand_p * add_qty - target_row.total_protein_g),
            )
            if best_choice is None or score_key > best_choice[0]:
                best_choice = (score_key, cand, add_qty)

    if best_choice is None:
        kept = plan.model_copy(deep=True)
        kept.intake = updated_intake
        line_label = (
            "chicken / egg / fish"
            if target_group.startswith("animal_protein_")
            else target_group.replace("_", " ")
        )
        kept.reroll_message = (
            f"No other eligible replacement in the {line_label} line fits your constraints and ±10% budget."
        )
        return kept

    _, chosen_cand, chosen_qty = best_choice
    new_counts = dict(in_cart_counts)
    new_counts[chosen_cand.item_id] = new_counts.get(chosen_cand.item_id, 0) + chosen_qty

    item_lookup: dict[str, CandidateItem] = {p.item.item_id: p.item for p in remaining_rows}
    item_lookup[chosen_cand.item_id] = chosen_cand

    # Protein-preservation top-up: if swapped item had less protein than the disliked item
    # and overall protein fell below desired_min_protein, top up with same-line or protein-dense items
    # (or swap a low-protein carb extra) without violating budget_max or overshoot (>108%).
    def _totals_from_counts() -> tuple[float, float]:
        c_sum = round(sum(item_lookup[iid].price_inr * q for iid, q in new_counts.items() if q > 0), 2)
        p_sum = round(sum(_item_macros(item_lookup[iid])[0] * q for iid, q in new_counts.items() if q > 0), 1)
        return c_sum, p_sum

    cur_cost, cur_protein = _totals_from_counts()
    if cur_protein < desired_min_protein:
        # Prefer adding same-line items first, then any eligible protein-rich item
        topup_pool = sorted(
            eligible,
            key=lambda it: (
                1 if item_reroll_group(it) == target_group else 0,
                _item_macros(it)[0] / max(1.0, it.price_inr),
            ),
            reverse=True,
        )
        for cand in topup_pool:
            if cur_protein >= desired_min_protein:
                break
            while new_counts.get(cand.item_id, 0) < _effective_max_units(cand):
                cand_p = _item_macros(cand)[0]
                if cand_p <= 5.0:
                    break
                if round(cur_cost + cand.price_inr, 2) > budget_max:
                    break
                if cur_protein + cand_p > targets.weekly_protein_g * 1.08:
                    break
                item_lookup[cand.item_id] = cand
                new_counts[cand.item_id] = new_counts.get(cand.item_id, 0) + 1
                cur_cost, cur_protein = _totals_from_counts()
                if cur_protein >= desired_min_protein:
                    break

    if cur_protein < desired_min_protein:
        # Swap excess low-protein carb/snack units if budget_max is tight
        for _ in range(6):
            if cur_protein >= desired_min_protein:
                break
            rem_pool = sorted(
                (
                    item_lookup[iid]
                    for iid, q in new_counts.items()
                    if q > 0
                    and iid != chosen_cand.item_id
                    and not _is_cooking_essential(item_lookup[iid])
                ),
                key=lambda x: _item_macros(x)[0] / max(1.0, x.price_inr),
            )
            add_pool = sorted(
                (
                    it
                    for it in eligible
                    if new_counts.get(it.item_id, 0) < _effective_max_units(it)
                    and _item_macros(it)[0] > 10.0
                ),
                key=lambda it: (
                    1 if item_reroll_group(it) == target_group else 0,
                    _item_macros(it)[0] / max(1.0, it.price_inr),
                ),
                reverse=True,
            )
            swapped = False
            for rem in rem_pool:
                rem_p = _item_macros(rem)[0]
                for add in add_pool:
                    if add.item_id == rem.item_id:
                        continue
                    add_p = _item_macros(add)[0]
                    if add_p <= rem_p:
                        continue
                    new_c = round(cur_cost - rem.price_inr + add.price_inr, 2)
                    new_p = cur_protein - rem_p + add_p
                    if budget_min <= new_c <= budget_max and new_p <= targets.weekly_protein_g * 1.08:
                        new_counts[rem.item_id] -= 1
                        if new_counts[rem.item_id] <= 0:
                            new_counts.pop(rem.item_id, None)
                        item_lookup[add.item_id] = add
                        new_counts[add.item_id] = new_counts.get(add.item_id, 0) + 1
                        cur_cost, cur_protein = _totals_from_counts()
                        swapped = True
                        break
                if swapped:
                    break
            if not swapped:
                break

    planned_items = [
        _build_planned_item(item_lookup[iid], qty)
        for iid, qty in new_counts.items()
        if qty > 0
    ]
    planned_items.sort(key=lambda p: (p.item.channel, -p.line_total_inr))
    instamart_items = [p for p in planned_items if p.item.channel == "instamart"]
    food_items = [p for p in planned_items if p.item.channel == "food"]

    total_cost = round(sum(p.line_total_inr for p in planned_items), 2)
    im_cost = round(sum(p.line_total_inr for p in instamart_items), 2)
    fd_cost = round(sum(p.line_total_inr for p in food_items), 2)
    total_protein = round(sum(p.total_protein_g for p in planned_items), 1)
    total_calories = round(sum(p.total_calories_kcal for p in planned_items), 1)
    total_carbs = round(sum(p.total_carbs_g for p in planned_items), 1)
    total_fat = round(sum(p.total_fat_g for p in planned_items), 1)

    within_tol = budget_min <= total_cost <= budget_max
    budget_status: BudgetStatus = (
        "below_band" if total_cost < budget_min else "above_band" if total_cost > budget_max else "in_band"
    )
    delta_pct = round(
        ((total_cost - targets.weekly_budget_inr) / targets.weekly_budget_inr) * 100.0,
        2,
    )
    warnings: list[str] = []
    if targets.underweight_fat_loss_warning:
        warnings.append(targets.underweight_fat_loss_warning)
    if not within_tol:
        warnings.append(
            f"Total spend INR {total_cost:.2f} is outside the +/-10% band "
            f"[INR {budget_min:.2f}, INR {budget_max:.2f}] after reroll."
        )

    macro_status = evaluate_macro_status(
        targets=targets,
        total_protein_g=total_protein,
        total_calories_kcal=total_calories,
        total_cost_inr=total_cost,
        channel_mode=updated_intake.channel_mode,
        eligible_count=len(eligible),
    )

    line_label = (
        "chicken / egg / fish"
        if target_group.startswith("animal_protein_")
        else target_group.replace("_", " ")
    )
    return CartPlan(
        plan_id=f"plan_{uuid.uuid4().hex[:10]}",
        intake=updated_intake,
        targets=targets,
        items=planned_items,
        instamart_items=instamart_items,
        food_items=food_items,
        total_cost_inr=total_cost,
        instamart_cost_inr=im_cost,
        food_cost_inr=fd_cost,
        budget_min_inr=budget_min,
        budget_max_inr=budget_max,
        within_budget_tolerance=within_tol,
        budget_status=budget_status,
        below_band_after_rebalance=False,
        budget_delta_pct=delta_pct,
        total_protein_g=total_protein,
        total_calories_kcal=total_calories,
        total_carbs_g=total_carbs,
        total_fat_g=total_fat,
        protein_attainment_pct=round(
            (total_protein / max(1.0, targets.weekly_protein_g)) * 100.0, 1
        ),
        calorie_attainment_pct=round(
            (total_calories / max(1.0, targets.weekly_calories_kcal)) * 100.0, 1
        ),
        macro_status=macro_status,
        monthly_essentials=plan.monthly_essentials,
        monthly_essentials_cost_inr=plan.monthly_essentials_cost_inr,
        monthly_essentials_budget_inr=plan.monthly_essentials_budget_inr,
        warnings=warnings,
        reroll_message=(
            f"Swapped {target_item.name} → {chosen_qty}x {chosen_cand.name} (same {line_label} line)."
        ),
        mcp_mode=plan.mcp_mode,
    )


def filter_monthly_candidates(
    candidates: list[CandidateItem], request: MonthlyEssentialsRequest
) -> list[CandidateItem]:
    """Filter Instamart catalog items for the independent monthly essentials planner."""
    excluded = {eid.strip() for eid in request.excluded_item_ids if eid.strip()}
    eligible: list[CandidateItem] = []
    for item in candidates:
        if item.channel != "instamart" or item.item_id in excluded:
            continue
        if not is_diet_compatible(item.diet_classification, request.dietary_preference):
            continue
        if not is_allergy_safe(
            item.allergens,
            request.allergies,
            item_text=f"{item.name} {item.category} {item.description}",
        ):
            continue
        if not is_appliance_compatible(
            item.appliance_options, item.requires_fridge, request.appliances
        ):
            continue
        eligible.append(item)
    return eligible


def _is_pantry_staple(item: CandidateItem) -> bool:
    """Identify dry, shelf-friendly 1-month pantry staples (excludes fresh meat/eggs/curd)."""
    if _is_cooking_essential(item) or _anchor_type(item) is not None:
        return False
    if item.requires_fridge:
        return False
    cat = item.category.lower()
    if cat in {"spreads", "grains", "breakfast_grains", "pulses", "flour", "supplements"}:
        return True
    name_l = item.name.lower()
    return any(
        kw in name_l
        for kw in (
            "oats",
            "quinoa",
            "poha",
            "sattu",
            "chana",
            "besan",
            "dal",
            "peanut butter",
            "almond butter",
            "whey",
            "honey",
            "masala",
            "spice",
            "turmeric",
            "pepper",
            "jeera",
        )
    )


def optimize_monthly_essentials(
    request: MonthlyEssentialsRequest,
    candidates: list[CandidateItem],
    mcp_mode: str = "mock",
) -> MonthlyEssentialsPlan:
    """
    Independently build a 1-month cooking & pantry essentials cart strictly
    within `request.monthly_budget_inr`, decoupled from the weekly ±10% plan.
    """
    budget = round(float(request.monthly_budget_inr), 2)
    eligible = filter_monthly_candidates(candidates, request)
    warnings: list[str] = []

    chosen = _select_salt_and_fat_essentials(
        budget=budget,
        appliances=request.appliances,
        allergies=request.allergies,
        all_eligible=eligible,
    )
    chosen_ids = {p.item.item_id for p in chosen}
    chosen_families = {_product_family_key(p.item) for p in chosen}
    has_spread = any(_is_spread_item(p.item) for p in chosen)
    spent = round(sum(p.line_total_inr for p in chosen), 2)
    remaining = round(max(0.0, budget - spent), 2)

    if request.scope == "pantry_staples" and remaining > 0:
        pantry_pool = sorted(
            (
                it
                for it in eligible
                if it.item_id not in chosen_ids and _is_pantry_staple(it) and it.price_inr <= remaining
            ),
            key=lambda it: (
                1 if _is_spread_item(it) else 0,
                _item_macros(it)[0] / max(1.0, it.price_inr),
                -it.price_inr,
            ),
            reverse=True,
        )
        for cand in pantry_pool:
            if cand.price_inr > remaining:
                continue
            if _is_spread_item(cand) and has_spread:
                continue
            fam = _product_family_key(cand)
            if fam in chosen_families:
                continue
            chosen.append(_build_planned_item(cand, 1))
            chosen_ids.add(cand.item_id)
            chosen_families.add(fam)
            if _is_spread_item(cand):
                has_spread = True
            spent = round(spent + cand.price_inr, 2)
            remaining = round(max(0.0, budget - spent), 2)

    if not chosen:
        if eligible:
            warnings.append(
                f"No eligible 1-month essentials fit within ₹{budget:.0f} under your appliance/allergy settings."
            )
        else:
            warnings.append(
                "No Instamart essentials matched your dietary, allergy, appliance, and cook-time constraints."
            )
    elif not _has_cooking_appliances(request.appliances) and request.scope == "cooking_basics":
        warnings.append(
            "No cooking appliances selected — showing only zero-prep essentials matching your setup."
        )

    return MonthlyEssentialsPlan(
        plan_id=f"ess_{uuid.uuid4().hex[:10]}",
        request=request,
        items=chosen,
        total_cost_inr=spent,
        monthly_budget_inr=budget,
        remaining_budget_inr=round(max(0.0, budget - spent), 2),
        within_budget=spent <= budget,
        scope=request.scope,
        warnings=warnings,
        mcp_mode=mcp_mode,  # type: ignore[arg-type]
    )


def reroll_monthly_essential(
    plan: MonthlyEssentialsPlan,
    target_item_id: str,
    candidates: list[CandidateItem],
    excluded_item_ids: list[str] | None = None,
) -> MonthlyEssentialsPlan:
    """Swap a single disliked monthly essential cleanly within `plan.monthly_budget_inr`."""
    target_row = next((p for p in plan.items if p.item.item_id == target_item_id), None)
    if target_row is None:
        kept = plan.model_copy(deep=True)
        kept.reroll_message = "Selected item was not found in the current monthly essentials list."
        return kept

    merged_excluded = sorted(
        {
            *(eid.strip() for eid in plan.request.excluded_item_ids if eid.strip()),
            *(eid.strip() for eid in (excluded_item_ids or []) if eid.strip()),
            target_item_id,
        }
    )
    updated_req = plan.request.model_copy(update={"excluded_item_ids": merged_excluded})
    eligible = filter_monthly_candidates(candidates, updated_req)

    other_rows = [p for p in plan.items if p.item.item_id != target_item_id]
    other_ids = {p.item.item_id for p in other_rows}
    has_other_salt = any(_is_salt_essential(p.item) for p in other_rows)
    has_other_fat = any(_is_fat_essential(p.item) for p in other_rows)
    has_other_spread = any(_is_spread_item(p.item) for p in other_rows)

    budget = round(float(plan.monthly_budget_inr), 2)
    spent_other = round(sum(p.line_total_inr for p in other_rows), 2)
    remaining = round(max(0.0, budget - spent_other), 2)

    target_item = target_row.item
    target_is_salt = _is_salt_essential(target_item)
    target_is_fat = _is_fat_essential(target_item)

    if target_is_salt:
        pool = [
            it
            for it in eligible
            if it.item_id not in other_ids and _is_salt_essential(it) and it.price_inr <= remaining
        ]
        kind_lbl = "salt"
    elif target_is_fat:
        pool = [
            it
            for it in eligible
            if it.item_id not in other_ids and _is_fat_essential(it) and it.price_inr <= remaining
        ]
        kind_lbl = "cooking fat/oil"
    else:
        pool = [
            it
            for it in eligible
            if it.item_id not in other_ids
            and _is_pantry_staple(it)
            and not (_is_salt_essential(it) and has_other_salt)
            and not (_is_fat_essential(it) and has_other_fat)
            and not (_is_spread_item(it) and has_other_spread)
            and it.price_inr <= remaining
        ]
        kind_lbl = "pantry staple"

    if not pool:
        kept = plan.model_copy(deep=True)
        kept.request = updated_req
        kept.reroll_message = (
            f"No other {kind_lbl} essential fits inside your ₹{budget:.0f} monthly budget."
        )
        return kept

    replacement = (
        min(pool, key=lambda it: it.price_inr)
        if (target_is_salt or target_is_fat)
        else max(pool, key=lambda it: (_item_macros(it)[0] / max(1.0, it.price_inr), -it.price_inr))
    )
    new_items = [*other_rows, _build_planned_item(replacement, 1)]
    new_total = round(sum(p.line_total_inr for p in new_items), 2)
    return MonthlyEssentialsPlan(
        plan_id=f"ess_{uuid.uuid4().hex[:10]}",
        request=updated_req,
        items=new_items,
        total_cost_inr=new_total,
        monthly_budget_inr=budget,
        remaining_budget_inr=round(max(0.0, budget - new_total), 2),
        within_budget=new_total <= budget,
        scope=plan.scope,
        warnings=[],
        reroll_message=f"Swapped 1-month essential {target_item.name} → 1x {replacement.name}.",
        mcp_mode=plan.mcp_mode,
    )
