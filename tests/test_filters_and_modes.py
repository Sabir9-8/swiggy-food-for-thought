from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.mcp_client import SwiggyMCPGateway
from app.models import StudentIntake
from app.nutrition import compute_macro_targets
from app.optimizer import filter_candidates, optimize_cart
from app.recipes import allocate_recipes
from app.models import RecipeAllocationRequest
from data.seed_nutrition import seed_database


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "test_planner.db"
    seed_database(db_file, force=True)
    return db_file


def _base_intake(**overrides) -> StudentIntake:
    defaults = dict(
        height_cm=175,
        weight_kg=70,
        age=21,
        sex="male",
        activity_level="moderate",
        goal="muscle_gain",
        dietary_preference="veg",
        allergies=[],
        appliances=["kettle", "fridge"],
        max_cook_time_min=15,
        weekly_budget_inr=1800,
        channel_mode="hybrid",
    )
    defaults.update(overrides)
    return StudentIntake(**defaults)


def test_dietary_hierarchy_filters(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("hybrid"))

    # Jain excludes non_veg, eggetarian, and non-jain veg items
    jain_items = filter_candidates(all_items, _base_intake(dietary_preference="jain", appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"], max_cook_time_min=30))
    assert jain_items
    assert all(it.diet_classification == "jain" for it in jain_items)

    # Veg excludes eggetarian and non_veg
    veg_items = filter_candidates(all_items, _base_intake(dietary_preference="veg", appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"], max_cook_time_min=30))
    assert all(it.diet_classification in {"jain", "veg"} for it in veg_items)
    assert any(it.diet_classification == "veg" for it in veg_items)

    # Eggetarian allows eggs but not meat
    egg_items = filter_candidates(all_items, _base_intake(dietary_preference="eggetarian", appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"], max_cook_time_min=30))
    assert any(it.diet_classification == "eggetarian" for it in egg_items)
    assert all(it.diet_classification != "non_veg" for it in egg_items)


def test_gluten_and_allergy_exclusion(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("hybrid"))

    gluten_free = filter_candidates(
        all_items,
        _base_intake(
            dietary_preference="veg",
            allergies=["Gluten", "peanut"],
            appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"],
            max_cook_time_min=30,
        ),
    )
    ids = {it.item_id for it in gluten_free}
    assert "IM_BREAD_400" not in ids
    assert "FD_PANEER_WRAP" not in ids
    assert "IM_PB_350" not in ids
    assert all("gluten" not in it.allergens and "peanut" not in it.allergens for it in gluten_free)


def test_appliance_fridge_and_cook_time_filters(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("instamart_only"))

    # Kettle-only without fridge and max 10 min cook time:
    # Should include kettle items <=10 min without fridge requirement, exclude paneer (requires fridge + pan) and chicken
    kettle_only = filter_candidates(
        all_items,
        _base_intake(
            channel_mode="instamart_only",
            dietary_preference="non_veg",
            appliances=["kettle"],
            max_cook_time_min=10,
        ),
    )
    ids = {it.item_id for it in kettle_only}
    assert "IM_OATS_500" in ids
    assert "IM_SOYA_200" in ids
    assert "IM_EGGS_6" in ids
    assert "IM_PANEER_200" not in ids  # needs fridge + pan/microwave
    assert "IM_MOONG_500" not in ids   # prep_time 18 > 10
    assert "IM_CHICKEN_500" not in ids # prep_time 18 > 10 and needs pan/microwave + fridge


def test_three_channel_modes_and_api_end_to_end(seeded_db: Path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(seeded_db))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    from app.main import app

    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["mcp_mode"] == "mock"

    for mode in ("instamart_only", "food_only", "hybrid"):
        intake = _base_intake(
            channel_mode=mode,
            dietary_preference="eggetarian",
            appliances=["kettle", "induction", "pan", "fridge"],
            max_cook_time_min=20,
            weekly_budget_inr=1800,
        )
        resp = client.post("/plan", json=intake.model_dump())
        assert resp.status_code == 200
        plan = resp.json()
        assert plan["within_budget_tolerance"] is True
        if mode == "instamart_only":
            assert len(plan["instamart_items"]) > 0
            assert len(plan["food_items"]) == 0
        elif mode == "food_only":
            assert len(plan["food_items"]) > 0
            assert len(plan["instamart_items"]) == 0
        else:
            assert len(plan["instamart_items"]) > 0
            assert len(plan["food_items"]) > 0

        # Test /cart/sync
        sync_payload = {
            "plan_id": plan["plan_id"],
            "items": [
                {
                    "item_id": p["item"]["item_id"],
                    "name": p["item"]["name"],
                    "channel": p["item"]["channel"],
                    "quantity": p["quantity"],
                    "unit_price_inr": p["item"]["price_inr"],
                }
                for p in plan["items"]
            ],
            "verify_checkout": True,
        }
        sync_resp = client.post("/cart/sync", json=sync_payload)
        assert sync_resp.status_code == 200
        sync_data = sync_resp.json()
        assert sync_data["synced"] is True
        assert sync_data["grand_verified_total_inr"] == pytest.approx(plan["total_cost_inr"], abs=0.05)

    # Test future-scope /recipes/allocate endpoint
    hybrid_plan = client.post("/plan", json=_base_intake(channel_mode="hybrid").model_dump()).json()
    rec_req = RecipeAllocationRequest(
        cart_items=hybrid_plan["items"],
        appliances=["kettle", "fridge"],
        max_cook_time_min=15,
        dietary_preference="veg",
        allergies=[],
        top_k=3,
    )
    rec_resp = client.post("/recipes/allocate", json=rec_req.model_dump(mode="json"))
    assert rec_resp.status_code == 200
    rec_data = rec_resp.json()
    assert len(rec_data["recipes"]) >= 1
    assert rec_data["recipes"][0]["resource_allocation_score"] > 0


def test_live_mcp_two_tuple_unpack(seeded_db: Path, tmp_path: Path, monkeypatch) -> None:
    """Verify _call_live_mcp unpacks the 2-tuple (read_stream, write_stream) from mcp>=2 streamable_http_client."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    import app.mcp_client as mcp_mod

    token_file = tmp_path / "tokens.json"
    oauth = mcp_mod.PKCEOAuthManager(token_path=token_file)
    oauth.save_tokens("instamart", {"access_token": "test_token_123"})

    @asynccontextmanager
    async def fake_streamable_http_client(url: str, *, http_client=None, **_kwargs):
        assert url == "https://mcp.swiggy.com/im"
        assert http_client is not None
        yield ("read_stream_stub", "write_stream_stub")

    class FakeClientSession:
        def __init__(self, read_stream, write_stream):
            assert read_stream == "read_stream_stub"
            assert write_stream == "write_stream_stub"

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def initialize(self):
            return None

        async def call_tool(self, tool_name, arguments):
            assert tool_name == "search_instamart_products"
            return SimpleNamespace(
                content=[SimpleNamespace(text='{"items": []}')],
                isError=False,
            )

    monkeypatch.setattr(mcp_mod, "streamable_http_client", fake_streamable_http_client)
    monkeypatch.setattr(mcp_mod, "ClientSession", FakeClientSession)

    client = mcp_mod.SwiggyInstamartClient(db_path=seeded_db, use_mock=False, oauth_manager=oauth)
    result = asyncio.run(client._call_live_mcp("search_instamart_products", {"query": "oats"}))
    assert result == {
        "ok": True,
        "data": {"items": []},
        "content": ['{"items": []}'],
        "isError": False,
    }


def test_combined_diet_and_multi_allergen_exclusions(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("hybrid"))

    # Strict Jain + gluten + dairy + soy + peanut
    strict_jain = filter_candidates(
        all_items,
        _base_intake(
            dietary_preference="jain",
            allergies=["gluten", "dairy", "soy", "peanut"],
            appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"],
            max_cook_time_min=30,
        ),
    )
    assert len(strict_jain) >= 4
    blocked = {"gluten", "dairy", "soy", "peanut", "egg"}
    for it in strict_jain:
        assert it.diet_classification == "jain"
        assert not (set(it.allergens) & blocked)
    strict_ids = {it.item_id for it in strict_jain}
    assert "IM_OATS_500" in strict_ids
    assert "IM_MOONG_500" in strict_ids
    assert "IM_CHANA_200" in strict_ids
    assert "IM_PANEER_200" not in strict_ids
    assert "IM_SOYA_200" not in strict_ids
    assert "FD_JAIN_KHICHDI" not in strict_ids
    assert "FD_JAIN_TOFU_SALAD" not in strict_ids

    # Veg + gluten exclusion keeps dairy/soy veg items, blocks wheat bread & paneer wrap
    veg_gf = filter_candidates(
        all_items,
        _base_intake(
            dietary_preference="veg",
            allergies=["gluten"],
            appliances=["kettle", "induction", "pan", "pot", "microwave", "fridge"],
            max_cook_time_min=30,
        ),
    )
    veg_gf_ids = {it.item_id for it in veg_gf}
    assert "IM_BREAD_400" not in veg_gf_ids
    assert "FD_PANEER_WRAP" not in veg_gf_ids
    assert "FD_PANEER_BOWL" in veg_gf_ids
    assert "FD_RAJMA_THALI" in veg_gf_ids


def test_hostel_appliance_upgrade_unlocks_items(seeded_db: Path) -> None:
    gateway = SwiggyMCPGateway(db_path=seeded_db, use_mock=True)
    all_items = asyncio.run(gateway.fetch_candidates("instamart_only"))

    kettle_no_fridge = filter_candidates(
        all_items,
        _base_intake(
            channel_mode="instamart_only",
            dietary_preference="non_veg",
            appliances=["kettle"],
            max_cook_time_min=10,
        ),
    )
    induction_pan_fridge = filter_candidates(
        all_items,
        _base_intake(
            channel_mode="instamart_only",
            dietary_preference="non_veg",
            appliances=["induction", "pan", "pot", "fridge"],
            max_cook_time_min=20,
        ),
    )
    kettle_ids = {it.item_id for it in kettle_no_fridge}
    full_ids = {it.item_id for it in induction_pan_fridge}

    assert "IM_PANEER_200" not in kettle_ids
    assert "IM_CHICKEN_500" not in kettle_ids
    assert "IM_BESAN_500" not in kettle_ids
    assert {"IM_PANEER_200", "IM_CHICKEN_500", "IM_BESAN_500", "IM_EGGS_12"}.issubset(full_ids)
    assert len(full_ids) > len(kettle_ids)


def test_cart_sync_trims_lowest_protein_per_rupee_when_fees_exceed_cap(
    seeded_db: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(seeded_db))
    monkeypatch.setenv("USE_MOCK_MCP", "true")

    from app.main import app

    client = TestClient(app)
    # Subtotal = 2*55 (Soya, ~0.95 g/INR) + 1*145 (Oats, ~0.46 g/INR) + 1*165 (PB, ~0.53 g/INR) = 420 INR
    # Weekly budget = 400 -> +10% cap = 440 INR.
    # Add fees_and_taxes_inr = 60 -> initial verified total = 480 INR > 440 INR.
    # Lowest protein/rupee item is Oats (66g / 145 = 0.455 g/INR), so Oats should be trimmed first.
    sync_payload = {
        "plan_id": "plan_trim_test",
        "items": [
            {
                "item_id": "IM_SOYA_200",
                "name": "Nutrela High-Protein Soya Chunks",
                "channel": "instamart",
                "quantity": 2,
                "unit_price_inr": 55.0,
                "protein_g": 104.0,
            },
            {
                "item_id": "IM_OATS_500",
                "name": "Gluten-Free Rolled Oats",
                "channel": "instamart",
                "quantity": 1,
                "unit_price_inr": 145.0,
                "protein_g": 66.0,
            },
            {
                "item_id": "IM_PB_350",
                "name": "Natural Unsweetened Peanut Butter",
                "channel": "instamart",
                "quantity": 1,
                "unit_price_inr": 165.0,
                "protein_g": 87.5,
            },
        ],
        "verify_checkout": True,
        "weekly_budget_inr": 400.0,
        "fees_and_taxes_inr": 60.0,
    }
    resp = client.post("/cart/sync", json=sync_payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["resynced"] is True
    assert data["within_budget_tolerance"] is True
    assert data["checkout_ready"] is True
    assert data["trimmed_items"] == ["Gluten-Free Rolled Oats"]
    assert data["grand_verified_total_inr"] == pytest.approx(335.0, abs=0.05)
    assert data["grand_verified_total_inr"] <= 440.0
