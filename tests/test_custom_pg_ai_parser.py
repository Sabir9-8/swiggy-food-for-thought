"""Tests for hybrid AI + deterministic custom PG menu parser and staple deduplication."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import app.gemini_curator as gem_cur
from app.config import Settings
from app.models import BOMItem, PlanItem, StudentIntake
from app.pg_offsets import (
    compute_pg_offsets,
    extract_pg_staples,
    parse_custom_pg_menu_with_gemini,
)
from app.recipe_planner import _rebuild_carts_from_boms


def test_deterministic_pg_staple_extraction_and_offsets() -> None:
    desc = "PG gives rice in both lunch and dinner, plus dal and morning poha"
    staples = extract_pg_staples(desc)
    assert "rice" in staples
    assert "moong_dal" in staples
    assert "poha" in staples

    intake = StudentIntake(
        weekly_budget_inr=1200.0,
        diet="non_veg",
        pg_preset="custom",
        pg_custom_description=desc,
    )
    pg, _ = compute_pg_offsets(intake)
    assert "rice" in pg.provided_staples
    assert "lunch" in pg.covered_slots
    assert "dinner" in pg.covered_slots
    assert pg.ai_parsed is False


@pytest.mark.asyncio
async def test_ai_pg_parser_caches_and_clamps_hallucinations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "pg_ai.db"
    cfg = Settings(use_mock_mcp=True, nutrition_db_path=db, gemini_api_key="fake-test-key")
    intake = StudentIntake(
        weekly_budget_inr=1200.0,
        diet="non_veg",
        pg_preset="custom",
        pg_custom_description="PG gives unlimited steamed rice and watery dal for lunch and dinner",
    )

    calls = 0

    async def _mock_gemini(prompt: str, settings: Settings, http_client: Any = None, response_schema: Any = None) -> Any:
        nonlocal calls
        calls += 1
        return {
            "covered_slots": ["lunch", "dinner"],
            "daily_protein_g": 999.0,  # hallucinated -> must clamp to 120.0
            "daily_calories_kcal": 1100.0,
            "daily_fiber_g": 12.0,
            "provided_staples": ["rice", "moong_dal"],
            "notes": "Lunch & dinner rice + dal covered by PG.",
        }

    monkeypatch.setattr(gem_cur, "_call_gemini_json", _mock_gemini)

    pg1, _ = await parse_custom_pg_menu_with_gemini(intake, settings=cfg)
    assert calls == 1
    assert pg1.ai_parsed is True
    assert pg1.daily_protein_g == 120.0  # safely clamped!
    assert "rice" in pg1.provided_staples
    assert "lunch" in pg1.covered_slots and "dinner" in pg1.covered_slots

    # Second call MUST hit SQLite pg_menu_cache (0 extra Gemini calls!)
    pg2, _ = await parse_custom_pg_menu_with_gemini(intake, settings=cfg)
    assert calls == 1
    assert pg2.ai_parsed is True
    assert pg2.provided_staples == pg1.provided_staples


@pytest.mark.asyncio
async def test_ai_pg_parser_graceful_fallback_on_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "pg_503.db"
    cfg = Settings(use_mock_mcp=True, nutrition_db_path=db, gemini_api_key="fake-test-key")
    intake = StudentIntake(
        weekly_budget_inr=1200.0,
        diet="veg",
        pg_preset="custom",
        pg_custom_description="PG gives rice and dal in lunch and dinner",
    )

    async def _fail_503(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Gemini HTTP 503 UNAVAILABLE")

    monkeypatch.setattr(gem_cur, "_call_gemini_json", _fail_503)
    pg, _ = await parse_custom_pg_menu_with_gemini(intake, settings=cfg)
    assert pg.ai_parsed is False
    assert "rice" in pg.provided_staples
    assert "lunch" in pg.covered_slots and "dinner" in pg.covered_slots


def test_rebuild_carts_skips_pg_provided_staples() -> None:
    rice_bom = BOMItem(
        bom_id="bom_rice",
        canonical_name="Basmati Rice",
        storage_kind="bulk_shelf_stable",
        category_group="grains",
        protein_bucket="plant_legume",
        required_grams=500.0,
        pack_grams=1000.0,
        matched_sku=PlanItem(
            item_id="sku_rice",
            name="India Gate Basmati Rice 1kg",
            source="instamart",
            quantity=1,
            unit_price_inr=120.0,
            total_price_inr=120.0,
            pack_grams=1000.0,
            storage_kind="bulk_shelf_stable",
            protein_bucket="plant_legume",
            category_group="grains",
        ),
    )
    eggs_bom = BOMItem(
        bom_id="bom_eggs",
        canonical_name="Eggs",
        storage_kind="perishable",
        category_group="eggs",
        protein_bucket="eggs",
        required_grams=300.0,
        required_units=12.0,
        pack_grams=300.0,
        matched_sku=PlanItem(
            item_id="sku_eggs",
            name="White Eggs Pack of 6",
            source="instamart",
            quantity=2,
            unit_price_inr=48.0,
            total_price_inr=96.0,
            pack_grams=300.0,
            storage_kind="perishable",
            protein_bucket="eggs",
            category_group="eggs",
        ),
    )

    wk_cart, mo_cart = _rebuild_carts_from_boms(
        [rice_bom, eggs_bom],
        pg_provided_staples=["rice"],
    )
    assert rice_bom.weekly_packs == 0
    assert rice_bom.cash_outflow_inr == 0.0
    assert "Provided by PG menu" in (rice_bom.recovery_note or "")
    assert all(i.item_id != "sku_rice" for i in wk_cart)
    assert all(i.item_id != "sku_rice" for i in mo_cart)
    # Protein item remains untouched!
    assert eggs_bom.weekly_packs == 2
    assert any(i.item_id == "sku_eggs" for i in wk_cart)


@pytest.mark.asyncio
async def test_partial_staple_only_pg_keeps_slots_open_and_skips_duplicate_buy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.models import CatalogItem
    from app.recipe_planner import build_recipe_plan, resolve_recipe_plan_skus
    from data.seed_nutrition import MOCK_CATALOG

    db = tmp_path / "pg_partial.db"
    cfg = Settings(use_mock_mcp=True, nutrition_db_path=db, gemini_api_key="fake-test-key")
    intake = StudentIntake(
        weekly_budget_inr=1200.0,
        diet="non_veg",
        pg_preset="custom",
        pg_custom_description="I am only getting rice all 7 days at lunch and dinner",
    )

    async def _mock_partial_gemini(*args: Any, **kwargs: Any) -> Any:
        return {
            "covered_slots": [],
            "daily_protein_g": 7.0,
            "daily_calories_kcal": 400.0,
            "daily_fiber_g": 1.0,
            "provided_staples": ["rice"],
            "notes": "Plain rice provided at lunch and dinner; complementary meals still needed.",
        }

    monkeypatch.setattr(gem_cur, "_call_gemini_json", _mock_partial_gemini)
    pg, _ = await parse_custom_pg_menu_with_gemini(intake, settings=cfg)
    assert pg.ai_parsed is True
    assert pg.covered_slots == []  # MUST NOT be overwritten to ['lunch', 'dinner']!
    assert "rice" in pg.provided_staples
    assert pg.daily_protein_g == 7.0

    catalog = [CatalogItem(**e) for e in MOCK_CATALOG]
    draft = build_recipe_plan(catalog=[], intake=intake, settings=cfg, pg_override=pg)
    plan = resolve_recipe_plan_skus(draft, catalog=catalog, settings=cfg)

    # All 21 slots must have real complementary meals (0 PG-blocked slots!)
    assert all(not e.is_pg_covered for e in plan.meal_matrix)
    # Rice skipped in cart even though all 21 slots stay open
    rice_in_cart = [it for it in plan.cart_items if "rice" in it.name.lower()]
    assert rice_in_cart == []


def test_deterministic_fallback_handles_partial_staple_only_note() -> None:
    intake = StudentIntake(
        weekly_budget_inr=1200.0,
        diet="non_veg",
        pg_preset="custom",
        pg_custom_description="I only get rice all 7 days at lunch and dinner, need complimentary meal",
    )
    pg, _ = compute_pg_offsets(intake)
    assert pg.covered_slots == []
    assert "rice" in pg.provided_staples
    assert pg.daily_protein_g == 8.0  # 4g + 4g realistic plain staple, NOT 47g!
    assert pg.daily_calories_kcal == 400.0


def test_partial_pg_reroll_slot_preserves_skipped_staples_and_refreshes_warnings(tmp_path: Path) -> None:
    from app.models import CatalogItem
    from app.recipe_planner import build_recipe_plan, reroll_recipe_slot, resolve_recipe_plan_skus
    from data.seed_nutrition import MOCK_CATALOG

    cfg = Settings(use_mock_mcp=True, nutrition_db_path=tmp_path / "pg_reroll.db")
    intake = StudentIntake(
        weekly_budget_inr=1200.0,
        diet="non_veg",
        pg_preset="custom",
        pg_custom_description="I only get rice at lunch and dinner",
    )
    pg, _ = compute_pg_offsets(intake)
    catalog = [CatalogItem(**e) for e in MOCK_CATALOG]
    draft = build_recipe_plan(catalog=[], intake=intake, settings=cfg, pg_override=pg)
    plan = resolve_recipe_plan_skus(draft, catalog=catalog, settings=cfg)

    target = next(e for e in plan.meal_matrix if not e.is_pg_covered)
    swapped = reroll_recipe_slot(
        plan,
        day=target.day,
        slot=target.slot,
        catalog=[],
        exclude_recipe_id=target.recipe_id,
        settings=cfg,
    )
    re_resolved = resolve_recipe_plan_skus(swapped, catalog=catalog, settings=cfg)

    assert all("rice" not in it.name.lower() for it in re_resolved.cart_items)
    pg_warnings = [w for w in re_resolved.warnings if w.startswith("Already provided by PG ")]
    assert len(pg_warnings) <= 1
