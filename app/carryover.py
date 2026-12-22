"""Pure pantry carryover math and W1->W4 renewal ledger helpers."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.models import BOMItem, StorageKind
from app.telemetry import get_pantry_carryover, upsert_pantry_carryover

_FRESH_HERBS_RE = re.compile(
    r"\b(?:coriander|dhania|mint|pudina|palak|spinach|methi|lettuce|curry\s+leaves|greens)\b",
    re.IGNORECASE,
)
_FRESH_DAIRY_RE = re.compile(
    r"\b(?:curd|dahi|milk|paneer|buttermilk|lassi|fresh\s+cream)\b",
    re.IGNORECASE,
)
_BAKED_RE = re.compile(r"\b(?:bread|roti|chapati|pav|bun)\b", re.IGNORECASE)
_RAW_MEAT_FISH_RE = re.compile(r"\b(?:chicken|fish|rohu|catla|mutton|prawns|salmon)\b", re.IGNORECASE)
_EGG_RE = re.compile(r"\b(?:egg|eggs|anda)\b", re.IGNORECASE)
_OIL_SPICE_RE = re.compile(
    r"\b(?:oil|ghee|salt|namak|turmeric|haldi|masala|spice|spices|jeera|cumin|pepper)\b",
    re.IGNORECASE,
)
_DRY_STAPLE_RE = re.compile(
    r"\b(?:rice|atta|flour|oats|poha|ragi|besan|dal|lentil|soya|soy|chana|rajma|dalia|quinoa)\b",
    re.IGNORECASE,
)


def default_shelf_life_days(canonical_name: str, storage_kind: str = "bulk_shelf_stable") -> int:
    """Return conservative default shelf-life window (days) by canonical item and storage kind."""
    name = (canonical_name or "").strip()
    if _FRESH_HERBS_RE.search(name):
        return 3
    if _RAW_MEAT_FISH_RE.search(name):
        return 2
    if _FRESH_DAIRY_RE.search(name) or _BAKED_RE.search(name):
        return 4
    if _EGG_RE.search(name):
        return 14
    if _OIL_SPICE_RE.search(name) and "peanut butter" not in name.lower():
        return 240
    if _DRY_STAPLE_RE.search(name):
        return 180
    if storage_kind == "food_topup":
        return 1
    if storage_kind == "perishable":
        return 4
    if storage_kind == "pantry_essential":
        return 240
    return 180


def compute_net_needed(bom_qty: float, carryover_qty: float) -> float:
    """Return net quantity that must still be purchased after subtracting pantry carryover."""
    return round(max(0.0, float(bom_qty) - max(0.0, float(carryover_qty))), 3)


def is_carryover_eligible(storage_kind: str, *, is_essential: bool = False) -> bool:
    """Bulk shelf-stable staples and pantry essentials carry over cleanly across weeks."""
    return is_essential or storage_kind in {"bulk_shelf_stable", "pantry_essential"}


@dataclass(slots=True)
class CarryoverEntry:
    canonical_name: str
    remaining_grams: float = 0.0
    remaining_units: float = 0.0
    storage_kind: str = "bulk_shelf_stable"
    remaining_amortized_cost_inr: float = 0.0
    source_week: int = 1
    remaining_shelf_days: int | None = None
    expires_after_week: int | None = None


def is_carryover_expired(
    entry: CarryoverEntry | dict[str, Any],
    *,
    current_week: int = 1,
    elapsed_days: int = 0,
) -> bool:
    """True when a carryover entry has exceeded its shelf-life or expiry week."""
    if isinstance(entry, CarryoverEntry):
        name = entry.canonical_name
        storage_kind = entry.storage_kind
        src_week = int(entry.source_week if entry.source_week is not None else 1)
        rem_days = entry.remaining_shelf_days
        exp_week = entry.expires_after_week
    else:
        name = str(entry.get("canonical_name") or "")
        storage_kind = str(entry.get("storage_kind") or "bulk_shelf_stable")
        raw_src_week = entry.get("source_week")
        src_week = int(raw_src_week) if raw_src_week is not None else 1
        rem_days = entry.get("remaining_shelf_days")
        exp_week = entry.get("expires_after_week")

    week_gap = max(0, int(current_week) - src_week)
    days_passed = max(int(elapsed_days), week_gap * 7)

    if exp_week is not None and int(current_week) > int(exp_week):
        return True
    if rem_days is not None and (int(rem_days) - days_passed) <= 0:
        return True

    default_days = default_shelf_life_days(name, storage_kind)
    if (default_days - days_passed) <= 0:
        return True
    if storage_kind == "perishable" and week_gap >= 1 and default_days <= 6:
        return True
    return False


def filter_expired_carryover(
    carryover_map: dict[str, dict[str, Any]] | dict[str, CarryoverEntry] | None,
    *,
    current_week: int = 1,
    elapsed_days: int = 0,
) -> tuple[dict[str, Any], list[str]]:
    """Split a carryover map into `(active_entries, expired_canonical_names)`."""
    if not carryover_map:
        return {}, []
    active: dict[str, Any] = {}
    expired: list[str] = []
    for key, entry in carryover_map.items():
        if is_carryover_expired(entry, current_week=current_week, elapsed_days=elapsed_days):
            expired.append(key)
        else:
            active[key] = entry
    return active, expired


@dataclass(slots=True)
class WeeklyRenewalItem:
    week_index: int
    canonical_name: str
    bom_grams: float
    carryover_grams: float
    net_needed_grams: float
    pack_grams: float
    packs_to_buy: int
    unit_price_inr: float
    cash_outflow_inr: float
    amortized_cost_inr: float
    remaining_grams_after: float
    remaining_amortized_cost_after: float
    carryover_from_week: int | None = None
    storage_kind: str = "bulk_shelf_stable"


@dataclass(slots=True)
class RenewalLedger:
    weeks: dict[int, list[WeeklyRenewalItem]] = field(default_factory=dict)
    total_cash_outflow_inr: float = 0.0
    total_amortized_cost_inr: float = 0.0
    monthly_budget_inr: float = 0.0
    within_budget_tolerance: bool = True
    expired_carryover_count: int = 0
    expired_items: list[str] = field(default_factory=list)

    def week_cash_outflow(self, week_index: int) -> float:
        return round(sum(i.cash_outflow_inr for i in self.weeks.get(week_index, [])), 2)

    def week_amortized_cost(self, week_index: int) -> float:
        return round(sum(i.amortized_cost_inr for i in self.weeks.get(week_index, [])), 2)


def load_carryover_map(
    db_path: Path,
    *,
    session_or_user_key: str,
    address_id_hash: str,
    week_index: int,
) -> dict[str, CarryoverEntry]:
    """Load persisted pantry carryover rows keyed by lowercased canonical name."""
    rows = get_pantry_carryover(
        db_path,
        session_or_user_key=session_or_user_key,
        address_id_hash=address_id_hash,
        week_index=week_index,
    )
    out: dict[str, CarryoverEntry] = {}
    for r in rows:
        name = str(r["canonical_name"]).strip().lower()
        out[name] = CarryoverEntry(
            canonical_name=name,
            remaining_grams=float(r["remaining_grams"]),
            remaining_units=float(r["remaining_units"]),
            storage_kind=str(r["storage_kind"]),
            remaining_amortized_cost_inr=float(r["remaining_amortized_cost_inr"]),
            source_week=max(1, int(week_index)),
        )
    return out


def persist_carryover_entries(
    db_path: Path,
    *,
    session_or_user_key: str,
    address_id_hash: str,
    week_index: int,
    entries: dict[str, CarryoverEntry],
) -> None:
    """Persist positive leftover pantry entries for the next week."""
    for name, entry in entries.items():
        if entry.remaining_grams <= 0 and entry.remaining_units <= 0:
            continue
        upsert_pantry_carryover(
            db_path,
            session_or_user_key=session_or_user_key,
            address_id_hash=address_id_hash,
            week_index=week_index,
            canonical_name=name,
            remaining_grams=entry.remaining_grams,
            remaining_units=entry.remaining_units,
            storage_kind=entry.storage_kind,
            remaining_amortized_cost_inr=entry.remaining_amortized_cost_inr,
        )


def apply_carryover_to_bom(
    bom: BOMItem,
    carryover_map: dict[str, dict[str, Any]] | dict[str, CarryoverEntry] | None,
    *,
    current_week: int = 1,
    elapsed_days: int = 0,
) -> tuple[float, float, int | None]:
    """Compute net needed (grams, units, source_week) for one BOM item without mutating safety caps.

    Filters out expired carryover entries before subtraction so stale dairy/herbs/meat are never
    double-counted as available pantry stock. Also populates `carryover_*`, `net_needed_*`, and
    `carryover_expired` metadata fields on `bom`.
    """
    if not carryover_map:
        bom.net_needed_grams = bom.required_grams
        bom.net_needed_units = bom.required_units
        return bom.required_grams, bom.required_units, None

    key = (bom.canonical_name or "").strip().lower()
    entry = carryover_map.get(key)
    if entry is None:
        bom.net_needed_grams = bom.required_grams
        bom.net_needed_units = bom.required_units
        return bom.required_grams, bom.required_units, None

    if is_carryover_expired(entry, current_week=current_week, elapsed_days=elapsed_days):
        bom.carryover_qty_grams = 0.0
        bom.carryover_qty_units = 0.0
        bom.carryover_from_week = None
        bom.carryover_expired = True
        bom.net_needed_grams = bom.required_grams
        bom.net_needed_units = bom.required_units
        return bom.required_grams, bom.required_units, None

    if isinstance(entry, CarryoverEntry):
        rem_g = entry.remaining_grams
        rem_u = entry.remaining_units
        src_week = entry.source_week
    else:
        rem_g = float(entry.get("remaining_grams", 0.0) or 0.0)
        rem_u = float(entry.get("remaining_units", 0.0) or 0.0)
        src_week = int(entry.get("source_week", 1) or 1)

    used_g = min(max(0.0, bom.required_grams), max(0.0, rem_g))
    used_u = min(max(0.0, bom.required_units), max(0.0, rem_u))
    net_g = compute_net_needed(bom.required_grams, rem_g)
    net_u = compute_net_needed(bom.required_units, rem_u)

    bom.carryover_qty_grams = round(used_g, 2)
    bom.carryover_qty_units = round(used_u, 2)
    bom.net_needed_grams = net_g
    bom.net_needed_units = net_u
    bom.carryover_from_week = src_week if (used_g > 0 or used_u > 0) else None
    return net_g, net_u, bom.carryover_from_week


def simulate_4week_renewal(
    weekly_requirements: list[dict[str, Any]],
    *,
    monthly_budget_inr: float,
    initial_carryover: dict[str, CarryoverEntry] | None = None,
    budget_low_factor: float = 0.90,
    budget_high_factor: float = 1.10,
) -> RenewalLedger:
    """Simulate Week 1 -> Week 4 pack purchasing with exact bulk carryover tracking.

    Each element of `weekly_requirements` is a dict with:
      - `canonical_name`: str
      - `bom_grams`: float (weekly consumed quantity)
      - `pack_grams`: float (retail pack size)
      - `unit_price_inr`: float (retail pack price)
      - `storage_kind`: StorageKind (optional, defaults to 'bulk_shelf_stable')
      - `weeks`: list[int] (optional, defaults to [1, 2, 3, 4])
    """
    pantry: dict[str, CarryoverEntry] = dict(initial_carryover or {})
    ledger = RenewalLedger(
        weeks={1: [], 2: [], 3: [], 4: []},
        monthly_budget_inr=round(float(monthly_budget_inr), 2),
    )

    for week in (1, 2, 3, 4):
        # Discard any expired pantry carryover rows at the start of the week
        pantry, expired_now = filter_expired_carryover(pantry, current_week=week)
        if expired_now:
            ledger.expired_carryover_count += len(expired_now)
            ledger.expired_items.extend(expired_now)

        for req in weekly_requirements:
            active_weeks = req.get("weeks", (1, 2, 3, 4))
            if week not in active_weeks:
                continue
            name = str(req["canonical_name"]).strip().lower()
            bom_g = max(0.0, float(req["bom_grams"]))
            pack_g = max(1.0, float(req["pack_grams"]))
            unit_price = max(0.0, float(req["unit_price_inr"]))
            storage_kind: StorageKind = req.get("storage_kind", "bulk_shelf_stable")  # type: ignore[assignment]
            eligible = is_carryover_eligible(storage_kind)

            prev = pantry.get(name) if eligible else None
            avail_g = prev.remaining_grams if prev else 0.0
            src_week = prev.source_week if (prev and avail_g > 0) else None

            net_g = compute_net_needed(bom_g, avail_g)
            packs_to_buy = int(math.ceil(net_g / pack_g)) if net_g > 0 else 0
            cash_outflow = round(packs_to_buy * unit_price, 2)

            # Amortized cost reflects consumed share only (macro/cost fairness)
            price_per_g = unit_price / pack_g
            amortized_cost = round(bom_g * price_per_g, 2)

            total_avail_g = avail_g + (packs_to_buy * pack_g)
            rem_after_g = round(max(0.0, total_avail_g - bom_g), 3) if eligible else 0.0
            rem_after_cost = round(rem_after_g * price_per_g, 2) if eligible else 0.0

            if eligible and rem_after_g > 0:
                next_src_week = week if packs_to_buy > 0 else (src_week or week)
                pantry[name] = CarryoverEntry(
                    canonical_name=name,
                    remaining_grams=rem_after_g,
                    remaining_units=0.0,
                    storage_kind=storage_kind,
                    remaining_amortized_cost_inr=rem_after_cost,
                    source_week=next_src_week,
                )
            elif name in pantry:
                del pantry[name]

            ledger.weeks[week].append(
                WeeklyRenewalItem(
                    week_index=week,
                    canonical_name=name,
                    bom_grams=round(bom_g, 2),
                    carryover_grams=round(min(bom_g, avail_g), 2),
                    net_needed_grams=net_g,
                    pack_grams=pack_g,
                    packs_to_buy=packs_to_buy,
                    unit_price_inr=unit_price,
                    cash_outflow_inr=cash_outflow,
                    amortized_cost_inr=amortized_cost,
                    remaining_grams_after=rem_after_g,
                    remaining_amortized_cost_after=rem_after_cost,
                    carryover_from_week=src_week if min(bom_g, avail_g) > 0 else None,
                    storage_kind=storage_kind,
                )
            )

    ledger.total_cash_outflow_inr = round(sum(ledger.week_cash_outflow(w) for w in (1, 2, 3, 4)), 2)
    ledger.total_amortized_cost_inr = round(sum(ledger.week_amortized_cost(w) for w in (1, 2, 3, 4)), 2)
    if ledger.monthly_budget_inr > 0:
        low = ledger.monthly_budget_inr * budget_low_factor
        high = ledger.monthly_budget_inr * budget_high_factor
        ledger.within_budget_tolerance = low <= ledger.total_cash_outflow_inr <= high
    return ledger
