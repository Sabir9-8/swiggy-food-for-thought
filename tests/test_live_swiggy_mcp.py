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
        if tool_name == "your_go_to_items":
            return {"ok": True, "data": {"products": []}, "isError": False}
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
    monkeypatch.setenv("ENABLE_LIVE_CART_MUTATION", "true")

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
                                    "spinId": "spin_milk_1l",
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
        if tool_name == "your_go_to_items":
            return {"ok": True, "data": {"products": []}, "isError": False}
        if tool_name == "update_cart":
            assert arguments["selectedAddressId"] == "env_addr_override"
            assert arguments["items"][0]["spinId"] == "spin_milk_1l"
            assert arguments["items"][0]["skuId"] == "sku_milk_1l"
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
                                "restaurant_id": "rest_eatfit",
                                "restaurant_name": "EatFit",
                            }
                        ]
                    }
                },
                "isError": False,
            }
        if tool_name == "update_food_cart":
            assert arguments["restaurantId"] == "rest_eatfit"
            assert arguments["cartItems"] == [{"menu_item_id": "m_202", "quantity": 1}]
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
                    spin_id=milk.spin_id,
                ),
                CartSyncItem(
                    item_id="m_202",
                    name="Grilled Chicken Protein Bowl",
                    channel="food",
                    quantity=1,
                    unit_price_inr=239.0,
                    restaurant_id=bowl.restaurant_id,
                    restaurant_name=bowl.brand_or_restaurant,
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


def test_read_only_cart_sync_guard_multi_query_and_single_restaurant_food(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify ENABLE_LIVE_CART_MUTATION=false never calls update_cart/update_food_cart,
    multi-query fan-out deduplicates + sets vegFilter=1 + caches, and single_restaurant_food works."""
    monkeypatch.setenv("ENABLE_LIVE_CART_MUTATION", "false")
    monkeypatch.delenv("SWIGGY_DEFAULT_ADDRESS_ID", raising=False)
    monkeypatch.delenv("SWIGGY_ADDRESS_ID", raising=False)

    oauth = OAuth2PKCEClient(token_path=tmp_path / "tokens.json")
    oauth.save_tokens("default", {"access_token": "live_tok"})
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)

    im_calls: list[tuple[str, dict]] = []
    food_calls: list[tuple[str, dict]] = []

    async def fake_im(tool_name: str, arguments: dict):
        im_calls.append((tool_name, arguments))
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": [{"id": "addr_hostel"}]}, "isError": False}
        if tool_name == "your_go_to_items":
            return {
                "ok": True,
                "data": {
                    "products": [
                        {
                            "displayName": "Nutrela High-Protein Soya Chunks",
                            "brand": "Nutrela",
                            "variations": [
                                {
                                    "skuId": "im_soya_goto",
                                    "spinId": "spin_soya",
                                    "quantityDescription": "200 g",
                                    "price": {"offerPrice": 55, "mrp": 60},
                                    "vegClassifier": "VEG",
                                }
                            ],
                        }
                    ]
                },
                "isError": False,
            }
        if tool_name == "search_products":
            return {
                "ok": True,
                "data": {
                    "products": [
                        {
                            "displayName": "Quaker Rolled Oats",
                            "brand": "Quaker",
                            "variations": [
                                {
                                    "skuId": "im_oats_500",
                                    "quantityDescription": "500 g",
                                    "price": {"offerPrice": 145, "mrp": 160},
                                    "vegClassifier": "VEG",
                                }
                            ],
                        }
                    ]
                },
                "isError": False,
            }
        if tool_name == "get_cart":
            return {"ok": True, "data": {"cartId": "existing_im_cart", "cartTotalAmount": 0}, "isError": False}
        raise AssertionError(f"Unexpected mutating or unknown /im tool: {tool_name}")

    async def fake_food(tool_name: str, arguments: dict):
        food_calls.append((tool_name, arguments))
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": [{"id": "addr_hostel"}]}, "isError": False}
        if tool_name == "search_menu":
            assert arguments.get("vegFilter") == 1
            return {
                "ok": True,
                "data": {
                    "items": [
                        {
                            "menu_item_id": "fd_r1_1",
                            "name": "Paneer Tikka Bowl",
                            "isVeg": True,
                            "inStock": 1,
                            "restaurant_id": "rest_1",
                            "restaurant_name": "EatFit",
                            "variantsV2": [
                                {
                                    "variations": [
                                        {"id": "v1", "price": 200, "default": 1, "inStock": 1}
                                    ]
                                }
                            ],
                        },
                        {
                            "menu_item_id": "fd_r2_1",
                            "name": "Dal Khichdi Bowl",
                            "price": 170,
                            "isVeg": True,
                            "inStock": 1,
                            "restaurant_id": "rest_2",
                            "restaurant_name": "Homely",
                        },
                        {
                            "menu_item_id": "fd_oos",
                            "name": "Out of Stock Bowl",
                            "price": 150,
                            "isVeg": True,
                            "inStock": 0,
                            "restaurant_id": "rest_2",
                        },
                    ]
                },
                "isError": False,
            }
        if tool_name == "get_food_cart":
            return {"ok": True, "data": {"data": {"cart_id": "existing_food_cart"}}, "isError": False}
        raise AssertionError(f"Unexpected mutating or unknown /food tool: {tool_name}")

    monkeypatch.setattr(gateway.instamart, "_call_live_mcp", fake_im)
    monkeypatch.setattr(gateway.food, "_call_live_mcp", fake_food)

    # Fetch hybrid catalog -> deduplicates across queries, filters out inStock=0, uses variantsV2
    candidates = asyncio.run(gateway.fetch_candidates("hybrid", dietary_preference="veg"))
    ids = {c.item_id for c in candidates}
    assert "im_soya_goto" in ids
    assert "im_oats_500" in ids
    assert "fd_r1_1" in ids
    assert "fd_r2_1" in ids
    assert "fd_oos" not in ids

    # Second fetch within TTL hits catalog cache without extra MCP calls
    prev_im_count = len(im_calls)
    prev_food_count = len(food_calls)
    cached_candidates = asyncio.run(gateway.fetch_candidates("hybrid", dietary_preference="veg"))
    assert len(cached_candidates) == len(candidates)
    assert len(im_calls) == prev_im_count
    assert len(food_calls) == prev_food_count

    # Single-restaurant Food grouping picks only 1 restaurant in Food channel
    intake = StudentIntake(
        height_cm=175,
        weight_kg=70,
        age=21,
        dietary_preference="veg",
        appliances=["kettle", "fridge"],
        max_cook_time_min=15,
        weekly_budget_inr=900,
        channel_mode="food_only",
        single_restaurant_food=True,
    )
    targets = compute_macro_targets(intake)
    plan = optimize_cart(intake=intake, candidates=candidates, targets=targets, mcp_mode="live")
    food_restaurants = {p.item.restaurant_id for p in plan.food_items}
    assert len(food_restaurants) == 1

    # Sync with ENABLE_LIVE_CART_MUTATION=false uses read-only get_cart/get_food_cart only
    sync_res = asyncio.run(
        gateway.sync_and_verify(
            [
                CartSyncItem(
                    item_id="im_soya_goto",
                    name="Nutrela Soya",
                    channel="instamart",
                    quantity=2,
                    unit_price_inr=55.0,
                ),
                CartSyncItem(
                    item_id="fd_r1_1",
                    name="Paneer Tikka Bowl",
                    channel="food",
                    quantity=1,
                    unit_price_inr=200.0,
                ),
            ],
            verify_checkout=True,
            address_id="addr_hostel",
        )
    )
    assert sync_res.live_mutation_executed is False
    assert sync_res.grand_verified_total_inr == 310.0
    assert all(name not in {"update_cart", "update_food_cart"} for name, _ in im_calls + food_calls)


def test_locations_addresses_mcp_tools_and_browser_oauth_redirect(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(seeded_db))
    monkeypatch.setenv("USE_MOCK_MCP", "true")
    monkeypatch.setenv("UI_REDIRECT_URL", "http://localhost:5173")

    import app.main as main_mod

    client = TestClient(main_mod.app)

    # Mock /locations/addresses & /mcp/tools
    addr_resp = client.get("/locations/addresses")
    assert addr_resp.status_code == 200
    addr_data = addr_resp.json()
    assert addr_data["mcp_mode"] == "mock"
    assert len(addr_data["addresses"]) == 1
    assert addr_data["default_address_id"]

    tools_resp = client.get("/mcp/tools?server=im")
    assert tools_resp.status_code == 200
    assert tools_resp.json()["mode"] == "mock"
    assert any(t["name"] == "search_products" for t in tools_resp.json()["tools"])

    # Live unauthenticated /locations/addresses returns 401 needs_auth
    monkeypatch.setenv("USE_MOCK_MCP", "false")
    monkeypatch.delenv("SWIGGY_MCP_BEARER_TOKEN", raising=False)
    monkeypatch.setattr(
        main_mod,
        "_get_oauth_client",
        lambda: OAuth2PKCEClient(token_path=tmp_path / "empty_tokens.json"),
    )
    unauth_plan = client.post(
        "/plan",
        json=StudentIntake(
            height_cm=175, weight_kg=70, age=21, weekly_budget_inr=1500
        ).model_dump(),
    )
    # No tokens -> gateway stays in mock mode when _is_live_ready() is False
    assert unauth_plan.status_code == 200

    # Test browser HTML Accept redirect on /oauth/callback
    transport, _ = _build_mock_oauth_transport()
    tok_file = tmp_path / "browser_tok.json"
    monkeypatch.setattr(
        main_mod,
        "_get_oauth_client",
        lambda: OAuth2PKCEClient(token_path=tok_file, http_transport=transport),
    )
    login_data = client.get("/oauth/login?channel=food").json()
    cb_redirect = client.get(
        f"/oauth/callback?code=auth_code_xyz&state={login_data['state']}",
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert cb_redirect.status_code == 302
    assert cb_redirect.headers["location"] == "http://localhost:5173/?auth=ok"


def test_rfc8414_path_based_authorization_server_discovery(tmp_path: Path) -> None:
    """Verify RFC 8414 path insertion when authorization_servers includes a path like /auth."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://mcp.swiggy.example/.well-known/oauth-protected-resource/food":
            return httpx.Response(401, json={"error": "invalid_token"})
        if url == "https://mcp.swiggy.example/food/.well-known/oauth-protected-resource":
            return httpx.Response(
                200,
                json={"authorization_servers": ["https://mcp.swiggy.example/auth"]},
            )
        if url == "https://mcp.swiggy.example/.well-known/oauth-authorization-server/auth":
            return httpx.Response(
                200,
                json={
                    "issuer": "https://mcp.swiggy.example/auth",
                    "authorization_endpoint": "https://mcp.swiggy.example/auth/authorize",
                    "token_endpoint": "https://mcp.swiggy.example/auth/token",
                    "registration_endpoint": "https://mcp.swiggy.example/auth/register",
                },
            )
        return httpx.Response(401, json={"error": "invalid_token"})

    oauth = OAuth2PKCEClient(
        token_path=tmp_path / "tok.json",
        http_transport=httpx.MockTransport(handler),
    )
    meta = asyncio.run(oauth.discover_metadata("https://mcp.swiggy.example/food"))
    assert meta["authorization_endpoint"] == "https://mcp.swiggy.example/auth/authorize"
    assert meta["token_endpoint"] == "https://mcp.swiggy.example/auth/token"
    assert meta["registration_endpoint"] == "https://mcp.swiggy.example/auth/register"


def test_snake_case_calltoolresult_city_coords_and_no_silent_mock_fallback(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify snake_case CallToolResult (structured_content, is_error), city fallback for 0 saved addresses,
    and that live failures raise LiveMCPError rather than silently returning mock data."""
    from app.mcp_client import LiveMCPError

    # 1. unwrap_mcp_result reads real mcp>=2 snake_case attributes
    snake_res = SimpleNamespace(
        content=[SimpleNamespace(text="Found 2 items")],
        structured_content={"products": [{"skuId": "s1", "displayName": "Oats", "price": 120}]},
        is_error=False,
    )
    unwrapped = unwrap_mcp_result(snake_res)
    assert unwrapped["ok"] is True
    assert unwrapped["data"]["products"][0]["skuId"] == "s1"

    snake_err = SimpleNamespace(
        content=[SimpleNamespace(text="Rate limited")],
        structured_content={"success": False, "error": {"message": "Too many requests"}},
        is_error=True,
    )
    unwrapped_err = unwrap_mcp_result(snake_err)
    assert unwrapped_err["ok"] is False
    assert "Too many requests" in unwrapped_err["error"]

    # 2. City fallback coordinates when Swiggy account has 0 saved addresses
    oauth = OAuth2PKCEClient(token_path=tmp_path / "tok.json")
    oauth.save_tokens("default", {"access_token": "tok_live"})
    gw = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)

    seen_args: list[dict] = []

    async def fake_im(tool_name: str, arguments: dict):
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": [], "resolution": {"resolutionSource": "no_saved_address"}}, "isError": False}
        seen_args.append(arguments)
        return {"ok": False, "error": "HTTP 429 rate limited", "isError": True}

    monkeypatch.setattr(gw.instamart, "_call_live_mcp", fake_im)
    with pytest.raises(LiveMCPError, match="429"):
        asyncio.run(gw.instamart.search_catalog(city="Bengaluru"))
    assert seen_args and seen_args[0]["latitude"] == 12.9716 and seen_args[0]["longitude"] == 77.5946


def test_live_catalog_cache_ttl_expiry_and_force_refresh(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Live MCP catalog entries expire after TTL, are deleted from memory, and support force_refresh."""
    import time

    oauth = OAuth2PKCEClient(token_path=tmp_path / "tok.json")
    oauth.save_tokens("default", {"access_token": "tok_live"})
    gw = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)
    gw.instamart.catalog_ttl_seconds = 0.05

    search_calls = 0

    async def fake_im(tool_name: str, arguments: dict):
        nonlocal search_calls
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": [{"id": "addr-1", "city": "Bengaluru"}]}, "isError": False}
        if tool_name in {"search_products", "your_go_to_items"}:
            search_calls += 1
            return {
                "ok": True,
                "data": {
                    "products": [
                        {
                            "spinId": f"spin-{search_calls}",
                            "displayName": "Rolled Oats",
                            "price": 180,
                            "quantity": "1 kg",
                            "inStock": True,
                        }
                    ]
                },
                "isError": False,
            }
        raise AssertionError(f"Unexpected tool: {tool_name}")

    monkeypatch.setattr(gw.instamart, "_call_live_mcp", fake_im)

    async def _run():
        first = await gw.instamart.search_catalog(address_id="addr-1")
        assert len(first) >= 1
        calls_after_first = search_calls
        assert calls_after_first >= 1
        assert len(gw.instamart._catalog_cache) == 1

        # Cache hit while fresh
        second = await gw.instamart.search_catalog(address_id="addr-1")
        assert len(second) == len(first)
        assert search_calls == calls_after_first

        # Explicit force_refresh bypasses unexpired cache
        refreshed = await gw.instamart.search_catalog(
            address_id="addr-1", force_refresh=True
        )
        assert len(refreshed) >= 1
        calls_after_refresh = search_calls
        assert calls_after_refresh > calls_after_first

        # Wait for TTL expiration -> purge removes entry and next search hits MCP again
        time.sleep(0.08)
        purged = gw.purge_expired_caches()
        assert purged >= 1
        assert len(gw.instamart._catalog_cache) == 0

        third = await gw.instamart.search_catalog(address_id="addr-1")
        assert len(third) >= 1
        assert search_calls > calls_after_refresh

    asyncio.run(_run())


def test_food_variants_extraction_status_error_and_cart_sync(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Food MCP extracts default variants/variantsV2, catches statusCode != 0 errors,
    forwards variants in update_food_cart, skips calling get_food_cart when pricing exists,
    and reports items skipped from other restaurants."""
    # 1. unwrap_mcp_result catches business errors embedded in structured_content
    biz_err = SimpleNamespace(
        content=[SimpleNamespace(text="Error")],
        structured_content={"statusCode": 1, "statusMessage": "CUSTOMIZATION_REQUIRED", "data": None},
        is_error=False,
    )
    parsed_err = unwrap_mcp_result(biz_err)
    assert parsed_err["ok"] is False
    assert "CUSTOMIZATION_REQUIRED" in parsed_err["error"]

    oauth = OAuth2PKCEClient(token_path=tmp_path / "tok.json")
    oauth.save_tokens("default", {"access_token": "tok_live"})
    gw = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)
    monkeypatch.setenv("ENABLE_LIVE_CART_MUTATION", "true")

    food_calls: list[tuple[str, dict]] = []

    async def fake_food(tool_name: str, arguments: dict):
        food_calls.append((tool_name, arguments))
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": []}, "isError": False}
        if tool_name == "search_menu":
            return {
                "ok": True,
                "data": {
                    "items": [
                        {
                            "menu_item_id": "m_var_1",
                            "name": "Grilled Chicken Rice Bowl",
                            "price": 249,
                            "restaurant_id": "rest_a",
                            "restaurant_name": "Protein Bistro",
                            "inStock": 1,
                            "isVeg": 0,
                            "variantsV2": {
                                "variantGroups": [
                                    {
                                        "groupId": "grp_1",
                                        "variations": [
                                            {"id": "var_reg", "name": "Regular", "default": 1, "inStock": 1},
                                            {"id": "var_lg", "name": "Large", "default": 0, "inStock": 1},
                                        ],
                                    }
                                ]
                            },
                        }
                    ]
                },
                "isError": False,
            }
        if tool_name == "update_food_cart":
            return {
                "ok": True,
                "data": {
                    "statusCode": 0,
                    "statusMessage": "CART_UPDATED_SUCCESSFULLY",
                    "cart_id": 998877,
                    "pricing": {"to_pay": 269.0},
                },
                "isError": False,
            }
        if tool_name == "get_food_cart":
            raise AssertionError("get_food_cart should not be called when update_food_cart already returned pricing")
        raise AssertionError(f"Unexpected tool: {tool_name}")

    monkeypatch.setattr(gw.food, "_call_live_mcp", fake_food)

    async def _run():
        candidates = await gw.food.search_catalog(
            query="chicken bowl", latitude=13.05, longitude=77.76
        )
        assert len(candidates) == 1
        cand = candidates[0]
        assert cand.food_variants_v2 == [{"group_id": "grp_1", "variation_id": "var_reg"}]

        resp = await gw.sync_and_verify(
            items=[
                CartSyncItem(
                    item_id=cand.item_id,
                    name=cand.name,
                    channel="food",
                    quantity=1,
                    unit_price_inr=cand.price_inr,
                    restaurant_id="rest_a",
                    restaurant_name="Protein Bistro",
                    food_variants=cand.food_variants,
                    food_variants_v2=cand.food_variants_v2,
                ),
                CartSyncItem(
                    item_id="m_other",
                    name="Secondary Restaurant Wrap",
                    channel="food",
                    quantity=1,
                    unit_price_inr=199.0,
                    restaurant_id="rest_b",
                    restaurant_name="Other Kitchen",
                ),
            ],
            verify_checkout=True,
            latitude=13.05,
            longitude=77.76,
        )
        assert resp.synced is True
        assert resp.food_verified_total_inr == pytest.approx(269.0)
        assert any("other restaurants skipped" in d for d in resp.details)
        assert any("supports 1 restaurant at a time" in d for d in resp.details)

        update_payloads = [args for name, args in food_calls if name == "update_food_cart"]
        assert len(update_payloads) == 1
        assert update_payloads[0]["restaurantId"] == "rest_a"
        assert update_payloads[0]["cartItems"][0]["variantsV2"] == [
            {"group_id": "grp_1", "variation_id": "var_reg"}
        ]

    asyncio.run(_run())


def test_live_diet_allergen_fridge_and_food_variations_integrity(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Live Food integer isVeg=0 never classifies as veg, Food customization variations stay intact,
    and Instamart/Food allergen/appliance/fridge inference filters strict constraints accurately."""
    oauth = OAuth2PKCEClient(token_path=tmp_path / "tok.json")
    oauth.save_tokens("default", {"access_token": "tok_live"})
    gw = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)

    async def fake_food(tool_name: str, arguments: dict):
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": []}, "isError": False}
        return {
            "ok": True,
            "data": {
                "items": [
                    {
                        "menu_item_id": "f_chicken",
                        "name": "Peri Peri Chicken Rice Bowl [38g Protein]",
                        "price": 249,
                        "restaurant_id": "r1",
                        "restaurant_name": "FitKitchen",
                        "isVeg": 0,  # integer zero!
                        "inStock": 1,
                        "variations": [
                            {
                                "group_id": "sz",
                                "variations": [
                                    {"id": "v_reg", "name": "Regular", "default": 1, "inStock": 1}
                                ],
                            }
                        ],
                    },
                    {
                        "menu_item_id": "f_paneer",
                        "name": "Malai Paneer Tikka Salad",
                        "price": 219,
                        "restaurant_id": "r1",
                        "restaurant_name": "FitKitchen",
                        "isVeg": 1,
                        "inStock": 1,
                    },
                    {
                        "menu_item_id": "f_wrap",
                        "name": "Grilled Soya Wheat Wrap",
                        "price": 179,
                        "restaurant_id": "r2",
                        "restaurant_name": "WrapBox",
                        "isVeg": 1,
                        "inStock": 1,
                    },
                ]
            },
            "isError": False,
        }

    async def fake_im(tool_name: str, arguments: dict):
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": []}, "isError": False}
        return {
            "ok": True,
            "data": {
                "products": [
                    {
                        "skuId": "im_chana",
                        "spinId": "sp_chana",
                        "displayName": "Roasted Sattu Chana Flour",
                        "price": {"mrp": 110, "offerPrice": 99},
                        "quantityDescription": "500 g",
                        "vegClassifier": "VEG",
                        "inStock": True,
                    },
                    {
                        "skuId": "im_paneer",
                        "spinId": "sp_paneer",
                        "displayName": "Fresh Malai Paneer",
                        "price": {"mrp": 95, "offerPrice": 90},
                        "quantityDescription": "200 g",
                        "vegClassifier": "VEG",
                        "inStock": True,
                    },
                    {
                        "skuId": "im_pb",
                        "spinId": "sp_pb",
                        "displayName": "Natural Peanut Butter",
                        "price": {"mrp": 180, "offerPrice": 165},
                        "quantityDescription": "350 g",
                        "vegClassifier": "VEG",
                        "inStock": True,
                    },
                ]
            },
            "isError": False,
        }

    monkeypatch.setattr(gw.food, "_call_live_mcp", fake_food)
    monkeypatch.setattr(gw.instamart, "_call_live_mcp", fake_im)

    async def _run():
        candidates = await gw.fetch_candidates(
            channel_mode="hybrid",
            dietary_preference="veg",
            latitude=12.9716,
            longitude=77.5946,
        )
        by_id = {c.item_id: c for c in candidates}
        # Food item with isVeg=0 + legacy customization variations was NOT dropped and is non_veg
        assert "f_chicken" in by_id
        assert by_id["f_chicken"].diet_classification == "non_veg"
        assert by_id["f_chicken"].food_variants == [{"group_id": "sz", "variation_id": "v_reg"}]
        assert by_id["f_chicken"].nutrition.protein_g == pytest.approx(38.0, abs=0.5)

        # Inferred allergens: paneer has dairy, peanut butter has peanut (NOT dairy!), wrap has gluten+soy
        assert "dairy" in by_id["im_paneer"].allergens
        assert "peanut" in by_id["im_pb"].allergens and "dairy" not in by_id["im_pb"].allergens
        assert "gluten" in by_id["f_wrap"].allergens and "soy" in by_id["f_wrap"].allergens
        assert by_id["im_paneer"].requires_fridge is True
        assert by_id["im_chana"].diet_classification == "jain"

        # Strict hostel user: jain + dairy/peanut allergy + kettle only + no fridge -> ONLY Sattu Chana survives
        intake = StudentIntake(
            height_cm=170,
            weight_kg=65,
            age=20,
            dietary_preference="jain",
            allergies=["dairy", "peanut", "gluten", "soy"],
            appliances=["kettle"],
            max_cook_time_min=10,
            weekly_budget_inr=600,
            channel_mode="hybrid",
        )
        targets = compute_macro_targets(intake)
        plan = optimize_cart(intake=intake, candidates=candidates, targets=targets, mcp_mode="live")
        assert [row.item.item_id for row in plan.items] == ["im_chana"]

    asyncio.run(_run())


def test_addresses_and_tools_map_429_without_500_and_cache_empty_addresses(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify /locations/addresses and /mcp/tools map MCP errors to JSON 429/502 (never 500),
    and negative address resolution (0 saved addresses) is cached across /im and /food."""
    from fastapi.testclient import TestClient
    import app.main as main_mod

    oauth = OAuth2PKCEClient(token_path=tmp_path / "tok.json")
    oauth.save_tokens("default", {"access_token": "tok_live"})
    gw = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)

    # 1. Verify _with_live_session / _call_live_mcp map rate-limit errors to LiveMCPError (JSON 429)
    async def fail_session(*args, **kwargs):
        raise RuntimeError("Server returned an error response")

    monkeypatch.setattr(gw.instamart, "_run_with_token", fail_session)
    monkeypatch.setenv("USE_MOCK_MCP", "false")
    monkeypatch.setattr(main_mod, "_get_gateway", lambda: gw)

    client = TestClient(main_mod.app)
    r_addr = client.get("/locations/addresses")
    assert r_addr.status_code == 429
    assert "429" in r_addr.json()["detail"]

    r_tools = client.get("/mcp/tools?server=im")
    assert r_tools.status_code == 429
    assert "429" in r_tools.json()["detail"]

    # 2. Verify 0 saved addresses is cached and shared between /im and /food in hybrid mode
    gw2 = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)
    get_addr_calls = 0

    async def fake_im_call(tool_name: str, arguments: dict):
        nonlocal get_addr_calls
        if tool_name == "get_addresses":
            get_addr_calls += 1
            return {"ok": True, "data": {"addresses": []}, "isError": False}
        return {
            "ok": True,
            "data": {"products": [{"skuId": "s1", "spinId": "sp1", "displayName": "Rolled Oats", "price": 150, "quantityDescription": "1 kg", "inStock": True}]},
            "isError": False,
        }

    async def fake_food_call(tool_name: str, arguments: dict):
        nonlocal get_addr_calls
        if tool_name == "get_addresses":
            get_addr_calls += 1
            return {"ok": True, "data": {"addresses": []}, "isError": False}
        return {
            "ok": True,
            "data": {"items": [{"menu_item_id": "m1", "name": "Paneer Bowl", "price": 210, "restaurant_id": "r1", "restaurant_name": "FitBowl", "isVeg": 1, "inStock": 1}]},
            "isError": False,
        }

    monkeypatch.setattr(gw2.instamart, "_call_live_mcp", fake_im_call)
    monkeypatch.setattr(gw2.food, "_call_live_mcp", fake_food_call)

    items = asyncio.run(gw2.fetch_candidates(channel_mode="hybrid", dietary_preference="veg"))
    assert len(items) == 2
    assert get_addr_calls == 1

    # Second search on another diet still reuses cached negative address lookup (0 new get_addresses)
    asyncio.run(gw2.fetch_candidates(channel_mode="hybrid", dietary_preference="non_veg"))
    assert get_addr_calls == 1

    # 3. Verify food_only never calls Instamart (even if Instamart fails with 429)
    gw3 = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)

    async def fail_im_call(*args, **kwargs):
        raise AssertionError("food_only should never invoke Instamart MCP")

    async def ok_food_only_call(tool_name: str, arguments: dict):
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": []}, "isError": False}
        return {
            "ok": True,
            "data": {"items": [{"menu_item_id": "m_fo", "name": "Chicken Salad", "price": 220, "restaurant_id": "r1", "restaurant_name": "FitBowl", "isVeg": 0, "inStock": 1}]},
            "isError": False,
        }

    monkeypatch.setattr(gw3.instamart, "_call_live_mcp", fail_im_call)
    monkeypatch.setattr(gw3.food, "_call_live_mcp", ok_food_only_call)
    fo_items = asyncio.run(gw3.fetch_candidates(channel_mode="food_only", dietary_preference="non_veg"))
    assert len(fo_items) == 1 and fo_items[0].item_id == "m_fo"


def test_live_roll_gluten_dedupe_fat_spread_and_oats_diversity_cap(
    seeded_db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify CHIKEN_ ROLL detects gluten & non_veg, duplicate SKUs dedupe cleanly,
    Delicious Fat Spread becomes cooking_essential, and optimizer avoids all-oats baskets."""
    oauth = OAuth2PKCEClient(token_path=tmp_path / "tok.json")
    oauth.save_tokens("default", {"access_token": "tok_live"})
    gw = SwiggyMCPGateway(db_path=seeded_db, use_mock=False, oauth_manager=oauth)

    async def fake_im(tool_name: str, arguments: dict):
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": [{"id": "addr1"}]}, "isError": False}
        return {
            "ok": True,
            "data": {
                "products": [
                    # Same SKU name/pack/price with two different IDs -> should dedupe to 1
                    {"skuId": "oats_1a", "spinId": "sp1a", "displayName": "Saffola Veggie Twist Masala Oats", "price": 78, "quantityDescription": "38 g x 4", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "oats_1b", "spinId": "sp1b", "displayName": "Saffola Veggie Twist Masala Oats", "price": 78, "quantityDescription": "38 g x 4", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "oats_2", "spinId": "sp2", "displayName": "Quaker Rolled Oats", "price": 180, "quantityDescription": "1 kg", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "oats_3", "spinId": "sp3", "displayName": "Disano Whole Grain Oats", "price": 172, "quantityDescription": "1 kg", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "oats_4", "spinId": "sp4", "displayName": "Bagrry White Oats", "price": 186, "quantityDescription": "1 kg", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "eggs_12", "spinId": "sp_e12", "displayName": "Fresh White Eggs", "price": 109, "quantityDescription": "12 Pieces", "vegClassifier": "EGG", "inStock": True},
                    {"skuId": "soya_1", "spinId": "sp_sy", "displayName": "Nutrela Soya Chunks", "price": 55, "quantityDescription": "200 g", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "milk_1", "spinId": "sp_mk", "displayName": "Amul Taaza UHT Milk", "price": 74, "quantityDescription": "1 L", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "tofu_1", "spinId": "sp_tf", "displayName": "Firm Soy Tofu", "price": 75, "quantityDescription": "200 g", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "pb_1", "spinId": "sp_pb", "displayName": "Pintola Peanut Butter", "price": 165, "quantityDescription": "350 g", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "chana_1", "spinId": "sp_ch", "displayName": "Roasted Chana Pack", "price": 60, "quantityDescription": "200 g", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "spread_1", "spinId": "sp_sp", "displayName": "Delicious Fat Spread", "price": 25, "quantityDescription": "100 g", "vegClassifier": "VEG", "inStock": True},
                    {"skuId": "salt_1", "spinId": "sp_sa", "displayName": "Tata Iodized Salt", "price": 28, "quantityDescription": "1 kg", "vegClassifier": "VEG", "inStock": True},
                ]
            },
            "isError": False,
        }

    async def fake_food(tool_name: str, arguments: dict):
        if tool_name == "get_addresses":
            return {"ok": True, "data": {"addresses": [{"id": "addr1"}]}, "isError": False}
        return {
            "ok": True,
            "data": {
                "items": [
                    {
                        "menu_item_id": "roll_1",
                        "name": "CHIKEN_ ROLL",
                        "price": 100,
                        "restaurant_id": "r_kati",
                        "restaurant_name": "Kolkata famous kati roll",
                        "isVeg": 0,
                        "inStock": 1,
                    },
                    {
                        "menu_item_id": "bowl_1",
                        "name": "Grilled Chicken Bowl [40g Protein]",
                        "price": 240,
                        "restaurant_id": "r_fit",
                        "restaurant_name": "WeFit",
                        "isVeg": 0,
                        "inStock": 1,
                    },
                ]
            },
            "isError": False,
        }

    monkeypatch.setattr(gw.instamart, "_call_live_mcp", fake_im)
    monkeypatch.setattr(gw.food, "_call_live_mcp", fake_food)

    cands = asyncio.run(gw.fetch_candidates("hybrid", dietary_preference="non_veg", address_id="addr1"))
    by_id = {c.item_id: c for c in cands}

    # Semantic dedupe removed duplicate Saffola Veggie Twist Masala Oats
    oats_veggie = [c for c in cands if "Veggie Twist" in c.name]
    assert len(oats_veggie) == 1
    assert oats_veggie[0].nutrition.parsed_weight_g == pytest.approx(152.0)

    # CHIKEN_ ROLL flagged as non_veg + gluten allergen
    assert by_id["roll_1"].diet_classification == "non_veg"
    assert "gluten" in by_id["roll_1"].allergens

    # Delicious Fat Spread recognized as cooking_essential with <=1.5g protein
    assert by_id["spread_1"].category == "cooking_essential"
    assert by_id["spread_1"].nutrition.protein_g <= 1.5

    # Gluten-free plan excludes CHIKEN_ ROLL and caps Oats variety so eggs + chana are picked too
    intake = StudentIntake(
        height_cm=175,
        weight_kg=74,
        age=21,
        dietary_preference="non_veg",
        allergies=["gluten"],
        appliances=["kettle", "fridge"],
        max_cook_time_min=15,
        weekly_budget_inr=900,
        channel_mode="instamart_only",
    )
    plan = optimize_cart(intake, cands, compute_macro_targets(intake), mcp_mode="live")
    oats_rows = [p for p in plan.items if "oats" in p.item.name.lower()]
    assert len(oats_rows) <= 2
    assert any(p.item.item_id == "eggs_12" for p in plan.items)
    assert all(p.item.item_id != "roll_1" for p in plan.items)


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
