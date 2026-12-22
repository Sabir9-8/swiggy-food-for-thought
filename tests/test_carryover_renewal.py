"""Tests for pantry_carryover renewal, cash vs amortized costs, and shared human caps."""

from __future__ import annotations

from pathlib import Path

from app.carryover import (
    CarryoverEntry,
    compute_net_needed,
    load_carryover_map,
    persist_carryover_entries,
    simulate_4week_renewal,
)
from app.models import BOMItem, PlanItem, StudentIntake
from app.optimizer import optimize_cart
from app.recipe_planner import _rebuild_carts_from_boms
from app.taxonomy import get_human_caps
from app.telemetry import hash_address_id
from data.seed_nutrition import MOCK_CATALOG
from app.models import CatalogItem


def test_shared_human_caps_no_drift_and_keyword_only() -> None:
    weekly = get_human_caps(horizon_days=7)
    monthly = get_human_caps(horizon_days=28)
    tight = get_human_caps(horizon_days=7, tight_budget=True)

    assert weekly.eggs_units == 18.0
    assert monthly.eggs_units == 72.0
    assert weekly.soya_grams == 250.0
    assert monthly.soya_grams == 1000.0
    assert monthly.soya_packs == 4
    assert weekly.meat_fish_grams == 1000.0
    assert monthly.meat_fish_grams == 4000.0
    assert tight.eggs_units == 24.0
    assert tight.soya_grams == 350.0


def test_week1_to_week4_carryover_zero_duplicate_bulk_buys() -> None:
    assert compute_net_needed(250.0, 750.0) == 0.0
    assert compute_net_needed(250.0, 100.0) == 150.0

    ledger = simulate_4week_renewal(
        [
            {
                "canonical_name": "Basmati Rice",
                "bom_grams": 250.0,
                "pack_grams": 1000.0,
                "unit_price_inr": 120.0,
                "storage_kind": "bulk_shelf_stable",
            },
            {
                "canonical_name": "Curd",
                "bom_grams": 400.0,
                "pack_grams": 400.0,
                "unit_price_inr": 35.0,
                "storage_kind": "perishable",
            },
        ],
        monthly_budget_inr=260.0,
    )

    rice_by_week = {
        w: next(i for i in ledger.weeks[w] if i.canonical_name == "basmati rice")
        for w in (1, 2, 3, 4)
    }
    # Week 1 buys 1x 1kg pack (₹120 cash outflow, ₹30 amortized)
    assert rice_by_week[1].packs_to_buy == 1
    assert rice_by_week[1].cash_outflow_inr == 120.0
    assert rice_by_week[1].amortized_cost_inr == 30.0
    assert rice_by_week[1].remaining_grams_after == 750.0
    assert rice_by_week[1].carryover_from_week is None

    # Weeks 2-4 MUST NOT re-buy bulk rice!
    for w in (2, 3, 4):
        assert rice_by_week[w].packs_to_buy == 0
        assert rice_by_week[w].cash_outflow_inr == 0.0
        assert rice_by_week[w].amortized_cost_inr == 30.0
        assert rice_by_week[w].carryover_from_week == 1

    # Total cash outflow == 120 (rice) + 4*35 (curd) == 260, exact match to monthly budget
    assert ledger.total_cash_outflow_inr == 260.0
    assert ledger.total_amortized_cost_inr == 260.0
    assert ledger.within_budget_tolerance is True
    assert ledger.week_cash_outflow(1) > ledger.week_amortized_cost(1)
    assert ledger.week_cash_outflow(2) < ledger.week_amortized_cost(2)


def test_rebuild_carts_from_boms_applies_carryover_and_skips_covered_bulk(tmp_path: Path) -> None:
    db = tmp_path / "carryover.db"
    addr_hash = hash_address_id("addr_live_1", secret="test-secret")
    persist_carryover_entries(
        db,
        session_or_user_key="phone:u1",
        address_id_hash=addr_hash,
        week_index=1,
        entries={
            "soya chunks": CarryoverEntry(
                canonical_name="soya chunks",
                remaining_grams=300.0,
                storage_kind="bulk_shelf_stable",
                remaining_amortized_cost_inr=60.0,
                source_week=1,
            ),
            "eggs": CarryoverEntry(
                canonical_name="eggs",
                remaining_grams=0.0,
                remaining_units=6.0,
                storage_kind="perishable",
                remaining_amortized_cost_inr=42.0,
                source_week=1,
            ),
        },
    )
    loaded = load_carryover_map(
        db,
        session_or_user_key="phone:u1",
        address_id_hash=addr_hash,
        week_index=1,
    )
    assert "soya chunks" in loaded

    soya_sku = PlanItem(
        item_id="sku_soya",
        name="Nutrela Soya Chunks 200g",
        source="instamart",
        quantity=1,
        unit_price_inr=50.0,
        total_price_inr=50.0,
        pack_grams=200.0,
        storage_kind="bulk_shelf_stable",
        protein_bucket="plant_legume",
        category_group="legumes",
    )
    eggs_sku = PlanItem(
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
    )
    boms = [
        BOMItem(
            bom_id="bom_soya",
            canonical_name="Soya Chunks",
            storage_kind="bulk_shelf_stable",
            category_group="legumes",
            protein_bucket="plant_legume",
            required_grams=200.0,
            pack_grams=200.0,
            matched_sku=soya_sku,
        ),
        BOMItem(
            bom_id="bom_eggs",
            canonical_name="Eggs",
            storage_kind="perishable",
            category_group="eggs",
            protein_bucket="eggs",
            required_grams=300.0,
            required_units=12.0,
            pack_grams=300.0,
            matched_sku=eggs_sku,
        ),
    ]

    wk_cart, _ = _rebuild_carts_from_boms(boms, carryover_map=loaded)
    # Soya fully covered by Week 1 carryover -> 0 packs purchased!
    assert boms[0].weekly_packs == 0
    assert boms[0].cash_outflow_inr == 0.0
    assert boms[0].amortized_cost_inr == 50.0
    assert boms[0].carryover_from_week == 1
    assert all(i.item_id != "sku_soya" for i in wk_cart)

    # Eggs partially covered (12 needed - 6 carried over = 6 net) -> metadata attached
    assert boms[1].carryover_qty_units == 6.0
    assert boms[1].net_needed_units == 6.0
    assert boms[1].carryover_from_week == 1


def test_optimizer_4week_split_populates_cash_amortized_and_carryover() -> None:
    catalog = [CatalogItem(**e) for e in MOCK_CATALOG]
    intake = StudentIntake(
        weekly_budget_inr=900.0,
        monthly_budget_inr=3600.0,
        diet="non_veg",
        pg_preset="breakfast_and_dinner",
    )
    plan = optimize_cart(catalog, intake)
    assert len(plan.weekly_splits) == 4

    w1 = plan.weekly_splits[0]
    total_cash = round(sum(s.cash_outflow_inr or 0.0 for s in plan.weekly_splits), 2)
    total_amort = round(sum(s.amortized_cost_inr or 0.0 for s in plan.weekly_splits), 2)
    monthly_split_total = round(sum(s.total_cost_inr for s in plan.weekly_splits), 2)
    assert total_cash == monthly_split_total
    assert total_amort == monthly_split_total
    assert w1.carryover_from_weeks == []
    if w1.bulk_cost_inr > 0:
        for s in plan.weekly_splits[1:]:
            assert s.carryover_from_weeks == [1]
        assert (w1.cash_outflow_inr or 0.0) >= (w1.amortized_cost_inr or 0.0)
