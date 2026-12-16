from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app.mcp_client import (
    SwiggyFoodClient,
    SwiggyInstamartClient,
    SwiggyMCPGateway,
    unwrap_mcp_result,
)
from app.models import CartSyncItem, StudentIntake
from app.nutrition import compute_macro_targets
from app.oauth import OAuth2PKCEClient, OAuthError
from app.optimizer import optimize_cart
from data.seed_nutrition import seed_database


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "live_mcp_test.db"
    seed_database(db_file, force=True)
    return db_file


def _build_mock_oauth_transport() -> tuple[httpx.MockTransport, dict[str, int]]:
    counters = {"register": 0, "token": 0, "refresh": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/.well-known/oauth-protected-resource/im") or url.endswith(
            "/.well-known/oauth-protected-resource"
        ):
            return httpx.Response(
                200,
                json={"authorization_servers": ["https://auth.swiggy.example"]},
            )
        if url == "https://auth.swiggy.example/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "authorization_endpoint": "https://auth.swiggy.example/authorize",
                    "token_endpoint": "https://auth.swiggy.example/token",
                    "registration_endpoint": "https://auth.swiggy.example/register",
                },
            )
        if url == "https://auth.swiggy.example/register":
            counters["register"] += 1
            body = json.loads(request.content.decode("utf-8"))
            assert body["token_endpoint_auth_method"] == "none"
            assert "http://localhost:8000/oauth/callback" in body["redirect_uris"]
            return httpx.Response(201, json={"client_id": "dcr_swiggy_client_001"})
        if url == "https://auth.swiggy.example/token":
            form = parse_qs(request.content.decode("utf-8"))
            grant = form.get("grant_type", [""])[0]
            if grant == "authorization_code":
                counters["token"] += 1
                assert form.get("code", [""])[0] == "auth_code_xyz"
                assert form.get("code_verifier", [""])[0]
                return httpx.Response(
                    200,
                    json={
                        "access_token": "secret_access_tok_v1",
                        "refresh_token": "secret_refresh_tok_v1",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                        "scope": "mcp:tools",
                    },
                )
            if grant == "refresh_token":
                counters["refresh"] += 1
                assert form.get("refresh_token", [""])[0] == "secret_refresh_tok_v1"
                return httpx.Response(
                    200,
                    json={
                        "access_token": "secret_access_tok_v2",
                        "refresh_token": "secret_refresh_tok_v2",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                        "scope": "mcp:tools",
                    },
                )
        return httpx.Response(404, json={"error": "not_found"})

    return httpx.MockTransport(handler), counters


def test_pkce_challenge_discovery_callback_and_no_token_leak(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    transport, counters = _build_mock_oauth_transport()
    token_file = tmp_path / ".tokens" / "swiggy_tokens.json"

    def make_oauth() -> OAuth2PKCEClient:
        return OAuth2PKCEClient(
            token_path=token_file,
            http_transport=transport,
        )

    # Verify S256 PKCE math directly
    verifier, challenge = OAuth2PKCEClient.generate_pkce_pair()
    expected_challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    assert challenge == expected_challenge

    monkeypatch.setenv("DATABASE_PATH", str(seeded_db))
    monkeypatch.setenv("USE_MOCK_MCP", "false")
    monkeypatch.delenv("SWIGGY_MCP_BEARER_TOKEN", raising=False)

    import app.main as main_mod

    monkeypatch.setattr(main_mod, "_get_oauth_client", make_oauth)
    client = TestClient(main_mod.app)

    # 1. Start login -> discovers endpoints, performs DCR, returns auth URL without verifier/tokens
    login_resp = client.get("/oauth/login?channel=instamart")
    assert login_resp.status_code == 200
    login_data = login_resp.json()
    assert counters["register"] == 1
    assert "code_verifier" not in login_data
    parsed_url = urlparse(login_data["authorization_url"])
    qs = parse_qs(parsed_url.query)
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["client_id"] == ["dcr_swiggy_client_001"]
    assert qs["scope"] == ["mcp:tools"]
    state = login_data["state"]

    # 2. Invalid CSRF state must be rejected cleanly
    bad_cb = client.get(f"/oauth/callback?code=auth_code_xyz&state=wrong_state")
    assert bad_cb.status_code == 400
    assert bad_cb.json()["authenticated"] is False

    # 3. OAuth error callback must be rejected cleanly
    err_cb = client.get("/oauth/callback?error=access_denied&error_description=User+cancelled")
    assert err_cb.status_code == 400
    assert "User cancelled" in err_cb.json()["error"]

    # 4. Valid code + state completes PKCE exchange without leaking raw tokens
    cb_resp = client.get(f"/oauth/callback?code=auth_code_xyz&state={state}")
    assert cb_resp.status_code == 200
    cb_data = cb_resp.json()
    assert cb_data["authenticated"] is True
    assert cb_data["has_refresh_token"] is True
    raw_body = cb_resp.text
    assert "secret_access_tok_v1" not in raw_body
    assert "secret_refresh_tok_v1" not in raw_body

    # 5. Token file permissions should be private (0o600)
    mode = stat.S_IMODE(os.stat(token_file).st_mode)
    assert mode == 0o600

    # 6. Replay of consumed state/code must fail
    replay_resp = client.get(f"/oauth/callback?code=auth_code_xyz&state={state}")
    assert replay_resp.status_code == 400

    # 7. Safe status endpoint reports authenticated without secrets
    status_resp = client.get("/oauth/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["authenticated"] is True
    assert "secret_access_tok" not in status_resp.text


def test_oauth_proactive_and_401_refresh_rotation(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    transport, counters = _build_mock_oauth_transport()
    token_file = tmp_path / "tokens.json"
    oauth = OAuth2PKCEClient(
        client_id="dcr_swiggy_client_001",
        token_path=token_file,
        http_transport=transport,
    )
    # Save an already-expired access token with valid refresh_token
    oauth.save_tokens(
        "instamart",
        {
            "access_token": "secret_access_tok_v1",
            "refresh_token": "secret_refresh_tok_v1",
            "expires_at": time.time() - 30.0,
            "token_endpoint": "https://auth.swiggy.example/token",
            "client_id": "dcr_swiggy_client_001",
        },
    )
    refreshed = asyncio.run(oauth.get_valid_access_token("instamart"))
    assert refreshed == "secret_access_tok_v2"
    assert counters["refresh"] == 1

    # Now test reactive 401 retry inside _call_live_mcp
    oauth2 = OAuth2PKCEClient(
        client_id="dcr_swiggy_client_001",
        token_path=tmp_path / "tokens2.json",
        http_transport=transport,
    )
    oauth2.save_tokens(
        "instamart",
        {
            "access_token": "stale_token",
            "refresh_token": "secret_refresh_tok_v1",
            "expires_at": time.time() + 3600,
            "token_endpoint": "https://auth.swiggy.example/token",
            "client_id": "dcr_swiggy_client_001",
        },
    )

    seen_tokens: list[str] = []
    im_client = SwiggyInstamartClient(db_path=seeded_db, use_mock=False, oauth_manager=oauth2)

    async def fake_once(token: str, tool_name: str, arguments: dict):
        seen_tokens.append(token)
        if token == "stale_token":
            req = httpx.Request("POST", "https://mcp.swiggy.com/im")
            resp = httpx.Response(401, request=req)
            raise httpx.HTTPStatusError("401 Unauthorized", request=req, response=resp)
        return {"ok": True, "data": {"addresses": [{"id": "addr_1"}]}, "content": [], "isError": False}

    monkeypatch.setattr(im_client, "_call_live_mcp_once", fake_once)
    addresses = asyncio.run(im_client.get_addresses())
    assert seen_tokens == ["stale_token", "secret_access_tok_v2"]
    assert addresses == [{"id": "addr_1"}]


def test_live_swiggy_im_and_food_payload_parsing_and_sync(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    oauth = OAuth2PKCEClient(token_path=tmp_path / "tokens.json")
    oauth.save_tokens("default", {"access_token": "valid_live_token"})
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)

    async def fake_im_call(tool_name: str, arguments: dict):
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": [{"id": "addr_blr_99"}]}, "isError": False}
        if tool_name == "search_products":
            return {
                "ok": True,
                "data": {
                    "products": [
                        {
                            "skuId": "LIVE_IM_OATS",
                            "displayName": "Quaker Rolled Oats",
                            "offerPrice": 150,
                            "quantity": "500 g",
                            "brand": "Quaker",
                            "isVeg": True,
                        },
                        {
                            "skuId": "LIVE_IM_SOYA",
                            "displayName": "Nutrela Soya Chunks",
                            "offerPrice": 55,
                            "quantity": "200 g",
                            "brand": "Nutrela",
                            "isVeg": True,
                        },
                    ]
                },
                "isError": False,
            }
        if tool_name in {"update_cart", "get_cart"}:
            return {"ok": True, "data": {"cartTotal": 310}, "isError": False}
        return {"ok": False, "error": f"unexpected {tool_name}", "isError": True}

    async def fake_food_call(tool_name: str, arguments: dict):
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": [{"id": "addr_blr_99"}]}, "isError": False}
        if tool_name == "search_menu":
            return {
                "ok": True,
                "data": {
                    "items": [
                        {
                            "id": "LIVE_FD_PANEER",
                            "name": "Paneer Tikka Rice Bowl",
                            "price": 210,
                            "restaurantName": "EatFit",
                            "isVeg": True,
                            "servingSize": "1 bowl (360 g)",
                        }
                    ]
                },
                "isError": False,
            }
        if tool_name in {"update_food_cart", "get_food_cart"}:
            return {"ok": True, "data": {"cartTotal": 210}, "isError": False}
        return {"ok": False, "error": f"unexpected {tool_name}", "isError": True}

    monkeypatch.setattr(gateway.instamart, "_call_live_mcp", fake_im_call)
    monkeypatch.setattr(gateway.food, "_call_live_mcp", fake_food_call)

    assert gateway.mode == "live"
    candidates = asyncio.run(gateway.fetch_candidates("hybrid"))
    assert len(candidates) == 3
    assert all(c.nutrition is not None and c.nutrition.protein_g > 0 for c in candidates)

    intake = StudentIntake(
        height_cm=175,
        weight_kg=70,
        age=21,
        dietary_preference="veg",
        appliances=["kettle", "fridge"],
        max_cook_time_min=15,
        weekly_budget_inr=1200,
        channel_mode="hybrid",
    )
    targets = compute_macro_targets(intake)
    plan = optimize_cart(intake=intake, candidates=candidates, targets=targets, mcp_mode=gateway.mode)
    assert plan.mcp_mode == "live"
    assert plan.within_budget_tolerance is True

    sync_items = [
        CartSyncItem(
            item_id=p.item.item_id,
            name=p.item.name,
            channel=p.item.channel,
            quantity=p.quantity,
            unit_price_inr=p.item.price_inr,
        )
        for p in plan.items
    ]
    sync_res = asyncio.run(gateway.sync_and_verify(sync_items, verify_checkout=True))
    assert sync_res.mcp_mode == "live"
    assert sync_res.synced is True

    # Verify unwrap_mcp_result handles Swiggy structuredContent envelopes & siblings cleanly
    fake_result = SimpleNamespace(
        content=[SimpleNamespace(text='{"success": true, "data": {"ok": 1}}')],
        structuredContent={
            "success": True,
            "nextOffset": "page2",
            "data": {"products": [{"skuId": "1"}]},
        },
        isError=False,
    )
    unwrapped = unwrap_mcp_result(fake_result)
    assert unwrapped["ok"] is True
    assert unwrapped["data"] == {"nextOffset": "page2", "products": [{"skuId": "1"}]}


def test_swiggy_nested_variations_resolution_and_verified_cart_totals(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Regression test for real Swiggy /im variations, dict prices, resolution.defaultAddressId, and cart toPay extraction."""
    monkeypatch.delenv("SWIGGY_DEFAULT_ADDRESS_ID", raising=False)
    monkeypatch.delenv("SWIGGY_ADDRESS_ID", raising=False)

    oauth = OAuth2PKCEClient(token_path=tmp_path / "tokens.json")
    oauth.save_tokens("default", {"access_token": "valid_live_token"})
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)

    seen_tools_im: list[str] = []
    seen_tools_food: list[str] = []

    async def fake_im_call(tool_name: str, arguments: dict):
        seen_tools_im.append(tool_name)
        if tool_name == "get_addresses":
            return {
                "ok": True,
                "data": {
                    "addresses": [{"id": "addr_1"}, {"id": "addr_2"}],
                    "resolution": {"defaultAddressId": "addr_2"},
                },
                "isError": False,
            }
        if tool_name == "search_products":
            assert arguments["addressId"] == "addr_2"
            return {
                "ok": True,
                "data": {
                    "products": [
                        {
                            "displayName": "Amul Taaza Toned Milk",
                            "brand": "Amul",
                            "variations": [
                                {
                                    "skuId": "sku_milk_1l",
                                    "displayName": "Amul Taaza Toned Milk (1 L)",
                                    "quantityDescription": "1 L",
                                    "price": {"mrp": 74, "offerPrice": 72},
                                    "isInStockAndAvailable": True,
                                    "vegClassifier": "VEG",
                                },
                                {
                                    "skuId": "sku_milk_oos",
                                    "displayName": "Amul Milk Out of Stock",
                                    "quantityDescription": "500 ml",
                                    "price": {"mrp": 38, "offerPrice": 37},
                                    "isInStockAndAvailable": False,
                                    "vegClassifier": "VEG",
                                },
                            ],
                        }
                    ]
                },
                "isError": False,
            }
        if tool_name == "update_cart":
            return {"ok": True, "data": {}, "isError": False}
        if tool_name == "get_cart":
            return {
                "ok": True,
                "data": {
                    "cartId": "im_live_cart_77",
                    "billBreakdown": {"toPay": {"label": "To Pay", "value": "₹149"}},
                },
                "isError": False,
            }
        return {"ok": False, "error": f"unexpected {tool_name}", "isError": True}

    async def fake_food_call(tool_name: str, arguments: dict):
        seen_tools_food.append(tool_name)
        if tool_name == "get_addresses":
            return {
                "ok": True,
                "data": {
                    "addresses": [{"id": "addr_1"}],
                    "resolution": {"defaultAddressId": "addr_1"},
                },
                "isError": False,
            }
        if tool_name == "search_menu":
            return {
                "ok": True,
                "data": {
                    "menuSearch": {
                        "items": [
                            {
                                "menu_item_id": "m_202",
                                "name": "Grilled Chicken Protein Bowl",
                                "price": 239,
                                "isVeg": False,
                                "restaurant_name": "EatFit",
                            }
                        ]
                    }
                },
                "isError": False,
            }
        if tool_name == "update_food_cart":
            return {"ok": True, "data": {}, "isError": False}
        if tool_name == "get_food_cart":
            return {
                "ok": True,
                "data": {
                    "data": {
                        "cart_id": "fd_live_cart_88",
                        "pricing": {"to_pay": 267.5},
                    }
                },
                "isError": False,
            }
        return {"ok": False, "error": f"unexpected {tool_name}", "isError": True}

    monkeypatch.setattr(gateway.instamart, "_call_live_mcp", fake_im_call)
    monkeypatch.setattr(gateway.food, "_call_live_mcp", fake_food_call)

    candidates = asyncio.run(gateway.fetch_candidates("hybrid"))
    ids = {c.item_id for c in candidates}
    assert ids == {"sku_milk_1l", "m_202"}  # out-of-stock variation skipped
    milk = next(c for c in candidates if c.item_id == "sku_milk_1l")
    assert milk.price_inr == 72.0
    assert milk.diet_classification == "veg"
    bowl = next(c for c in candidates if c.item_id == "m_202")
    assert bowl.brand_or_restaurant == "EatFit"
    assert bowl.diet_classification == "non_veg"

    # Check SWIGGY_DEFAULT_ADDRESS_ID precedence
    monkeypatch.setenv("SWIGGY_DEFAULT_ADDRESS_ID", "env_addr_override")
    assert asyncio.run(gateway.instamart.resolve_address_id()) == "env_addr_override"

    # Verify sync_and_verify captures live verified totals & cart IDs from get_cart / get_food_cart
    sync_res = asyncio.run(
        gateway.sync_and_verify(
            [
                CartSyncItem(
                    item_id="sku_milk_1l",
                    name="Amul Taaza Toned Milk (1 L)",
                    channel="instamart",
                    quantity=2,
                    unit_price_inr=72.0,
                ),
                CartSyncItem(
                    item_id="m_202",
                    name="Grilled Chicken Protein Bowl",
                    channel="food",
                    quantity=1,
                    unit_price_inr=239.0,
                ),
            ],
            verify_checkout=True,
        )
    )
    assert sync_res.instamart_cart_id == "im_live_cart_77"
    assert sync_res.food_cart_id == "fd_live_cart_88"
    assert sync_res.instamart_verified_total_inr == 149.0
    assert sync_res.food_verified_total_inr == 267.5
    assert sync_res.grand_verified_total_inr == 416.5

    # Ensure zero cross-server tool confusion
    assert "search_menu" not in seen_tools_im
    assert "get_food_cart" not in seen_tools_im
    assert "search_products" not in seen_tools_food
    assert "get_cart" not in seen_tools_food


def test_mock_fallback_when_live_tokens_absent(seeded_db: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("SWIGGY_MCP_BEARER_TOKEN", raising=False)
    oauth = OAuth2PKCEClient(token_path=tmp_path / "missing_tokens.json")
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True, oauth_manager=oauth)
    assert gateway.mode == "mock"
    items = asyncio.run(gateway.fetch_candidates("hybrid"))
    assert len(items) > 10


def _live_tests_enabled() -> bool:
    if os.getenv("RUN_LIVE_SWIGGY_MCP_TESTS", "0").strip() != "1":
        return False
    oauth = OAuth2PKCEClient()
    return oauth.has_tokens("instamart") or oauth.has_tokens("food")


@pytest.mark.skipif(
    not _live_tests_enabled(),
    reason=(
        "Live Swiggy MCP tests require RUN_LIVE_SWIGGY_MCP_TESTS=1 and a valid bearer "
        "token via /oauth/login or SWIGGY_MCP_BEARER_TOKEN."
    ),
)
def test_real_live_swiggy_im_and_food_mcp(tmp_path: Path) -> None:
    """Opt-in integration test hitting https://mcp.swiggy.com/im and https://mcp.swiggy.com/food."""
    db_file = tmp_path / "real_live.db"
    seed_database(db_file, force=True)
    gateway = SwiggyMCPGateway(db_path=db_file, use_mock=False)

    async def _run():
        im_addresses = await gateway.instamart.get_addresses()
        food_addresses = await gateway.food.get_addresses()
        assert isinstance(im_addresses, list)
        assert isinstance(food_addresses, list)

        addr_id = await gateway.instamart.resolve_address_id()
        im_items = await gateway.instamart.search_catalog(query="oats", address_id=addr_id)
        food_items = await gateway.food.search_catalog(query="paneer bowl", address_id=addr_id)
        assert len(im_items) > 0
        assert len(food_items) > 0

        # Read-only cart inspection
        im_cart = await gateway.instamart.get_live_cart(address_id=addr_id)
        food_cart = await gateway.food.get_live_cart(address_id=addr_id)
        assert im_cart.get("ok") is True
        assert food_cart.get("ok") is True

        intake = StudentIntake(
            height_cm=175,
            weight_kg=70,
            age=21,
            dietary_preference="veg",
            appliances=["kettle", "fridge"],
            max_cook_time_min=15,
            weekly_budget_inr=1500,
            channel_mode="hybrid",
        )
        targets = compute_macro_targets(intake)
        plan = optimize_cart(
            intake=intake,
            candidates=[*im_items, *food_items],
            targets=targets,
            mcp_mode="live",
        )
        assert plan.total_cost_inr <= targets.budget_max_inr

        if os.getenv("ALLOW_LIVE_CART_MUTATION", "0").strip() == "1" and plan.items:
            sync_items = [
                CartSyncItem(
                    item_id=p.item.item_id,
                    name=p.item.name,
                    channel=p.item.channel,
                    quantity=p.quantity,
                    unit_price_inr=p.item.price_inr,
                )
                for p in plan.items[:1]
            ]
            sync_res = await gateway.sync_and_verify(sync_items, verify_checkout=True, address_id=addr_id)
            assert sync_res.synced is True

    asyncio.run(_run())
