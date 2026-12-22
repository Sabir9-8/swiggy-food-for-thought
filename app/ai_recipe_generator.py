"""Dynamic Gemini AI recipe generator with strict deterministic Python validation.

Turns `/plan/recipes` into a real hybrid AI planner:
- Hands Gemini the user's exact budget (including ultra-saver ₹500/wk!), PG-adjusted
  calorie/protein/fiber gaps, diet, allergies, appliances, cook-time limit, and
  (when available) cheapest live in-stock Swiggy SKUs + pack prices.
- Deterministically validates EVERY AI-generated recipe against strict word-boundary
  diet/allergy regexes, appliance constraints, cook-time caps, and safe numeric bounds
  before letting it enter the Reverse-BOM solver.
- Caches validated recipe sets in SQLite (`ai_recipe_cache`) so repeat requests cost
  0 tokens and 0 latency.
- Falls back cleanly to `([], False)` (static `RECIPE_LIBRARY`) if Gemini is unconfigured,
  rate-limited, unreachable, or returns fewer than 3 valid recipes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

import httpx
from app.sqlite_utils import connect_sqlite

from app.auth import redact_secrets
from app.gemini_curator import _call_gemini_json
from app.config import Settings, get_settings
from app.models import CatalogItem, MealSlot, PGBaselineMacros, RecipeIngredient, StudentIntake
from app.recipes import RecipeSpec
from app.taxonomy import (
    DAIRY_REGEX,
    EGG_REGEX,
    FISH_REGEX,
    JAIN_FORBIDDEN_REGEX,
    MEAT_REGEX,
    normalize_protein_bucket,
    text_matches_allergen,
)
from app.telemetry import record_ai_cache_event

logger = logging.getLogger(__name__)

_ESSENTIAL_PATTERN = re.compile(
    r"\b(?:salt|namak|cooking\s+oil|sunflower\s+oil|mustard\s+oil|soybean\s+oil|olive\s+oil|oil|butter|ghee|turmeric|haldi|garam\s+masala|magic\s+masala|chat\s+masala|sabzi\s+masala|kitchen\s+king|spice|spices|jeera|cumin)\b",
    re.IGNORECASE,
)
_CORE_FOOD_NOUN_PATTERN = re.compile(
    r"\b(?:oats|poha|dalia|upma|khichdi|rice|dal|chana|rajma|paneer|tofu|soya|chicken|egg|eggs|milk|curd|dahi|bread|roti|besan|quinoa|noodles|vermicelli|sprouts)\b",
    re.IGNORECASE,
)

# Strict Gemini responseSchema to cut malformed-JSON retries and output token bloat
AI_RECIPE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "required": ["recipes"],
    "properties": {
        "recipes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": [
                    "title",
                    "slot",
                    "calories_kcal",
                    "protein_g",
                    "est_cost_inr",
                    "active_cook_minutes",
                    "ingredients",
                ],
                "properties": {
                    "title": {"type": "STRING"},
                    "slot": {"type": "STRING", "enum": ["breakfast", "lunch", "dinner"]},
                    "description": {"type": "STRING"},
                    "calories_kcal": {"type": "NUMBER"},
                    "protein_g": {"type": "NUMBER"},
                    "fiber_g": {"type": "NUMBER"},
                    "carbs_g": {"type": "NUMBER"},
                    "fat_g": {"type": "NUMBER"},
                    "est_cost_inr": {"type": "NUMBER"},
                    "active_cook_minutes": {"type": "INTEGER"},
                    "required_appliances": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "allergens": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "ingredients": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "required": ["canonical_name", "qty_grams"],
                            "properties": {
                                "canonical_name": {"type": "STRING"},
                                "qty_grams": {"type": "NUMBER"},
                                "unit_count": {"type": "NUMBER"},
                                "storage_kind": {"type": "STRING"},
                                "category_group": {"type": "STRING"},
                                "protein_bucket": {"type": "STRING"},
                                "is_essential": {"type": "BOOLEAN"},
                                "search_query": {"type": "STRING"},
                                "pack_grams": {"type": "NUMBER"},
                                "unit_price_est_inr": {"type": "NUMBER"},
                            },
                        },
                    },
                },
            },
        }
    },
}


def compress_skus_for_prompt(
    catalog: list[CatalogItem] | None,
    *,
    limit: int = 30,
) -> list[list[Any]]:
    """Compress SKUs into compact `[id, name, unit_price, in_stock, bucket]` tuples."""
    if not catalog:
        return []
    ranked = sorted(
        (i for i in catalog if i.in_stock and i.source == "instamart" and i.price_inr > 0),
        key=lambda x: x.price_inr,
    )[: max(1, int(limit))]
    return [
        [
            s.item_id,
            s.name[:42],
            int(round(s.price_inr)),
            1 if s.in_stock else 0,
            normalize_protein_bucket(s.protein_bucket),
        ]
        for s in ranked
    ]


def sku_price_bucket_for_catalog(catalog: list[CatalogItem] | None) -> str:
    """Bucket median in-stock Instamart SKU price for cohort cache sharing."""
    if not catalog:
        return "no_catalog"
    prices = sorted(
        float(i.price_inr)
        for i in catalog
        if i.in_stock and i.source == "instamart" and i.price_inr > 0
    )
    if not prices:
        return "no_catalog"
    median = prices[len(prices) // 2]
    if median <= 60:
        return "budget_low"
    if median <= 120:
        return "budget_mid"
    return "budget_high"


def build_cohort_cache_key(
    *,
    city_or_zone_bucket: str,
    pg_preset: str,
    diet: str,
    sku_price_bucket: str,
) -> str:
    """Deterministic cohort cache key for warming shared ai_recipe_cache entries."""
    diet_hash = hashlib.sha256((diet or "non_veg").strip().lower().encode("utf-8")).hexdigest()[:12]
    raw = json.dumps(
        {
            "v": 2,
            "kind": "cohort",
            "zone": (city_or_zone_bucket or "default").strip().lower()[:32],
            "pg_preset": (pg_preset or "none").strip().lower(),
            "diet_hash": diet_hash,
            "price_bucket": (sku_price_bucket or "no_catalog").strip().lower(),
        },
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _ensure_recipe_cache_table(db_path: Path) -> None:
    with connect_sqlite(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_recipe_cache (
                cache_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def _build_cache_key(
    intake: StudentIntake,
    pg: PGBaselineMacros,
    catalog: list[CatalogItem] | None,
) -> str:
    cat_sig = ""
    if catalog:
        # Compact signature of cheapest ~20 in-stock SKUs
        cheap = sorted(
            (i for i in catalog if i.in_stock and i.source == "instamart" and i.price_inr > 0),
            key=lambda x: x.price_inr,
        )[:20]
        cat_sig = "|".join(f"{x.name.lower()[:18]}:{int(x.price_inr)}" for x in cheap)
    raw = json.dumps(
        {
            "v": 1,
            "budget": round(intake.effective_weekly_budget / 25.0) * 25,
            "diet": intake.diet,
            "allergies": sorted(a.strip().lower() for a in intake.allergies),
            "apps": sorted(a.strip().lower() for a in intake.appliances),
            "cook_min": intake.max_cook_minutes_per_day,
            "covered": sorted(pg.covered_slots),
            "cal_gap": round(pg.remaining_weekly_calories_kcal / 500.0) * 500,
            "prot_gap": round(pg.remaining_weekly_protein_g / 25.0) * 25,
            "food": intake.allow_food_topup,
            "cat": cat_sig,
        },
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _read_recipe_cache(db_path: Path, key: str) -> list[dict[str, Any]] | None:
    try:
        _ensure_recipe_cache_table(db_path)
        with connect_sqlite(db_path) as conn:
            row = conn.execute(
                "SELECT payload_json FROM ai_recipe_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None
        parsed = json.loads(row[0])
        return parsed if isinstance(parsed, list) else None
    except Exception:
        return None


def _write_recipe_cache(db_path: Path, key: str, raw_recipes: list[dict[str, Any]]) -> None:
    try:
        _ensure_recipe_cache_table(db_path)
        with connect_sqlite(db_path) as conn:
            conn.execute(
                """
                INSERT INTO ai_recipe_cache (cache_key, payload_json, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (key, json.dumps(raw_recipes)),
            )
            conn.commit()
    except Exception as exc:
        logger.debug("ai_recipe_cache write skipped: %s", exc)


def _clamp_float(val: Any, default: float, low: float, high: float) -> float:
    try:
        num = float(val)
    except Exception:
        return default
    return round(max(low, min(high, num)), 1)


def _clamp_int(val: Any, default: int, low: int, high: int) -> int:
    try:
        num = int(round(float(val)))
    except Exception:
        return default
    return max(low, min(high, num))


def _validate_ai_recipe(
    raw: dict[str, Any],
    idx: int,
    intake: StudentIntake,
    allowed_slots: set[MealSlot],
) -> RecipeSpec | None:
    """Strictly validate one Gemini-generated recipe against diet, allergies, appliances & bounds."""
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()
    slot = str(raw.get("slot") or "").strip().lower()
    if not title or slot not in allowed_slots:
        return None

    raw_ings = raw.get("ingredients")
    if not isinstance(raw_ings, list) or not raw_ings:
        return None

    avail_apps = {a.strip().lower() for a in intake.appliances}
    req_apps_raw = raw.get("required_appliances") or []
    req_apps = tuple(
        str(a).strip().lower()
        for a in req_apps_raw
        if isinstance(a, str) and str(a).strip()
    )
    if any(app not in avail_apps for app in req_apps):
        return None

    cook_min = _clamp_int(raw.get("active_cook_minutes"), 10, 0, max(0, intake.max_cook_minutes_per_day + 10))
    if cook_min > intake.max_cook_minutes_per_day:
        return None

    ingredients: list[RecipeIngredient] = []
    non_essential_count = 0
    for ing_raw in raw_ings[:8]:
        if not isinstance(ing_raw, dict):
            continue
        name = str(ing_raw.get("canonical_name") or ing_raw.get("name") or "").strip()
        if not name or len(name) > 80:
            continue
        has_core_food_noun = bool(_CORE_FOOD_NOUN_PATTERN.search(name))
        is_ess = (not has_core_food_noun) and (
            bool(ing_raw.get("is_essential", False))
            or (bool(_ESSENTIAL_PATTERN.search(name)) and "peanut butter" not in name.lower() and "almond butter" not in name.lower())
        )
        storage = str(ing_raw.get("storage_kind") or "perishable").strip().lower()
        if storage not in {"bulk_shelf_stable", "perishable", "food_topup"}:
            storage = "perishable"
        if storage == "food_topup" and not intake.allow_food_topup:
            return None
        raw_cat_group = str(ing_raw.get("category_group") or ("pantry_seasoning" if is_ess else "staples")).strip().lower()
        cat_group = "grains" if has_core_food_noun and raw_cat_group == "pantry_seasoning" else raw_cat_group
        bucket = normalize_protein_bucket(ing_raw.get("protein_bucket") or "plant_legume")
        search_q = str(ing_raw.get("search_query") or name).strip().lower()[:50]

        ingredients.append(
            RecipeIngredient(
                canonical_name=name,
                qty_grams=_clamp_float(ing_raw.get("qty_grams"), 60.0, 2.0, 500.0),
                unit_count=_clamp_float(ing_raw.get("unit_count"), 0.0, 0.0, 12.0),
                storage_kind=storage,  # type: ignore[arg-type]
                category_group=cat_group,
                protein_bucket=bucket,
                is_essential=is_ess,
                search_query=search_q,
                pack_grams=_clamp_float(ing_raw.get("pack_grams"), 500.0, 50.0, 5000.0),
                unit_price_est_inr=_clamp_float(ing_raw.get("unit_price_est_inr"), 55.0, 5.0, 1000.0),
            )
        )
        if not is_ess:
            non_essential_count += 1

    if non_essential_count == 0:
        return None

    desc = str(raw.get("description") or "").strip()[:240]
    combined = f"{title} {desc} " + " ".join(i.canonical_name for i in ingredients)

    # Hard word-boundary diet safety check (never trust AI labels blindly!)
    diet = intake.diet
    if diet == "veg":
        if EGG_REGEX.search(combined) or MEAT_REGEX.search(combined) or FISH_REGEX.search(combined):
            return None
        diet_tags: tuple[str, ...] = ("veg", "egg", "non_veg")
    elif diet == "jain":
        if JAIN_FORBIDDEN_REGEX.search(combined):
            return None
        diet_tags = ("veg", "egg", "non_veg", "jain")
    elif diet == "vegan":
        if EGG_REGEX.search(combined) or MEAT_REGEX.search(combined) or FISH_REGEX.search(combined) or DAIRY_REGEX.search(combined):
            return None
        diet_tags = ("veg", "egg", "non_veg", "vegan")
    elif diet == "egg":
        if MEAT_REGEX.search(combined) or FISH_REGEX.search(combined):
            return None
        diet_tags = ("egg", "non_veg")
    else:
        diet_tags = ("non_veg",)

    # Hard allergy safety check
    for al in intake.allergies:
        if al.strip() and text_matches_allergen(combined, al):
            return None

    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:28] or f"meal_{idx}"
    return RecipeSpec(
        recipe_id=f"ai_{slot[:2]}_{slug}_{idx}",
        title=title[:90],
        slot=slot,  # type: ignore[arg-type]
        description=desc or "AI-curated budget-adaptive Indian student meal.",
        calories_kcal=_clamp_float(raw.get("calories_kcal"), 420.0, 120.0, 1100.0),
        protein_g=_clamp_float(raw.get("protein_g"), 18.0, 3.0, 75.0),
        fiber_g=_clamp_float(raw.get("fiber_g"), 5.5, 0.5, 30.0),
        carbs_g=_clamp_float(raw.get("carbs_g"), 55.0, 5.0, 160.0),
        fat_g=_clamp_float(raw.get("fat_g"), 10.0, 1.0, 60.0),
        est_cost_inr=_clamp_float(raw.get("est_cost_inr"), 28.0, 8.0, 450.0),
        active_cook_minutes=cook_min,
        required_appliances=req_apps,
        diet_tags=diet_tags,
        allergens=tuple(str(a).strip().lower() for a in (raw.get("allergens") or []) if isinstance(a, str)),
        ingredients=tuple(ingredients),
    )


def _build_prompt(
    intake: StudentIntake,
    pg: PGBaselineMacros,
    allowed_slots: list[MealSlot],
    catalog: list[CatalogItem] | None,
) -> str:
    non_pg_slots = max(1, len(allowed_slots) * 7)
    per_meal_cost = round(intake.effective_weekly_budget / non_pg_slots, 1)
    per_meal_cal = round(pg.remaining_weekly_calories_kcal / non_pg_slots, 0)
    per_meal_prot = round(pg.remaining_weekly_protein_g / non_pg_slots, 1)

    ultra_saver = per_meal_cost <= 35.0
    sku_hint = ""
    tuples = compress_skus_for_prompt(catalog, limit=30)
    if tuples:
        compact_json = json.dumps(tuples, separators=(",", ":"))
        sku_hint = (
            "\nLive in-stock Swiggy Instamart SKUs as [id,name,unit_price,in_stock,bucket] "
            "(prioritize reusing these):\n"
            f"{compact_json}\n"
        )

    tier_guidance = (
        "ULTRA-SAVER BUDGET: Design realistic ₹14-₹28/meal Indian hostel meals sharing ONLY 6-8 ultra-cheap pantry staples "
        "(e.g., rice, poha, dal, sattu, roasted chana, soya chunks, atta, besan, curd, eggs if diet allows, seasonal veg). "
        "Do NOT suggest expensive bowls, almonds, makhana, or salmon."
        if ultra_saver
        else "BUDGET-CONSCIOUS: Mix affordable home-cooked Indian hostel meals with varied protein sources allowed by the diet, "
        "sharing overlapping pantry staples to minimize total retail packs."
    )

    return f"""You are a nutrition-savvy Indian hostel meal planner designing Swiggy Instamart home-cooked recipes.

Target profile:
- Weekly budget: ₹{round(intake.effective_weekly_budget)} across {non_pg_slots} meals (~₹{per_meal_cost}/meal target)
- Per-meal targets: ~{int(per_meal_cal)} kcal, ~{per_meal_prot}g protein
- Remaining weekly fiber target: {round(pg.remaining_weekly_fiber_g)}g
- Diet: {intake.diet} (STRICT: never include forbidden items; for jain exclude onion/garlic/potato/root veg; for vegan exclude all dairy/eggs/meat/fish)
- Allergies to EXCLUDE: {", ".join(intake.allergies) if intake.allergies else "none"}
- Allowed appliances ONLY: {", ".join(intake.appliances) if intake.appliances else "none (no-cook only)"}
- Max active cook time per meal: {intake.max_cook_minutes_per_day} minutes
- Slots needed: {", ".join(allowed_slots)}
- Strategy: {tier_guidance}
{sku_hint}
Return STRICT JSON: an object {{"recipes": [ ... ]}} with 12 to 15 recipes (4 to 5 per needed slot).
Each recipe MUST follow this exact schema:
{{
  "title": "Short realistic Indian meal name",
  "slot": "breakfast" | "lunch" | "dinner",
  "description": "1 short line",
  "calories_kcal": number,
  "protein_g": number,
  "fiber_g": number,
  "carbs_g": number,
  "fat_g": number,
  "est_cost_inr": number (realistic consumed portion cost in INR),
  "active_cook_minutes": integer <= {intake.max_cook_minutes_per_day},
  "required_appliances": ["subset of allowed appliances"],
  "allergens": ["dairy"|"egg"|"gluten"|"soy"|"peanut"|"fish"],
  "ingredients": [
    {{
      "canonical_name": "Simple staple name e.g. Basmati Rice",
      "qty_grams": number,
      "unit_count": number (0 unless countable like eggs/bread/banana),
      "storage_kind": "bulk_shelf_stable" | "perishable",
      "category_group": "grains"|"legumes"|"eggs"|"poultry"|"fish"|"dairy"|"vegetables"|"fruits"|"pantry_seasoning",
      "protein_bucket": "eggs"|"meat"|"fish"|"dairy"|"plant_legume",
      "is_essential": boolean (true ONLY for salt/oil/butter/ghee/spices),
      "search_query": "short 1-2 word Swiggy Instamart search term",
      "pack_grams": number (typical retail pack e.g. 500 or 1000),
      "unit_price_est_inr": number (typical Indian retail pack price)
    }}
  ]
}}"""


def build_progressive_recipe_skeleton(
    intake: StudentIntake,
    pg: PGBaselineMacros,
    *,
    catalog: list[CatalogItem] | None = None,
    settings: Settings | None = None,
    zone_bucket: str = "default",
) -> tuple[list[RecipeSpec], str]:
    """Return an immediate non-blocking skeleton: cohort-cached AI recipes if valid, else static RECIPE_LIBRARY."""
    from app.recipes import RECIPE_LIBRARY

    cfg = settings or get_settings()
    covered = set(pg.covered_slots)
    allowed_set: set[MealSlot] = {s for s in ("breakfast", "lunch", "dinner") if s not in covered}  # type: ignore[misc]
    cohort_key = build_cohort_cache_key(
        city_or_zone_bucket=zone_bucket,
        pg_preset=intake.pg_preset,
        diet=intake.diet,
        sku_price_bucket=sku_price_bucket_for_catalog(catalog),
    )
    cached_raw = _read_recipe_cache(cfg.nutrition_db_path, cohort_key)
    if cached_raw:
        valid = [
            spec
            for idx, item in enumerate(cached_raw[:20])
            if (spec := _validate_ai_recipe(item, idx, intake, allowed_set)) is not None
        ]
        if len(valid) >= 3:
            return valid, "cohort_cache"
    return list(RECIPE_LIBRARY), "static_skeleton"


async def generate_ai_recipes_with_gemini(
    intake: StudentIntake,
    pg: PGBaselineMacros,
    *,
    catalog: list[CatalogItem] | None = None,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    zone_bucket: str = "default",
) -> tuple[list[RecipeSpec], bool]:
    """Generate & deterministically validate dynamic recipes via Gemini AI (+ SQLite & cohort cache).

    Returns `(validated_recipes, ai_used_bool)`. Never raises.
    """
    cfg = settings or get_settings()
    if not cfg.gemini_api_key:
        return [], False

    covered = set(pg.covered_slots)
    allowed_slots: list[MealSlot] = [s for s in ("breakfast", "lunch", "dinner") if s not in covered]  # type: ignore[misc]
    if not allowed_slots:
        return [], False
    allowed_set = set(allowed_slots)

    cache_key = _build_cache_key(intake, pg, catalog)
    cohort_key = build_cohort_cache_key(
        city_or_zone_bucket=zone_bucket,
        pg_preset=intake.pg_preset,
        diet=intake.diet,
        sku_price_bucket=sku_price_bucket_for_catalog(catalog),
    )
    raw_list = _read_recipe_cache(cfg.nutrition_db_path, cache_key)
    from_cohort = False
    if raw_list is None:
        raw_list = _read_recipe_cache(cfg.nutrition_db_path, cohort_key)
        from_cohort = raw_list is not None
    from_cache = raw_list is not None

    if raw_list is None:
        prompt = _build_prompt(intake, pg, allowed_slots, catalog)
        try:
            try:
                data = await _call_gemini_json(
                    prompt,
                    settings=cfg,
                    http_client=http_client,
                    response_schema=AI_RECIPE_RESPONSE_SCHEMA,
                )
            except TypeError:
                data = await _call_gemini_json(prompt, settings=cfg, http_client=http_client)
            if isinstance(data, dict) and isinstance(data.get("recipes"), list):
                raw_list = data["recipes"]
            elif isinstance(data, list):
                raw_list = data
            else:
                record_ai_cache_event(
                    cfg.nutrition_db_path,
                    cache_status="fallback",
                    reason="invalid_gemini_payload",
                    jsonl_path=cfg.telemetry_jsonl_path,
                )
                return [], False
        except Exception as exc:
            logger.warning("Gemini recipe generation failed; falling back to static library: %s", redact_secrets(str(exc)))
            record_ai_cache_event(
                cfg.nutrition_db_path,
                cache_status="fallback",
                reason=redact_secrets(str(exc)),
                jsonl_path=cfg.telemetry_jsonl_path,
            )
            return [], False

    validated_all: list[RecipeSpec] = []
    seen_base_titles: set[str] = set()
    validated_unique: list[RecipeSpec] = []
    for idx, item in enumerate(raw_list[:20]):
        spec = _validate_ai_recipe(item, idx, intake, allowed_set)
        if spec is not None:
            validated_all.append(spec)
            base_title = re.sub(r"(?:\s*[-#:]?\s*\d+|\s+meal\s*\d+)$", "", spec.title.lower()).strip()
            if base_title not in seen_base_titles:
                seen_base_titles.add(base_title)
                validated_unique.append(spec)

    validated = list(validated_unique)
    if len(validated) < 3 and len(validated_all) >= 3:
        for spec in validated_all:
            if spec not in validated:
                validated.append(spec)
            if len(validated) >= 3:
                break

    if len(validated) < 3:
        logger.warning("Only %d valid Gemini recipes passed safety checks; falling back to static library.", len(validated))
        record_ai_cache_event(
            cfg.nutrition_db_path,
            cache_status="fallback",
            reason=f"insufficient_valid_recipes:{len(validated)}",
            jsonl_path=cfg.telemetry_jsonl_path,
        )
        return [], False

    record_ai_cache_event(
        cfg.nutrition_db_path,
        cache_status=("hit" if from_cache else "miss"),
        reason=("cohort_cache" if from_cohort else None),
        jsonl_path=cfg.telemetry_jsonl_path,
    )

    if not from_cache:
        _write_recipe_cache(cfg.nutrition_db_path, cache_key, raw_list[:20])
        _write_recipe_cache(cfg.nutrition_db_path, cohort_key, raw_list[:20])

    return validated, True
