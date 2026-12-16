from __future__ import annotations

import json
from pathlib import Path

from app.models import (
    RecipeAllocationRequest,
    RecipeAllocationResponse,
    ScoredRecipe,
)
from app.optimizer import (
    is_allergy_safe,
    is_appliance_compatible,
    is_diet_compatible,
)
from data.seed_nutrition import DEFAULT_DB_PATH, get_connection, seed_database


def allocate_recipes(
    request: RecipeAllocationRequest,
    db_path: Path | str | None = None,
) -> RecipeAllocationResponse:
    """Future-scope scorer ranking recipes from current cart items for weekly burn-down."""
    target = Path(db_path) if db_path else DEFAULT_DB_PATH
    if not target.exists():
        seed_database(target)

    with get_connection(target) as conn:
        rows = conn.execute("SELECT * FROM starter_recipes").fetchall()
        if not rows:
            seed_database(target)
            rows = conn.execute("SELECT * FROM starter_recipes").fetchall()

    # Build searchable cart corpus (preferring Instamart grocery items)
    cart_corpus = " ".join(
        f"{ci.item.name} {ci.item.category} {ci.item.description}".lower()
        for ci in request.cart_items
    )
    instamart_servings = sum(
        ci.item.servings_per_unit * ci.quantity
        for ci in request.cart_items
        if ci.item.channel == "instamart"
    )

    scored: list[ScoredRecipe] = []
    for row in rows:
        diet_cls = row["diet_classification"]
        allergens = json.loads(row["allergens"])
        prep_time = int(row["prep_time_min"])
        appliance_options = json.loads(row["appliance_options"])

        if not is_diet_compatible(diet_cls, request.dietary_preference):
            continue
        if not is_allergy_safe(allergens, request.allergies):
            continue
        if prep_time > request.max_cook_time_min:
            continue
        if not is_appliance_compatible(appliance_options, False, request.appliances):
            continue

        ingredients: list[str] = json.loads(row["ingredients"])
        matched = [ing for ing in ingredients if ing.lower() in cart_corpus]
        missing = [ing for ing in ingredients if ing.lower() not in cart_corpus]
        overlap_pct = round((len(matched) / max(1, len(ingredients))) * 100.0, 1)

        protein_g = float(row["estimated_protein_g"])
        cost_inr = float(row["estimated_cost_inr"])
        p_per_inr = round(protein_g / max(1.0, cost_inr), 3)

        # Normalize protein-per-rupee around ~1.0 g/INR upper bound for student recipes
        p_score = min(1.0, p_per_inr / 0.90)
        time_fit = 1.0 - (prep_time / max(1.0, float(request.max_cook_time_min or 1))) * 0.4
        composite = round(
            (0.50 * (overlap_pct / 100.0) + 0.35 * p_score + 0.15 * time_fit) * 100.0,
            1,
        )

        scored.append(
            ScoredRecipe(
                recipe_id=row["recipe_id"],
                name=row["name"],
                diet_classification=diet_cls,
                prep_time_min=prep_time,
                appliance_options=appliance_options,
                ingredients_used=ingredients,
                matched_cart_ingredients=matched,
                missing_ingredients=missing,
                cart_overlap_pct=overlap_pct,
                estimated_protein_g=protein_g,
                estimated_calories_kcal=float(row["estimated_calories_kcal"]),
                estimated_cost_inr=cost_inr,
                protein_per_rupee=p_per_inr,
                resource_allocation_score=composite,
                burn_down_servings=int(row["burn_down_servings"]),
                instructions_summary=row["instructions_summary"],
            )
        )

    scored.sort(
        key=lambda r: (r.resource_allocation_score, r.cart_overlap_pct, r.protein_per_rupee),
        reverse=True,
    )
    top_recipes = scored[: request.top_k]

    total_recipe_servings = sum(r.burn_down_servings for r in top_recipes)
    denominator = max(1, instamart_servings or 14)
    coverage_pct = round(min(100.0, (total_recipe_servings / denominator) * 100.0), 1)

    notes: list[str] = []
    if not top_recipes:
        notes.append(
            "No starter recipes matched your current appliances, cooking time, diet, or allergy constraints."
        )
    elif instamart_servings == 0:
        notes.append(
            "Cart has no Instamart grocery items; recipe scores reflect theoretical fit rather than cart burn-down."
        )

    return RecipeAllocationResponse(
        recipes=top_recipes,
        weekly_burn_down_coverage_pct=coverage_pct,
        notes=notes,
    )
