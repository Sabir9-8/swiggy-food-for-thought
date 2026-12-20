"""End-to-end FastAPI integration tests in mock MCP mode."""

from __future__ import annotations

import httpx

from app.config import Settings
from app.main import create_app


async def test_full_api_flow_mock_mode(temp_settings: Settings) -> None:
    app = create_app(temp_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        h = await client.get("/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        presets = await client.get("/pg-presets")
        assert presets.status_code == 200
        ids = [p["id"] for p in presets.json()["presets"]]
        assert {"none", "breakfast_only", "dinner_only", "breakfast_and_dinner", "custom"} <= set(ids)

        addrs = await client.get("/addresses")
        assert addrs.status_code == 200
        assert len(addrs.json()["addresses"]) >= 1

        plan_resp = await client.post(
            "/plan",
            json={
                "weekly_budget_inr": 1500,
                "diet": "non_veg",
                "pg_preset": "breakfast_only",
            },
        )
        assert plan_resp.status_code == 200
        plan = plan_resp.json()
        assert len(plan["weekly_splits"]) == 4
        assert len(plan["monthly_items"]) > 0
        assert len(plan["items"]) > 0

        exclude_id = plan["monthly_items"][0]["item_id"]
        reroll_resp = await client.post(
            "/plan/reroll",
            json={"plan": plan, "exclude_item_id": exclude_id, "horizon": "both"},
        )
        assert reroll_resp.status_code == 200
        updated = reroll_resp.json()
        assert exclude_id in updated["excluded_item_ids"]
        assert all(i["item_id"] != exclude_id for i in updated["monthly_items"])
        assert all(i["item_id"] != exclude_id for i in updated["items"])

        sync_resp = await client.post(
            "/cart/sync",
            json={"items": updated["items"], "addressId": "mock_addr_pg_koramangala"},
        )
        assert sync_resp.status_code == 200
        sync_body = sync_resp.json()
        assert sync_body["order_placed"] is False
        assert sync_body["added_count"] == len(updated["items"])
