"""Canonical protein buckets and word-boundary regex matchers.

Fixes two root-cause bugs from the previous build:
1. Naive `"egg" in name` matched `"veggies"` ("v" + "egg" + "ies").
2. `protein_bucket` split between `"egg"` (food dishes) and `"eggs"` (Instamart SKUs).
"""

from __future__ import annotations

import re
from typing import Literal

ProteinBucket = Literal[
    "eggs",
    "meat",
    "fish",
    "dairy",
    "plant_legume",
    "supplement",
    "food_meal",
]

CANONICAL_PROTEIN_BUCKETS: tuple[ProteinBucket, ...] = (
    "eggs",
    "meat",
    "fish",
    "dairy",
    "plant_legume",
    "supplement",
    "food_meal",
)

_BUCKET_ALIASES: dict[str, ProteinBucket] = {
    "egg": "eggs",
    "eggs": "eggs",
    "omelette": "eggs",
    "meat": "meat",
    "chicken": "meat",
    "poultry": "meat",
    "mutton": "meat",
    "pork": "meat",
    "beef": "meat",
    "fish": "fish",
    "seafood": "fish",
    "prawn": "fish",
    "prawns": "fish",
    "dairy": "dairy",
    "milk": "dairy",
    "curd": "dairy",
    "yogurt": "dairy",
    "paneer": "dairy",
    "cheese": "dairy",
    "plant_legume": "plant_legume",
    "plant": "plant_legume",
    "legume": "plant_legume",
    "legumes": "plant_legume",
    "soy": "plant_legume",
    "soya": "plant_legume",
    "tofu": "plant_legume",
    "dal": "plant_legume",
    "lentil": "plant_legume",
    "lentils": "plant_legume",
    "sprouts": "plant_legume",
    "nuts": "plant_legume",
    "supplement": "supplement",
    "whey": "supplement",
    "protein_powder": "supplement",
    "food_meal": "food_meal",
    "meal": "food_meal",
    "restaurant": "food_meal",
    "cooked_meal": "food_meal",
}


def normalize_protein_bucket(raw: str | None) -> ProteinBucket:
    """Map any legacy or alias bucket string to its canonical ProteinBucket."""
    if not raw:
        return "plant_legume"
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if key in _BUCKET_ALIASES:
        return _BUCKET_ALIASES[key]
    return "plant_legume"


# Compiled word-boundary regexes (NEVER substring checks!)
EGG_REGEX = re.compile(
    r"\b(?:eggs?|omelette|omelet|egg\s+bhurji|anda|ovo\s+farm|hen\s+fruit)\b",
    re.IGNORECASE,
)
NON_FOOD_REGEX = re.compile(
    r"\b(?:strainer|maker|separator|container|bottle|flask|lid|mesh|filter|utensil|spoon|fork|knife|plate|blender|grinder|cooker|kadhai|tawa|frypan|saucepan|spatula|towel|foil|napkin|soap|detergent|shampoo|cleaner|brush|scrubber|box\s+set|storage\s+jar)\b",
    re.IGNORECASE,
)
OIL_FREE_CLAIM_REGEX = re.compile(
    r"\b(?:no\s+palm\s+oil|palm\s+oil\s+free|oil\s+free|zero\s+oil|less\s+oil|low\s+oil)\b",
    re.IGNORECASE,
)
MEAT_REGEX = re.compile(
    r"\b(?:chicken|mutton|lamb|pork|beef|bacon|sausage|salami|keema|turkey)\b",
    re.IGNORECASE,
)
FISH_REGEX = re.compile(
    r"\b(?:fish|salmon|tuna|rohu|catla|pomfret|prawn|prawns|shrimp|crab|seafood|sardine|mackerel)\b",
    re.IGNORECASE,
)
JAIN_FORBIDDEN_REGEX = re.compile(
    r"\b(?:onion|onions|garlic|potato|potatoes|aloo|ginger|carrot|carrots|beetroot|radish|turnip|scallion|shallot|mushroom|mushrooms|egg|eggs|omelette|chicken|fish|mutton|meat|prawn|prawns|shrimp)\b",
    re.IGNORECASE,
)
DAIRY_REGEX = re.compile(
    r"\b(?:milk|curd|dahi|yogurt|yoghurt|paneer|cheese|butter|ghee|whey|cream|buttermilk|lassi|khoya)\b",
    re.IGNORECASE,
)
SOY_REGEX = re.compile(
    r"\b(?:soy|soya|nutrela|tofu|edamame|tempeh|soybean|soyabean)\b",
    re.IGNORECASE,
)
GLUTEN_REGEX = re.compile(
    r"\b(?:wheat|atta|maida|bread|roti|paratha|chapati|naan|pasta|noodles|oats|barley|rye|semolina|suji|sooji|rava|seitan|poha|wrap|kulcha|pav|bun)\b",
    re.IGNORECASE,
)
# Oats are naturally gluten-free only if certified; treat standard Indian packaged oats cautiously for gluten allergy
STRICT_GLUTEN_REGEX = re.compile(
    r"\b(?:wheat|atta|maida|bread|roti|paratha|chapati|naan|pasta|noodles|barley|rye|semolina|suji|sooji|rava|seitan|kulcha|pav|bun|oats)\b",
    re.IGNORECASE,
)
PEANUT_REGEX = re.compile(r"\b(?:peanut|peanuts|groundnut|groundnuts|moongphali)\b", re.IGNORECASE)
TREE_NUT_REGEX = re.compile(
    r"\b(?:almond|almonds|badam|cashew|cashews|kaju|walnut|walnuts|pistachio|pistachios|hazelnut|pecan|macadamia|nuts)\b",
    re.IGNORECASE,
)
SHELLFISH_REGEX = re.compile(r"\b(?:prawn|prawns|shrimp|crab|lobster|shellfish)\b", re.IGNORECASE)

SOYA_ITEM_REGEX = re.compile(
    r"\b(?:(?:soya|soy)\s+(?:chunks?|granules?|mini\s+chunks?|nuggets?)|nutrela)\b",
    re.IGNORECASE,
)
SPREAD_NUT_REGEX = re.compile(
    r"\b(?:peanut\s+butter|almond\s+butter|spread|almonds|cashews|walnuts|mixed\s+nuts|badam|kaju|trail\s+mix)\b",
    re.IGNORECASE,
)
RAW_MEAT_FISH_REGEX = re.compile(
    r"\b(?:chicken|fish|salmon|tuna|prawns?|mutton|keema)\b",
    re.IGNORECASE,
)
PANTRY_SEASONING_REGEX = re.compile(
    r"\b(?:salt|namak|oil|cooking\s+oil|olive\s+oil|mustard\s+oil|sunflower\s+oil|soyabean\s+oil|soybean\s+oil|groundnut\s+oil|rice\s+bran\s+oil|butter|ghee|masala|turmeric|haldi|pepper|chilli\s+powder|spice|spices|jeera|cumin)\b",
    re.IGNORECASE,
)
VEGGIE_REGEX = re.compile(
    r"\b(?:vegetables?|veggies?|spinach|palak|broccoli|capsicum|tomato|tomatoes|onion|onions|cucumber|beans|carrots?|cabbage|cauliflower|bhindi|lauki|methi|greens|lettuce|peas|matar)\b",
    re.IGNORECASE,
)
FRUIT_REGEX = re.compile(
    r"\b(?:banana|bananas|apple|apples|orange|oranges|guava|papaya|pomegranate|mango|grapes|berries|kiwi|pear|fruit|fruits)\b",
    re.IGNORECASE,
)
GRAIN_REGEX = re.compile(
    r"\b(?:rice|basmati|poha|oats|dal|atta|flour|roti|bread|pasta|quinoa|millets?|ragi|jowar|bajra|suji|sooji|vermicelli|dalia|idli|dosa|moong|chana|rajma|besan)\b",
    re.IGNORECASE,
)

ALLERGY_REGEX_MAP: dict[str, re.Pattern[str]] = {
    "dairy": DAIRY_REGEX,
    "lactose": DAIRY_REGEX,
    "milk": DAIRY_REGEX,
    "egg": EGG_REGEX,
    "eggs": EGG_REGEX,
    "soy": SOY_REGEX,
    "soya": SOY_REGEX,
    "gluten": STRICT_GLUTEN_REGEX,
    "wheat": STRICT_GLUTEN_REGEX,
    "peanut": PEANUT_REGEX,
    "peanuts": PEANUT_REGEX,
    "nuts": re.compile(f"(?:{PEANUT_REGEX.pattern}|{TREE_NUT_REGEX.pattern})", re.IGNORECASE),
    "tree_nuts": TREE_NUT_REGEX,
    "shellfish": SHELLFISH_REGEX,
    "fish": FISH_REGEX,
    "seafood": re.compile(f"(?:{FISH_REGEX.pattern}|{SHELLFISH_REGEX.pattern})", re.IGNORECASE),
}


def has_egg_reference(text: str) -> bool:
    """True only for genuine egg references (never 'veggies')."""
    return bool(EGG_REGEX.search(text or ""))


def count_egg_units(name: str, pack_size_text: str = "") -> int:
    """Extract egg count from SKU name/pack string using word boundaries."""
    combined = f"{name} {pack_size_text}".strip()
    if not has_egg_reference(combined):
        return 0
    m = re.search(r"\b(\d{1,3})\s*(?:pcs?|pieces?|nos?|eggs?|pack|tray)?\b", combined, re.IGNORECASE)
    if m:
        val = int(m.group(1))
        if 1 <= val <= 60:
            return val
    if re.search(r"\bdozen\b", combined, re.IGNORECASE):
        return 12
    return 1


def extract_weight_grams(text: str) -> float:
    """Extract pack weight in grams (or ml≈g) from a product title or pack string."""
    if not text:
        return 0.0
    m_kg = re.search(r"(\d+(?:\.\d+)?)\s*(?:kg|kgs|kilogram|kilograms|l|ltr|litre|liter|litres|liters)\b", text, re.IGNORECASE)
    if m_kg:
        return float(m_kg.group(1)) * 1000.0
    m_g = re.search(r"(\d+(?:\.\d+)?)\s*(?:g|gm|gms|gram|grams|ml)\b", text, re.IGNORECASE)
    if m_g:
        return float(m_g.group(1))
    return 0.0


def text_matches_allergen(text: str, allergen: str) -> bool:
    key = allergen.strip().lower().replace(" ", "_")
    pat = ALLERGY_REGEX_MAP.get(key)
    if pat is not None:
        return bool(pat.search(text))
    # Fallback word-boundary check for custom allergen terms
    return bool(re.search(rf"\b{re.escape(key)}\b", text, re.IGNORECASE))


# Word-boundary-safe Indian <-> English ingredient alias groups (never substring-matched!)
INGREDIENT_ALIAS_GROUPS: dict[str, tuple[str, ...]] = {
    "spinach": ("spinach", "palak", "palong", "baby spinach", "palong shaak"),
    "curd": ("curd", "dahi", "yogurt", "yoghurt", "greek yogurt"),
    "tomato": ("tomato", "tomatoes", "tamatar"),
    "salt": ("salt", "namak", "iodized salt", "iodised salt", "sendha namak"),
    "turmeric": ("turmeric", "haldi", "turmeric powder", "basic masala", "masala", "spice", "spices"),
    "oil": ("cooking oil", "sunflower oil", "mustard oil", "soybean oil", "soyabean oil", "olive oil", "groundnut oil", "rice bran oil", "kachi ghani"),
    "butter": ("butter", "salted butter", "amul butter", "table butter"),
    "egg": ("eggs", "egg", "anda", "ovo farm", "hen fruit", "white eggs", "brown eggs"),
    "banana": ("banana", "bananas", "kela", "robusta banana"),
    "apple": ("apple", "apples", "seb", "shimla apple"),
    "paneer": ("paneer", "panner", "cottage cheese", "high protein paneer", "malai paneer"),
    "tofu": ("tofu", "soy paneer", "firm tofu"),
    "soya": ("soya chunks", "soy chunks", "soya granules", "soya mini chunks", "soya nuggets", "nutrela"),
    "moong_dal": ("moong dal", "yellow moong dal", "green gram", "split moong"),
    "toor_dal": ("toor dal", "arhar dal", "pigeon pea"),
    "roasted_chana": ("roasted chana", "bhuna chana", "split roasted gram"),
    "atta": ("atta", "whole wheat flour", "wheat flour", "gehu atta"),
    "rice": ("basmati rice", "rice", "sona masoori", "white rice"),
    "oats": ("oats", "rolled oats", "quaker oats"),
    "poha": ("poha", "flattened rice", "avalakki", "thick poha"),
    "ragi": ("ragi", "ragi flour", "finger millet", "nachni"),
    "besan": ("besan", "gram flour", "chickpea flour"),
    "bread": ("whole wheat bread", "brown bread", "atta bread", "bread"),
    "mixed_vegetables": ("mixed vegetables", "mixed veggies", "seasonal vegetables", "sabzi pack", "frozen mixed vegetables"),
    "fish": ("fish", "rohu", "rohu fish", "catla", "salmon", "fresh fish"),
    "chicken": ("chicken", "chicken breast", "chicken curry cut", "boneless chicken", "skinless chicken"),
    "milk": ("milk", "toned milk", "double toned milk", "taaza"),
    "soy_milk": ("soy milk", "soya milk", "soya drink", "soy drink", "soya beverage", "soy beverage", "sofit"),
    "sprouts": ("sprouts", "moong sprouts", "green moong sprouts"),
    "peanut_butter": ("peanut butter", "natural peanut butter", "unsweetened peanut butter"),
    "almonds": ("almonds", "badam", "california almonds"),
    "makhana": ("makhana", "fox nuts", "lotus seeds"),
}

_COMPILED_ALIAS_PATTERNS: dict[str, re.Pattern[str]] = {
    canon: re.compile(
        r"\b(?:" + "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True)) + r")\b",
        re.IGNORECASE,
    )
    for canon, aliases in INGREDIENT_ALIAS_GROUPS.items()
}


def matching_alias_groups(text: str) -> set[str]:
    """Return canonical alias group keys matching `text` via strict word boundaries.

    Guarantees `"Mixed Veggies Pack"` maps to `{"mixed_vegetables"}` and NEVER `"egg"`.
    """
    if not text:
        return set()
    # Strip "no palm oil" / "oil free" claims so snacks don't match "oil"
    cleaned = OIL_FREE_CLAIM_REGEX.sub(" ", text)
    hits: set[str] = set()
    for canon, pattern in _COMPILED_ALIAS_PATTERNS.items():
        if pattern.search(cleaned):
            hits.add(canon)
    # Soy beverages/drinks must never collide with solid cooking soya chunks
    if "soy_milk" in hits:
        hits.discard("soya")
    return hits


def matches_same_alias_group(name_a: str, name_b: str) -> bool:
    """True when both strings refer to the same canonical ingredient via word boundaries."""
    groups_a = matching_alias_groups(name_a)
    if not groups_a:
        return False
    groups_b = matching_alias_groups(name_b)
    return bool(groups_a & groups_b)


# --- Shared Human Weekly/Monthly Consumption Caps (single source of truth) ---

from dataclasses import dataclass as _dataclass  # noqa: E402


@_dataclass(frozen=True, slots=True)
class HumanCaps:
    """Safe human consumption limits shared by optimizer.py and recipe_planner.py."""

    eggs_units: float
    soya_grams: float
    soya_packs: int
    meat_fish_grams: float
    dal_grams: float
    dal_packs: int
    paneer_tofu_grams: float
    bread_units: float


def get_human_caps(*, horizon_days: int, tight_budget: bool = False) -> HumanCaps:
    """Return horizon-scaled human consumption caps (horizon_days is required keyword-only)."""
    weeks = 4.0 if horizon_days >= 28 else max(1.0, float(horizon_days) / 7.0)
    is_monthly = horizon_days >= 28
    weekly_eggs = 24.0 if tight_budget else 18.0
    weekly_soya_g = 350.0 if tight_budget else 250.0
    weekly_dal_g = 650.0 if tight_budget else 520.0
    weekly_paneer_g = 800.0 if tight_budget else 650.0
    return HumanCaps(
        eggs_units=weekly_eggs * weeks,
        soya_grams=weekly_soya_g * weeks,
        soya_packs=4 if is_monthly else 1,
        meat_fish_grams=1000.0 * weeks,
        dal_grams=(1500.0 if is_monthly and not tight_budget else weekly_dal_g * weeks),
        dal_packs=3 if is_monthly else 1,
        paneer_tofu_grams=weekly_paneer_g * weeks,
        bread_units=16.0 * weeks,
    )

