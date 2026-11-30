"""FastAPI router for the Hermes llm-inspector dashboard backend."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger("llm-inspector")

PLUGIN_ID = "llm-inspector"
PLUGIN_VERSION = "0.1.0"

router = APIRouter()

_WINDOW_SECONDS: dict[str, float] = {
    "24h": 86400.0,
    "7d": 7 * 86400.0,
    "30d": 30 * 86400.0,
}

_DDL = """
CREATE TABLE IF NOT EXISTS requests (
  id                        INTEGER PRIMARY KEY AUTOINCREMENT,
  api_request_id            TEXT NOT NULL UNIQUE,
  session_id                TEXT NOT NULL,
  turn_id                   TEXT,
  task_id                   TEXT,
  platform                  TEXT,
  provider                  TEXT,
  model                     TEXT,
  response_model            TEXT,
  base_url                  TEXT,
  api_mode                  TEXT,
  status                    TEXT NOT NULL DEFAULT 'ok',
  started_at                REAL,
  ended_at                  REAL,
  first_chunk_at            REAL,
  duration_ms               REAL,
  finish_reason             TEXT,
  status_code               INTEGER,
  retry_count               INTEGER,
  error_json                TEXT,
  usage_json                TEXT,
  input_tokens              INTEGER,
  output_tokens             INTEGER,
  approx_input_tokens       INTEGER,
  message_count             INTEGER,
  tool_count                INTEGER,
  api_call_count            INTEGER,
  assistant_tool_call_count INTEGER,
  assistant_content_chars   INTEGER,
  is_auxiliary              INTEGER NOT NULL DEFAULT 0,
  aux_task                  TEXT,
  request_json              TEXT,
  response_json             TEXT,
  recorded_at               REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_req_session  ON requests(session_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_req_recorded ON requests(recorded_at DESC);
"""

_LIGHTWEIGHT_COLUMNS = (
    "id, api_request_id, session_id, turn_id, task_id, platform, provider, "
    "model, response_model, api_mode, status, started_at, ended_at, first_chunk_at, "
    "duration_ms, finish_reason, status_code, retry_count, input_tokens, output_tokens, "
    "approx_input_tokens, message_count, tool_count, api_call_count, "
    "assistant_tool_call_count, assistant_content_chars, is_auxiliary, aux_task, recorded_at"
)


def _connect() -> sqlite3.Connection:
    from plugins.plugin_storage import plugin_db

    conn = cast(sqlite3.Connection, plugin_db(PLUGIN_ID))
    conn.execute("PRAGMA busy_timeout=3000")
    conn.row_factory = sqlite3.Row
    conn.executescript(_DDL)
    return conn


def _read_statusbar_chip_setting() -> bool:
    try:
        from hermes_cli.config import load_config

        cfg = load_config() or {}
        entries = (cfg.get("plugins") or {}).get("entries") or {}
        settings = (entries.get(PLUGIN_ID) or {}).get("settings") or {}
        if "statusbar_chip" in settings:
            return bool(settings["statusbar_chip"])
    except Exception:
        pass
    return True


def _recorder_drop_counts() -> tuple[int, int]:
    try:
        import sys

        for mod in list(sys.modules.values()):
            if getattr(mod, "_PLUGIN_MARKER", None) != PLUGIN_ID:
                continue
            getter = getattr(mod, "get_recorder", None)
            if callable(getter):
                rec = getter()
                if rec is not None:
                    return (
                        int(getattr(rec, "_dropped_pending", 0)),
                        int(getattr(rec, "_dropped_rows", 0)),
                    )
    except Exception:
        pass
    return (0, 0)


def _decode_json_field(raw: str | None) -> Any:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return {"__parse_error": True, "raw": raw}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _broadcast_pruned(deleted: int) -> None:
    if deleted <= 0:
        return
    try:
        from hermes_cli.plugin_events import broadcast_plugin_event

        broadcast_plugin_event(PLUGIN_ID, "data.pruned", {"deleted": deleted})
    except Exception:
        logger.debug("data.pruned broadcast skipped")


@router.get("/health")
def get_health() -> dict[str, Any]:
    """Return plugin health, storage size, row count, and drop counters."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt, MAX(recorded_at) AS last_at FROM requests"
        ).fetchone()
        page_count = conn.execute("PRAGMA page_count").fetchone()[0]
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    finally:
        conn.close()

    dropped_pending, dropped_rows = _recorder_drop_counts()
    return {
        "ok": True,
        "version": PLUGIN_VERSION,
        "rows": int(row["cnt"] or 0) if row else 0,
        "db_bytes": int(page_count or 0) * int(page_size or 0),
        "dropped_pending": dropped_pending,
        "dropped_rows": dropped_rows,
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
        f"SELECT {_LIGHTWEIGHT_COLUMNS} FROM requests "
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
            """
            SELECT
              COUNT(*) AS requests,
              SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS errors,
              SUM(COALESCE(input_tokens, 0)) AS input_tokens,
              SUM(COALESCE(output_tokens, 0)) AS output_tokens,
              AVG(CASE WHEN status = 'ok' THEN duration_ms ELSE NULL END) AS avg_duration_ms
            FROM requests
            WHERE recorded_at >= ?
            """,
            (since,),
        ).fetchone()
        by_model_rows = conn.execute(
            """
            SELECT
              COALESCE(NULLIF(model, ''), 'unknown') AS model,
              COUNT(*) AS requests,
              SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS errors,
              SUM(COALESCE(input_tokens, 0)) AS input_tokens,
              SUM(COALESCE(output_tokens, 0)) AS output_tokens,
              AVG(CASE WHEN status = 'ok' THEN duration_ms ELSE NULL END) AS avg_duration_ms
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
        "totals": {
            "requests": int(tot["requests"] or 0) if tot else 0,
            "errors": int(tot["errors"] or 0) if tot else 0,
            "input_tokens": int(tot["input_tokens"] or 0) if tot else 0,
            "output_tokens": int(tot["output_tokens"] or 0) if tot else 0,
            "avg_duration_ms": float(tot["avg_duration_ms"])
            if tot and tot["avg_duration_ms"] is not None
            else None,
        },
        "by_model": [
            {
                "model": r["model"],
                "requests": int(r["requests"] or 0),
                "errors": int(r["errors"] or 0),
                "input_tokens": int(r["input_tokens"] or 0),
                "output_tokens": int(r["output_tokens"] or 0),
                "avg_duration_ms": float(r["avg_duration_ms"])
                if r["avg_duration_ms"] is not None
                else None,
            }
            for r in by_model_rows
        ],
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

    _broadcast_pruned(deleted)
    return {"deleted": deleted}
