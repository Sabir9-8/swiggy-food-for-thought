from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
from rapidfuzz import fuzz

from app.models import (
    MacroTargets,
    NutritionBreakdown,
    ParsedPackInfo,
    StudentIntake,
)
from data.seed_nutrition import DEFAULT_DB_PATH, get_connection, seed_database


ACTIVITY_MULTIPLIERS = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.9,
}


def compute_macro_targets(intake: StudentIntake) -> MacroTargets:
    """Compute daily and 7-day macro targets dynamically from BMI, weight, height, age, sex, activity, and goal."""
    height_m = max(1.0, intake.height_cm / 100.0)
    bmi = intake.weight_kg / (height_m * height_m)

    base_bmr = (10.0 * intake.weight_kg) + (6.25 * intake.height_cm) - (5.0 * intake.age)
    if intake.sex == "male":
        bmr = base_bmr + 5.0
    elif intake.sex == "female":
        bmr = base_bmr - 161.0
    else:
        bmr = base_bmr - 78.0

    tdee = bmr * ACTIVITY_MULTIPLIERS[intake.activity_level]

    # BMI-aware reference weight prevents unrealistic protein inflation at high BMI
    if bmi >= 27.5:
        healthy_cap_wt = 25.0 * (height_m * height_m)
        ref_weight_kg = healthy_cap_wt + 0.45 * (intake.weight_kg - healthy_cap_wt)
    else:
        ref_weight_kg = intake.weight_kg

    if intake.goal == "fat_loss":
        deficit = 250.0 if bmi < 18.5 else 450.0
        daily_cal = max(1200.0, tdee - deficit)
        protein_per_kg = 1.8
    elif intake.goal == "muscle_gain":
        surplus = 350.0 if bmi < 18.5 else 300.0
        daily_cal = tdee + surplus
        protein_per_kg = 1.8
    else:
        daily_cal = tdee
        protein_per_kg = 1.4

    daily_protein = round(max(45.0, ref_weight_kg * protein_per_kg), 1)
    daily_fat = round((daily_cal * 0.25) / 9.0, 1)
    remaining_cal = max(200.0, daily_cal - (daily_protein * 4.0) - (daily_fat * 9.0))
    daily_carbs = round(remaining_cal / 4.0, 1)

    budget_min = round(intake.weekly_budget_inr * 0.90, 2)
    budget_max = round(intake.weekly_budget_inr * 1.10, 2)
    bmi_rounded = round(bmi, 1)
    underweight_warning: str | None = None
    if bmi < 18.5 and intake.goal == "fat_loss":
        underweight_warning = (
            f"Your BMI is {bmi_rounded:.1f} (underweight range < 18.5), so Fat Loss is not recommended. "
            "Consider switching your goal to Maintenance or Muscle Gain."
        )

    return MacroTargets(
        bmr_kcal=round(bmr, 1),
        tdee_kcal=round(tdee, 1),
        daily_calories_kcal=round(daily_cal, 1),
        daily_protein_g=daily_protein,
        daily_carbs_g=daily_carbs,
        daily_fat_g=daily_fat,
        weekly_calories_kcal=round(daily_cal * 7.0, 1),
        weekly_protein_g=round(daily_protein * 7.0, 1),
        weekly_carbs_g=round(daily_carbs * 7.0, 1),
        weekly_fat_g=round(daily_fat * 7.0, 1),
        weekly_budget_inr=round(intake.weekly_budget_inr, 2),
        budget_min_inr=budget_min,
        budget_max_inr=budget_max,
        bmi=bmi_rounded,
        underweight_fat_loss_warning=underweight_warning,
    )


def evaluate_macro_status(
    *,
    targets: MacroTargets,
    total_protein_g: float,
    total_calories_kcal: float,
    total_cost_inr: float,
    channel_mode: str,
    eligible_count: int,
) -> dict[str, Any]:
    """Produce an honest breakdown of protein & calorie attainment separate from budget compliance."""
    protein_pct = round((total_protein_g / max(1.0, targets.weekly_protein_g)) * 100.0, 1)
    cal_pct = round((total_calories_kcal / max(1.0, targets.weekly_calories_kcal)) * 100.0, 1)
    protein_met = protein_pct >= 90.0
    calories_met = cal_pct >= 88.0

    if protein_pct > 108.0:
        protein_status = "above_target"
    elif protein_met:
        protein_status = "on_target"
    else:
        protein_status = "below_target"

    calorie_gap_reason: str | None = None
    if not calories_met:
        daily_budget = targets.weekly_budget_inr / 7.0
        if eligible_count == 0:
            calorie_gap_reason = (
                "No catalog items satisfied all dietary, allergy, and appliance filters."
            )
        elif channel_mode == "food_only":
            calorie_gap_reason = (
                f"Prepared Swiggy Food meals average higher cost per kcal within ₹{targets.weekly_budget_inr:.0f}/wk "
                f"(~₹{daily_budget:.0f}/day) — switch to Hybrid or Instamart for higher calorie coverage."
            )
        elif total_cost_inr >= targets.budget_min_inr * 0.90 and daily_budget < 220.0:
            calorie_gap_reason = (
                f"Tight weekly budget (~₹{daily_budget:.0f}/day) limits remaining calories after hitting "
                f"{protein_pct}% protein — this is a budget/pricing limit, not a plan failure."
            )
        elif eligible_count <= 3:
            calorie_gap_reason = (
                "Strict dietary, allergy, or appliance limits narrowed eligible calorie-dense staples."
            )
        else:
            calorie_gap_reason = (
                f"Current catalog prices limit total calories to {cal_pct}% inside ₹{targets.weekly_budget_inr:.0f}/wk "
                "once protein targets are prioritized."
            )

    return {
        "protein_met": protein_met,
        "calories_met": calories_met,
        "protein_status": protein_status,
        "calorie_status": "on_target" if calories_met else "below_target",
        "calorie_gap_reason": calorie_gap_reason,
    }


def _parse_pack_text(raw_text: str, label: str) -> ParsedPackInfo:
    lower = raw_text.lower()

    # Check multi-pack pattern: both "2 x 200 g" (count x weight) and "38 g x 2" (weight x count)
    unit_pat = r"(kg|kgs|g|gm|gms|grams|l|ltr|ltrs|litre|liter|ml)"
    multipack = re.search(rf"(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)\s*{unit_pat}\b", lower)
    multipack_rev = re.search(rf"(\d+(?:\.\d+)?)\s*{unit_pat}\s*[x×]\s*(\d+)\b", lower)
    if multipack or multipack_rev:
        if multipack:
            count = int(multipack.group(1))
            val = float(multipack.group(2))
            unit = multipack.group(3)
        else:
            assert multipack_rev is not None
            val = float(multipack_rev.group(1))
            unit = multipack_rev.group(2)
            count = int(multipack_rev.group(3))
        unit_g = val * 1000.0 if unit in {"kg", "kgs", "l", "ltr", "ltrs", "litre", "liter"} else val
        return ParsedPackInfo(
            raw_text=label,
            total_grams=round(count * unit_g, 2),
            unit_count=count,
            unit_grams=round(unit_g, 2),
            is_liquid=unit in {"l", "ltr", "ltrs", "litre", "liter", "ml"},
        )

    # Extract explicit count like "6 pcs", "12 eggs", "pack of 6", "5 sachets", "1 bowl"
    count_match = re.search(
        r"\b(\d+)\s*(pcs|pc|pieces|eggs|egg|sachets|sachet|packs|pack|bowls|bowl|thali|wraps|wrap|portion|servings|serves|serve)\b",
        lower,
    )
    pack_of_match = re.search(
        r"\b(?:pack|box|set|combo|tray|carton)\s+of\s+(\d+)\b",
        lower,
    )
    serve_of_match = re.search(r"\bserves?\s+(\d+)\b", lower)
    unit_count = (
        int(count_match.group(1))
        if count_match
        else int(pack_of_match.group(1))
        if pack_of_match
        else int(serve_of_match.group(1))
        if serve_of_match
        else None
    )

    # Extract explicit weight/volume like "(330 g)", "500g", "1.5 kg", "1 L", "200ml", "1 Ltr"
    weight_match = re.search(
        r"(\d+(?:\.\d+)?)\s*(kg|kgs|g|gm|gms|grams|l|ltr|ltrs|litre|liter|ml)\b",
        lower,
    )
    total_grams: float | None = None
    is_liquid = False
    if weight_match:
        val = float(weight_match.group(1))
        unit = weight_match.group(2)
        is_liquid = unit in {"l", "ltr", "ltrs", "litre", "liter", "ml"}
        if unit in {"kg", "kgs", "l", "ltr", "ltrs", "litre", "liter"}:
            total_grams = val * 1000.0
        else:
            total_grams = val

    unit_grams = (
        round(total_grams / unit_count, 2)
        if total_grams is not None and unit_count and unit_count > 0
        else total_grams
    )

    return ParsedPackInfo(
        raw_text=label,
        total_grams=round(total_grams, 2) if total_grams is not None else None,
        unit_count=unit_count,
        unit_grams=unit_grams,
        is_liquid=is_liquid,
    )


def parse_pack_or_portion(text: str, description: str = "") -> ParsedPackInfo:
    """Extract total grams/ml and unit count from pack or dish portion strings."""
    primary = _parse_pack_text(text.strip(), text)
    if primary.total_grams is not None or not description.strip():
        return primary
    combined = f"{text} {description}".strip()
    fallback = _parse_pack_text(combined, text)
    if primary.unit_count is not None and fallback.unit_count is None:
        return ParsedPackInfo(
            raw_text=text,
            total_grams=fallback.total_grams,
            unit_count=primary.unit_count,
            unit_grams=(
                round(fallback.total_grams / primary.unit_count, 2)
                if fallback.total_grams is not None and primary.unit_count > 0
                else fallback.unit_grams
            ),
            is_liquid=fallback.is_liquid,
        )
    return fallback


_OIL_GHEE_RE = re.compile(
    r"\b(ghee|vanaspati|palmolein|(?:cooking|sunflower|mustard|olive|groundnut|rice\s+bran|soyabean|soybean|canola|coconut|sesame|gingelly|til|corn|vegetable|refined|edible|safflower)\s+oil)\b"
)
_SALT_NAME_RE = re.compile(
    r"\b(salt|sendha\s+namak|kala\s+namak|black\s+salt|rock\s+salt|pink\s+salt|sea\s+salt|iodized\s+salt|namak)\b"
)
_FAT_SPREAD_RE = re.compile(r"\b(butter|fat spread|margarine|table spread|cheese spread)\b")
_NON_DAIRY_NUT_BUTTERS = ("peanut butter", "almond butter", "cashew butter", "nut butter", "cocoa butter")
_FALSE_FAT_WORDS = ("buttermilk", "butter chicken", "butter paneer", "butter masala", "butterscotch")
_NON_OIL_CARRIER_WORDS = ("tuna", "sardine", "pickle", "achar", "achaar", "chips", "namkeen", "biscuit", "cracker")


def _nutrition_bounds_per_100(name: str, description: str = "") -> tuple[float, float, float, float, float]:
    """Return physical upper bounds (kcal, protein_g, carbs_g, fat_g, fiber_g) per 100g/100ml."""
    text = _normalize_text(f"{name} {description}")
    has_salt_exclusion = any(
        w in text for w in ("salted", "chana", "peanut", "almond", "cashew", "chips", "popcorn", "butter", "namkeen", "lassi", "buttermilk")
    )
    if _SALT_NAME_RE.search(text) and not has_salt_exclusion:
        return (5.0, 1.0, 1.0, 1.0, 0.5)
    is_oil_product = (
        _OIL_GHEE_RE.search(text) is not None
        or (re.search(r"\boil\b", text) is not None and "oil free" not in text)
    ) and not any(w in text for w in _NON_OIL_CARRIER_WORDS)
    if is_oil_product:
        return (900.0, 2.0, 2.0, 100.0, 0.5)
    is_fat_spread = (
        _FAT_SPREAD_RE.search(text) is not None
        and not any(w in text for w in (*_NON_DAIRY_NUT_BUTTERS, *_FALSE_FAT_WORDS))
    )
    if is_fat_spread:
        return (760.0, 15.0, 25.0, 85.0, 2.0)
    return (900.0, 95.0, 100.0, 100.0, 90.0)


_RAW_SINGLE_ING_REFS = {
    "Paneer (Cottage Cheese)",
    "Chicken Breast (Raw / Skinless)",
    "Whole Egg (Boiled)",
    "Tofu (Firm Soy Paneer)",
    "Toned Milk",
}
_BAKED_WRAPPED_HINTS = (
    "pizza",
    "cheese burst",
    "calzone",
    "garlic bread",
    "burger",
    "sandwich",
    "wrap",
    "roll",
    "kati",
    "kathi",
    "frankie",
    "shawarma",
    "puff",
    "samosa",
    "kachori",
)


def _is_breakdown_sane(
    name: str,
    pack_or_portion: str,
    breakdown: NutritionBreakdown,
    description: str = "",
) -> bool:
    """Validate cached or extracted nutrition against explicit pack weights and per-100g bounds."""
    if (
        breakdown.calories_kcal < 0
        or breakdown.protein_g < 0
        or breakdown.carbs_g < 0
        or breakdown.fat_g < 0
        or breakdown.fiber_g < 0
    ):
        return False
    norm_item = _normalize_text(f"{name} {description}")
    ref_name = str(breakdown.matched_reference_name or "")
    if ref_name in _RAW_SINGLE_ING_REFS and any(h in norm_item for h in _BAKED_WRAPPED_HINTS):
        return False
    if (
        ref_name in {"Toned Milk", "Greek Yogurt / High Protein Curd"}
        and any(w in norm_item for w in ("curd", "dahi"))
        and not any(w in norm_item for w in ("greek", "protein", "epigamia", "skyr", "milk", "lassi"))
    ):
        return False
    pack_parsed = parse_pack_or_portion(pack_or_portion)
    if (
        pack_parsed.total_grams is not None
        and pack_parsed.total_grams > 0
        and breakdown.parsed_weight_g is not None
        and breakdown.parsed_weight_g > pack_parsed.total_grams * 1.35 + 5.0
    ):
        return False
    check_g = pack_parsed.total_grams or breakdown.parsed_weight_g
    if check_g is None or check_g <= 0:
        return True
    max_kcal_100, max_p_100, max_c_100, max_f_100, max_fib_100 = _nutrition_bounds_per_100(
        name, description
    )
    factor = check_g / 100.0
    if breakdown.calories_kcal > max_kcal_100 * factor + 2.0:
        return False
    if breakdown.protein_g > max_p_100 * factor + 0.5:
        return False
    if breakdown.carbs_g > max_c_100 * factor + 0.5:
        return False
    if breakdown.fat_g > max_f_100 * factor + 0.5:
        return False
    if breakdown.fiber_g > max_fib_100 * factor + 0.5:
        return False
    return True


def _apply_nutrition_sanity_caps(
    name: str,
    pack_or_portion: str,
    breakdown: NutritionBreakdown,
    description: str = "",
) -> NutritionBreakdown:
    """Clamp nutrition values to physically valid per-100g/100ml bounds for the pack size."""
    pack_parsed = parse_pack_or_portion(pack_or_portion)
    effective_g = pack_parsed.total_grams or breakdown.parsed_weight_g
    if effective_g is None or effective_g <= 0:
        return breakdown
    max_kcal_100, max_p_100, max_c_100, max_f_100, max_fib_100 = _nutrition_bounds_per_100(
        name, description
    )
    factor = effective_g / 100.0
    updates: dict[str, Any] = {}
    if (
        pack_parsed.total_grams is not None
        and pack_parsed.total_grams > 0
        and breakdown.parsed_weight_g is not None
        and breakdown.parsed_weight_g > pack_parsed.total_grams * 1.35 + 5.0
    ):
        updates["parsed_weight_g"] = round(pack_parsed.total_grams, 2)
    clamped_kcal = round(min(max(0.0, breakdown.calories_kcal), max_kcal_100 * factor), 1)
    clamped_p = round(min(max(0.0, breakdown.protein_g), max_p_100 * factor), 1)
    clamped_c = round(min(max(0.0, breakdown.carbs_g), max_c_100 * factor), 1)
    clamped_f = round(min(max(0.0, breakdown.fat_g), max_f_100 * factor), 1)
    clamped_fib = round(min(max(0.0, breakdown.fiber_g), max_fib_100 * factor), 1)
    if clamped_kcal != breakdown.calories_kcal:
        updates["calories_kcal"] = clamped_kcal
    if clamped_p != breakdown.protein_g:
        updates["protein_g"] = clamped_p
    if clamped_c != breakdown.carbs_g:
        updates["carbs_g"] = clamped_c
    if clamped_f != breakdown.fat_g:
        updates["fat_g"] = clamped_f
    if clamped_fib != breakdown.fiber_g:
        updates["fiber_g"] = clamped_fib
    if not updates:
        return breakdown
    return breakdown.model_copy(update=updates)


def _normalize_text(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", value.lower())
    cleaned = re.sub(r"\bchiken\b", "chicken", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _make_cache_key(name: str, pack_or_portion: str) -> str:
    canonical = f"v3|{_normalize_text(name)}|{_normalize_text(pack_or_portion)}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class NutritionExtractor:
    """3-tier nutrition extraction: IFCT/INDB RapidFuzz -> structured fallback -> SQLite cache."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        fuzzy_threshold: float = 72.0,
        enable_gemini_fallback: bool = False,
        cache_ttl_seconds: float | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.fuzzy_threshold = fuzzy_threshold
        self.enable_gemini_fallback = enable_gemini_fallback
        self.cache_ttl_seconds = cache_ttl_seconds
        if not self.db_path.exists():
            seed_database(self.db_path)
        self._ensure_seeded()

    def _get_cache_ttl(self) -> float:
        if self.cache_ttl_seconds is not None:
            return max(0.0, float(self.cache_ttl_seconds))
        raw = os.getenv("NUTRITION_CACHE_TTL_SECONDS", "3600").strip()
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 3600.0

    def _connect(self) -> sqlite3.Connection:
        return get_connection(self.db_path)

    def _ensure_seeded(self) -> None:
        with self._connect() as conn:
            cols = {
                r["name"]
                for r in conn.execute("PRAGMA table_info(nutrition_cache)").fetchall()
            }
            if cols and "cached_at" not in cols:
                conn.execute("ALTER TABLE nutrition_cache ADD COLUMN cached_at REAL")
                conn.commit()
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM nutrition_reference"
            ).fetchone()
            if row is None or row["cnt"] == 0:
                seed_database(self.db_path)

    def purge_expired_cache(self) -> int:
        """Delete expired or physically anomalous rows from SQLite nutrition_cache."""
        ttl = self._get_cache_ttl()
        cutoff = time.time() - ttl
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM nutrition_cache
                WHERE cached_at IS NULL
                   OR cached_at <= ?
                   OR calories_kcal < 0
                   OR (
                        parsed_weight_g IS NOT NULL
                        AND parsed_weight_g > 0
                        AND calories_kcal > (parsed_weight_g * 9.0 + 2.0)
                   )
                """,
                (cutoff,),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def _load_reference_entries(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM nutrition_reference").fetchall()
        entries: list[dict[str, Any]] = []
        for r in rows:
            aliases = json.loads(r["aliases"])
            entries.append(
                {
                    "food_code": r["food_code"],
                    "name": r["name"],
                    "aliases": aliases,
                    "category": r["category"],
                    "per_100g_calories": float(r["per_100g_calories"]),
                    "per_100g_protein": float(r["per_100g_protein"]),
                    "per_100g_carbs": float(r["per_100g_carbs"]),
                    "per_100g_fat": float(r["per_100g_fat"]),
                    "per_100g_fiber": float(r["per_100g_fiber"]),
                    "default_serving_g": float(r["default_serving_g"]),
                }
            )
        return entries

    def _lookup_cache(
        self,
        cache_key: str,
        name: str = "",
        pack_or_portion: str = "",
        description: str = "",
    ) -> NutritionBreakdown | None:
        self.purge_expired_cache()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM nutrition_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if row is None:
            return None
        breakdown = NutritionBreakdown(
            calories_kcal=float(row["calories_kcal"]),
            protein_g=float(row["protein_g"]),
            carbs_g=float(row["carbs_g"]),
            fat_g=float(row["fat_g"]),
            fiber_g=float(row["fiber_g"]),
            source="cache",
            confidence=float(row["confidence"]),
            matched_reference_name=row["matched_reference_name"],
            parsed_weight_g=row["parsed_weight_g"],
            parsed_count=row["parsed_count"],
        )
        check_name = name or str(row["item_name"] or "")
        check_pack = pack_or_portion or str(row["pack_or_portion"] or "")
        if not _is_breakdown_sane(check_name, check_pack, breakdown, description):
            with self._connect() as conn:
                conn.execute(
                    "DELETE FROM nutrition_cache WHERE cache_key = ?",
                    (cache_key,),
                )
                conn.commit()
            return None
        return breakdown

    def _save_cache(
        self,
        cache_key: str,
        item_name: str,
        pack_or_portion: str,
        breakdown: NutritionBreakdown,
    ) -> None:
        now_ts = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO nutrition_cache (
                    cache_key, item_name, pack_or_portion,
                    calories_kcal, protein_g, carbs_g, fat_g, fiber_g,
                    source, confidence, matched_reference_name,
                    parsed_weight_g, parsed_count, cached_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cache_key,
                    item_name,
                    pack_or_portion,
                    breakdown.calories_kcal,
                    breakdown.protein_g,
                    breakdown.carbs_g,
                    breakdown.fat_g,
                    breakdown.fiber_g,
                    breakdown.source,
                    breakdown.confidence,
                    breakdown.matched_reference_name,
                    breakdown.parsed_weight_g,
                    breakdown.parsed_count,
                    now_ts,
                ),
            )
            conn.commit()

    def _match_ifct_indb(
        self, name: str
    ) -> tuple[dict[str, Any] | None, str, float]:
        entries = self._load_reference_entries()
        norm_query = _normalize_text(name)

        # Tier 1a: Exact match on canonical name or alias
        search_index: list[tuple[str, dict[str, Any]]] = []
        for entry in entries:
            candidates = [entry["name"], *entry["aliases"]]
            for cand in candidates:
                norm_cand = _normalize_text(cand)
                if norm_cand == norm_query:
                    return entry, "ifct_indb_exact", 0.96
                search_index.append((norm_cand, entry))

        # Tier 1b: RapidFuzz matching across reference names and aliases
        best_entry: dict[str, Any] | None = None
        best_score = 0.0
        query_tokens = set(norm_query.split())

        # Avoid letting pure supplement entries ("Whey Protein Powder") hijack composite foods
        # like "High Protein Oats Whey Protein Added" or "Whey Protein Milkshake".
        food_carriers = {
            "oats", "oat", "muesli", "granola", "cereal", "bread", "roti",
            "biscuit", "cookie", "pancake", "lassi", "milk", "curd", "yogurt",
            "yoghurt", "shake", "smoothie", "bar", "chocolate", "butter",
            "sandwich", "bowl", "salad", "biryani", "wrap", "paratha", "khichdi",
            "pizza", "calzone", "croissant", "puff", "samosa", "kachori",
        }
        condiment_tokens = {
            "sauce", "vinegar", "ketchup", "chutney", "pickle", "dressing", "seasoning",
        }
        meat_fish_tokens = {
            "chicken", "mutton", "lamb", "fish", "rohu", "basa", "prawn", "shrimp",
            "tuna", "salmon", "meat", "kebab", "keema", "tandoori", "drumstick", "tangdi",
        }
        wrapped_meal_tokens = {
            "roll", "rolls", "kati", "kathi", "frankie", "shawarma", "wrap",
            "sandwich", "burger", "pizza", "burst", "crust", "calzone", "puff", "samosa", "kachori",
        }
        has_food_carrier = bool(query_tokens & food_carriers)
        is_condiment_query = bool(query_tokens & condiment_tokens)
        has_meat_fish = bool(query_tokens & meat_fish_tokens)
        is_wrapped_meal = bool(query_tokens & wrapped_meal_tokens)

        for norm_cand, entry in search_index:
            cand_tokens = set(norm_cand.split())
            cat = str(entry.get("category", "")).lower()
            ref_name_l = str(entry.get("name", "")).lower()
            ref_diet = str(entry.get("diet_classification", "")).lower()
            if not has_meat_fish and ref_diet == "non_veg":
                continue
            if is_wrapped_meal and cat in {"meat", "fish", "dairy", "soy", "pulses"}:
                continue
            if (
                is_condiment_query
                and not (cand_tokens & condiment_tokens)
            ):
                continue
            if (
                has_food_carrier
                and (cat in {"supplement", "supplements"} or "whey" in ref_name_l or "casein" in ref_name_l)
                and not (query_tokens & {"powder", "isolate", "concentrate", "sachet", "sachets", "scoop"})
            ):
                continue
            w_score = fuzz.WRatio(norm_query, norm_cand)
            sort_score = fuzz.token_sort_ratio(norm_query, norm_cand)
            # Full multi-word or exact token containment (e.g. "malai paneer" inside "amul fresh malai paneer block")
            # should rank highly, while partial 1-word overlap ("chicken biryani" vs "chicken breast") stays low.
            if cand_tokens and cand_tokens.issubset(query_tokens):
                containment_bonus = 92.0 if len(cand_tokens) >= 2 else 82.0
                score = max(containment_bonus, 0.70 * w_score + 0.30 * sort_score)
            else:
                score = 0.60 * w_score + 0.40 * sort_score

            if score > best_score:
                best_score = score
                best_entry = entry

        if best_entry is not None and best_score >= self.fuzzy_threshold:
            conf = round(min(0.93, max(0.70, best_score / 100.0)), 2)
            return best_entry, "ifct_indb_fuzzy", conf

        return None, "structured_fallback", 0.60

    def _structured_json_fallback(
        self,
        name: str,
        pack_or_portion: str,
        description: str,
        parsed: ParsedPackInfo,
    ) -> NutritionBreakdown:
        """Structured JSON fallback (optional Gemini API -> deterministic local profile)."""
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if self.enable_gemini_fallback and api_key:
            try:
                gemini_result = self._call_gemini_structured(
                    api_key=api_key,
                    name=name,
                    pack_or_portion=pack_or_portion,
                    description=description,
                    parsed=parsed,
                )
                if gemini_result is not None:
                    return gemini_result
            except Exception:
                # Fall back silently to offline heuristic estimator
                pass

        # Deterministic structured profile estimator based on Indian food keywords
        text = _normalize_text(f"{name} {description}")
        weight_g = parsed.total_grams
        if weight_g is None:
            if parsed.unit_count and "egg" in text:
                weight_g = parsed.unit_count * 55.0
            elif parsed.unit_count:
                weight_g = parsed.unit_count * 150.0
            elif any(k in text for k in ["pizza", "calzone", "bowl", "thali", "biryani", "meal"]):
                weight_g = 350.0
            else:
                weight_g = 200.0

        # Per-100g macro priors
        if any(k in text for k in ["fat spread", "margarine", "table spread"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 720.0, 0.5, 0.5, 80.0, 0.0
        elif any(k in text for k in ["soya sauce", "soy sauce", "sauce", "vinegar", "ketchup", "chutney", "pickle"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 70.0, 2.5, 12.0, 0.5, 0.5
        elif any(k in text for k in ["protein shake", "protein drink"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 85.0, 10.0, 6.5, 1.8, 0.5
        elif any(k in text for k in ["pizza", "cheese burst", "calzone", "garlic bread"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 255.0, 9.5, 31.0, 10.0, 2.0
        elif any(k in text for k in ["roll", "kati", "kathi", "frankie", "shawarma", "wrap", "sandwich", "burger"]):
            if any(k in text for k in ["chicken", "egg", "paneer", "meat", "mutton"]):
                cal_100, pro_100, carb_100, fat_100, fib_100 = 215.0, 11.5, 24.0, 8.0, 2.0
            else:
                cal_100, pro_100, carb_100, fat_100, fib_100 = 205.0, 6.5, 29.0, 7.0, 2.5
        elif any(k in text for k in ["protein bar", "whey", "isolate"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 360.0, 35.0, 32.0, 9.0, 5.0
        elif any(k in text for k in ["chicken", "fish", "mutton", "kebab", "tikka"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 170.0, 22.0, 4.0, 7.0, 0.5
        elif any(k in text for k in ["paneer", "tofu", "soya"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 210.0, 16.0, 8.0, 12.0, 1.5
        elif any(k in text for k in ["dal", "chana", "rajma", "sprout", "khichdi", "lentil"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 140.0, 7.0, 20.0, 3.2, 3.5
        elif any(k in text for k in ["idli", "dosa", "poha", "upma", "rice", "biryani", "paratha"]):
            cal_100, pro_100, carb_100, fat_100, fib_100 = 165.0, 4.5, 27.0, 4.2, 2.0
        else:
            cal_100, pro_100, carb_100, fat_100, fib_100 = 180.0, 6.5, 22.0, 6.5, 2.5

        factor = weight_g / 100.0
        return NutritionBreakdown(
            calories_kcal=round(cal_100 * factor, 1),
            protein_g=round(pro_100 * factor, 1),
            carbs_g=round(carb_100 * factor, 1),
            fat_g=round(fat_100 * factor, 1),
            fiber_g=round(fib_100 * factor, 1),
            source="structured_fallback",
            confidence=0.62,
            matched_reference_name=None,
            parsed_weight_g=round(weight_g, 2),
            parsed_count=parsed.unit_count,
        )

    def _call_gemini_structured(
        self,
        api_key: str,
        name: str,
        pack_or_portion: str,
        description: str,
        parsed: ParsedPackInfo,
    ) -> NutritionBreakdown | None:
        model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        prompt = (
            "Estimate total nutrition for the FULL pack or dish portion described below. "
            "Return JSON with numeric keys: calories_kcal, protein_g, carbs_g, fat_g, fiber_g.\n"
            f"Item: {name}\nPack/Portion: {pack_or_portion}\nDescription: {description}\n"
            f"Parsed weight (g): {parsed.total_grams}"
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.1,
            },
        }
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(url, params={"key": api_key}, json=payload)
            resp.raise_for_status()
            data = resp.json()
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        obj = json.loads(raw_text)
        return NutritionBreakdown(
            calories_kcal=round(float(obj["calories_kcal"]), 1),
            protein_g=round(float(obj["protein_g"]), 1),
            carbs_g=round(float(obj["carbs_g"]), 1),
            fat_g=round(float(obj["fat_g"]), 1),
            fiber_g=round(float(obj.get("fiber_g", 0.0)), 1),
            source="structured_fallback",
            confidence=0.72,
            matched_reference_name=None,
            parsed_weight_g=parsed.total_grams,
            parsed_count=parsed.unit_count,
        )

    def extract(
        self,
        name: str,
        pack_or_portion: str,
        description: str = "",
        use_cache: bool = True,
    ) -> NutritionBreakdown:
        """Extract pack/portion macros via Cache -> IFCT/INDB RapidFuzz -> Structured Fallback."""
        cache_key = _make_cache_key(name, pack_or_portion)
        if use_cache:
            cached = self._lookup_cache(
                cache_key,
                name=name,
                pack_or_portion=pack_or_portion,
                description=description,
            )
            if cached is not None:
                return cached

        parsed = parse_pack_or_portion(pack_or_portion, description)
        ref_entry, tier_source, confidence = self._match_ifct_indb(name)

        if ref_entry is not None:
            effective_grams = parsed.total_grams
            if effective_grams is None:
                if parsed.unit_count is not None:
                    effective_grams = parsed.unit_count * ref_entry["default_serving_g"]
                else:
                    effective_grams = ref_entry["default_serving_g"]
            factor = effective_grams / 100.0
            breakdown = NutritionBreakdown(
                calories_kcal=round(ref_entry["per_100g_calories"] * factor, 1),
                protein_g=round(ref_entry["per_100g_protein"] * factor, 1),
                carbs_g=round(ref_entry["per_100g_carbs"] * factor, 1),
                fat_g=round(ref_entry["per_100g_fat"] * factor, 1),
                fiber_g=round(ref_entry["per_100g_fiber"] * factor, 1),
                source=tier_source,  # type: ignore[arg-type]
                confidence=confidence,
                matched_reference_name=ref_entry["name"],
                parsed_weight_g=round(effective_grams, 2),
                parsed_count=parsed.unit_count,
            )
        else:
            breakdown = self._structured_json_fallback(
                name=name,
                pack_or_portion=pack_or_portion,
                description=description,
                parsed=parsed,
            )

        breakdown = self._apply_explicit_macro_claims(
            name=name,
            description=description,
            parsed=parsed,
            breakdown=breakdown,
        )
        breakdown = _apply_nutrition_sanity_caps(
            name=name,
            pack_or_portion=pack_or_portion,
            breakdown=breakdown,
            description=description,
        )
        self._save_cache(cache_key, name, pack_or_portion, breakdown)
        return breakdown

    @staticmethod
    def _apply_explicit_macro_claims(
        name: str,
        description: str,
        parsed: ParsedPackInfo,
        breakdown: NutritionBreakdown,
    ) -> NutritionBreakdown:
        """Apply explicit label claims like '27% Protein', '[44g Protein]', or '480 kcal'."""
        combined = f"{name} {description}".lower()
        effective_g = breakdown.parsed_weight_g or parsed.total_grams

        # 1. Explicit percentage protein claim (e.g. "27% Protein" on 500 g oats -> 135g protein)
        pct_match = re.search(
            r"(?:(\d+(?:\.\d+)?)\s*%\s*protein|protein\s*(\d+(?:\.\d+)?)\s*%)",
            combined,
        )
        if pct_match and effective_g and effective_g > 0:
            pct = float(pct_match.group(1) or pct_match.group(2))
            if 1.0 <= pct <= 95.0:
                declared_p = round(effective_g * (pct / 100.0), 1)
                delta_kcal = (declared_p - breakdown.protein_g) * 4.0
                new_kcal = round(max(declared_p * 4.0, breakdown.calories_kcal + delta_kcal), 1)
                breakdown = breakdown.model_copy(
                    update={
                        "protein_g": declared_p,
                        "calories_kcal": new_kcal,
                        "confidence": max(breakdown.confidence, 0.88),
                    }
                )

        # 2. Explicit gram protein claim on dishes / RTD drinks (e.g. "[44g Protein]", "15g dairy protein")
        gram_match = re.search(
            r"(?<!\d)(\d+(?:\.\d+)?)\s*g\s+(?:[a-z]+\s+){0,2}protein\b",
            combined,
        )
        per_serving_hint = any(
            kw in combined for kw in ("per serve", "per serving", "per scoop", "per 100", "per sachet")
        )
        bulk_powder = (
            any(kw in combined for kw in ("whey", "isolate", "concentrate", "mass gainer", "powder"))
            and (effective_g or 0.0) >= 400.0
            and parsed.unit_count in {None, 1}
        )
        dry_staple_pack = (
            any(kw in combined for kw in ("oats", "muesli", "granola", "cereal", "flour", "atta", "dal", "besan", "quinoa", "pasta"))
            and (effective_g or 0.0) > 250.0
        )
        if gram_match and not per_serving_hint and not bulk_powder and not dry_staple_pack:
            declared_p = float(gram_match.group(1))
            if 2.0 <= declared_p <= 150.0:
                if (effective_g or 0.0) <= 650.0 or any(
                    kw in combined
                    for kw in (
                        "sandwich", "bowl", "salad", "wrap", "burger", "biryani",
                        "roll", "meal", "thali", "lassi", "shake", "bar", "khichdi",
                    )
                ):
                    delta_kcal = (declared_p - breakdown.protein_g) * 4.0
                    new_kcal = round(max(declared_p * 4.0, breakdown.calories_kcal + delta_kcal), 1)
                    breakdown = breakdown.model_copy(
                        update={
                            "protein_g": round(declared_p, 1),
                            "calories_kcal": new_kcal,
                            "confidence": max(breakdown.confidence, 0.88),
                        }
                    )

        # 3. Explicit calorie label on single dish/pack when not "per 100"
        kcal_match = re.search(r"(?<!\d)(\d{2,4}(?:\.\d+)?)\s*k?cal\b", combined)
        if kcal_match and "per 100" not in combined and "per serve" not in combined:
            declared_kcal = float(kcal_match.group(1))
            if 40.0 <= declared_kcal <= 2500.0:
                breakdown = breakdown.model_copy(
                    update={"calories_kcal": round(declared_kcal, 1)}
                )

        return breakdown
