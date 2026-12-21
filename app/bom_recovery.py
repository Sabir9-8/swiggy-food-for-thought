"""Resilient Partial-BOM Fallback & Targeted Reroll Pipeline.

When a recipe matrix requires N ingredients (e.g., 14) and only a subset (e.g., 9)
are available/in-stock for the active Swiggy MCP addressId, this module classifies
every BOM item by role and executes a strict 5-tier recovery order BEFORE declaring
an item missing:

  Role Classification:
    - core_anchor:        primary proteins (eggs, chicken, fish, paneer, tofu, curd,
                          legumes, soya, sprouts, roasted chana, milk) and satiety
                          bases (atta, rice, oats, poha, ragi, bread, besan)
    - functional_enabler: salt, cooking oil, butter, ghee, key spices (protected
                          when cooking appliances are enabled)
    - optional_swappable: garnishes, secondary sauces, specialty produce & snacks

  Tiered Recovery Order:
    1. Query/alias retry       (strict word-boundary aliases: palak/spinach, dahi/curd, ...)
    2. Same-role substitution  (matching diet, allergies, appliances, cook time, weekly caps)
    3. Slot-level Food fallback (route ONLY affected slot losing anchor protein to Swiggy Food)
    4. Targeted recipe reroll  (reroll ONLY affected recipes toward computable available SKUs)
    5. Last-resort trim        (drop low-value optional extras first; keep cooking essentials)
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Literal

from app.models import (
    BOMItem,
    CatalogItem,
    IngredientRole,
    MealSlotEntry,
    PlanItem,
    RecoveryEvent,
    RecoveryStatus,
    StudentIntake,
)
from app.recipes import RECIPE_LIBRARY, RecipeSpec
from app.taxonomy import (
    DAIRY_REGEX,
    EGG_REGEX,
    FISH_REGEX,
    JAIN_FORBIDDEN_REGEX,
    MEAT_REGEX,
    NON_FOOD_REGEX,
    matches_same_alias_group,
    matching_alias_groups,
    normalize_protein_bucket,
    text_matches_allergen,
)

_CORE_PROTEIN_BUCKETS = {"eggs", "meat", "fish", "dairy", "supplement"}
_SATIETY_BASE_PATTERN = re.compile(
    r"\b(?:atta|rice|basmati|oats|poha|ragi|bread|besan|flour|millet|quinoa|dalia)\b",
    re.IGNORECASE,
)
_PRIMARY_PLANT_PROTEIN_PATTERN = re.compile(
    r"\b(?:soya|soy|nutrela|tofu|dal|lentils?|moong|toor|arhar|rajma|chana|sprouts|tempayy)\b",
    re.IGNORECASE,
)
_ENABLER_PATTERN = re.compile(
    r"\b(?:salt|namak|oil|cooking\s+oil|butter|ghee|turmeric|haldi|masala|spice|spices|jeera|pepper|cumin)\b",
    re.IGNORECASE,
)
_OPTIONAL_PATTERN = re.compile(
    r"\b(?:garnish|coriander|dhania|mint|sauce|ketchup|chutney|makhana|almond|almonds|badam|banana|apple|spinach|palak|tomato|tamatar|mixed\s+vegetables?|mixed\s+veggies?|capsicum)\b",
    re.IGNORECASE,
)


def classify_ingredient_role(
    name: str,
    *,
    is_essential: bool = False,
    category_group: str = "",
    protein_bucket: str = "plant_legume",
) -> IngredientRole:
    """Classify any BOM ingredient into core_anchor, functional_enabler, or optional_swappable."""
    low = (name or "").strip().lower()
    bucket = normalize_protein_bucket(protein_bucket)

    if is_essential or category_group == "pantry_seasoning" or _ENABLER_PATTERN.search(low):
        # Peanut butter is a core snack/protein spread, not a cooking oil/butter enabler
        if "peanut butter" not in low and "almond butter" not in low:
            return "functional_enabler"

    if category_group in {"eggs", "poultry", "seafood", "dairy", "legumes", "grains", "supplement"}:
        return "core_anchor"
    if bucket in _CORE_PROTEIN_BUCKETS:
        return "core_anchor"
    if _PRIMARY_PLANT_PROTEIN_PATTERN.search(low) or _SATIETY_BASE_PATTERN.search(low):
        return "core_anchor"
    if _OPTIONAL_PATTERN.search(low) or category_group in {"vegetables", "fruits", "snacks", "condiments"}:
        return "optional_swappable"
    return "optional_swappable"


def is_anchor_protein_ingredient(name: str, protein_bucket: str = "plant_legume") -> bool:
    """True when an ingredient is a primary protein anchor (eggs, chicken, fish, paneer, curd, legumes)."""
    bucket = normalize_protein_bucket(protein_bucket)
    if bucket in {"eggs", "meat", "fish", "dairy", "supplement"}:
        if "butter" in name.lower() or "ghee" in name.lower():
            return False
        return True
    return bool(_PRIMARY_PLANT_PROTEIN_PATTERN.search(name or ""))


def sku_passes_hard_filters(sku: CatalogItem, intake: StudentIntake) -> bool:
    """Strict word-boundary diet, allergy, appliance, cook-time, and non-food checks."""
    if not sku.in_stock:
        return False
    if sku.source == "instamart" and NON_FOOD_REGEX.search(sku.name):
        return False
    if sku.source == "food" and not intake.allow_food_topup:
        return False

    low = f"{sku.name} {sku.brand}".lower()
    if any(j in low for j in ("chips", "namkeen", "bhujia", "amrakhand", "shrikhand", "ice cream", "candy", "cookie", "biscuit", "cake")):
        return False

    tags = {t.lower() for t in sku.diet_tags}
    diet = intake.diet
    if diet == "veg":
        if EGG_REGEX.search(low) or MEAT_REGEX.search(low) or FISH_REGEX.search(low):
            return False
        if tags and "veg" not in tags:
            return False
    elif diet == "jain":
        if JAIN_FORBIDDEN_REGEX.search(low):
            return False
        if tags and "jain" not in tags:
            return False
    elif diet == "vegan":
        if EGG_REGEX.search(low) or MEAT_REGEX.search(low) or FISH_REGEX.search(low) or DAIRY_REGEX.search(low):
            return False
        if tags and "vegan" not in tags:
            return False
    elif diet == "egg":
        if MEAT_REGEX.search(low) or FISH_REGEX.search(low):
            return False
        if tags and "egg" not in tags:
            return False

    item_allergens = {a.lower() for a in sku.allergens}
    for al in intake.allergies:
        key = al.strip().lower()
        if not key:
            continue
        if key in item_allergens or text_matches_allergen(low, key):
            return False
        if key in {"lactose", "milk"} and "dairy" in item_allergens:
            return False
        if key in {"egg", "eggs"} and ({"egg", "eggs"} & item_allergens):
            return False
        if key == "soya" and "soy" in item_allergens:
            return False
        if key == "peanuts" and "peanut" in item_allergens:
            return False
        if key == "wheat" and "gluten" in item_allergens:
            return False

    avail_apps = {a.lower() for a in intake.appliances}
    for req in sku.required_appliances:
        if req.lower() not in avail_apps:
            return False

    if sku.active_cook_minutes > intake.max_cook_minutes_per_day:
        return False

    return True


def _sku_weekly_cap_ok(sku: CatalogItem, current_qty: int = 1) -> bool:
    """Ensure substitute respects human weekly caps."""
    low = sku.name.lower()
    if "soya" in low and (sku.pack_grams or 200.0) * current_qty > 300.0:
        return False
    if EGG_REGEX.search(low) and sku.source == "instamart" and (sku.unit_count or 1) * current_qty > 18:
        return False
    if any(t in low for t in ("chicken", "fish", "rohu")) and sku.source == "instamart":
        if (sku.pack_grams or 500.0) * current_qty > 1000.0:
            return False
    return True


def find_alias_retry_sku(
    bom: BOMItem,
    catalog: list[CatalogItem],
    intake: StudentIntake,
) -> CatalogItem | None:
    """Tier 1: Strict word-boundary alias retry (palak/spinach, dahi/curd, namak/salt, ...)."""
    want_food = bom.storage_kind == "food_topup"
    cands = [
        sku
        for sku in catalog
        if sku_passes_hard_filters(sku, intake)
        and ((sku.source == "food") == want_food)
        and matches_same_alias_group(bom.canonical_name, sku.name)
    ]
    if not cands:
        return None
    # Prefer matching canonical protein bucket + lower price
    target_bucket = normalize_protein_bucket(bom.protein_bucket)
    cands.sort(
        key=lambda s: (
            0 if normalize_protein_bucket(s.protein_bucket) == target_bucket else 1,
            s.price_inr,
        )
    )
    return cands[0]


def find_same_role_substitute(
    bom: BOMItem,
    role: IngredientRole,
    catalog: list[CatalogItem],
    intake: StudentIntake,
    already_used_ids: set[str] | None = None,
) -> CatalogItem | None:
    """Tier 2: Same-role in-stock substitution respecting diet, allergies, appliances, time, and caps."""
    if bom.storage_kind == "food_topup":
        return None

    used = already_used_ids or set()
    target_bucket = normalize_protein_bucket(bom.protein_bucket)
    is_satiety_base = bool(_SATIETY_BASE_PATTERN.search(bom.canonical_name))
    is_anchor_prot = is_anchor_protein_ingredient(bom.canonical_name, target_bucket)
    low_target = bom.canonical_name.lower()

    eligible = [
        sku
        for sku in catalog
        if sku.source == "instamart"
        and sku_passes_hard_filters(sku, intake)
        and _sku_weekly_cap_ok(sku, 1)
    ]

    matches: list[tuple[int, float, CatalogItem]] = []
    for sku in eligible:
        sku_bucket = normalize_protein_bucket(sku.protein_bucket)
        sku_role = classify_ingredient_role(
            sku.name,
            category_group=sku.category_group,
            protein_bucket=sku_bucket,
        )
        if sku_role != role:
            continue

        rank = 99
        sku_low = sku.name.lower()

        if role == "functional_enabler":
            # Keep salt->salt, oil/butter/ghee->oil/butter/ghee, spice->spice
            if ("salt" in low_target or "namak" in low_target) and ("salt" in sku_low or "namak" in sku_low):
                rank = 0
            elif any(f in low_target for f in ("oil", "butter", "ghee")) and any(
                f in sku_low for f in ("oil", "butter", "ghee")
            ):
                rank = 0 if (("oil" in low_target) == ("oil" in sku_low)) else 1
            elif any(s in low_target for s in ("turmeric", "haldi", "masala", "spice")) and any(
                s in sku_low for s in ("turmeric", "haldi", "masala", "spice", "jeera", "pepper")
            ):
                rank = 0
            else:
                continue
        elif role == "core_anchor":
            if is_anchor_prot and not is_satiety_base:
                # Primary protein -> substitute with another primary protein (prefer same bucket!)
                if not is_anchor_protein_ingredient(sku.name, sku_bucket):
                    continue
                if sku_bucket == target_bucket:
                    rank = 0
                elif sku.item_id in used:
                    # Do NOT pretend an already-allocated different-bucket item (e.g. dinner dal) replaced missing fish/chicken!
                    continue
                elif target_bucket in {"meat", "fish", "eggs"} and sku_bucket in {"meat", "fish", "eggs", "dairy"}:
                    rank = 1
                elif target_bucket == "dairy" and sku_bucket in {"dairy", "plant_legume"} and sku.protein_g >= 15.0:
                    rank = 1
                elif target_bucket == "plant_legume" and sku_bucket == "plant_legume" and sku.protein_g >= 15.0:
                    rank = 1
                elif sku_bucket == "supplement" and sku.protein_g >= 18.0:
                    rank = 2
                else:
                    continue
            elif is_satiety_base:
                # Satiety carb base -> substitute with another satiety carb base
                if not _SATIETY_BASE_PATTERN.search(sku.name):
                    continue
                rank = 0 if sku.category_group == bom.category_group else 1
            else:
                continue
        else:
            # optional_swappable: prefer same category (veg->veg, fruit->fruit, snack->snack)
            if sku.category_group == bom.category_group:
                rank = 0
            else:
                rank = 2

        unused_pref = 0 if sku.item_id not in used else 1
        matches.append((rank * 2 + unused_pref, sku.price_inr, sku))

    if not matches:
        return None
    matches.sort(key=lambda t: (t[0], t[1]))
    return matches[0][2]


_HIGH_CONF_PORTION_RE = re.compile(
    r"\b\d+\s*(?:g|gm|gms|gram|grams|kg|ml|l|pcs?|pieces?|eggs?|rotis?|chapatis?|parathas?|idlis?)\b",
    re.IGNORECASE,
)
_MED_CONF_PORTION_RE = re.compile(
    r"\b(?:bowl|plate|thali|combo|meal|box|platter|half|full|regular|large)\b",
    re.IGNORECASE,
)
_VARIANCE_BY_CONFIDENCE: dict[str, float] = {
    "high": 0.15,
    "medium": 0.22,
    "low": 0.30,
}


def infer_portion_confidence(name: str, pack_size_text: str = "") -> Literal["high", "medium", "low"]:
    """Infer restaurant portion-size confidence from dish title & pack size text."""
    text = f"{name or ''} {pack_size_text or ''}".strip()
    if _HIGH_CONF_PORTION_RE.search(text):
        return "high"
    if _MED_CONF_PORTION_RE.search(text):
        return "medium"
    return "low"


def estimate_variance_pct(confidence: Literal["high", "medium", "low"]) -> float:
    """Return fractional macro uncertainty band for restaurant estimates."""
    return _VARIANCE_BY_CONFIDENCE.get(confidence, 0.30)


def macro_range(value: float, variance_pct: float) -> tuple[float, float]:
    """Return conservative (low, high) macro range for an estimated restaurant value."""
    v = max(0.0, float(value))
    pct = max(0.0, min(0.60, float(variance_pct)))
    return round(v * (1.0 - pct), 1), round(v * (1.0 + pct), 1)


def effective_food_fallback_cost(
    price_inr: float,
    *,
    delivery_buffer_inr: float = 45.0,
) -> float:
    """Estimate all-in Swiggy Food cost including delivery, packaging & platform fees."""
    return round(max(0.0, float(price_inr)) + max(0.0, float(delivery_buffer_inr)), 2)


def find_food_fallback_for_slot(
    entry: MealSlotEntry,
    catalog: list[CatalogItem],
    intake: StudentIntake,
    *,
    remaining_budget_inr: float | None = None,
    delivery_buffer_inr: float = 45.0,
    resolver: Any | None = None,
    budget_tolerance_high: float = 1.10,
) -> CatalogItem | None:
    """Tier 3: Route ONLY an affected meal slot losing its core protein anchor to Swiggy Food.

    Improvements over naive title/protein sorting:
    1. Resolves missing Food macros through the 3-tier NutritionResolver cache when supplied.
    2. Scores by protein-gram AND calorie-band closeness to the affected meal slot (not title alone).
    3. Gates candidates on `price + delivery_buffer_inr <= remaining_budget_inr * 1.10` so a
       restaurant fallback never silently blows the student's budget (returning None lets recovery
       prefer a same-role Instamart substitute or cap-safe donor-recipe repeat).
    4. Tags the returned copy with `nutrition_source="food_estimate"` while keeping `source="food"`
       intact for Swiggy Food cart sync routing.
    """
    if not intake.allow_food_topup:
        return None
    target_prot = max(1.0, float(entry.protein_g or 20.0))
    target_cal = max(100.0, float(entry.calories_kcal or 450.0))
    budget_cap = (
        max(0.0, float(remaining_budget_inr)) * budget_tolerance_high
        if remaining_budget_inr is not None
        else None
    )

    scored: list[tuple[float, CatalogItem]] = []
    for sku in catalog:
        if sku.source != "food" or not sku_passes_hard_filters(sku, intake):
            continue

        all_in_cost = effective_food_fallback_cost(sku.price_inr, delivery_buffer_inr=delivery_buffer_inr)
        if budget_cap is not None and all_in_cost > budget_cap + 1e-6:
            continue

        prot = float(sku.protein_g or 0.0)
        cals = float(sku.calories_kcal or 0.0)
        if (prot <= 0 or cals <= 0) and resolver is not None:
            try:
                resolved = resolver.resolve_item(sku)
                prot = float(getattr(resolved, "protein_g", prot) or prot)
                cals = float(getattr(resolved, "calories_kcal", cals) or cals)
            except Exception:
                pass

        # Protein-gram and calorie-band distance (lower is better)
        prot_err = abs(prot - target_prot) / target_prot
        cal_err = abs(cals - target_cal) / target_cal
        # Penalize under-delivering protein more heavily than modest overshoot
        under_prot_penalty = 0.35 * max(0.0, (target_prot - prot) / target_prot)
        cost_ratio = all_in_cost / max(target_prot * 10.0, 150.0)
        score = (prot_err * 0.50) + (cal_err * 0.30) + under_prot_penalty + (cost_ratio * 0.20)

        # Keep source="food" for cart_sync routing, tag provenance as "food_estimate"
        tagged = sku.model_copy(
            update={
                "protein_g": prot,
                "calories_kcal": cals,
                "nutrition_source": "food_estimate",
            }
        )
        scored.append((score, tagged))

    if not scored:
        return None
    scored.sort(key=lambda pair: (pair[0], pair[1].price_inr))
    return scored[0][1]


def _recipe_computable_from_available(
    recipe: RecipeSpec,
    available_alias_groups: set[str],
    missing_alias_groups: set[str],
    intake: StudentIntake,
) -> tuple[bool, float]:
    """Score how well `recipe` can be made purely from in-stock + pantry/bulk ingredients."""
    from app.recipe_planner import _recipe_compatible

    if not _recipe_compatible(recipe, intake):
        return False, -1.0

    # Check non-essential ingredients
    total_ing = 0
    matched = 0
    blocked = False
    for ing in recipe.ingredients:
        if ing.is_essential:
            continue
        total_ing += 1
        groups = matching_alias_groups(ing.canonical_name)
        if groups and (groups & missing_alias_groups) and not (groups & available_alias_groups):
            blocked = True
        if groups and (groups & available_alias_groups):
            matched += 1
        elif ing.storage_kind == "bulk_shelf_stable":
            matched += 0.5  # pantry/bulk fallback friendly
    if blocked or total_ing == 0:
        return False, -1.0
    coverage = matched / total_ing
    return coverage >= 0.5, coverage


def find_computable_reroll_recipe(
    entry: MealSlotEntry,
    available_names: Iterable[str],
    missing_names: Iterable[str],
    intake: StudentIntake,
    existing_matrix: list[MealSlotEntry],
    excluded_ids: set[str] | None = None,
) -> RecipeSpec | None:
    """Tier 4: Reroll ONLY an affected slot toward a recipe computable from available + pantry items."""
    avail_groups: set[str] = set()
    for n in available_names:
        avail_groups |= matching_alias_groups(n)

    miss_groups: set[str] = set()
    for n in missing_names:
        miss_groups |= matching_alias_groups(n)

    excl = set(excluded_ids or set()) | {entry.recipe_id}
    used_counts: dict[str, int] = {}
    for e in existing_matrix:
        if not e.is_pg_covered:
            used_counts[e.recipe_id] = used_counts.get(e.recipe_id, 0) + 1

    # Soft default cap = 2 repeats/week; auto-relax to 3 -> 4 -> unlimited ONLY when
    # other computable recipes are unavailable due to stock shortages.
    eligible: list[tuple[float, int, RecipeSpec]] = []
    for recipe in RECIPE_LIBRARY:
        if recipe.slot != entry.slot or recipe.recipe_id in excl:
            continue
        ok, coverage = _recipe_computable_from_available(recipe, avail_groups, miss_groups, intake)
        if not ok:
            continue
        uses = used_counts.get(recipe.recipe_id, 0)
        prot_close = -abs(recipe.protein_g - entry.protein_g) * 0.05
        cal_close = -abs(recipe.calories_kcal - entry.calories_kcal) * 0.002
        repeat_pen = uses * 0.35
        eligible.append((coverage * 5.0 + prot_close + cal_close - repeat_pen, uses, recipe))

    if not eligible:
        return None

    for cap in (2, 3, 4):
        within_cap = [(score, recipe) for score, uses, recipe in eligible if uses < cap]
        if within_cap:
            within_cap.sort(key=lambda t: t[0], reverse=True)
            return within_cap[0][1]

    eligible.sort(key=lambda t: t[0], reverse=True)
    return eligible[0][2]


def summarize_recovery(
    bom_items: list[BOMItem],
    events: list[RecoveryEvent],
) -> dict[str, int]:
    """Build honest per-item status summary across available/substituted/food_fallback/rerolled/dropped."""
    summary: dict[str, int] = {
        "available": 0,
        "substituted": 0,
        "food_fallback": 0,
        "rerolled": 0,
        "dropped": 0,
    }
    for bom in bom_items:
        status: RecoveryStatus = bom.recovery_status or "available"
        summary[status] = summary.get(status, 0) + 1
    # Count rerolled slots recorded as events if their original ingredient isn't already in bom_items
    event_rerolls = sum(1 for ev in events if ev.status == "rerolled")
    if event_rerolls > summary["rerolled"]:
        summary["rerolled"] = event_rerolls
    event_food = sum(1 for ev in events if ev.status == "food_fallback")
    if event_food > summary["food_fallback"]:
        summary["food_fallback"] = event_food
    event_dropped = sum(1 for ev in events if ev.status == "dropped")
    if event_dropped > summary["dropped"]:
        summary["dropped"] = event_dropped
    return summary
