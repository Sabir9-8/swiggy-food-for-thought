from __future__ import annotations

import uuid
from typing import Iterable

from app.models import (
    Appliance,
    CandidateItem,
    CartPlan,
    DietClassification,
    MacroTargets,
    PlannedCartItem,
    StudentIntake,
)


ALLOWED_DIETS: dict[str, set[DietClassification]] = {
    "jain": {"jain"},
    "veg": {"jain", "veg"},
    "eggetarian": {"jain", "veg", "eggetarian"},
    "non_veg": {"jain", "veg", "eggetarian", "non_veg"},
}


def is_diet_compatible(
    item_diet: DietClassification, preference: str
) -> bool:
    return item_diet in ALLOWED_DIETS.get(preference, {"jain", "veg"})


def is_allergy_safe(item_allergens: Iterable[str], user_allergies: Iterable[str]) -> bool:
    item_set = {a.strip().lower() for a in item_allergens if a.strip()}
    user_set = {a.strip().lower() for a in user_allergies if a.strip()}
    return len(item_set & user_set) == 0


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
    """Apply channel mode, diet, allergy, cooking time, and appliance constraints."""
    eligible: list[CandidateItem] = []
    for item in candidates:
        if intake.channel_mode == "instamart_only" and item.channel != "instamart":
            continue
        if intake.channel_mode == "food_only" and item.channel != "food":
            continue
        if not is_diet_compatible(item.diet_classification, intake.dietary_preference):
            continue
        if not is_allergy_safe(item.allergens, intake.allergies):
            continue
        if item.prep_time_min > intake.max_cook_time_min:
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


def _marginal_score(
    item: CandidateItem,
    current_qty: int,
    targets: MacroTargets,
    current_protein: float,
    current_calories: float,
    channel_mode: str,
    instamart_cost: float,
    food_cost: float,
) -> float:
    protein, calories, _, _ = _item_macros(item)
    protein_need = max(10.0, targets.weekly_protein_g - current_protein)
    calorie_need = max(200.0, targets.weekly_calories_kcal - current_calories)

    # Normalized macro gain weighted toward protein-dense student staples/meals
    protein_gain = min(protein, protein_need) / max(1.0, targets.weekly_protein_g)
    extra_protein_bonus = (protein / max(1.0, targets.weekly_protein_g)) * 0.25
    calorie_gain = min(calories, calorie_need) / max(1.0, targets.weekly_calories_kcal)

    # Penalize excessive calories once weekly target is already exceeded
    over_cal_penalty = 0.0
    if current_calories > targets.weekly_calories_kcal * 1.15:
        over_cal_penalty = (calories / max(1.0, targets.weekly_calories_kcal)) * 0.40

    base_utility = (protein_gain * 2.2 + extra_protein_bonus + calorie_gain * 1.0 - over_cal_penalty)
    value_per_rupee = max(1e-5, base_utility / max(1.0, item.price_inr))

    # Diversity penalty so optimizer builds a realistic multi-item weekly basket
    diversity_factor = 1.0 / (1.0 + 0.45 * current_qty)

    # In hybrid mode, gently encourage mixing Instamart groceries and Swiggy Food meals
    channel_bonus = 1.0
    if channel_mode == "hybrid":
        total_so_far = instamart_cost + food_cost
        if total_so_far > 0:
            im_share = instamart_cost / total_so_far
            fd_share = food_cost / total_so_far
            if item.channel == "food" and fd_share < 0.25:
                channel_bonus = 1.35
            elif item.channel == "instamart" and im_share < 0.45:
                channel_bonus = 1.25

    return value_per_rupee * diversity_factor * channel_bonus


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


def optimize_cart(
    intake: StudentIntake,
    candidates: list[CandidateItem],
    targets: MacroTargets,
    mcp_mode: str = "mock",
) -> CartPlan:
    """Select item quantities within [0.90 * budget, 1.10 * budget] maximizing macro attainment."""
    eligible = filter_candidates(candidates, intake)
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
                def _rest_score(key: str) -> tuple[int, float, int, float]:
                    items_r = by_rest[key]
                    max_cap = sum(x.price_inr * x.max_weekly_units for x in items_r)
                    # Prefer restaurants that can reach the +/-10% budget floor and offer diverse high-protein dishes
                    can_reach_floor = 1 if (intake.channel_mode != "food_only" or max_cap >= budget_min) else 0
                    total_protein_cap = sum(
                        _item_macros(x)[0] * x.max_weekly_units for x in items_r
                    )
                    efficiency = sum(
                        _item_macros(x)[0] / max(1.0, x.price_inr) for x in items_r
                    )
                    return (can_reach_floor, min(total_protein_cap, targets.weekly_protein_g), len(items_r), efficiency)

                best_rest = max(by_rest, key=_rest_score)
                eligible = [
                    it
                    for it in eligible
                    if it.channel != "food"
                    or (it.restaurant_id or it.brand_or_restaurant or "default") == best_rest
                ]

    if not eligible:
        warnings.append(
            "No catalog items matched all dietary, allergy, appliance, and cooking-time constraints."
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
            budget_delta_pct=-100.0,
            total_protein_g=0.0,
            total_calories_kcal=0.0,
            total_carbs_g=0.0,
            total_fat_g=0.0,
            protein_attainment_pct=0.0,
            calorie_attainment_pct=0.0,
            warnings=warnings,
            mcp_mode=mcp_mode,  # type: ignore[arg-type]
        )

    by_id: dict[str, CandidateItem] = {it.item_id: it for it in eligible}
    counts: dict[str, int] = {it.item_id: 0 for it in eligible}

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

    # Phase 1: Hybrid seed — if hybrid mode has both channels, seed top item from each if affordable
    if intake.channel_mode == "hybrid":
        im_items = [it for it in eligible if it.channel == "instamart" and it.price_inr <= budget_max]
        fd_items = [it for it in eligible if it.channel == "food" and it.price_inr <= budget_max]
        if im_items and fd_items:
            best_im = max(
                im_items,
                key=lambda x: _marginal_score(
                    x, 0, targets, total_protein, total_calories, "hybrid", im_cost, fd_cost
                ),
            )
            best_fd = max(
                fd_items,
                key=lambda x: _marginal_score(
                    x, 0, targets, total_protein, total_calories, "hybrid", im_cost, fd_cost
                ),
            )
            if total_cost + best_im.price_inr <= budget_max:
                add_unit(best_im)
            if (
                total_cost + best_fd.price_inr <= budget_max
                and best_fd.price_inr <= budget_max * 0.65
            ):
                add_unit(best_fd)

    # Phase 2: Two-stage greedy fill (Pass A: variety-capped, Pass B: sparse-pool / floor top-up)
    aim_budget = targets.weekly_budget_inr
    n_eligible = len(eligible)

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
        if n_eligible >= 4:
            return min(item.max_weekly_units, max(2, (item.max_weekly_units + 1) // 2))
        return item.max_weekly_units

    def _passes_variety_cap(item: CandidateItem) -> bool:
        qty = counts[item.item_id]
        if qty == 0:
            # Always allow at least 1 unit of an eligible item if it fits budget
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
                if counts[it.item_id] < it.max_weekly_units
                and round(total_cost + it.price_inr, 2) <= cap
                and (not enforce_variety or _passes_variety_cap(it))
            ]
            if not affordable and total_cost < budget_min:
                affordable = [
                    it
                    for it in eligible
                    if counts[it.item_id] < it.max_weekly_units
                    and round(total_cost + it.price_inr, 2) <= budget_max
                    and (not enforce_variety or _passes_variety_cap(it))
                ]
            if not affordable:
                break

            best_item = max(
                affordable,
                key=lambda it: _marginal_score(
                    it,
                    counts[it.item_id],
                    targets,
                    total_protein,
                    total_calories,
                    intake.channel_mode,
                    im_cost,
                    fd_cost,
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

    # Phase 3: Budget floor repair if total_cost < budget_min
    # Try swapping a lower-priced item in cart for a higher-priced eligible item to land in [budget_min, budget_max]
    if total_cost < budget_min:
        for _ in range(25):
            if total_cost >= budget_min:
                break
            in_cart = [by_id[iid] for iid, qty in counts.items() if qty > 0]
            candidates_up = [it for it in eligible if counts[it.item_id] < it.max_weekly_units]
            best_swap: tuple[float, CandidateItem, CandidateItem] | None = None
            for rem in in_cart:
                for add in candidates_up:
                    if rem.item_id == add.item_id:
                        continue
                    new_cost = round(total_cost - rem.price_inr + add.price_inr, 2)
                    if total_cost < new_cost <= budget_max:
                        add_p, _, _, _ = _item_macros(add)
                        rem_p, _, _, _ = _item_macros(rem)
                        gain = (new_cost - total_cost) * 0.15 + (add_p - rem_p) * 0.5
                        if best_swap is None or gain > best_swap[0]:
                            best_swap = (gain, rem, add)
            if best_swap is None:
                break
            _, rem_item, add_item = best_swap
            remove_unit(rem_item)
            add_unit(add_item)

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
    delta_pct = round(
        ((total_cost - targets.weekly_budget_inr) / targets.weekly_budget_inr) * 100.0,
        2,
    )

    if not within_tol:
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

    if planned_items and (protein_pct < 60.0 or cal_pct < 50.0):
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
        budget_delta_pct=delta_pct,
        total_protein_g=total_protein,
        total_calories_kcal=total_calories,
        total_carbs_g=total_carbs,
        total_fat_g=total_fat,
        protein_attainment_pct=protein_pct,
        calorie_attainment_pct=cal_pct,
        warnings=warnings,
        mcp_mode=mcp_mode,  # type: ignore[arg-type]
    )
