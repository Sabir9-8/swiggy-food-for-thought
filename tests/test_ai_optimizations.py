"""Tests for AI recipe generator compression, cohort caching, schema fallback, and curator gating."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import app.ai_recipe_generator as ai_gen
import app.gemini_curator as gem_cur
from app.config import Settings
from app.models import CatalogItem, StudentIntake
from app.pg_offsets import compute_pg_offsets


def _sample_recipes() -> dict[str, Any]:
    return {
        "recipes": [
            {
                "title": "Dal Chawal Bowl",
                "slot": "lunch",
                "calories_kcal": 520,
                "protein_g": 20,
                "est_cost_inr": 25,
                "active_cook_minutes": 15,
                "required_appliances": ["induction", "pot"],
                "allergens": [],
                "ingredients": [{"canonical_name": "Moong Dal", "qty_grams": 80}],
            },
            {
                "title": "Poha Peanuts",
                "slot": "breakfast",
                "calories_kcal": 380,
                "protein_g": 12,
                "est_cost_inr": 18,
                "active_cook_minutes": 10,
                "required_appliances": ["induction", "pan"],
                "allergens": ["peanut"],
                "ingredients": [{"canonical_name": "Poha", "qty_grams": 80}],
            },
            {
                "title": "Oats Curd Bowl",
                "slot": "breakfast",
                "calories_kcal": 360,
                "protein_g": 15,
                "est_cost_inr": 22,
                "active_cook_minutes": 5,
                "required_appliances": ["fridge"],
                "allergens": ["dairy"],
                "ingredients": [{"canonical_name": "Oats", "qty_grams": 60}],
            },
            {
                "title": "Soya Pulao",
                "slot": "dinner",
                "calories_kcal": 480,
                "protein_g": 26,
                "est_cost_inr": 28,
                "active_cook_minutes": 15,
                "required_appliances": ["induction", "pot"],
                "allergens": ["soy"],
                "ingredients": [{"canonical_name": "Soya Chunks", "qty_grams": 50}],
            },
        ]
    }


def _sample_catalog() -> list[CatalogItem]:
    return [
        CatalogItem(item_id="sku_1", name="Tata Moong Dal 500g", price_inr=88.0, pack_size_text="500g", in_stock=True, protein_bucket="plant_legume"),
        CatalogItem(item_id="sku_2", name="Fortune Basmati Rice 1kg", price_inr=110.0, pack_size_text="1kg", in_stock=True, protein_bucket="plant_legume"),
        CatalogItem(item_id="sku_oos", name="Out of Stock Paneer", price_inr=90.0, pack_size_text="200g", in_stock=False, protein_bucket="dairy"),
    ]


def test_compress_skus_to_compact_tuples() -> None:
    catalog = _sample_catalog()
    tuples = ai_gen.compress_skus_for_prompt(catalog, limit=10)
    # Out-of-stock SKU excluded; exact 5-element tuple shape
    assert len(tuples) == 2
    assert tuples[0] == ["sku_1", "Tata Moong Dal 500g", 88, 1, "plant_legume"]
    assert tuples[1] == ["sku_2", "Fortune Basmati Rice 1kg", 110, 1, "plant_legume"]

    compact_len = len(json.dumps(tuples, separators=(",", ":")))
    verbose_len = len(json.dumps([i.model_dump() for i in catalog[:2]]))
    assert compact_len < verbose_len / 5


def test_cohort_cache_keys_and_allergen_safety_gate(tmp_path: Path) -> None:
    k1 = ai_gen.build_cohort_cache_key(
        city_or_zone_bucket="blr_koramangala",
        pg_preset="none",
        diet="veg",
        sku_price_bucket="budget_mid",
    )
    k2 = ai_gen.build_cohort_cache_key(
        city_or_zone_bucket="blr_koramangala",
        pg_preset="none",
        diet="veg",
        sku_price_bucket="budget_mid",
    )
    k_diff_diet = ai_gen.build_cohort_cache_key(
        city_or_zone_bucket="blr_koramangala",
        pg_preset="none",
        diet="non_veg",
        sku_price_bucket="budget_mid",
    )
    assert k1 == k2
    assert k1 != k_diff_diet
    assert ai_gen.sku_price_bucket_for_catalog(_sample_catalog()) == "budget_mid"

    db = tmp_path / "ai_opt.db"
    cfg = Settings(use_mock_mcp=True, nutrition_db_path=db, gemini_api_key="fake-test-key")
    intake_allergic = StudentIntake(
        weekly_budget_inr=700.0,
        diet="veg",
        allergies=["peanut", "dairy"],
        pg_preset="none",
    )
    pg, _ = compute_pg_offsets(intake_allergic)

    # Cold cache -> static skeleton
    skel, src = ai_gen.build_progressive_recipe_skeleton(
        intake_allergic, pg, catalog=_sample_catalog(), settings=cfg, zone_bucket="blr_koramangala"
    )
    assert src == "static_skeleton"
    assert len(skel) > 0

    # Warm cohort cache with recipes containing peanut & dairy
    ai_gen._write_recipe_cache(db, k1, _sample_recipes()["recipes"])

    # Progressive skeleton for allergic user MUST still filter out peanut & dairy recipes!
    intake_no_allergy = StudentIntake(weekly_budget_inr=700.0, diet="veg", pg_preset="none")
    pg_ok, _ = compute_pg_offsets(intake_no_allergy)
    hydrated, src_ok = ai_gen.build_progressive_recipe_skeleton(
        intake_no_allergy, pg_ok, catalog=_sample_catalog(), settings=cfg, zone_bucket="blr_koramangala"
    )
    assert src_ok == "cohort_cache"
    assert len(hydrated) == 4


@pytest.mark.asyncio
async def test_schema_fallback_and_curator_min_uncached_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "fallback.db"
    cfg = Settings(use_mock_mcp=True, nutrition_db_path=db, gemini_api_key="fake-test-key")
    intake = StudentIntake(weekly_budget_inr=700.0, diet="veg", pg_preset="none")
    pg, _ = compute_pg_offsets(intake)

    seen_schemas: list[Any] = []

    async def _bad_gemini(prompt: str, settings: Settings, http_client: Any = None, response_schema: Any = None) -> Any:
        seen_schemas.append(response_schema)
        return {"unexpected": "shape"}

    monkeypatch.setattr(ai_gen, "_call_gemini_json", _bad_gemini)
    recipes, used = await ai_gen.generate_ai_recipes_with_gemini(
        intake, pg, catalog=_sample_catalog(), settings=cfg, zone_bucket="blr_test"
    )
    assert recipes == []
    assert used is False
    assert seen_schemas and seen_schemas[0] is ai_gen.AI_RECIPE_RESPONSE_SCHEMA

    # Curator threshold: skip remote Gemini call when uncached count < min_uncached_skus
    curator_calls = 0

    async def _count_curator_call(*args: Any, **kwargs: Any) -> Any:
        nonlocal curator_calls
        curator_calls += 1
        return []

    monkeypatch.setattr(gem_cur, "_call_gemini_json", _count_curator_call)
    tiny_catalog = _sample_catalog()[:2]
    out, ai_used = await gem_cur.curate_catalog_with_gemini(
        tiny_catalog, settings=cfg, min_uncached_skus=4
    )
    assert curator_calls == 0
    assert ai_used is False
    assert len(out) == 2
