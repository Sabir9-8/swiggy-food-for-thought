"""Tests for Gemini AI catalog curator, SQLite cache, and deterministic fallback leak fixes."""

from __future__ import annotations

import json
import httpx

from app.config import Settings
from app.gemini_curator import curate_catalog_with_gemini
from app.models import CatalogItem, StudentIntake
from app.optimizer import _solve_horizon
from app.taxonomy import count_egg_units, has_egg_reference


def test_deterministic_fixes_for_strainer_no_palm_oil_and_ovo_farm() -> None:
    assert has_egg_reference("On-Day By Ovo Farm") is True
    assert count_egg_units("On-Day By Ovo Farm", "30 Pieces") == 30

    dirty_live_items = [
        CatalogItem(
            item_id="strainer",
            name="Clazkit Hung Curd and Greek Yogurt Maker (1.4 ltr, Fine Mesh Strainer)",
            price_inr=329.0,
            storage_kind="perishable",
            protein_bucket="dairy",
            category_group="dairy",
            diet_tags=["veg"],
            protein_g=20.0,
            calories_kcal=300.0,
        ),
        CatalogItem(
            item_id="chips",
            name="Too Yumm Dahi Papdi Chaat Multigrain Chips, No Palm Oil",
            price_inr=32.0,
            storage_kind="bulk_shelf_stable",
            protein_bucket="plant_legume",
            category_group="pantry_seasoning",
            diet_tags=["veg"],
            protein_g=2.0,
            calories_kcal=200.0,
        ),
        CatalogItem(
            item_id="ovo_30",
            name="On-Day By Ovo Farm",
            pack_size_text="30 Pieces",
            price_inr=301.0,
            unit_count=30,
            storage_kind="perishable",
            protein_bucket="eggs",
            category_group="eggs",
            required_appliances=["fridge"],
            diet_tags=["egg", "non_veg"],
            protein_g=180.0,
            calories_kcal=2300.0,
        ),
    ]
    intake = StudentIntake(weekly_budget_inr=2000, diet="non_veg")
    sol = _solve_horizon(
        dirty_live_items,
        intake,
        horizon_days=28,
        budget_inr=8000.0,
        target_protein_g=3000.0,
        target_calories_kcal=60000.0,
    )
    ids = {i.item_id for i in sol.items}
    assert "strainer" not in ids
    assert "chips" not in ids
    # 30-piece Ovo Farm eggs capped at <= 72 eggs/mo (max 2 trays = 60 eggs)
    ovo = next(i for i in sol.items if i.item_id == "ovo_30")
    assert ovo.quantity <= 2


async def test_gemini_curator_filters_junk_fixes_eggs_and_caches(tmp_path) -> None:
    cfg = Settings(
        use_mock_mcp=False,
        nutrition_db_path=tmp_path / "ai_cache.db",
        token_store_path=tmp_path / "tok.json",
        gemini_api_key="fake-test-gemini-key",
        gemini_model="gemini-2.5-flash",
    )
    raw_items = [
        CatalogItem(item_id="strainer", name="Clazkit Hung Curd Maker Strainer", price_inr=329.0),
        CatalogItem(item_id="chips", name="Too Yumm Dahi Chips No Palm Oil", price_inr=32.0),
        CatalogItem(item_id="ovo_30", name="On-Day By Ovo Farm", pack_size_text="30 Pieces", price_inr=301.0),
    ]

    gemini_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal gemini_calls
        gemini_calls += 1
        assert request.headers.get("x-goog-api-key") == "fake-test-gemini-key"
        classified = [
            {
                "item_id": "strainer",
                "is_edible_food": False,
                "is_junk_snack": False,
                "true_category": "non_food",
                "diet_type": "veg",
                "unit_count": 1,
                "storage_kind": "bulk_shelf_stable",
                "active_cook_minutes": 0,
                "protein_g": 0,
                "calories_kcal": 0,
                "carbs_g": 0,
                "fat_g": 0,
            },
            {
                "item_id": "chips",
                "is_edible_food": True,
                "is_junk_snack": True,
                "true_category": "junk_snack",
                "diet_type": "veg",
                "unit_count": 1,
                "storage_kind": "bulk_shelf_stable",
                "active_cook_minutes": 0,
                "protein_g": 4,
                "calories_kcal": 380,
                "carbs_g": 48,
                "fat_g": 18,
            },
            {
                "item_id": "ovo_30",
                "is_edible_food": True,
                "is_junk_snack": False,
                "true_category": "eggs",
                "diet_type": "egg",
                "unit_count": 30,
                "storage_kind": "perishable",
                "active_cook_minutes": 8,
                "protein_g": 180,
                "calories_kcal": 2100,
                "carbs_g": 15,
                "fat_g": 150,
            },
        ]
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": json.dumps(classified)}]}}]},
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        curated1, used1 = await curate_catalog_with_gemini(raw_items, settings=cfg, http_client=client)
        assert used1 is True
        assert gemini_calls == 1
        assert [i.item_id for i in curated1] == ["ovo_30"]
        assert curated1[0].protein_bucket == "eggs"
        assert curated1[0].unit_count == 30
        assert curated1[0].nutrition_source == "gemini_ai"

        # Second call hits SQLite cache (0 extra Gemini API calls!)
        curated2, used2 = await curate_catalog_with_gemini(raw_items, settings=cfg, http_client=client)
        assert used2 is True
        assert gemini_calls == 1
        assert [i.item_id for i in curated2] == ["ovo_30"]


async def test_gemini_curator_graceful_fallback_without_key(tmp_path) -> None:
    cfg = Settings(
        use_mock_mcp=False,
        nutrition_db_path=tmp_path / "no_key.db",
        token_store_path=tmp_path / "tok.json",
        gemini_api_key="",
    )
    items = [CatalogItem(item_id="a", name="Amul Masti Dahi", price_inr=35.0)]
    curated, used = await curate_catalog_with_gemini(items, settings=cfg)
    assert used is False
    assert len(curated) == 1
