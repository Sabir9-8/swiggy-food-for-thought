"""Smart PG meal presets, BMI/BMR/TDEE guardrails, and macro gap math."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.auth import redact_secrets
from app.config import Settings, get_settings
from app.models import BMIInfo, MealSlot, PGBaselineMacros, PGMealPreset, StudentIntake

logger = logging.getLogger(__name__)

_PG_STAPLE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("rice", re.compile(r"\b(?:rice|chawal|jeera\s+rice|steamed\s+rice|khichdi)\b", re.IGNORECASE)),
    ("atta", re.compile(r"\b(?:roti|rotis|chapati|chapatis|phulka|atta|paratha|parathas)\b", re.IGNORECASE)),
    ("moong_dal", re.compile(r"\b(?:dal|daal|sambar|rasam|toor|moong)\b", re.IGNORECASE)),
    ("poha", re.compile(r"\bpoha\b", re.IGNORECASE)),
    ("oats", re.compile(r"\boats\b", re.IGNORECASE)),
    ("bread", re.compile(r"\b(?:bread|toast)\b", re.IGNORECASE)),
    ("curd", re.compile(r"\b(?:curd|dahi|buttermilk|raita)\b", re.IGNORECASE)),
    ("milk", re.compile(r"\bmilk\b", re.IGNORECASE)),
    ("egg", re.compile(r"\b(?:eggs?|omelette|anda|bhurji)\b", re.IGNORECASE)),
    ("paneer", re.compile(r"\bpaneer\b", re.IGNORECASE)),
    ("chicken", re.compile(r"\bchicken\b", re.IGNORECASE)),
]

_PG_MENU_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "required": ["covered_slots", "daily_protein_g", "daily_calories_kcal", "provided_staples"],
    "properties": {
        "covered_slots": {
            "type": "ARRAY",
            "items": {"type": "STRING", "enum": ["breakfast", "lunch", "dinner"]},
        },
        "daily_protein_g": {"type": "NUMBER"},
        "daily_calories_kcal": {"type": "NUMBER"},
        "daily_fiber_g": {"type": "NUMBER"},
        "provided_staples": {"type": "ARRAY", "items": {"type": "STRING"}},
        "notes": {"type": "STRING"},
    },
}


def extract_pg_staples(description: str | None) -> list[str]:
    """Deterministically detect staple ingredients already provided by a custom PG menu note."""
    if not description or not description.strip():
        return []
    found: list[str] = []
    for staple, pat in _PG_STAPLE_PATTERNS:
        if pat.search(description):
            found.append(staple)
    return found


def _ensure_pg_menu_cache(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path), timeout=5.0) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pg_menu_cache (
                cache_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def _pg_cache_key(description: str, diet: str) -> str:
    norm = " ".join((description or "").strip().lower().split())
    raw = f"v1|{(diet or 'non_veg').strip().lower()}|{norm}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _clamp_pg(val: Any, default: float, low: float, high: float) -> float:
    try:
        num = float(val)
    except Exception:
        return default
    return round(max(low, min(high, num)), 1)


async def parse_custom_pg_menu_with_gemini(
    intake: StudentIntake,
    *,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[PGBaselineMacros, BMIInfo]:
    """Hybrid AI + deterministic parser for custom free-text PG menus (SQLite cached).

    Extracts covered meal slots, safely clamped macros, AND `provided_staples` (e.g. rice,
    atta/roti, dal) so the planner does not re-buy staples the PG already serves.
    Never raises — falls back cleanly to `compute_pg_offsets(intake)` if Gemini is unset,
    rate-limited, or returns HTTP 503.
    """
    base_pg, bmi_info = compute_pg_offsets(intake)
    desc = (intake.pg_custom_description or "").strip()
    if intake.pg_preset != "custom" or not desc:
        return base_pg, bmi_info
    if (
        intake.pg_custom_daily_protein_g is not None
        or intake.pg_custom_daily_calories_kcal is not None
        or intake.pg_custom_daily_fiber_g is not None
    ):
        return base_pg, bmi_info

    cfg = settings or get_settings()
    if not cfg.gemini_api_key:
        return base_pg, bmi_info

    ckey = _pg_cache_key(desc, intake.diet)
    parsed: dict[str, Any] | None = None
    try:
        _ensure_pg_menu_cache(cfg.nutrition_db_path)
        with sqlite3.connect(str(cfg.nutrition_db_path), timeout=5.0) as conn:
            row = conn.execute("SELECT payload_json FROM pg_menu_cache WHERE cache_key = ?", (ckey,)).fetchone()
        if row:
            obj = json.loads(row[0])
            if isinstance(obj, dict):
                parsed = obj
    except Exception:
        parsed = None

    if parsed is None:
        from app.gemini_curator import _call_gemini_json

        prompt = (
            "Parse this Indian college hostel/PG menu note into realistic DAILY totals.\n"
            f"Student diet: {intake.diet}\n"
            f"PG menu note: {desc}\n"
            "CRITICAL RULES:\n"
            "- Add a slot (breakfast/lunch/dinner) to `covered_slots` ONLY if the PG provides a "
            "complete standalone meal for that slot (e.g., full thali/curry/protein + carbs) so the "
            "student does NOT need a complementary meal for that slot.\n"
            "- If the PG provides ONLY a partial item or single staple (e.g., 'only rice at lunch "
            "and dinner', 'just roti', 'only plain dal', 'only milk in the morning', etc.), leave that "
            "slot OUT of `covered_slots` (return `[]` if no slot is a complete meal!) so the planner "
            "still creates a complementary protein/side meal for that slot.\n"
            "- Put ALL food/staple ingredients the PG already gives (any item — rice, atta/roti, dal, "
            "poha, oats, bread, curd, milk, eggs, paneer, sprouts, etc.) into `provided_staples` as "
            "canonical lowercase singular names so the app does NOT buy duplicates.\n"
            "- Estimate realistic partial macros (e.g. 1 bowl plain cooked rice ~ 3-4g protein, ~200 kcal; "
            "NEVER pretend plain rice is a 24g protein meal!).\n"
            "Return JSON with:\n"
            "- covered_slots: subset of [breakfast, lunch, dinner] FULLY covered by PG (empty [] if partial only)\n"
            "- daily_protein_g: realistic total daily protein from ONLY what the PG actually gives (0-120)\n"
            "- daily_calories_kcal: realistic total daily calories from ONLY what the PG actually gives (0-2400)\n"
            "- daily_fiber_g: realistic total daily fiber (0-35)\n"
            "- provided_staples: canonical staple names already provided by PG\n"
            "- notes: short 1-line summary"
        )
        try:
            try:
                raw = await _call_gemini_json(
                    prompt,
                    settings=cfg,
                    http_client=http_client,
                    response_schema=_PG_MENU_RESPONSE_SCHEMA,
                )
            except TypeError:
                raw = await _call_gemini_json(prompt, settings=cfg, http_client=http_client)
            if isinstance(raw, dict):
                parsed = raw
                try:
                    _ensure_pg_menu_cache(cfg.nutrition_db_path)
                    with sqlite3.connect(str(cfg.nutrition_db_path), timeout=5.0) as conn:
                        conn.execute(
                            """
                            INSERT INTO pg_menu_cache (cache_key, payload_json, updated_at)
                            VALUES (?, ?, CURRENT_TIMESTAMP)
                            ON CONFLICT(cache_key) DO UPDATE SET
                                payload_json = excluded.payload_json,
                                updated_at = CURRENT_TIMESTAMP
                            """,
                            (ckey, json.dumps(parsed)),
                        )
                        conn.commit()
                except Exception:
                    pass
        except Exception as exc:
            logger.warning("Gemini custom PG menu parse failed; using deterministic estimator: %s", redact_secrets(str(exc)))
            return base_pg, bmi_info

    if not isinstance(parsed, dict):
        return base_pg, bmi_info

    raw_slots = parsed.get("covered_slots")
    slots: list[MealSlot] = []
    if isinstance(raw_slots, list):
        for s in raw_slots:
            if s in ("breakfast", "lunch", "dinner") and s not in slots:
                slots.append(s)  # type: ignore[arg-type]
    else:
        # Only fall back to heuristic slots if Gemini omitted/corrupted the field;
        # an explicit [] means the PG gives partial staples only and still needs complementary meals!
        slots = list(base_pg.covered_slots)

    pg_p = _clamp_pg(parsed.get("daily_protein_g"), base_pg.daily_protein_g, 0.0, 120.0)
    pg_c = _clamp_pg(parsed.get("daily_calories_kcal"), base_pg.daily_calories_kcal, 0.0, 2400.0)
    pg_f = _clamp_pg(parsed.get("daily_fiber_g"), base_pg.daily_fiber_g, 0.0, 35.0)

    staples_set = set(extract_pg_staples(desc))
    raw_staples = parsed.get("provided_staples")
    if isinstance(raw_staples, list):
        for st in raw_staples:
            clean = str(st).strip().lower().replace(" ", "_")
            if clean:
                staples_set.add(clean)

    rem_daily_p = max(0.0, round(base_pg.target_daily_protein_g - pg_p, 1))
    rem_daily_c = max(0.0, round(base_pg.target_daily_calories_kcal - pg_c, 1))
    rem_daily_f = max(0.0, round(base_pg.target_daily_fiber_g - pg_f, 1))
    note = str(parsed.get("notes") or f"AI-parsed from PG notes: '{desc}'")[:240]

    return (
        base_pg.model_copy(
            update={
                "covered_slots": slots,
                "provided_staples": sorted(staples_set),
                "ai_parsed": True,
                "daily_protein_g": pg_p,
                "daily_calories_kcal": pg_c,
                "daily_fiber_g": pg_f,
                "weekly_protein_g": round(pg_p * 7.0, 1),
                "weekly_calories_kcal": round(pg_c * 7.0, 1),
                "weekly_fiber_g": round(pg_f * 7.0, 1),
                "monthly_protein_g": round(pg_p * 28.0, 1),
                "monthly_calories_kcal": round(pg_c * 28.0, 1),
                "monthly_fiber_g": round(pg_f * 28.0, 1),
                "remaining_daily_protein_g": rem_daily_p,
                "remaining_daily_calories_kcal": rem_daily_c,
                "remaining_daily_fiber_g": rem_daily_f,
                "remaining_weekly_protein_g": round(rem_daily_p * 7.0, 1),
                "remaining_weekly_calories_kcal": round(rem_daily_c * 7.0, 1),
                "remaining_weekly_fiber_g": round(rem_daily_f * 7.0, 1),
                "remaining_monthly_protein_g": round(rem_daily_p * 28.0, 1),
                "remaining_monthly_calories_kcal": round(rem_daily_c * 28.0, 1),
                "remaining_monthly_fiber_g": round(rem_daily_f * 28.0, 1),
                "notes": note,
            }
        ),
        bmi_info,
    )


@dataclass(frozen=True, slots=True)
class PGPresetSpec:
    preset: PGMealPreset
    label: str
    description: str
    daily_protein_g: float
    daily_calories_kcal: float
    daily_fiber_g: float
    covered_slots: tuple[MealSlot, ...]


PG_PRESETS: dict[PGMealPreset, PGPresetSpec] = {
    "none": PGPresetSpec(
        preset="none",
        label="No PG Meals",
        description="Self-managed 100% of daily meals",
        daily_protein_g=0.0,
        daily_calories_kcal=0.0,
        daily_fiber_g=0.0,
        covered_slots=(),
    ),
    "breakfast_only": PGPresetSpec(
        preset="breakfast_only",
        label="PG Breakfast Only",
        description="Poha/idli/paratha + chai (~12g protein, 450 kcal, 4g fiber/day)",
        daily_protein_g=12.0,
        daily_calories_kcal=450.0,
        daily_fiber_g=4.0,
        covered_slots=("breakfast",),
    ),
    "dinner_only": PGPresetSpec(
        preset="dinner_only",
        label="PG Dinner Only",
        description="Roti, dal, sabzi, rice (~28g protein, 700 kcal, 9g fiber/day)",
        daily_protein_g=28.0,
        daily_calories_kcal=700.0,
        daily_fiber_g=9.0,
        covered_slots=("dinner",),
    ),
    "breakfast_and_dinner": PGPresetSpec(
        preset="breakfast_and_dinner",
        label="PG Breakfast + Dinner",
        description="PG assumption: about 40 g protein and 1,150 kcal a day (13g fiber).",
        daily_protein_g=40.0,
        daily_calories_kcal=1150.0,
        daily_fiber_g=13.0,
        covered_slots=("breakfast", "dinner"),
    ),
    "custom": PGPresetSpec(
        preset="custom",
        label="Custom PG Menu",
        description="Estimate from your own PG meal notes",
        daily_protein_g=20.0,
        daily_calories_kcal=600.0,
        daily_fiber_g=6.0,
        covered_slots=("dinner",),
    ),
}

_ACTIVITY_MULTIPLIERS = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.9,
}

_PROTEIN_PER_KG = {
    "muscle_gain": 1.8,
    "recomp": 1.8,
    "fat_loss": 1.7,
    "maintenance": 1.4,
}


def compute_bmi_info(intake: StudentIntake) -> BMIInfo:
    if not intake.height_cm or not intake.weight_kg:
        return BMIInfo()
    h_m = intake.height_cm / 100.0
    bmi = round(intake.weight_kg / (h_m * h_m), 1)
    warning = None
    if bmi < 18.5:
        cat = "underweight"
        if intake.goal == "fat_loss":
            warning = (
                f"BMI is {bmi} (underweight). A steep fat-loss deficit is discouraged; "
                "using maintenance calorie floor for safety."
            )
    elif bmi < 25.0:
        cat = "normal"
    elif bmi < 30.0:
        cat = "overweight"
    else:
        cat = "obese"
        if intake.goal == "muscle_gain":
            warning = (
                f"BMI is {bmi} (obese). Consider 'recomp' or mild 'fat_loss' "
                "to protect metabolic health."
            )
    return BMIInfo(bmi=bmi, category=cat, warning=warning)


def estimate_daily_targets(intake: StudentIntake) -> tuple[float, float, BMIInfo]:
    """Return (daily_protein_g, daily_calories_kcal, bmi_info)."""
    bmi_info = compute_bmi_info(intake)

    if intake.weight_kg and intake.height_cm and intake.age:
        # Mifflin-St Jeor equation
        base = 10.0 * intake.weight_kg + 6.25 * intake.height_cm - 5.0 * intake.age
        if intake.sex == "male":
            bmr = base + 5.0
        elif intake.sex == "female":
            bmr = base - 161.0
        else:
            bmr = base - 78.0
        tdee = bmr * _ACTIVITY_MULTIPLIERS.get(intake.activity_level, 1.55)
        if intake.goal == "fat_loss":
            # Guardrail: do not aggressively cut when underweight
            delta = 0.0 if (bmi_info.bmi is not None and bmi_info.bmi < 18.5) else -350.0
        elif intake.goal == "muscle_gain":
            delta = 250.0
        else:
            delta = 0.0
        kcal = max(1400.0, tdee + delta)
        protein = max(55.0, intake.weight_kg * _PROTEIN_PER_KG.get(intake.goal, 1.4))
    else:
        # Smart student defaults when user takes the 3-tap quick start
        kcal = 2100.0 if intake.goal != "fat_loss" else 1750.0
        if intake.goal == "muscle_gain":
            kcal = 2350.0
            protein = 115.0
        elif intake.goal == "fat_loss":
            protein = 95.0
        elif intake.goal == "recomp":
            protein = 110.0
        else:
            protein = 90.0

    if intake.target_daily_protein_g is not None:
        protein = float(intake.target_daily_protein_g)
    if intake.target_daily_calories_kcal is not None:
        kcal = float(intake.target_daily_calories_kcal)

    return round(protein, 1), round(kcal, 1), bmi_info


_PARTIAL_PG_RE = re.compile(
    r"\b(?:only|just|plain|compl[ei]mentary|no\s+protein|not\s+(?:a\s+)?full|carbs?\s+only)\b",
    re.IGNORECASE,
)


def _estimate_custom_pg_macros(description: str | None) -> tuple[float, float]:
    """Deterministic keyword estimator for free-text custom PG menus."""
    if not description or not description.strip():
        return 20.0, 600.0
    text = description.lower()
    is_partial = bool(_PARTIAL_PG_RE.search(text))
    protein = 0.0
    kcal = 0.0

    meals = 0
    if re.search(r"\bbreakfast\b", text):
        protein += 4.0 if is_partial else 12.0
        kcal += 180.0 if is_partial else 420.0
        meals += 1
    if re.search(r"\blunch\b", text):
        protein += 4.0 if is_partial else 22.0
        kcal += 200.0 if is_partial else 650.0
        meals += 1
    if re.search(r"\bdinner\b", text):
        protein += 4.0 if is_partial else 25.0
        kcal += 200.0 if is_partial else 680.0
        meals += 1
    if meals == 0:
        protein = 4.0 if is_partial else 18.0
        kcal = 200.0 if is_partial else 550.0

    # Extra protein mentions in PG description
    if re.search(r"\b(?:eggs?|omelette|anda)\b", text):
        protein += 12.0
        kcal += 150.0
    if re.search(r"\b(?:chicken|fish|mutton)\b", text):
        protein += 22.0
        kcal += 220.0
    if re.search(r"\b(?:paneer|curd|dahi|milk)\b", text):
        protein += 10.0
        kcal += 160.0
    if re.search(r"\b(?:dal|rajma|chole|sprouts)\b", text):
        protein += 8.0
        kcal += 140.0

    return round(min(protein, 120.0), 1), round(min(kcal, 2200.0), 1)


def estimate_daily_fiber_floor(daily_calories_kcal: float, override: float | None = None) -> float:
    """Compute supporting daily fiber floor (~14g per 1000 kcal, clamped 22–38g)."""
    if override is not None:
        return round(float(override), 1)
    return round(min(38.0, max(22.0, (daily_calories_kcal / 1000.0) * 14.0)), 1)


def _resolve_covered_slots(intake: StudentIntake) -> list[MealSlot]:
    if intake.pg_covered_slots is not None:
        seen: list[MealSlot] = []
        for s in intake.pg_covered_slots:
            if s in ("breakfast", "lunch", "dinner") and s not in seen:
                seen.append(s)
        return seen
    if intake.pg_preset == "custom" and intake.pg_custom_description:
        low = intake.pg_custom_description.lower()
        if _PARTIAL_PG_RE.search(low):
            return []
        slots: list[MealSlot] = []
        if re.search(r"\bbreakfast\b", low):
            slots.append("breakfast")
        if re.search(r"\blunch\b", low):
            slots.append("lunch")
        if re.search(r"\bdinner\b", low):
            slots.append("dinner")
        if slots:
            return slots
    return list(PG_PRESETS[intake.pg_preset].covered_slots)


def compute_pg_offsets(intake: StudentIntake) -> tuple[PGBaselineMacros, BMIInfo]:
    """Compute PG baseline subtraction and remaining daily/weekly/monthly macro gaps."""
    target_daily_p, target_daily_c, bmi_info = estimate_daily_targets(intake)
    target_daily_f = estimate_daily_fiber_floor(target_daily_c, intake.target_daily_fiber_g)
    covered_slots = _resolve_covered_slots(intake)

    spec = PG_PRESETS[intake.pg_preset]
    if intake.pg_covered_slots is not None and intake.pg_preset == "none" and covered_slots:
        # Derive baseline macros directly from explicit slot toggles
        slot_macro_map: dict[MealSlot, tuple[float, float, float]] = {
            "breakfast": (12.0, 450.0, 4.0),
            "lunch": (25.0, 680.0, 8.0),
            "dinner": (28.0, 700.0, 9.0),
        }
        pg_p = sum(slot_macro_map[s][0] for s in covered_slots)
        pg_c = sum(slot_macro_map[s][1] for s in covered_slots)
        pg_f = sum(slot_macro_map[s][2] for s in covered_slots)
        notes = f"Per-slot PG coverage: {', '.join(covered_slots)}."
    elif intake.pg_preset == "custom":
        if (
            intake.pg_custom_daily_protein_g is not None
            or intake.pg_custom_daily_calories_kcal is not None
            or intake.pg_custom_daily_fiber_g is not None
        ):
            pg_p = float(intake.pg_custom_daily_protein_g or 0.0)
            pg_c = float(intake.pg_custom_daily_calories_kcal or 0.0)
            pg_f = float(intake.pg_custom_daily_fiber_g or 0.0)
            notes = "Custom PG numeric override applied."
        else:
            pg_p, pg_c = _estimate_custom_pg_macros(intake.pg_custom_description)
            pg_f = round(min(18.0, max(4.0, (pg_c / 1000.0) * 10.0)), 1)
            notes = f"Estimated from custom PG notes: '{(intake.pg_custom_description or '').strip()}'"
    else:
        pg_p = spec.daily_protein_g
        pg_c = spec.daily_calories_kcal
        pg_f = spec.daily_fiber_g
        notes = spec.description

    rem_daily_p = max(0.0, round(target_daily_p - pg_p, 1))
    rem_daily_c = max(0.0, round(target_daily_c - pg_c, 1))
    rem_daily_f = max(0.0, round(target_daily_f - pg_f, 1))
    fee = 0.0 if intake.pg_included_in_rent else round(float(intake.pg_weekly_fee_inr), 2)

    return (
        PGBaselineMacros(
            preset=intake.pg_preset,
            covered_slots=covered_slots,
            provided_staples=extract_pg_staples(intake.pg_custom_description) if intake.pg_preset == "custom" else [],
            included_in_rent=intake.pg_included_in_rent,
            weekly_fee_deducted_inr=fee,
            daily_protein_g=round(pg_p, 1),
            daily_calories_kcal=round(pg_c, 1),
            daily_fiber_g=round(pg_f, 1),
            weekly_protein_g=round(pg_p * 7.0, 1),
            weekly_calories_kcal=round(pg_c * 7.0, 1),
            weekly_fiber_g=round(pg_f * 7.0, 1),
            monthly_protein_g=round(pg_p * 28.0, 1),
            monthly_calories_kcal=round(pg_c * 28.0, 1),
            monthly_fiber_g=round(pg_f * 28.0, 1),
            target_daily_protein_g=target_daily_p,
            target_daily_calories_kcal=target_daily_c,
            target_daily_fiber_g=target_daily_f,
            remaining_daily_protein_g=rem_daily_p,
            remaining_daily_calories_kcal=rem_daily_c,
            remaining_daily_fiber_g=rem_daily_f,
            remaining_weekly_protein_g=round(rem_daily_p * 7.0, 1),
            remaining_weekly_calories_kcal=round(rem_daily_c * 7.0, 1),
            remaining_weekly_fiber_g=round(rem_daily_f * 7.0, 1),
            remaining_monthly_protein_g=round(rem_daily_p * 28.0, 1),
            remaining_monthly_calories_kcal=round(rem_daily_c * 28.0, 1),
            remaining_monthly_fiber_g=round(rem_daily_f * 28.0, 1),
            notes=notes,
        ),
        bmi_info,
    )
