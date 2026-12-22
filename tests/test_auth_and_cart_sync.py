"""Tests for OAuth 2.1 PKCE, secret redaction, live address enforcement, and per-item cart sync."""

from __future__ import annotations

import os
import stat
import sys
from unittest.mock import AsyncMock

import httpx
import pytest

from app.auth import SwiggyOAuthManager, TokenRecord, generate_pkce_pair, redact_secrets
from app.cart_sync import sync_cart_per_item
from app.config import Settings
from app.main import create_app
from app.mcp_client import MCPToolError, SwiggyMCPClient
from app.models import CartSyncRequest, PlanItem


def _sample_item(
    item_id: str,
    *,
    source: str = "instamart",
    qty: int = 1,
    in_stock: bool = True,
    step: int = 1,
) -> PlanItem:
    return PlanItem(
        item_id=item_id,
        name=f"Item {item_id}",
        source=source,  # type: ignore[arg-type]
        quantity=qty,
        unit_price_inr=100.0,
        total_price_inr=100.0 * qty,
        storage_kind="food_topup" if source == "food" else "perishable",
        protein_bucket="food_meal" if source == "food" else "dairy",
        category_group="dairy",
        in_stock=in_stock,
        step_multiple=step,
    )


async def test_pkce_challenge_discovery_callback_and_no_token_leak(temp_settings: Settings) -> None:
    verifier, challenge = generate_pkce_pair()
    assert len(verifier) >= 43
    assert verifier != challenge

    oauth = SwiggyOAuthManager(temp_settings)
    login = oauth.build_authorization_url(state="test_state_123")
    assert "code_challenge_method=S256" in login["authorization_url"]
    assert "scope=mcp%3Atools" in login["authorization_url"]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("oauth-authorization-server"):
            return httpx.Response(200, json={"authorization_endpoint": "https://mcp.swiggy.com/auth/authorize"})
        return httpx.Response(
            200,
            json={
                "access_token": "super_secret_access_token_xyz",
                "refresh_token": "super_secret_refresh_token_abc",
                "expires_in": 3600,
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        meta = await oauth.discover_metadata(client)
        assert "authorization_endpoint" in meta
        token = await oauth.exchange_code("auth_code_1", "test_state_123", client=client)
        assert token.access_token == "super_secret_access_token_xyz"

    # Never leak tokens through redactor
    leaked = redact_secrets("Authorization: Bearer super_secret_access_token_xyz access_token=abc123")
    assert "super_secret_access_token_xyz" not in leaked
    assert "abc123" not in leaked
    assert "[REDACTED]" in leaked


@pytest.mark.skipif(sys.platform == "win32", reason="NTFS does not enforce POSIX 0o600 mode bits")
def test_token_store_posix_permissions(temp_settings: Settings) -> None:
    oauth = SwiggyOAuthManager(temp_settings)
    oauth.save_token(TokenRecord(access_token="tok"))
    mode = stat.S_IMODE(os.stat(oauth.token_path).st_mode)
    assert mode == 0o600


async def test_live_mode_addresses_returns_401_and_no_mock_fallback(tmp_path) -> None:
    live_settings = Settings(
        use_mock_mcp=False,
        nutrition_db_path=tmp_path / "live.db",
        token_store_path=tmp_path / "missing_token.json",
    )
    app = create_app(live_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/addresses")
        assert resp.status_code == 401
        body = resp.json()
        assert "login_url" in body
        assert "mock" not in str(body).lower()

        # /plan requires real addressId in live mode
        plan_resp = await client.post("/plan", json={"weekly_budget_inr": 1500, "diet": "veg"})
        assert plan_resp.status_code == 400


async def test_per_item_cart_sync_isolates_failures_and_never_orders(tmp_path) -> None:
    live_settings = Settings(
        use_mock_mcp=False,
        nutrition_db_path=tmp_path / "live.db",
        token_store_path=tmp_path / "tok.json",
    )
    client = SwiggyMCPClient(live_settings)
    client.oauth.save_token(TokenRecord(access_token="live_tok_secret"))

    calls: list[tuple[str, dict]] = []

    async def fake_call_tool(endpoint, tool, args, http_client=None):
        calls.append((tool, args))
        if tool == "get_cart":
            return {"items": [{"spinId": "existing_item", "quantity": 1}]}
        return {"ok": True}

    client.call_tool = AsyncMock(side_effect=fake_call_tool)  # type: ignore[method-assign]

    req = CartSyncRequest(
        addressId="real_addr_42",
        items=[
            _sample_item("sku_ok", qty=2),
            _sample_item("sku_oos_local", qty=1, in_stock=False),
            _sample_item("sku_bad_step", qty=3, step=2),
        ],
    )
    res = await sync_cart_per_item(req, client)
    assert res.order_placed is False
    # Exact call sequence: get_cart (read) -> ONE update_cart (merged) -> get_cart (verify)
    assert [t for t, _ in calls] == ["get_cart", "update_cart", "get_cart"]
    merged_ids = {i["spinId"]: i["quantity"] for i in calls[1][1]["items"]}
    assert merged_ids == {"existing_item": 1, "sku_ok": 2}
    by_id = {r.item_id: r for r in res.results}
    assert by_id["sku_ok"].status == "added"
    assert by_id["sku_oos_local"].status == "skipped_stock"
    assert by_id["sku_bad_step"].status == "failed_schema"
    assert res.added_count == 1
    assert res.skipped_stock_count == 1
    assert res.failed_schema_count == 1


async def test_merged_update_cart_rejection_aborts_safely_and_never_orders(tmp_path) -> None:
    """When Swiggy rejects one item in the single merged update_cart call, the whole batch fails
    cleanly (no partial write) while tokens stay redacted and pre-write read failure blocks writes."""
    live_settings = Settings(
        use_mock_mcp=False,
        nutrition_db_path=tmp_path / "live2.db",
        token_store_path=tmp_path / "tok2.json",
    )
    client = SwiggyMCPClient(live_settings)
    client.oauth.save_token(TokenRecord(access_token="live_tok_secret"))

    # Case A: update_cart rejects one item inside the single merged batch
    calls_a: list[str] = []

    async def fake_reject(endpoint, tool, args, http_client=None):
        calls_a.append(tool)
        if tool == "get_cart":
            return {"items": [{"spinId": "existing_keep", "quantity": 1}]}
        if tool == "update_cart":
            raise MCPToolError(tool, "Item sku_bad out of stock (Bearer live_tok_secret)")
        return {"ok": True}

    client.call_tool = AsyncMock(side_effect=fake_reject)  # type: ignore[method-assign]
    req = CartSyncRequest(
        addressId="real_addr_42",
        items=[_sample_item("sku_good", qty=1), _sample_item("sku_bad", qty=1)],
    )
    res_a = await sync_cart_per_item(req, client)
    assert calls_a == ["get_cart", "update_cart"]  # no verify read after failed write
    assert res_a.order_placed is False
    assert res_a.added_count == 0
    assert res_a.skipped_stock_count == 2  # both items in the rejected batch fail together
    assert all("live_tok_secret" not in r.reason for r in res_a.results)

    # Case B: initial get_cart fails -> update_cart MUST NOT be called at all
    calls_b: list[str] = []

    async def fake_read_fail(endpoint, tool, args, http_client=None):
        calls_b.append(tool)
        raise MCPToolError(tool, "Temporary read error")

    client.call_tool = AsyncMock(side_effect=fake_read_fail)  # type: ignore[method-assign]
    res_b = await sync_cart_per_item(req, client)
    assert calls_b == ["get_cart"]
    assert res_b.order_placed is False
    assert res_b.failed_schema_count == 2
    assert all("initial get_cart read failed" in r.reason for r in res_b.results)
