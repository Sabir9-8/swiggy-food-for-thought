"""Smart PG meal presets, BMI/BMR/TDEE guardrails, and macro gap math."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import BMIInfo, MealSlot, PGBaselineMacros, PGMealPreset, StudentIntake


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
        description="Two PG meals included (~40g protein, 1,150 kcal, 13g fiber/day)",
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


def _estimate_custom_pg_macros(description: str | None) -> tuple[float, float]:
    """Deterministic keyword estimator for free-text custom PG menus."""
    if not description or not description.strip():
        return 20.0, 600.0
    text = description.lower()
    protein = 0.0
    kcal = 0.0

    meals = 0
    if re.search(r"\bbreakfast\b", text):
        protein += 12.0
        kcal += 420.0
        meals += 1
    if re.search(r"\blunch\b", text):
        protein += 22.0
        kcal += 650.0
        meals += 1
    if re.search(r"\bdinner\b", text):
        protein += 25.0
        kcal += 680.0
        meals += 1
    if meals == 0:
        protein = 18.0
        kcal = 550.0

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
