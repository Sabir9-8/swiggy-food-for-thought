"""Regression tests for latency & zero-risk transport optimizations."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

import app.gemini_curator as gem_cur
from app.auth import TokenRecord
from app.config import Settings
from app.main import create_app
from app.mcp_client import MCPToolError, SwiggyMCPClient
from app.models import CatalogItem, StudentIntake
from app.sqlite_utils import connect_sqlite


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(
        use_mock_mcp=False,
        nutrition_db_path=tmp_path / "nutrition.db",
        token_store_path=tmp_path / "oauth.json",
        telemetry_jsonl_path=tmp_path / "telemetry.jsonl",
        **overrides,
    )


def _im_payload(item_id: str, name: str, price: float = 120.0) -> dict[str, Any]:
    return {
        "products": [
            {
                "id": item_id,
                "name": name,
                "brand": "TestBrand",
                "weight": "500 g",
                "price": price,
                "inStock": True,
            }
        ]
    }


def _food_payload(item_id: str, name: str, price: float = 180.0) -> dict[str, Any]:
    return {
        "items": [
            {
                "id": item_id,
                "name": name,
                "restaurantName": "Protein Bowl Co",
                "price": price,
                "inStock": True,
                "isVeg": 1,
            }
        ]
    }


def test_sqlite_connect_uses_wal_and_busy_timeout(tmp_path: Path) -> None:
    db_path = tmp_path / "wal_check.db"
    with connect_sqlite(db_path) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        timeout_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    assert str(mode).lower() == "wal"
    assert int(timeout_ms) == 5000


async def test_single_flight_coalesces_concurrent_uncached_queries(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    client = SwiggyMCPClient(settings)
    client.oauth.save_token(TokenRecord(access_token="tok_sf", expires_at=time.time() + 3600))

    upstream_calls = 0

    async def fake_call_tool(endpoint_url: str, tool_name: str, arguments: dict[str, Any], http_client=None):
        nonlocal upstream_calls
        upstream_calls += 1
        await asyncio.sleep(0.05)
        return _im_payload("im_oats_1", "Rolled Oats 500g", 110.0)

    client.call_tool = fake_call_tool  # type: ignore[method-assign]

    res1, res2 = await asyncio.gather(
        client.fetch_catalog_for_queries("addr_1", ["oats"], diet="veg"),
        client.fetch_catalog_for_queries("addr_1", ["rolled oats"], diet="veg"),
    )

    assert upstream_calls == 1
    assert [i.item_id for i in res1[0]] == ["im_oats_1"]
    assert [i.item_id for i in res2[0]] == ["im_oats_1"]
    assert client._in_flight == {}
    await client.aclose()


async def test_parallel_lanes_and_per_endpoint_429_isolation(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    client = SwiggyMCPClient(settings)
    client.oauth.save_token(TokenRecord(access_token="tok_par", expires_at=time.time() + 3600))

    async def slow_call_tool(endpoint_url: str, tool_name: str, arguments: dict[str, Any], http_client=None):
        await asyncio.sleep(0.12)
        if endpoint_url == settings.swiggy_food_mcp_url:
            return _food_payload(f"fd_{arguments['query']}", f"Food {arguments['query']}")
        return _im_payload(f"im_{arguments['query']}", f"IM {arguments['query']}")

    client.call_tool = slow_call_tool  # type: ignore[method-assign]

    t0 = time.perf_counter()
    items, _ = await client.fetch_catalog_for_queries(
        "addr_par",
        ["oats", "paneer"],
        food_queries=["paneer bowl", "tofu bowl"],
        diet="veg",
        allow_food_topup=True,
    )
    elapsed = time.perf_counter() - t0
    assert len(items) == 4
    # 2 IM + 2 Food calls at 0.12s each serially would be >= 0.48s (+ pacing); parallel lanes finish faster
    assert elapsed < 0.45

    # Now verify 429 on /im isolates cooldown to /im and does NOT block /food
    async def im_429_food_ok(endpoint_url: str, tool_name: str, arguments: dict[str, Any], http_client=None):
        if endpoint_url == settings.swiggy_im_mcp_url:
            raise MCPToolError(tool_name, "HTTP 429 rate limited")
        return _food_payload("fd_ok", "Healthy Bowl")

    client.call_tool = im_429_food_ok  # type: ignore[method-assign]
    items_after, _ = await client.fetch_catalog_for_queries(
        "addr_par2",
        ["quinoa"],
        food_queries=["salad bowl"],
        diet="veg",
        allow_food_topup=True,
    )
    assert client._in_rate_limit_cooldown(settings.swiggy_im_mcp_url) is True
    assert client._in_rate_limit_cooldown(settings.swiggy_food_mcp_url) is False
    assert [i.item_id for i in items_after] == ["fd_ok"]
    await client.aclose()


async def test_concurrent_gemini_curator_micro_batches_and_shared_pool(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _make_settings(tmp_path, gemini_api_key="AIzaFakeKey1234567890")
    catalog = [
        CatalogItem(
            item_id=f"sku_{idx}",
            name=f"Protein Oats Pack {idx}",
            price_inr=100.0 + idx,
            pack_size_text="500g",
            in_stock=True,
        )
        for idx in range(55)
    ]

    seen_client_ids: set[int] = set()
    batch_sizes: list[int] = []
    seen_schemas: list[dict[str, Any] | None] = []

    async def fake_call(
        prompt: str,
        cfg: Settings,
        http_client: httpx.AsyncClient | None = None,
        response_schema: dict[str, Any] | None = None,
    ):
        assert http_client is not None
        seen_client_ids.add(id(http_client))
        seen_schemas.append(response_schema)
        raw_items = json.loads(prompt.split("Items JSON:\n", 1)[1])
        batch_sizes.append(len(raw_items))
        await asyncio.sleep(0.03)
        return [
            {
                "item_id": entry["item_id"],
                "is_edible_food": True,
                "is_junk_snack": False,
                "true_category": "grain_staple",
                "diet_type": "veg",
                "unit_count": 1,
                "storage_kind": "bulk_shelf_stable",
                "active_cook_minutes": 5,
                "protein_g": 65.0,
                "calories_kcal": 1850.0,
                "carbs_g": 320.0,
                "fat_g": 35.0,
            }
            for entry in raw_items
        ]

    monkeypatch.setattr(gem_cur, "_call_gemini_json", fake_call)

    shared_pool = httpx.AsyncClient(timeout=10.0)
    try:
        curated, ai_used = await gem_cur.curate_catalog_with_gemini(
            catalog,
            settings=settings,
            http_client=shared_pool,
        )
    finally:
        await shared_pool.aclose()

    assert ai_used is True
    assert len(curated) == 55
    assert sorted(batch_sizes) == [5, 25, 25]
    assert seen_client_ids == {id(shared_pool)}
    assert all(s == gem_cur._CURATOR_RESPONSE_SCHEMA for s in seen_schemas)


async def test_lifespan_pools_and_lazy_plan_schedule_endpoints(
    tmp_path: Path, monkeypatch
) -> None:
    settings = Settings(
        use_mock_mcp=True,
        nutrition_db_path=tmp_path / "nutrition.db",
        token_store_path=tmp_path / "oauth.json",
        telemetry_jsonl_path=tmp_path / "telemetry.jsonl",
        gemini_api_key="AIzaFakeKey1234567890",
    )
    app = create_app(settings)

    async def fake_schedule(plan, intake, settings=None, http_client=None):
        assert http_client is app.state.gemini_http_client
        return [{"day": "Mon", "breakfast": "Oats", "lunch": "Dal", "snack": "Curd", "dinner": "Paneer", "tip": "Hydrate"}]

    monkeypatch.setattr("app.main.generate_meal_schedule_with_gemini", fake_schedule)

    intake = StudentIntake(weekly_budget_inr=1500, diet="veg", planner_mode="monthly_first_4week_split")
    async with app.router.lifespan_context(app):
        assert app.state.mcp_client._shared_http_client is app.state.mcp_http_client
        assert app.state.mcp_http_client.is_closed is False
        assert app.state.gemini_http_client.is_closed is False

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
            # 1) Critical /plan path skips schedule generation by default
            plan_resp = await client.post("/plan", json=intake.model_dump())
            assert plan_resp.status_code == 200
            plan_data = plan_resp.json()
            assert plan_data["meal_schedule"] == []

            # 2) Explicit /plan/schedule returns schedule lazily and uses shared gemini_http_client
            sched_resp = await client.post("/plan/schedule", json=plan_data)
            assert sched_resp.status_code == 200
            sched_data = sched_resp.json()
            assert sched_data["plan_id"] == plan_data["plan_id"]
            assert len(sched_data["meal_schedule"]) == 1
            assert sched_data["meal_schedule"][0]["day"] == "Mon"

    # Lifespan exit closes shared pools cleanly
    assert app.state.mcp_http_client.is_closed is True
    assert app.state.gemini_http_client.is_closed is True
