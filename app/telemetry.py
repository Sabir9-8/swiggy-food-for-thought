"""Lightweight SQLite persistence for pantry carryover and redaction-safe telemetry."""

from __future__ import annotations

import email.utils
import hashlib
import hmac
import json
import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from app.auth import redact_secrets
from app.models import RecoveryEvent

logger = logging.getLogger(__name__)

_DEFAULT_ADDRESS_HASH_SECRET = "dev-local-profile-hash-secret"
_ALLOWED_STORAGE_KINDS = {"bulk_shelf_stable", "perishable", "food_topup", "pantry_essential"}


def hash_address_id(address_id: str, secret: str = "") -> str:
    """Return a deterministic HMAC-SHA256 digest of a Swiggy addressId (never raw)."""
    clean = (address_id or "").strip()
    if not clean:
        return ""
    key = (secret or _DEFAULT_ADDRESS_HASH_SECRET).encode("utf-8")
    return hmac.new(key, clean.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def ensure_persistence_tables(db_path: Path) -> None:
    """Idempotently create pantry_carryover and telemetry_events tables."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pantry_carryover (
                session_or_user_key TEXT NOT NULL,
                address_id_hash TEXT NOT NULL,
                week_index INTEGER NOT NULL,
                canonical_name TEXT NOT NULL,
                remaining_grams REAL NOT NULL DEFAULT 0.0,
                remaining_units REAL NOT NULL DEFAULT 0.0,
                storage_kind TEXT NOT NULL DEFAULT 'bulk_shelf_stable',
                remaining_amortized_cost_inr REAL NOT NULL DEFAULT 0.0,
                updated_at REAL NOT NULL,
                PRIMARY KEY (session_or_user_key, address_id_hash, week_index, canonical_name)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS telemetry_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                created_at REAL NOT NULL,
                tier TEXT,
                role TEXT,
                reason TEXT,
                resolved INTEGER,
                latency_ms REAL,
                status_code INTEGER,
                retry_after_ms INTEGER,
                endpoint TEXT,
                tool_name TEXT,
                cache_status TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_telemetry_events_type_created
            ON telemetry_events (event_type, created_at)
            """
        )
        conn.commit()


# --- Pantry Carryover CRUD ---

def upsert_pantry_carryover(
    db_path: Path,
    *,
    session_or_user_key: str,
    address_id_hash: str,
    week_index: int,
    canonical_name: str,
    remaining_grams: float = 0.0,
    remaining_units: float = 0.0,
    storage_kind: str = "bulk_shelf_stable",
    remaining_amortized_cost_inr: float = 0.0,
) -> None:
    """Insert or update a single carried-over pantry item for a user/address/week."""
    clean_name = (canonical_name or "").strip().lower()
    if not clean_name or not session_or_user_key:
        return
    clean_storage = storage_kind if storage_kind in _ALLOWED_STORAGE_KINDS else "bulk_shelf_stable"
    ensure_persistence_tables(db_path)
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO pantry_carryover (
                session_or_user_key,
                address_id_hash,
                week_index,
                canonical_name,
                remaining_grams,
                remaining_units,
                storage_kind,
                remaining_amortized_cost_inr,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_or_user_key, address_id_hash, week_index, canonical_name)
            DO UPDATE SET
                remaining_grams = excluded.remaining_grams,
                remaining_units = excluded.remaining_units,
                storage_kind = excluded.storage_kind,
                remaining_amortized_cost_inr = excluded.remaining_amortized_cost_inr,
                updated_at = excluded.updated_at
            """,
            (
                session_or_user_key,
                address_id_hash,
                int(week_index),
                clean_name,
                max(0.0, float(remaining_grams)),
                max(0.0, float(remaining_units)),
                clean_storage,
                max(0.0, float(remaining_amortized_cost_inr)),
                time.time(),
            ),
        )
        conn.commit()


def get_pantry_carryover(
    db_path: Path,
    *,
    session_or_user_key: str,
    address_id_hash: str,
    week_index: int,
) -> list[dict[str, Any]]:
    """Return all carried-over pantry rows for a user/address/week."""
    ensure_persistence_tables(db_path)
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT canonical_name, remaining_grams, remaining_units, storage_kind,
                   remaining_amortized_cost_inr, updated_at
            FROM pantry_carryover
            WHERE session_or_user_key = ?
              AND address_id_hash = ?
              AND week_index = ?
            ORDER BY canonical_name ASC
            """,
            (session_or_user_key, address_id_hash, int(week_index)),
        ).fetchall()
    return [dict(r) for r in rows]


def clear_pantry_carryover(
    db_path: Path,
    *,
    session_or_user_key: str,
    address_id_hash: str,
    week_index: int | None = None,
) -> int:
    """Delete carried-over pantry rows for a user/address (optionally scoped to one week)."""
    ensure_persistence_tables(db_path)
    with _connect(db_path) as conn:
        if week_index is None:
            cur = conn.execute(
                """
                DELETE FROM pantry_carryover
                WHERE session_or_user_key = ? AND address_id_hash = ?
                """,
                (session_or_user_key, address_id_hash),
            )
        else:
            cur = conn.execute(
                """
                DELETE FROM pantry_carryover
                WHERE session_or_user_key = ? AND address_id_hash = ? AND week_index = ?
                """,
                (session_or_user_key, address_id_hash, int(week_index)),
            )
        conn.commit()
        return cur.rowcount


# --- Redaction-Safe Telemetry ---

def parse_retry_after_ms(header_value: str | None) -> int | None:
    """Parse an HTTP Retry-After header (delta-seconds or HTTP-date) into milliseconds."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0, int(round(seconds * 1000)))
    except ValueError:
        pass
    try:
        target = email.utils.parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        delta_s = (target - datetime.now(timezone.utc)).total_seconds()
        return max(0, int(round(delta_s * 1000)))
    except Exception:
        return None


def _append_jsonl(jsonl_path: Path | None, record: dict[str, Any]) -> None:
    if not jsonl_path:
        return
    try:
        jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        with jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, separators=(",", ":")) + "\n")
    except Exception as exc:
        logger.debug("Telemetry JSONL write skipped: %s", redact_secrets(str(exc)))


def _safe_endpoint_label(endpoint_url: str) -> str:
    low = (endpoint_url or "").lower()
    if "/food" in low:
        return "swiggy_food"
    if "/im" in low:
        return "swiggy_im"
    if "/auth" in low:
        return "swiggy_auth"
    return "mcp_other"


def record_telemetry_event(
    db_path: Path,
    *,
    event_type: str,
    tier: str | None = None,
    role: str | None = None,
    reason: str | None = None,
    resolved: bool | None = None,
    latency_ms: float | None = None,
    status_code: int | None = None,
    retry_after_ms: int | None = None,
    endpoint: str | None = None,
    tool_name: str | None = None,
    cache_status: str | None = None,
    jsonl_path: Path | None = None,
    created_at: float | None = None,
) -> None:
    """Persist one structured, redacted telemetry event. Never raises."""
    ts = float(created_at) if created_at is not None else time.time()
    safe_reason = redact_secrets(reason)[:300] if reason else None
    safe_tier = redact_secrets(tier)[:80] if tier else None
    safe_role = redact_secrets(role)[:64] if role else None
    safe_endpoint = redact_secrets(endpoint)[:64] if endpoint else None
    safe_tool = redact_secrets(tool_name)[:64] if tool_name else None
    safe_cache = redact_secrets(cache_status)[:32] if cache_status else None
    resolved_int = None if resolved is None else (1 if resolved else 0)
    safe_latency = round(max(0.0, float(latency_ms)), 2) if latency_ms is not None else None

    record = {
        "event_type": event_type,
        "created_at": ts,
        "tier": safe_tier,
        "role": safe_role,
        "reason": safe_reason,
        "resolved": resolved,
        "latency_ms": safe_latency,
        "status_code": status_code,
        "retry_after_ms": retry_after_ms,
        "endpoint": safe_endpoint,
        "tool_name": safe_tool,
        "cache_status": safe_cache,
    }

    try:
        ensure_persistence_tables(db_path)
        with _connect(db_path) as conn:
            conn.execute(
                """
                INSERT INTO telemetry_events (
                    event_type, created_at, tier, role, reason, resolved,
                    latency_ms, status_code, retry_after_ms, endpoint,
                    tool_name, cache_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_type,
                    ts,
                    safe_tier,
                    safe_role,
                    safe_reason,
                    resolved_int,
                    safe_latency,
                    status_code,
                    retry_after_ms,
                    safe_endpoint,
                    safe_tool,
                    safe_cache,
                ),
            )
            conn.commit()
    except Exception as exc:
        logger.debug("Telemetry DB write skipped: %s", redact_secrets(str(exc)))

    _append_jsonl(jsonl_path, record)


def record_recovery_events(
    db_path: Path,
    events: Iterable[RecoveryEvent],
    *,
    latency_ms: float | None = None,
    jsonl_path: Path | None = None,
) -> None:
    """Record a batch of RecoveryEvent objects as redacted telemetry rows."""
    for ev in events:
        record_telemetry_event(
            db_path,
            event_type="recovery",
            tier=ev.tier,
            role=ev.role,
            reason=ev.reason,
            resolved=(ev.status != "dropped"),
            latency_ms=latency_ms,
            jsonl_path=jsonl_path,
        )


def record_mcp_response(
    db_path: Path,
    *,
    endpoint_url: str,
    tool_name: str,
    status_code: int,
    latency_ms: float,
    retry_after_ms: int | None = None,
    reason: str | None = None,
    jsonl_path: Path | None = None,
) -> None:
    """Record a redacted Swiggy MCP HTTP response event."""
    record_telemetry_event(
        db_path,
        event_type="mcp_response",
        status_code=int(status_code),
        retry_after_ms=retry_after_ms,
        endpoint=_safe_endpoint_label(endpoint_url),
        tool_name=tool_name,
        latency_ms=latency_ms,
        reason=reason,
        resolved=(status_code < 400),
        jsonl_path=jsonl_path,
    )


def record_ai_cache_event(
    db_path: Path,
    *,
    cache_status: str,
    latency_ms: float | None = None,
    reason: str | None = None,
    jsonl_path: Path | None = None,
) -> None:
    """Record an ai_recipe_cache outcome: 'hit', 'miss', or 'fallback'."""
    record_telemetry_event(
        db_path,
        event_type="ai_recipe_cache",
        cache_status=cache_status,
        latency_ms=latency_ms,
        reason=reason,
        resolved=(cache_status in {"hit", "miss"}),
        jsonl_path=jsonl_path,
    )


# --- Aggregate Planner Metrics ---

def compute_planner_metrics(db_path: Path, *, window_hours: float = 24.0) -> dict[str, Any]:
    """Compute aggregate-only planner telemetry metrics (zero PII or tokens)."""
    ensure_persistence_tables(db_path)
    safe_window = max(0.1, min(24.0 * 30.0, float(window_hours)))
    cutoff = time.time() - (safe_window * 3600.0)

    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        tier_rows = conn.execute(
            """
            SELECT COALESCE(tier, 'unknown') AS tier,
                   COUNT(*) AS total,
                   SUM(CASE WHEN resolved = 1 THEN 1 ELSE 0 END) AS resolved
            FROM telemetry_events
            WHERE event_type = 'recovery' AND created_at >= ?
            GROUP BY COALESCE(tier, 'unknown')
            ORDER BY tier ASC
            """,
            (cutoff,),
        ).fetchall()

        anchor_row = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN resolved = 0 THEN 1 ELSE 0 END) AS unresolved
            FROM telemetry_events
            WHERE event_type = 'recovery' AND role = 'core_anchor' AND created_at >= ?
            """,
            (cutoff,),
        ).fetchone()

        mcp_row = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status_code = 429 THEN 1 ELSE 0 END) AS count_429,
                   AVG(latency_ms) AS avg_latency_ms
            FROM telemetry_events
            WHERE event_type = 'mcp_response' AND created_at >= ?
            """,
            (cutoff,),
        ).fetchone()

        cache_rows = conn.execute(
            """
            SELECT COALESCE(cache_status, 'unknown') AS cache_status,
                   COUNT(*) AS cnt
            FROM telemetry_events
            WHERE event_type = 'ai_recipe_cache' AND created_at >= ?
            GROUP BY COALESCE(cache_status, 'unknown')
            """,
            (cutoff,),
        ).fetchall()

        pool_rows = conn.execute(
            """
            SELECT reason
            FROM telemetry_events
            WHERE event_type = 'recipe_pool' AND created_at >= ?
            """,
            (cutoff,),
        ).fetchall()

    recovery_total = 0
    hit_rates_by_tier: dict[str, dict[str, Any]] = {}
    for row in tier_rows:
        total = int(row["total"] or 0)
        resolved = int(row["resolved"] or 0)
        recovery_total += total
        hit_rates_by_tier[str(row["tier"])] = {
            "total": total,
            "resolved": resolved,
            "hit_rate": round(resolved / total, 4) if total > 0 else 0.0,
        }

    anchor_total = int((anchor_row["total"] if anchor_row else 0) or 0)
    anchor_unresolved = int((anchor_row["unresolved"] if anchor_row else 0) or 0)

    mcp_total = int((mcp_row["total"] if mcp_row else 0) or 0)
    mcp_429_count = int((mcp_row["count_429"] if mcp_row else 0) or 0)
    mcp_avg_latency = (
        round(float(mcp_row["avg_latency_ms"]), 2)
        if mcp_row and mcp_row["avg_latency_ms"] is not None
        else 0.0
    )

    cache_counts = {str(r["cache_status"]): int(r["cnt"] or 0) for r in cache_rows}
    hits = cache_counts.get("hit", 0)
    misses = cache_counts.get("miss", 0)
    fallbacks = cache_counts.get("fallback", 0)
    cache_lookups = hits + misses

    pool_metrics = {
        "pool_hit_count": 0,
        "pool_miss_count": 0,
        "pool_topup_slots": 0,
        "pool_evictions": 0,
    }
    for pr in pool_rows:
        text = str(pr["reason"] or "")
        for part in text.split(";"):
            if ":" not in part:
                continue
            k, v = part.split(":", 1)
            k = k.strip()
            if k in pool_metrics:
                try:
                    pool_metrics[k] += int(v.strip())
                except ValueError:
                    pass

    return {
        "window_hours": safe_window,
        "recovery_total": recovery_total,
        "recovery_hit_rates_by_tier": hit_rates_by_tier,
        "core_anchor_total": anchor_total,
        "core_anchor_unresolved": anchor_unresolved,
        "core_anchor_unresolved_rate": round(anchor_unresolved / anchor_total, 4) if anchor_total > 0 else 0.0,
        "mcp_total": mcp_total,
        "mcp_429_count": mcp_429_count,
        "mcp_avg_latency_ms": mcp_avg_latency,
        "ai_cache_hits": hits,
        "ai_cache_misses": misses,
        "ai_cache_fallbacks": fallbacks,
        "ai_cache_hit_ratio": round(hits / cache_lookups, 4) if cache_lookups > 0 else 0.0,
        **pool_metrics,
    }
