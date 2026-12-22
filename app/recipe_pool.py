"""Capped 63-recipe rolling pool (3 weeks x 21 slots) with atomic SQLite persistence.

Key invariants:
- Scoped per `(user_or_cohort_key, address_id_hash, diet_allergies_hash, pg_preset)`.
- UNIQUE `(scope_key, meal_hash)` constraint with atomic upserts.
- Hard ceiling of 63 recipes (balanced target: 21 per slot across breakfast/lunch/dinner).
- Evicts non-pinned entries with lowest `stock_hit_rate` first, tie-breaking by oldest
  `last_used_week` and `verified_stock_at`. Over-represented slots (> 21) are trimmed first
  so one slot can never crowd out others.
- Re-validates EVERY pool hit against strict word-boundary diet, allergy, appliance, and
  cook-time gates via `app.ai_recipe_generator._validate_ai_recipe`.
- Never persists `food_estimate` takeout fallbacks into the grocery recipe pool.
- Logs allowlisted pool metrics (`pool_hit_count`, `pool_miss_count`, `pool_topup_slots`,
  `pool_evictions`) to `telemetry_events` without raw tokens or PII.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import httpx

from app.ai_recipe_generator import (
    AI_RECIPE_RESPONSE_SCHEMA,
    _build_prompt,
    _validate_ai_recipe,
)
from app.auth import redact_secrets
from app.config import Settings, get_settings
from app.gemini_curator import _call_gemini_json
from app.models import CatalogItem, MealSlot, PGBaselineMacros, StudentIntake
from app.recipes import RecipeSpec
from app.taxonomy import get_human_caps, has_egg_reference
from app.telemetry import record_telemetry_event

logger = logging.getLogger(__name__)

MAX_POOL_SIZE = 63
SLOTS_PER_DAY = ("breakfast", "lunch", "dinner")
MAX_PER_SLOT = MAX_POOL_SIZE // len(SLOTS_PER_DAY)  # 21


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def ensure_recipe_pool_table(db_path: Path) -> None:
    """Idempotently create the `recipe_pool` table (never drops existing tables)."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS recipe_pool (
                scope_key TEXT NOT NULL,
                meal_hash TEXT NOT NULL,
                slot_type TEXT NOT NULL,
                recipe_json TEXT NOT NULL,
                calories_kcal REAL NOT NULL DEFAULT 0.0,
                protein_g REAL NOT NULL DEFAULT 0.0,
                fiber_g REAL NOT NULL DEFAULT 0.0,
                appliance_tags_json TEXT NOT NULL DEFAULT '[]',
                last_used_week INTEGER NOT NULL DEFAULT 0,
                stock_hit_rate REAL NOT NULL DEFAULT 1.0,
                verified_stock_at REAL NOT NULL DEFAULT 0.0,
                is_pinned INTEGER NOT NULL DEFAULT 0,
                nutrition_source TEXT NOT NULL DEFAULT 'reference_db',
                updated_at REAL NOT NULL,
                PRIMARY KEY (scope_key, meal_hash),
                UNIQUE (scope_key, meal_hash)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_recipe_pool_scope_slot
            ON recipe_pool (scope_key, slot_type)
            """
        )
        conn.commit()


def build_pool_scope_key(
    *,
    user_or_cohort_key: str,
    address_id_hash: str,
    diet: str,
    allergies: Iterable[str] = (),
    pg_preset: str = "none",
) -> str:
    """Build deterministic scope key from `(user_or_cohort_key, address_id_hash, diet_allergies_hash, pg_preset)`."""
    clean_allergies = sorted({str(a).strip().lower() for a in allergies if str(a).strip()})
    diet_allergies_raw = f"{(diet or 'non_veg').strip().lower()}|{','.join(clean_allergies)}"
    diet_allergies_hash = hashlib.sha256(diet_allergies_raw.encode("utf-8")).hexdigest()[:16]
    payload = json.dumps(
        {
            "v": 1,
            "owner": (user_or_cohort_key or "cohort:default").strip().lower(),
            "addr": (address_id_hash or "").strip().lower(),
            "da": diet_allergies_hash,
            "pg": (pg_preset or "none").strip().lower(),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def compute_meal_hash(slot_type: str, title: str, ingredients: Iterable[dict[str, Any] | str]) -> str:
    """Compute canonical deduplication hash for a recipe within a scope."""
    norm_slot = (slot_type or "lunch").strip().lower()
    norm_title = " ".join((title or "").strip().lower().split())
    ing_names: list[str] = []
    for ing in ingredients:
        if isinstance(ing, dict):
            n = str(ing.get("canonical_name") or ing.get("name") or "").strip().lower()
        else:
            n = str(ing).strip().lower()
        if n:
            ing_names.append(n)
    sig = f"{norm_slot}|{norm_title}|{'|'.join(sorted(set(ing_names)))}"
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]


def _is_food_estimate_recipe(raw: dict[str, Any]) -> bool:
    """Return True if a candidate is a restaurant `food_estimate` fallback (never promoted to pool)."""
    if str(raw.get("nutrition_source") or "").strip().lower() == "food_estimate":
        return True
    if str(raw.get("source") or "").strip().lower() == "food_estimate":
        return True
    if str(raw.get("recovery_status") or "").strip().lower() == "food_fallback":
        return True
    ings = raw.get("ingredients")
    if isinstance(ings, list) and ings:
        all_food = all(
            isinstance(i, dict)
            and (
                str(i.get("storage_kind") or "").lower() == "food_topup"
                or str(i.get("nutrition_source") or "").lower() == "food_estimate"
            )
            for i in ings
        )
        if all_food:
            return True
    return False


def _enforce_pool_cap_locked(conn: sqlite3.Connection, scope_key: str) -> int:
    """Trim over-represented slots (> 21) first, then total pool (> 63). Never evicts pinned rows."""
    evicted = 0

    def _evict_from(slot_filter: str | None, count_to_evict: int) -> int:
        if count_to_evict <= 0:
            return 0
        if slot_filter is not None:
            rows = conn.execute(
                """
                SELECT meal_hash
                FROM recipe_pool
                WHERE scope_key = ? AND slot_type = ? AND is_pinned = 0
                ORDER BY stock_hit_rate ASC, last_used_week ASC, verified_stock_at ASC, updated_at ASC
                LIMIT ?
                """,
                (scope_key, slot_filter, count_to_evict),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT meal_hash
                FROM recipe_pool
                WHERE scope_key = ? AND is_pinned = 0
                ORDER BY stock_hit_rate ASC, last_used_week ASC, verified_stock_at ASC, updated_at ASC
                LIMIT ?
                """,
                (scope_key, count_to_evict),
            ).fetchall()
        if not rows:
            return 0
        hashes = [r[0] for r in rows]
        placeholders = ",".join("?" for _ in hashes)
        cur = conn.execute(
            f"DELETE FROM recipe_pool WHERE scope_key = ? AND meal_hash IN ({placeholders})",
            [scope_key, *hashes],
        )
        return cur.rowcount

    # Pass 1: slot-balance ceiling (21 per slot) so one slot cannot crowd out others
    for slot in SLOTS_PER_DAY:
        slot_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM recipe_pool WHERE scope_key = ? AND slot_type = ?",
                (scope_key, slot),
            ).fetchone()[0]
        )
        if slot_count > MAX_PER_SLOT:
            evicted += _evict_from(slot, slot_count - MAX_PER_SLOT)

    # Pass 2: hard global ceiling (63 total)
    total_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM recipe_pool WHERE scope_key = ?",
            (scope_key,),
        ).fetchone()[0]
    )
    if total_count > MAX_POOL_SIZE:
        evicted += _evict_from(None, total_count - MAX_POOL_SIZE)

    return evicted


def upsert_pool_recipes(
    db_path: Path,
    *,
    scope_key: str,
    raw_recipes: Iterable[dict[str, Any]],
    last_used_week: int = 0,
    stock_hit_rate: float = 1.0,
    verified_stock_at: float | None = None,
    is_pinned: bool = False,
    jsonl_path: Path | None = None,
) -> dict[str, int]:
    """Atomically upsert grocery recipes into the 63-item rolling pool.

    Rejects `food_estimate` restaurant fallbacks automatically.
    """
    ensure_recipe_pool_table(db_path)
    now = time.time()
    ver_ts = float(verified_stock_at) if verified_stock_at is not None else now
    inserted = 0
    updated = 0
    skipped_food = 0
    evicted = 0

    with _connect(db_path) as conn:
        for raw in raw_recipes:
            if not isinstance(raw, dict):
                continue
            if _is_food_estimate_recipe(raw):
                skipped_food += 1
                continue
            slot = str(raw.get("slot") or raw.get("slot_type") or "").strip().lower()
            title = str(raw.get("title") or "").strip()
            if slot not in SLOTS_PER_DAY or not title:
                continue
            ings = raw.get("ingredients") if isinstance(raw.get("ingredients"), list) else []
            mhash = compute_meal_hash(slot, title, ings)
            existed = conn.execute(
                "SELECT 1 FROM recipe_pool WHERE scope_key = ? AND meal_hash = ?",
                (scope_key, mhash),
            ).fetchone()
            apps = raw.get("required_appliances") or raw.get("appliance_tags") or []
            apps_json = json.dumps(sorted({str(a).strip().lower() for a in apps if str(a).strip()}))
            conn.execute(
                """
                INSERT INTO recipe_pool (
                    scope_key, meal_hash, slot_type, recipe_json,
                    calories_kcal, protein_g, fiber_g, appliance_tags_json,
                    last_used_week, stock_hit_rate, verified_stock_at,
                    is_pinned, nutrition_source, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(scope_key, meal_hash) DO UPDATE SET
                    recipe_json = excluded.recipe_json,
                    calories_kcal = excluded.calories_kcal,
                    protein_g = excluded.protein_g,
                    fiber_g = excluded.fiber_g,
                    appliance_tags_json = excluded.appliance_tags_json,
                    last_used_week = MAX(recipe_pool.last_used_week, excluded.last_used_week),
                    stock_hit_rate = excluded.stock_hit_rate,
                    verified_stock_at = MAX(recipe_pool.verified_stock_at, excluded.verified_stock_at),
                    is_pinned = MAX(recipe_pool.is_pinned, excluded.is_pinned),
                    updated_at = excluded.updated_at
                """,
                (
                    scope_key,
                    mhash,
                    slot,
                    json.dumps(raw),
                    float(raw.get("calories_kcal") or 0.0),
                    float(raw.get("protein_g") or 0.0),
                    float(raw.get("fiber_g") or 0.0),
                    apps_json,
                    max(0, int(last_used_week)),
                    max(0.0, min(1.0, float(stock_hit_rate))),
                    ver_ts,
                    1 if is_pinned else 0,
                    str(raw.get("nutrition_source") or "reference_db"),
                    now,
                ),
            )
            if existed:
                updated += 1
            else:
                inserted += 1

        evicted = _enforce_pool_cap_locked(conn, scope_key)
        conn.commit()

    if evicted > 0:
        record_telemetry_event(
            db_path,
            event_type="recipe_pool",
            reason=f"pool_evictions:{evicted}",
            resolved=True,
            jsonl_path=jsonl_path,
        )
    return {
        "inserted": inserted,
        "updated": updated,
        "evicted": evicted,
        "skipped_food_estimate": skipped_food,
    }


def set_pool_recipe_pinned(db_path: Path, *, scope_key: str, meal_hash: str, pinned: bool) -> bool:
    """Pin or unpin a pool recipe (pinned recipes are never evicted)."""
    ensure_recipe_pool_table(db_path)
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE recipe_pool SET is_pinned = ?, updated_at = ? WHERE scope_key = ? AND meal_hash = ?",
            (1 if pinned else 0, time.time(), scope_key, meal_hash),
        )
        conn.commit()
        return cur.rowcount > 0


def mark_pool_recipes_used(db_path: Path, *, scope_key: str, meal_hashes: Iterable[str], week_index: int) -> int:
    """Stamp `last_used_week` for selected recipes to drive anti-repeat diversity in later weeks."""
    hashes = [h for h in meal_hashes if h]
    if not hashes:
        return 0
    ensure_recipe_pool_table(db_path)
    placeholders = ",".join("?" for _ in hashes)
    with _connect(db_path) as conn:
        cur = conn.execute(
            f"""
            UPDATE recipe_pool
            SET last_used_week = MAX(last_used_week, ?), updated_at = ?
            WHERE scope_key = ? AND meal_hash IN ({placeholders})
            """,
            [max(0, int(week_index)), time.time(), scope_key, *hashes],
        )
        conn.commit()
        return cur.rowcount


def pool_counts(db_path: Path, *, scope_key: str) -> dict[str, int]:
    """Return total and per-slot row counts for a scope."""
    ensure_recipe_pool_table(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT slot_type, COUNT(*) FROM recipe_pool WHERE scope_key = ? GROUP BY slot_type",
            (scope_key,),
        ).fetchall()
    counts = {s: 0 for s in SLOTS_PER_DAY}
    for slot, cnt in rows:
        if slot in counts:
            counts[slot] = int(cnt)
    counts["total"] = sum(counts.values())
    return counts


@dataclass(slots=True)
class PoolSelectionResult:
    candidates_by_slot: dict[MealSlot, list[tuple[str, RecipeSpec, float]]] = field(default_factory=dict)
    missing_slots: list[MealSlot] = field(default_factory=list)
    pool_hit_count: int = 0
    pool_miss_count: int = 0
    rejected_on_revalidation: int = 0


def _diversity_and_macro_score(
    spec: RecipeSpec,
    *,
    last_used_week: int,
    stock_hit_rate: float,
    current_week: int,
    per_slot_cal_target: float,
    per_slot_prot_target: float,
) -> float:
    """Higher score = better candidate: prefers unused/older weeks, high stock reliability, ~95-105% macros."""
    cal_err = abs(spec.calories_kcal - per_slot_cal_target) / max(per_slot_cal_target, 100.0)
    prot_err = abs(spec.protein_g - per_slot_prot_target) / max(per_slot_prot_target, 10.0)
    macro_score = max(0.0, 1.0 - cal_err) * 35.0 + max(0.0, 1.0 - prot_err) * 40.0

    # Diversity penalty: heavily penalize meals used in current/previous week
    if last_used_week <= 0:
        recency_bonus = 25.0
    else:
        gap = max(0, current_week - last_used_week)
        recency_bonus = min(20.0, gap * 8.0) - (18.0 if gap <= 1 else 0.0)

    stock_score = max(0.0, min(1.0, stock_hit_rate)) * 15.0
    return round(macro_score + recency_bonus + stock_score, 3)


def _respects_human_caps_add(
    spec: RecipeSpec,
    totals_g: dict[str, float],
    totals_units: dict[str, float],
    *,
    horizon_days: int = 7,
) -> bool:
    caps = get_human_caps(horizon_days=horizon_days)
    for ing in spec.ingredients:
        if ing.is_essential:
            continue
        key = ing.canonical_name.lower()
        if has_egg_reference(key) and ing.storage_kind != "food_topup":
            if totals_units["eggs"] + ing.unit_count > caps.eggs_units:
                return False
        if "soya" in key:
            if totals_g["soya"] + ing.qty_grams > caps.soya_grams:
                return False
        if any(t in key for t in ("chicken", "fish", "rohu")) and ing.storage_kind != "food_topup":
            if totals_g["meat_fish"] + ing.qty_grams > caps.meat_fish_grams:
                return False
    return True


def select_pool_candidates(
    db_path: Path,
    *,
    scope_key: str,
    intake: StudentIntake,
    pg: PGBaselineMacros,
    allowed_slots: Iterable[MealSlot],
    current_week: int = 1,
    min_per_slot: int = 3,
    jsonl_path: Path | None = None,
) -> PoolSelectionResult:
    """Fetch, re-validate (diet/allergy/appliance/time), rank by diversity+macros, and apply human caps."""
    ensure_recipe_pool_table(db_path)
    slots = [s for s in allowed_slots if s in SLOTS_PER_DAY]
    result = PoolSelectionResult(candidates_by_slot={s: [] for s in slots})
    if not slots:
        return result

    non_pg_slots = max(1, len(slots) * 7)
    per_slot_cal = pg.remaining_weekly_calories_kcal / non_pg_slots
    per_slot_prot = pg.remaining_weekly_protein_g / non_pg_slots
    allowed_set = set(slots)

    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT meal_hash, slot_type, recipe_json, last_used_week, stock_hit_rate
            FROM recipe_pool
            WHERE scope_key = ?
            """,
            (scope_key,),
        ).fetchall()

    raw_scored: dict[MealSlot, list[tuple[float, str, RecipeSpec]]] = {s: [] for s in slots}
    for idx, (mhash, slot_type, rjson, last_used_wk, hit_rate) in enumerate(rows):
        if slot_type not in allowed_set:
            continue
        try:
            raw = json.loads(rjson)
        except Exception:
            continue
        if _is_food_estimate_recipe(raw):
            continue
        # Mandatory per-user re-validation on every pool hit
        spec = _validate_ai_recipe(raw, idx, intake, allowed_set)
        if spec is None:
            result.rejected_on_revalidation += 1
            continue
        score = _diversity_and_macro_score(
            spec,
            last_used_week=int(last_used_wk or 0),
            stock_hit_rate=float(hit_rate if hit_rate is not None else 1.0),
            current_week=max(1, int(current_week)),
            per_slot_cal_target=per_slot_cal,
            per_slot_prot_target=per_slot_prot,
        )
        raw_scored[slot_type].append((score, str(mhash), spec))  # type: ignore[index]

    totals_g = {"soya": 0.0, "meat_fish": 0.0}
    totals_units = {"eggs": 0.0}

    for slot in slots:
        ranked = sorted(raw_scored[slot], key=lambda t: (-t[0], t[1]))
        chosen: list[tuple[str, RecipeSpec, float]] = []
        for score, mhash, spec in ranked:
            if not _respects_human_caps_add(spec, totals_g, totals_units, horizon_days=7):
                continue
            chosen.append((mhash, spec, score))
            for ing in spec.ingredients:
                if ing.is_essential:
                    continue
                key = ing.canonical_name.lower()
                if has_egg_reference(key) and ing.storage_kind != "food_topup":
                    totals_units["eggs"] += ing.unit_count
                if "soya" in key:
                    totals_g["soya"] += ing.qty_grams
                if any(t in key for t in ("chicken", "fish", "rohu")) and ing.storage_kind != "food_topup":
                    totals_g["meat_fish"] += ing.qty_grams
        result.candidates_by_slot[slot] = chosen
        result.pool_hit_count += len(chosen)
        if len(chosen) < max(1, int(min_per_slot)):
            result.missing_slots.append(slot)
            result.pool_miss_count += max(1, int(min_per_slot)) - len(chosen)

    record_telemetry_event(
        db_path,
        event_type="recipe_pool",
        reason=(
            f"pool_hit_count:{result.pool_hit_count};"
            f"pool_miss_count:{result.pool_miss_count};"
            f"rejected:{result.rejected_on_revalidation}"
        ),
        resolved=(len(result.missing_slots) == 0),
        jsonl_path=jsonl_path,
    )
    return result


async def topup_pool_for_missing_slots(
    *,
    intake: StudentIntake,
    pg: PGBaselineMacros,
    scope_key: str,
    allowed_slots: Iterable[MealSlot],
    catalog: list[CatalogItem] | None = None,
    settings: Settings | None = None,
    current_week: int = 1,
    min_per_slot: int = 3,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[PoolSelectionResult, dict[str, int]]:
    """Select eligible recipes from the 63-item pool first; call Gemini ONLY for missing slots."""
    cfg = settings or get_settings()
    selection = select_pool_candidates(
        cfg.nutrition_db_path,
        scope_key=scope_key,
        intake=intake,
        pg=pg,
        allowed_slots=allowed_slots,
        current_week=current_week,
        min_per_slot=min_per_slot,
        jsonl_path=cfg.telemetry_jsonl_path,
    )
    stats: dict[str, int] = {
        "pool_hit_count": selection.pool_hit_count,
        "pool_miss_count": selection.pool_miss_count,
        "pool_topup_slots": 0,
        "pool_evictions": 0,
        "skipped_food_estimate": 0,
    }
    if not selection.missing_slots or not cfg.gemini_api_key:
        return selection, stats

    # Delta-only Gemini call for ONLY the missing slots
    prompt = _build_prompt(intake, pg, list(selection.missing_slots), catalog)
    raw_list: list[dict[str, Any]] = []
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
    except Exception as exc:
        logger.warning("Delta pool top-up skipped: %s", redact_secrets(str(exc)))
        return selection, stats

    missing_set = set(selection.missing_slots)
    valid_raw: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_list[:20]):
        if not isinstance(raw, dict):
            continue
        if _is_food_estimate_recipe(raw):
            stats["skipped_food_estimate"] += 1
            continue
        if _validate_ai_recipe(raw, idx, intake, missing_set) is not None:
            valid_raw.append(raw)

    if valid_raw:
        upsert_stats = upsert_pool_recipes(
            cfg.nutrition_db_path,
            scope_key=scope_key,
            raw_recipes=valid_raw,
            last_used_week=current_week,
            jsonl_path=cfg.telemetry_jsonl_path,
        )
        stats["pool_topup_slots"] = len(selection.missing_slots)
        stats["pool_evictions"] = upsert_stats["evicted"]
        stats["skipped_food_estimate"] += upsert_stats["skipped_food_estimate"]
        record_telemetry_event(
            cfg.nutrition_db_path,
            event_type="recipe_pool",
            reason=f"pool_topup_slots:{stats['pool_topup_slots']}",
            resolved=True,
            jsonl_path=cfg.telemetry_jsonl_path,
        )
        selection = select_pool_candidates(
            cfg.nutrition_db_path,
            scope_key=scope_key,
            intake=intake,
            pg=pg,
            allowed_slots=allowed_slots,
            current_week=current_week,
            min_per_slot=min_per_slot,
            jsonl_path=cfg.telemetry_jsonl_path,
        )
        stats["pool_hit_count"] = selection.pool_hit_count
        stats["pool_miss_count"] = selection.pool_miss_count

    return selection, stats
