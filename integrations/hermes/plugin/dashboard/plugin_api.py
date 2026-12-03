"""FastAPI router for the Hermes llm-interceptor dashboard backend."""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Query


def _load_storage() -> Any:
    try:
        from plugin import storage as pkg_storage

        return pkg_storage
    except ImportError:
        storage_path = Path(__file__).resolve().parent.parent / "storage.py"
        mod_name = "llm_interceptor_hermes_storage"
        if mod_name in sys.modules:
            return sys.modules[mod_name]
        spec = importlib.util.spec_from_file_location(mod_name, storage_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Cannot load storage module from {storage_path}") from None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        return mod


_storage = _load_storage()
_storage.configure_plugin_logging()
logger = logging.getLogger(_storage.PLUGIN_ID)

router = APIRouter()

_WINDOW_SECONDS: dict[str, float] = {
    "24h": 86400.0,
    "7d": 7 * 86400.0,
    "30d": 30 * 86400.0,
}

_AGGREGATE_METRICS_SQL = """
  COUNT(*) AS requests,
  SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS errors,
  SUM(COALESCE(input_tokens, 0)) AS input_tokens,
  SUM(COALESCE(output_tokens, 0)) AS output_tokens,
  AVG(CASE WHEN status = 'ok' THEN duration_ms ELSE NULL END) AS avg_duration_ms
"""

_schema_ready = False


def _connect() -> sqlite3.Connection:
    global _schema_ready
    conn = cast(sqlite3.Connection, _storage.connect_plugin_db(row_factory=sqlite3.Row))
    if not _schema_ready:
        _storage.ensure_schema(conn)
        _schema_ready = True
    return conn


def _read_statusbar_chip_setting() -> bool:
    try:
        from hermes_cli.config import load_config

        cfg = load_config() or {}
        entries = (cfg.get("plugins") or {}).get("entries") or {}
        settings = (entries.get(_storage.PLUGIN_ID) or {}).get("settings") or {}
        if "statusbar_chip" in settings:
            return bool(settings["statusbar_chip"])
    except Exception:
        logger.debug("failed to read statusbar_chip setting", exc_info=True)
    return True


def _decode_json_field(raw: str | None) -> Any:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return {"__parse_error": True, "raw": raw}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _row_to_aggregate(row: sqlite3.Row | None) -> dict[str, Any]:
    if row is None:
        return {
            "requests": 0,
            "errors": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "avg_duration_ms": None,
        }
    return {
        "requests": int(row["requests"] or 0),
        "errors": int(row["errors"] or 0),
        "input_tokens": int(row["input_tokens"] or 0),
        "output_tokens": int(row["output_tokens"] or 0),
        "avg_duration_ms": float(row["avg_duration_ms"])
        if row["avg_duration_ms"] is not None
        else None,
    }


@router.get("/health")
def get_health() -> dict[str, Any]:
    """Return plugin health, paths, hook activity, drop counters, and last error."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt, MAX(recorded_at) AS last_at FROM requests"
        ).fetchone()
        page_count = conn.execute("PRAGMA page_count").fetchone()[0]
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        dropped_pending, dropped_rows = _storage.read_drop_counts(conn)
        hook_counts = _storage.read_hook_counts(conn)
    finally:
        conn.close()

    paths = _storage.resolve_plugin_paths()
    return {
        "ok": True,
        "version": _storage.PLUGIN_VERSION,
        "pid": os.getpid(),
        "data_dir": paths["data_dir"],
        "db_path": paths["db_path"],
        "log_path": paths["log_path"],
        "rows": int(row["cnt"] or 0) if row else 0,
        "db_bytes": int(page_count or 0) * int(page_size or 0),
        "dropped_pending": dropped_pending,
        "dropped_rows": dropped_rows,
        "hook_counts": hook_counts,
        "last_error": _storage.get_last_error(),
        "last_recorded_at": row["last_at"] if row else None,
        "statusbar_chip": _read_statusbar_chip_setting(),
    }


@router.get("/sessions")
def get_sessions(limit: int = Query(default=200, ge=1, le=1000)) -> dict[str, Any]:
    """Return session summaries ordered by most recent request timestamp."""
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT
              session_id,
              MAX(NULLIF(platform, '')) AS platform,
              GROUP_CONCAT(DISTINCT NULLIF(model, '')) AS models_csv,
              COUNT(*) AS request_count,
              SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_count,
              SUM(COALESCE(input_tokens, 0)) AS input_tokens,
              SUM(COALESCE(output_tokens, 0)) AS output_tokens,
              MIN(recorded_at) AS first_at,
              MAX(recorded_at) AS last_at
            FROM requests
            GROUP BY session_id
            ORDER BY last_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    sessions = []
    for r in rows:
        models_csv = r["models_csv"] or ""
        models = sorted({m for m in models_csv.split(",") if m})
        sessions.append(
            {
                "session_id": r["session_id"],
                "platform": r["platform"],
                "models": models,
                "request_count": int(r["request_count"] or 0),
                "error_count": int(r["error_count"] or 0),
                "input_tokens": int(r["input_tokens"] or 0),
                "output_tokens": int(r["output_tokens"] or 0),
                "first_at": r["first_at"],
                "last_at": r["last_at"],
            }
        )
    return {"sessions": sessions}


@router.get("/requests")
def get_requests(
    session_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    before_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return lightweight request rows for a session using keyset pagination."""
    if not session_id or not session_id.strip():
        raise HTTPException(status_code=400, detail="session_id is required")
    if status is not None and status != "" and status not in {"ok", "error"}:
        raise HTTPException(status_code=400, detail="status must be 'ok' or 'error'")

    clauses = ["session_id = ?"]
    params: list[Any] = [session_id]
    if before_id is not None:
        clauses.append("id < ?")
        params.append(before_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if q and q.strip():
        pat = f"%{_escape_like(q.strip())}%"
        clauses.append(
            "(model LIKE ? ESCAPE '\\' OR response_model LIKE ? ESCAPE '\\' "
            "OR api_request_id LIKE ? ESCAPE '\\' OR provider LIKE ? ESCAPE '\\')"
        )
        params.extend([pat, pat, pat, pat])

    sql = (
        f"SELECT {_storage.LIGHTWEIGHT_COLUMNS} FROM requests "
        f"WHERE {' AND '.join(clauses)} "
        "ORDER BY id DESC LIMIT ?"
    )
    params.append(limit + 1)

    conn = _connect()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    has_more = len(rows) > limit
    items = [dict(r) for r in rows[:limit]]
    return {"requests": items, "has_more": has_more}


@router.get("/requests/{request_id}")
def get_request_detail(request_id: int) -> dict[str, Any]:
    """Return a full request row with parsed JSON payload columns."""
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
    finally:
        conn.close()

    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")

    detail = dict(row)
    for col in ("error_json", "usage_json", "request_json", "response_json"):
        detail[col] = _decode_json_field(detail.get(col))
    return detail


@router.get("/stats")
def get_stats(window: str = Query(default="24h")) -> dict[str, Any]:
    """Return aggregated request, token, and latency statistics over a time window."""
    seconds = _WINDOW_SECONDS.get(window)
    if seconds is None:
        raise HTTPException(status_code=400, detail="window must be 24h, 7d, or 30d")

    since = time.time() - seconds
    conn = _connect()
    try:
        tot = conn.execute(
            f"SELECT {_AGGREGATE_METRICS_SQL} FROM requests WHERE recorded_at >= ?",
            (since,),
        ).fetchone()
        by_model_rows = conn.execute(
            f"""
            SELECT
              COALESCE(NULLIF(model, ''), 'unknown') AS model,
              {_AGGREGATE_METRICS_SQL}
            FROM requests
            WHERE recorded_at >= ?
            GROUP BY COALESCE(NULLIF(model, ''), 'unknown')
            ORDER BY requests DESC
            """,
            (since,),
        ).fetchall()
    finally:
        conn.close()

    return {
        "window": window,
        "since": since,
        "totals": _row_to_aggregate(tot),
        "by_model": [{"model": r["model"], **_row_to_aggregate(r)} for r in by_model_rows],
    }


@router.delete("/data")
def delete_data(session_id: str | None = Query(default=None)) -> dict[str, int]:
    """Delete recorded requests for one session or the entire database."""
    conn = _connect()
    try:
        with conn:
            if session_id and session_id.strip():
                cur = conn.execute(
                    "DELETE FROM requests WHERE session_id = ?", (session_id.strip(),)
                )
            else:
                cur = conn.execute("DELETE FROM requests")
            deleted = max(0, int(cur.rowcount or 0))
    finally:
        conn.close()

    if deleted > 0:
        _storage.broadcast_event("data.pruned", {"deleted": deleted})
    return {"deleted": deleted}


@router.get("/diagnostics")
def get_diagnostics(lines: int = Query(default=80, ge=1, le=500)) -> dict[str, Any]:
    """Return full health snapshot plus the tail of the plugin log file."""
    health = get_health()
    log_tail = _storage.read_log_tail(health["log_path"], lines=lines)
    return {
        "health": health,
        "log_tail": log_tail,
    }
