"""Unit tests for SQLite pantry carryover persistence, redaction-safe telemetry, and /metrics/planner."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import redact_secrets
from app.config import Settings
from app.main import create_app
from app.models import RecoveryEvent
from app.telemetry import (
    clear_pantry_carryover,
    compute_planner_metrics,
    get_pantry_carryover,
    hash_address_id,
    parse_retry_after_ms,
    record_ai_cache_event,
    record_mcp_response,
    record_recovery_events,
    record_telemetry_event,
    upsert_pantry_carryover,
)


def test_pantry_carryover_multi_item_crud(tmp_path: Path) -> None:
    db = tmp_path / "test_telemetry.db"
    addr_hash = hash_address_id("real_addr_123", secret="unit-test-secret")
    assert addr_hash and "real_addr_123" not in addr_hash
    assert addr_hash == hash_address_id("real_addr_123", secret="unit-test-secret")
    assert addr_hash != hash_address_id("real_addr_123", secret="different-secret")

    upsert_pantry_carryover(
        db,
        session_or_user_key="phone:abc",
        address_id_hash=addr_hash,
        week_index=1,
        canonical_name="Basmati Rice",
        remaining_grams=650.0,
        remaining_units=0.0,
        storage_kind="bulk_shelf_stable",
        remaining_amortized_cost_inr=78.5,
    )
    upsert_pantry_carryover(
        db,
        session_or_user_key="phone:abc",
        address_id_hash=addr_hash,
        week_index=1,
        canonical_name="Cooking Oil",
        remaining_grams=400.0,
        remaining_units=0.0,
        storage_kind="pantry_essential",
        remaining_amortized_cost_inr=55.0,
    )
    # Update existing item (idempotent upsert)
    upsert_pantry_carryover(
        db,
        session_or_user_key="phone:abc",
        address_id_hash=addr_hash,
        week_index=1,
        canonical_name="basmati rice",
        remaining_grams=500.0,
        remaining_units=0.0,
        storage_kind="bulk_shelf_stable",
        remaining_amortized_cost_inr=60.0,
    )
    # Different week should stay isolated
    upsert_pantry_carryover(
        db,
        session_or_user_key="phone:abc",
        address_id_hash=addr_hash,
        week_index=2,
        canonical_name="Basmati Rice",
        remaining_grams=250.0,
        remaining_units=0.0,
        storage_kind="bulk_shelf_stable",
        remaining_amortized_cost_inr=30.0,
    )

    wk1 = get_pantry_carryover(db, session_or_user_key="phone:abc", address_id_hash=addr_hash, week_index=1)
    assert len(wk1) == 2
    by_name = {r["canonical_name"]: r for r in wk1}
    assert by_name["basmati rice"]["remaining_grams"] == 500.0
    assert by_name["basmati rice"]["remaining_amortized_cost_inr"] == 60.0
    assert by_name["cooking oil"]["storage_kind"] == "pantry_essential"

    deleted = clear_pantry_carryover(db, session_or_user_key="phone:abc", address_id_hash=addr_hash, week_index=1)
    assert deleted == 2
    assert get_pantry_carryover(db, session_or_user_key="phone:abc", address_id_hash=addr_hash, week_index=1) == []
    assert len(get_pantry_carryover(db, session_or_user_key="phone:abc", address_id_hash=addr_hash, week_index=2)) == 1


def test_redact_secrets_covers_bearer_headers_and_key_prefixes() -> None:
    sample = (
        "Authorization: Bearer super.secret.jwt-token "
        "access_token=abc123 refresh_token=xyz789 "
        "x-api-key: mysecretapikey "
        "cookie: fft_account_session=cookieval; "
        "supabase=sb_secret_FAKE_TEST_KEY_0123456789abcdef "
        "gemini=AQ.FAKE_TEST_GEMINI_KEY_0123456789abcdef"
    )
    cleaned = redact_secrets(sample)
    assert "super.secret.jwt-token" not in cleaned
    assert "abc123" not in cleaned
    assert "xyz789" not in cleaned
    assert "mysecretapikey" not in cleaned
    assert "cookieval" not in cleaned
    assert "sb_secret_FAKE_TEST_KEY_0123456789abcdef" not in cleaned
    assert "AQ.FAKE_TEST_GEMINI_KEY_0123456789abcdef" not in cleaned
    assert "[REDACTED]" in cleaned


def test_telemetry_redacts_db_and_jsonl_and_parses_retry_after(tmp_path: Path) -> None:
    db = tmp_path / "test_telemetry.db"
    jsonl = tmp_path / "telemetry.jsonl"

    assert parse_retry_after_ms("2.5") == 2500
    assert parse_retry_after_ms("0") == 0
    assert parse_retry_after_ms("") is None
    assert parse_retry_after_ms("not-a-date") is None

    record_telemetry_event(
        db,
        event_type="mcp_response",
        status_code=429,
        retry_after_ms=parse_retry_after_ms("15"),
        endpoint="swiggy_im",
        tool_name="search_products",
        latency_ms=142.35,
        reason="HTTP 429 Bearer topsecret_token_value api_key=my_leak_key",
        resolved=False,
        jsonl_path=jsonl,
    )

    with sqlite3.connect(str(db)) as conn:
        row = conn.execute(
            "SELECT reason, status_code, retry_after_ms, endpoint FROM telemetry_events"
        ).fetchone()
    assert row is not None
    assert "topsecret_token_value" not in row[0]
    assert "my_leak_key" not in row[0]
    assert row[1] == 429
    assert row[2] == 15000
    assert row[3] == "swiggy_im"

    lines = jsonl.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert "topsecret_token_value" not in parsed["reason"]
    assert "my_leak_key" not in parsed["reason"]


def test_metrics_planner_endpoint_aggregates_safely(tmp_path: Path) -> None:
    db = tmp_path / "test_metrics.db"
    events = [
        RecoveryEvent(
            ingredient_name="Eggs",
            role="core_anchor",
            status="substituted",
            tier="tier2_substitution",
            reason="Swapped to Paneer",
        ),
        RecoveryEvent(
            ingredient_name="Tofu",
            role="core_anchor",
            status="dropped",
            tier="tier5_trim",
            reason="Bearer leaked_token_do_not_expose",
        ),
        RecoveryEvent(
            ingredient_name="Coriander",
            role="optional_swappable",
            status="dropped",
            tier="tier5_trim",
            reason="Optional garnish dropped",
        ),
    ]
    record_recovery_events(db, events, latency_ms=12.5)
    record_mcp_response(
        db,
        endpoint_url="https://mcp.swiggy.com/im",
        tool_name="search_products",
        status_code=200,
        latency_ms=100.0,
    )
    record_mcp_response(
        db,
        endpoint_url="https://mcp.swiggy.com/im",
        tool_name="search_products",
        status_code=429,
        latency_ms=50.0,
        retry_after_ms=3000,
    )
    record_ai_cache_event(db, cache_status="hit")
    record_ai_cache_event(db, cache_status="hit")
    record_ai_cache_event(db, cache_status="miss")
    record_ai_cache_event(db, cache_status="fallback", reason="rate_limited")

    # Old event outside 24h window should be ignored
    record_telemetry_event(
        db,
        event_type="mcp_response",
        status_code=429,
        created_at=time.time() - (48 * 3600),
    )

    cfg = Settings(use_mock_mcp=True, nutrition_db_path=db)
    client = TestClient(create_app(cfg))
    resp = client.get("/metrics/planner?window_hours=24")
    assert resp.status_code == 200
    data = resp.json()

    # Aggregate-only: must never expose raw secret strings or user identifiers
    raw_json = json.dumps(data)
    assert "leaked_token_do_not_expose" not in raw_json
    assert "session_or_user_key" not in raw_json
    assert "address_id" not in raw_json

    assert data["recovery_total"] == 3
    assert data["recovery_hit_rates_by_tier"]["tier2_substitution"]["hit_rate"] == 1.0
    assert data["recovery_hit_rates_by_tier"]["tier5_trim"]["hit_rate"] == 0.0
    assert data["core_anchor_total"] == 2
    assert data["core_anchor_unresolved"] == 1
    assert data["core_anchor_unresolved_rate"] == 0.5
    assert data["mcp_total"] == 2
    assert data["mcp_429_count"] == 1
    assert data["mcp_avg_latency_ms"] == 75.0
    assert data["ai_cache_hits"] == 2
    assert data["ai_cache_misses"] == 1
    assert data["ai_cache_fallbacks"] == 1
    assert data["ai_cache_hit_ratio"] == round(2 / 3, 4)

    # Internal helper matches API output
    assert compute_planner_metrics(db, window_hours=24) == data
