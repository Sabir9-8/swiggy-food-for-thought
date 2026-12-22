"""Hybrid Gemini AI catalog curator, macro enricher, and 7-day meal schedule generator.

Uses Gemini REST API (`generateContent` with `responseMimeType: application/json`)
with SQLite caching (`ai_catalog_cache`) so repeat plans cost 0 tokens.
Falls back cleanly to deterministic Python logic if `GEMINI_API_KEY` is unset or unreachable.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

import httpx

from app.sqlite_utils import connect_sqlite

from app.auth import redact_secrets
from app.config import Settings, get_settings
from app.models import CartPlan, CatalogItem, StudentIntake
from app.taxonomy import normalize_protein_bucket

logger = logging.getLogger(__name__)

_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

_CATEGORY_TO_BUCKET = {
    "eggs": "eggs",
    "meat": "meat",
    "fish": "fish",
    "dairy": "dairy",
    "paneer_tofu": "dairy",
    "soya": "plant_legume",
    "dal_pulse": "plant_legume",
    "grain_staple": "plant_legume",
    "bread": "plant_legume",
    "vegetable": "plant_legume",
    "fruit": "plant_legume",
    "spread_nut": "plant_legume",
    "salt": "plant_legume",
    "cooking_oil": "plant_legume",
    "spice": "plant_legume",
    "supplement": "supplement",
    "food_meal": "food_meal",
}

_CATEGORY_TO_GROUP = {
    "eggs": "eggs",
    "meat": "poultry",
    "fish": "seafood",
    "dairy": "dairy",
    "paneer_tofu": "dairy",
    "soya": "legumes",
    "dal_pulse": "legumes",
    "grain_staple": "grains",
    "bread": "grains",
    "vegetable": "vegetables",
    "fruit": "fruits",
    "spread_nut": "spreads",
    "salt": "pantry_seasoning",
    "cooking_oil": "pantry_seasoning",
    "spice": "pantry_seasoning",
    "supplement": "supplement",
    "food_meal": "food_meals",
}


_CURATOR_BATCH_SIZE = 25
_CURATOR_CONCURRENCY = 3

_CURATOR_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "item_id": {"type": "STRING"},
            "is_edible_food": {"type": "BOOLEAN"},
            "is_junk_snack": {"type": "BOOLEAN"},
            "true_category": {"type": "STRING"},
            "diet_type": {"type": "STRING"},
            "unit_count": {"type": "INTEGER"},
            "storage_kind": {"type": "STRING"},
            "active_cook_minutes": {"type": "INTEGER"},
            "protein_g": {"type": "NUMBER"},
            "calories_kcal": {"type": "NUMBER"},
            "carbs_g": {"type": "NUMBER"},
            "fat_g": {"type": "NUMBER"},
        },
        "required": [
            "item_id",
            "is_edible_food",
            "is_junk_snack",
            "true_category",
            "diet_type",
            "unit_count",
            "storage_kind",
            "active_cook_minutes",
            "protein_g",
            "calories_kcal",
            "carbs_g",
            "fat_g",
        ],
    },
}

_SCHEDULE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "day": {"type": "STRING"},
            "breakfast": {"type": "STRING"},
            "lunch": {"type": "STRING"},
            "snack": {"type": "STRING"},
            "dinner": {"type": "STRING"},
            "tip": {"type": "STRING"},
        },
        "required": ["day", "breakfast", "lunch", "snack", "dinner", "tip"],
    },
}


def _ensure_cache_table(db_path: Path) -> None:
    with connect_sqlite(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_catalog_cache (
                cache_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def _cache_key(item: CatalogItem) -> str:
    raw = f"{item.source}|{item.name.strip().lower()}|{item.pack_size_text.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _read_cache(db_path: Path, items: list[CatalogItem]) -> dict[str, dict[str, Any]]:
    _ensure_cache_table(db_path)
    keys = {item.item_id: _cache_key(item) for item in items}
    key_list = list(set(keys.values()))
    if not key_list:
        return {}
    found_by_hash: dict[str, dict[str, Any]] = {}
    with connect_sqlite(db_path) as conn:
        placeholders = ",".join("?" for _ in key_list)
        rows = conn.execute(
            f"SELECT cache_key, payload_json FROM ai_catalog_cache WHERE cache_key IN ({placeholders})",
            key_list,
        ).fetchall()
    for ckey, raw_json in rows:
        try:
            found_by_hash[ckey] = json.loads(raw_json)
        except Exception:
            continue
    return {
        item_id: found_by_hash[ckey]
        for item_id, ckey in keys.items()
        if ckey in found_by_hash
    }


def _write_cache(db_path: Path, items_by_id: dict[str, CatalogItem], records: dict[str, dict[str, Any]]) -> None:
    if not records:
        return
    _ensure_cache_table(db_path)
    with connect_sqlite(db_path) as conn:
        for item_id, rec in records.items():
            item = items_by_id.get(item_id)
            if not item:
                continue
            conn.execute(
                """
                INSERT INTO ai_catalog_cache (cache_key, payload_json)
                VALUES (?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (_cache_key(item), json.dumps(rec)),
            )
        conn.commit()


def _apply_curation(item: CatalogItem, rec: dict[str, Any]) -> CatalogItem | None:
    """Apply Gemini classification to a CatalogItem. Returns None to drop non-food / junk."""
    if not rec.get("is_edible_food", True):
        return None
    if rec.get("is_junk_snack", False):
        return None

    true_cat = str(rec.get("true_category") or "").strip().lower()
    if true_cat in {"non_food", "kitchenware", "junk_snack"}:
        return None

    bucket = _CATEGORY_TO_BUCKET.get(true_cat, item.protein_bucket)
    group = _CATEGORY_TO_GROUP.get(true_cat, item.category_group)
    if true_cat == "paneer_tofu" and "tofu" in item.name.lower():
        bucket = "plant_legume"
        group = "legumes"

    diet_type = str(rec.get("diet_type") or "").strip().lower()
    if diet_type == "jain":
        diet_tags = ["veg", "egg", "non_veg", "jain"]
    elif diet_type == "vegan":
        diet_tags = ["veg", "egg", "non_veg", "vegan"]
        if "onion" not in item.name.lower() and "garlic" not in item.name.lower():
            diet_tags.append("jain")
    elif diet_type == "veg":
        diet_tags = ["veg", "egg", "non_veg"]
    elif diet_type == "egg":
        diet_tags = ["egg", "non_veg"]
    elif diet_type == "non_veg":
        diet_tags = ["non_veg"]
    else:
        diet_tags = item.diet_tags

    storage = str(rec.get("storage_kind") or item.storage_kind)
    if storage not in {"bulk_shelf_stable", "perishable", "food_topup"}:
        storage = item.storage_kind

    def _safe_float(val: Any, fallback: float, max_val: float = 100000.0) -> float:
        try:
            f = float(val)
            return round(max(0.0, min(f, max_val)), 1)
        except Exception:
            return fallback

    unit_count = item.unit_count
    if true_cat == "eggs":
        try:
            uc = int(rec.get("unit_count") or unit_count)
            if 1 <= uc <= 120:
                unit_count = uc
        except Exception:
            pass

    cook_mins = item.active_cook_minutes
    try:
        cm = int(rec.get("active_cook_minutes") if rec.get("active_cook_minutes") is not None else cook_mins)
        cook_mins = max(0, min(cm, 120))
    except Exception:
        pass

    return item.model_copy(
        update={
            "protein_bucket": normalize_protein_bucket(bucket),
            "category_group": group,
            "storage_kind": storage,
            "diet_tags": diet_tags,
            "unit_count": unit_count,
            "active_cook_minutes": cook_mins,
            "protein_g": _safe_float(rec.get("protein_g"), item.protein_g, 2000.0),
            "calories_kcal": _safe_float(rec.get("calories_kcal"), item.calories_kcal, 25000.0),
            "carbs_g": _safe_float(rec.get("carbs_g"), item.carbs_g, 5000.0),
            "fat_g": _safe_float(rec.get("fat_g"), item.fat_g, 2000.0),
            "nutrition_source": "gemini_ai",
        }
    )


async def _call_gemini_json(
    prompt: str,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
    response_schema: dict[str, Any] | None = None,
) -> Any:
    url = f"{_GEMINI_BASE}/{settings.gemini_model}:generateContent"
    gen_config: dict[str, Any] = {
        "temperature": 0.0,
        "responseMimeType": "application/json",
    }
    if response_schema:
        gen_config["responseSchema"] = response_schema
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": gen_config,
    }
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=25.0)
    try:
        resp: httpx.Response | None = None
        for attempt in range(2):
            resp = await client.post(
                url,
                headers={"x-goog-api-key": settings.gemini_api_key, "Content-Type": "application/json"},
                json=payload,
            )
            if resp.status_code in {429, 500, 502, 503, 504} and attempt == 0:
                await asyncio.sleep(0.8)
                continue
            break
        assert resp is not None
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini HTTP {resp.status_code}: {redact_secrets(resp.text[:300])}")
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    finally:
        if owns_client:
            await client.aclose()


async def _call_with_optional_schema(
    prompt: str,
    cfg: Settings,
    http_client: httpx.AsyncClient | None,
    response_schema: dict[str, Any],
) -> Any:
    try:
        return await _call_gemini_json(
            prompt,
            cfg,
            http_client=http_client,
            response_schema=response_schema,
        )
    except TypeError:
        return await _call_gemini_json(prompt, cfg, http_client=http_client)


async def curate_catalog_with_gemini(
    catalog: list[CatalogItem],
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    *,
    min_uncached_skus: int = 1,
) -> tuple[list[CatalogItem], bool]:
    """Curate raw Swiggy SKUs with Gemini AI + SQLite cache.

    Skips calling Gemini when `len(uncached) < min_uncached_skus` (still applying cached records)
    to avoid burning tokens / hitting 429s on tiny diffs. Never raises.
    """
    cfg = settings or get_settings()
    if not catalog or not cfg.gemini_api_key:
        return catalog, False

    cached = _read_cache(cfg.nutrition_db_path, catalog)
    uncached = [item for item in catalog if item.item_id not in cached]
    new_records: dict[str, dict[str, Any]] = {}
    ai_used = bool(cached)

    # Skip remote Gemini call when too few uncached SKUs exist (apply cached records only)
    if len(uncached) < max(1, int(min_uncached_skus)):
        all_records = dict(cached)
        if not all_records:
            return catalog, False
        curated_cached: list[CatalogItem] = []
        for item in catalog:
            rec = all_records.get(item.item_id)
            if not rec:
                curated_cached.append(item)
                continue
            updated = _apply_curation(item, rec)
            if updated is not None:
                curated_cached.append(updated)
        return (curated_cached or catalog), ai_used

    batches = [uncached[start : start + _CURATOR_BATCH_SIZE] for start in range(0, len(uncached), _CURATOR_BATCH_SIZE)]
    owns_client = http_client is None
    shared_client = http_client or httpx.AsyncClient(
        timeout=25.0,
        limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
    )
    sem = asyncio.Semaphore(_CURATOR_CONCURRENCY)

    async def _curate_batch(batch: list[CatalogItem]) -> list[dict[str, Any]]:
        compact = [
            {
                "item_id": i.item_id,
                "name": i.name,
                "brand": i.brand,
                "pack": i.pack_size_text,
                "price_inr": i.price_inr,
                "source": i.source,
            }
            for i in batch
        ]
        prompt = (
            "You are an Indian nutritionist curating Swiggy Instamart/Food items for college students.\n"
            "For EACH item below, return a JSON array of objects with exact keys:\n"
            "- item_id (string, exact match)\n"
            "- is_edible_food (boolean; FALSE for strainers, curd makers, utensils, containers, bottles, non-food)\n"
            "- is_junk_snack (boolean; TRUE for chips, namkeen, amrakhand, shrikhand, cookies, biscuits, ice cream, candy, sugary fruit yogurt, fried nuggets)\n"
            "- true_category (one of: eggs, meat, fish, dairy, paneer_tofu, soya, dal_pulse, grain_staple, bread, vegetable, fruit, spread_nut, salt, cooking_oil, spice, supplement, food_meal, junk_snack, non_food)\n"
            "- diet_type (one of: jain, vegan, veg, egg, non_veg)\n"
            "- unit_count (int; exact egg count for egg packs like 'Ovo Farm 30 Pieces' -> 30, else 1)\n"
            "- storage_kind (bulk_shelf_stable, perishable, or food_topup)\n"
            "- active_cook_minutes (int, active student prep mins per meal, 0 for ready-to-eat)\n"
            "- protein_g, calories_kcal, carbs_g, fat_g (realistic TOTAL macros for the entire pack/serving)\n\n"
            f"Items JSON:\n{json.dumps(compact)}"
        )
        async with sem:
            parsed = await _call_with_optional_schema(
                prompt,
                cfg,
                shared_client,
                _CURATOR_RESPONSE_SCHEMA,
            )
        return [entry for entry in parsed if isinstance(entry, dict) and entry.get("item_id")] if isinstance(parsed, list) else []

    try:
        results = await asyncio.gather(*(_curate_batch(b) for b in batches), return_exceptions=True)
    finally:
        if owns_client:
            await shared_client.aclose()

    for res in results:
        if isinstance(res, Exception):
            logger.warning("Gemini curation fallback triggered: %s", redact_secrets(str(res)))
            continue
        if res:
            for entry in res:
                new_records[str(entry["item_id"])] = entry
            ai_used = True

    if new_records:
        items_by_id = {i.item_id: i for i in uncached}
        _write_cache(cfg.nutrition_db_path, items_by_id, new_records)

    all_records = {**cached, **new_records}
    if not all_records:
        return catalog, False

    curated: list[CatalogItem] = []
    for item in catalog:
        rec = all_records.get(item.item_id)
        if not rec:
            curated.append(item)
            continue
        updated = _apply_curation(item, rec)
        if updated is not None:
            curated.append(updated)

    # Safety: never return empty catalog if Gemini filtered too aggressively
    if not curated:
        return catalog, False
    return curated, ai_used


def _fallback_meal_schedule(plan: CartPlan, intake: StudentIntake) -> list[dict[str, Any]]:
    """Build a deterministic 7-day hostel schedule grounded in the actual cart when Gemini is busy."""
    items = plan.monthly_items or plan.items
    if not items:
        return []

    def _pick(keywords: tuple[str, ...], default: str) -> str:
        for item in items:
            low = item.name.lower()
            if any(k in low for k in keywords):
                return item.name
        return default

    breakfast_base = _pick(("oats", "poha", "bread", "muesli", "egg"), items[0].name)
    dairy_base = _pick(("milk", "curd", "dahi", "yogurt", "tofu", "paneer"), items[min(1, len(items) - 1)].name)
    lunch_base = _pick(("soya", "chicken", "paneer", "dal", "chana", "rajma", "kebab"), items[0].name)
    carb_base = _pick(("rice", "poha", "atta", "roti", "bread", "oats"), breakfast_base)
    snack_base = _pick(("banana", "apple", "peanut", "chana", "curd", "dahi"), dairy_base)
    pg_covered = set(getattr(plan.pg_baseline_macros, "covered_slots", []) or [])
    apps = ", ".join(intake.appliances) if intake.appliances else "hostel setup"

    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    schedule: list[dict[str, Any]] = []
    for idx, day in enumerate(days):
        item_rot = items[idx % len(items)].name
        schedule.append(
            {
                "day": day,
                "breakfast": (
                    f"PG / Hostel mess ({intake.pg_preset.replace('_', ' ')})"
                    if "breakfast" in pg_covered
                    else f"{breakfast_base} + {dairy_base}"
                ),
                "lunch": (
                    f"PG / Hostel mess ({intake.pg_preset.replace('_', ' ')})"
                    if "lunch" in pg_covered
                    else f"{lunch_base} paired with {carb_base}"
                ),
                "snack": f"{snack_base} + {item_rot}",
                "dinner": (
                    f"PG / Hostel mess ({intake.pg_preset.replace('_', ' ')})"
                    if "dinner" in pg_covered
                    else f"{item_rot} bowl + {dairy_base}"
                ),
                "tip": f"Prep in ≤{intake.max_cook_minutes_per_day} min using {apps} ({intake.diet.replace('_', ' ')}).",
            }
        )
    return schedule


async def generate_meal_schedule_with_gemini(
    plan: CartPlan,
    intake: StudentIntake,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """Generate a concise 7-day student hostel meal schedule using Gemini (with cart fallback on transient failure)."""
    cfg = settings or get_settings()
    if not (plan.monthly_items or plan.items):
        return []
    if not cfg.gemini_api_key:
        return []

    source_items = plan.monthly_items or plan.items
    basket_summary = [
        {"name": i.name, "pack": i.pack_size_text, "qty": i.quantity, "protein_g": i.total_protein_g}
        for i in source_items[:18]
    ]
    prompt = (
        f"Create a realistic 7-day Indian college student meal schedule using ONLY items from this basket "
        f"(plus PG preset '{intake.pg_preset}', diet '{intake.diet}', max cook {intake.max_cook_minutes_per_day} min/day, "
        f"appliances: {', '.join(intake.appliances)}).\n"
        "Return strict JSON array of 7 objects (Mon..Sun) with keys: day, breakfast, lunch, snack, dinner, tip.\n"
        f"Basket:\n{json.dumps(basket_summary)}"
    )
    try:
        parsed = await _call_with_optional_schema(
            prompt,
            cfg,
            http_client,
            _SCHEDULE_RESPONSE_SCHEMA,
        )
        if isinstance(parsed, list):
            rows = [row for row in parsed[:7] if isinstance(row, dict)]
            if rows:
                return rows
    except Exception as exc:
        logger.warning("Gemini meal schedule skipped, using cart fallback: %s", redact_secrets(str(exc)))
    return _fallback_meal_schedule(plan, intake)
