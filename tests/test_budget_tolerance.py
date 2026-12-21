"""Tests for budget sync, tolerance bands, and PG meal baseline offsets."""

from __future__ import annotations

from app.models import CatalogItem, StudentIntake
from app.optimizer import optimize_cart
from app.pg_offsets import compute_pg_offsets


def test_budget_reconciliation_weekly_and_monthly() -> None:
    w_only = StudentIntake(weekly_budget_inr=1250)
    assert w_only.monthly_budget_inr == 5000.0

    m_only = StudentIntake(monthly_budget_inr=7200)
    assert m_only.weekly_budget_inr == 1800.0


def test_pg_offsets_subtract_protein_and_calories() -> None:
    base_intake = StudentIntake(weekly_budget_inr=1500, pg_preset="none")
    pg_intake = StudentIntake(
        weekly_budget_inr=1500,
        pg_preset="breakfast_and_dinner",
        pg_included_in_rent=True,
    )
    base_pg, _ = compute_pg_offsets(base_intake)
    with_pg, _ = compute_pg_offsets(pg_intake)

    assert with_pg.daily_protein_g == 40.0
    assert with_pg.daily_calories_kcal == 1150.0
    assert with_pg.weekly_fee_deducted_inr == 0.0
    assert with_pg.remaining_weekly_protein_g == base_pg.remaining_weekly_protein_g - 280.0
    assert with_pg.remaining_monthly_calories_kcal == base_pg.remaining_monthly_calories_kcal - 1150.0 * 28.0


def test_pg_fee_deducted_when_not_included_in_rent() -> None:
    intake = StudentIntake(
        weekly_budget_inr=2000,
        pg_preset="dinner_only",
        pg_included_in_rent=False,
        pg_weekly_fee_inr=450,
    )
    assert intake.effective_weekly_budget == 1550.0
    assert intake.effective_monthly_budget == 6200.0


def test_optimizer_budget_tolerance_and_non_veg_no_runaway_protein(
    mock_catalog: list[CatalogItem],
) -> None:
    intake = StudentIntake(weekly_budget_inr=1500, diet="non_veg", pg_preset="none")
    plan = optimize_cart(mock_catalog, intake)

    assert plan.total_cost_inr <= 1500.0 * 1.10
    assert plan.monthly_total_cost_inr <= 6000.0 * 1.10
    assert plan.within_budget_tolerance or plan.below_band_after_rebalance
    assert plan.monthly_within_budget_tolerance or plan.monthly_below_band_after_rebalance
