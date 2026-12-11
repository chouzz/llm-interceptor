"""FastAPI router for the Hermes llm-interceptor dashboard backend."""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import sqlite3
import sys
import threading
import time
from collections import Counter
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
_SCHEMA_LOCK = threading.Lock()


def _connect() -> sqlite3.Connection:
    global _schema_ready
    conn = cast(sqlite3.Connection, _storage.connect_plugin_db(row_factory=sqlite3.Row))
    if not _schema_ready:
        with _SCHEMA_LOCK:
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
        "payload_max_chars": os.getenv("HERMES_PLUGIN_PAYLOAD_MAX_CHARS") or "50000 (default)",
        "rows": int(row["cnt"] or 0) if row else 0,
        "db_bytes": int(page_count or 0) * int(page_size or 0),
        "dropped_pending": dropped_pending,
        "dropped_rows": dropped_rows,
        "hook_counts": hook_counts,
        "last_error": _storage.get_last_error(),
        "last_recorded_at": row["last_at"] if row else None,
        "statusbar_chip": _read_statusbar_chip_setting(),
    }


def _compact_title(text: str | None, max_len: int = 64) -> str | None:
    if not text:
        return None
    cleaned = " ".join(text.split())
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _extract_user_text_from_messages(messages: Any) -> str | None:
    if not isinstance(messages, list):
        return None
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str):
            return _compact_title(content)
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ]
            if parts:
                return _compact_title("\n".join(parts))
    return None


def _decode_json_string_or_prefix(rest: str, decoder: json.JSONDecoder) -> str | None:
    if not rest.startswith('"'):
        return None
    try:
        val, _ = decoder.raw_decode(rest)
        if isinstance(val, str):
            return _compact_title(val)
    except Exception:
        raw_slice = rest[1:256]
        raw_slice = raw_slice.replace("\\n", " ").replace('\\"', '"')
        return _compact_title(raw_slice)
    return None


def _scan_user_snippet(text: str) -> str | None:
    """Scan partial JSON text for the first user message (string or text-block list)."""
    decoder = json.JSONDecoder()
    pos = 0
    while True:
        idx = text.find('"role": "user"', pos)
        alt = text.find('"role":"user"', pos)
        if idx == -1 or (alt != -1 and alt < idx):
            idx = alt
        if idx == -1:
            return None

        next_role = text.find('"role":', idx + 10)
        search_end = next_role if next_role != -1 else len(text)
        content_key = text.find('"content":', idx, search_end)
        if content_key == -1:
            pos = idx + 12
            continue

        rest = text[content_key + len('"content":') :].lstrip()
        if rest.startswith('"'):
            snippet = _decode_json_string_or_prefix(rest, decoder)
            if snippet:
                return snippet
        elif rest.startswith("["):
            array_region = text[content_key + len('"content":') : search_end]
            text_key = array_region.find('"text":')
            if text_key != -1:
                text_rest = array_region[text_key + len('"text":') :].lstrip()
                snippet = _decode_json_string_or_prefix(text_rest, decoder)
                if snippet:
                    return snippet
        pos = idx + 12


def _extract_first_user_snippet(raw_request_json: str | None) -> str | None:
    if not raw_request_json:
        return None
    try:
        parsed = json.loads(raw_request_json)
    except Exception:
        return _scan_user_snippet(raw_request_json)

    if isinstance(parsed, dict):
        observer = parsed.get("_hermes_observer")
        if isinstance(observer, dict):
            snippet = _extract_user_text_from_messages(observer.get("messages"))
            if snippet:
                return snippet

        body = parsed.get("body") if isinstance(parsed.get("body"), dict) else parsed
        if isinstance(body, dict):
            snippet = _extract_user_text_from_messages(body.get("messages") or body.get("input"))
            if snippet:
                return snippet
            if isinstance(body.get("input"), str):
                return _compact_title(body["input"])

        if parsed.get("_truncated") is True and isinstance(parsed.get("preview"), str):
            return _scan_user_snippet(parsed["preview"])
        if (
            isinstance(body, dict)
            and body.get("_truncated") is True
            and isinstance(body.get("preview"), str)
        ):
            return _scan_user_snippet(body["preview"])
    return None


_HERMES_TITLE_RECHECK_SEC = 120.0
_FALLBACK_TITLE_RECHECK_SEC = 20.0
_TOP_RECHECK_LIMIT = 30


def _read_hermes_session_titles(target_ids: set[str]) -> dict[str, str]:
    """Read session titles from Hermes state.db using O(N) indexed primary-key lookups."""
    if not target_ids:
        return {}
    try:
        from persistence_assembly import open_persistence_reader, profile_scope
    except Exception:
        return {}

    titles: dict[str, str] = {}
    try:
        with open_persistence_reader(profile_scope().profile_dir) as store:
            for sid in target_ids:
                raw_title = store.sessions.get_title(sid)
                title = _compact_title(str(raw_title) if raw_title else None)
                if title:
                    titles[sid] = title
    except Exception:
        logger.debug("failed to read session titles from Hermes store", exc_info=True)
    return titles


def _resolve_session_titles(conn: sqlite3.Connection, session_ids: list[str]) -> dict[str, str]:
    if not session_ids:
        return {}

    now = time.time()
    cached: dict[str, tuple[str | None, int, float]] = {}
    chunk_size = 200
    for i in range(0, len(session_ids), chunk_size):
        chunk = session_ids[i : i + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT session_id, title, is_hermes_title, updated_at "
            f"FROM session_titles WHERE session_id IN ({placeholders})",
            chunk,
        ).fetchall()
        for row in rows:
            cached[str(row["session_id"])] = (
                row["title"],
                int(row["is_hermes_title"] or 0),
                float(row["updated_at"] or 0.0),
            )

    hermes_check_ids: set[str] = set()
    for idx, sid in enumerate(session_ids):
        if not sid:
            continue
        entry = cached.get(sid)
        if entry is None:
            hermes_check_ids.add(sid)
            continue
        _, is_hermes, updated_at = entry
        age = now - updated_at
        if is_hermes == 0 and age >= _FALLBACK_TITLE_RECHECK_SEC:
            hermes_check_ids.add(sid)
        elif is_hermes == 1 and idx < _TOP_RECHECK_LIMIT and age >= _HERMES_TITLE_RECHECK_SEC:
            hermes_check_ids.add(sid)

    titles: dict[str, str] = {}
    for sid, (title, _, _) in cached.items():
        if title:
            titles[sid] = title

    to_persist: list[tuple[str, str | None, int, float]] = []
    if hermes_check_ids:
        hermes_titles = _read_hermes_session_titles(hermes_check_ids)
        for sid, htitle in hermes_titles.items():
            titles[sid] = htitle
            to_persist.append((sid, htitle, 1, now))
        for sid in hermes_check_ids - set(hermes_titles):
            if sid in cached:
                old_title, _, _ = cached[sid]
                if old_title is not None:
                    # Preserve existing fallback snippet while refreshing its check timestamp
                    to_persist.append((sid, old_title, 0, now))

    need_snippet = [
        sid
        for sid in session_ids
        if sid and sid not in titles and (sid not in cached or sid in hermes_check_ids)
    ]
    if need_snippet:
        found_sids: set[str] = set()
        for i in range(0, len(need_snippet), chunk_size):
            chunk = need_snippet[i : i + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"""
                SELECT session_id, request_json
                FROM requests
                WHERE id IN (
                    SELECT MIN(id) FROM requests
                    WHERE session_id IN ({placeholders})
                    GROUP BY session_id
                )
                """,
                chunk,
            ).fetchall()
            for row in rows:
                sid = str(row["session_id"])
                found_sids.add(sid)
                snippet = _extract_first_user_snippet(row["request_json"])
                if snippet:
                    titles[sid] = snippet
                to_persist.append((sid, snippet, 0, now))
        for sid in need_snippet:
            if sid not in found_sids:
                to_persist.append((sid, None, 0, now))

    if to_persist:
        try:
            with conn:
                conn.executemany(
                    "INSERT INTO session_titles (session_id, title, is_hermes_title, updated_at) "
                    "SELECT v.sid, v.title, v.is_h, v.ts "
                    "FROM (SELECT ? AS sid, ? AS title, ? AS is_h, ? AS ts) AS v "
                    "WHERE EXISTS (SELECT 1 FROM requests r WHERE r.session_id = v.sid) "
                    "ON CONFLICT(session_id) DO UPDATE SET "
                    "title = excluded.title, "
                    "is_hermes_title = excluded.is_hermes_title, "
                    "updated_at = excluded.updated_at",
                    to_persist,
                )
        except sqlite3.OperationalError:
            logger.debug("failed to persist session_titles cache", exc_info=True)

    return titles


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
        session_ids = [str(r["session_id"]) for r in rows if r["session_id"]]
        titles = _resolve_session_titles(conn, session_ids)
    finally:
        conn.close()

    sessions = []
    for r in rows:
        models_csv = r["models_csv"] or ""
        models = sorted({m for m in models_csv.split(",") if m})
        sid = r["session_id"]
        sessions.append(
            {
                "session_id": sid,
                "title": titles.get(sid),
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


def _backfill_tool_call_summaries(conn: sqlite3.Connection, items: list[dict[str, Any]]) -> None:
    """Populate last tool name/args for legacy rows where assistant_tool_call_count > 0."""
    pending_ids = [
        int(item["id"])
        for item in items
        if item.get("assistant_tool_name") is None
        and int(item.get("assistant_tool_call_count") or 0) > 0
    ]
    if not pending_ids:
        return
    placeholders = ",".join("?" for _ in pending_ids)
    rows = conn.execute(
        f"SELECT id, response_json FROM requests WHERE id IN ({placeholders})",
        pending_ids,
    ).fetchall()
    extracted: dict[int, tuple[str | None, str | None]] = {}
    updates: list[tuple[str, str | None, int]] = []
    for row in rows:
        row_id = int(row["id"])
        name, args = _storage.extract_last_tool_call(row["response_json"])
        extracted[row_id] = (name, args)
        updates.append((name or "", args if name else None, row_id))
    for item in items:
        row_id = int(item["id"])
        if row_id in extracted:
            item["assistant_tool_name"], item["assistant_tool_args"] = extracted[row_id]
    if updates:
        try:
            with conn:
                conn.executemany(
                    "UPDATE requests SET assistant_tool_name = ?, assistant_tool_args = ? "
                    "WHERE id = ? AND assistant_tool_name IS NULL",
                    updates,
                )
        except sqlite3.OperationalError:
            logger.debug("failed to backfill assistant_tool_name cache", exc_info=True)


_BACKFILL_BATCH_SIZE = 20


def _backfill_session_tool_names(conn: sqlite3.Connection, session_id: str) -> None:
    """Populate assistant_tool_names JSON arrays for legacy rows in bounded batches."""
    while True:
        rows = conn.execute(
            """
            SELECT id, response_json, assistant_tool_name
            FROM requests
            WHERE session_id = ?
              AND assistant_tool_names IS NULL
              AND (
                COALESCE(assistant_tool_call_count, 0) > 0
                OR NULLIF(assistant_tool_name, '') IS NOT NULL
              )
            ORDER BY id ASC
            LIMIT ?
            """,
            (session_id, _BACKFILL_BATCH_SIZE),
        ).fetchall()
        if not rows:
            return
        updates: list[tuple[str, int]] = []
        for row in rows:
            names = _storage.extract_tool_call_names(row["response_json"])
            if not names:
                fallback_name = row["assistant_tool_name"]
                if isinstance(fallback_name, str) and fallback_name.strip():
                    names = [fallback_name.strip()]
            updates.append((json.dumps(names, ensure_ascii=False), int(row["id"])))
        try:
            with conn:
                conn.executemany(
                    "UPDATE requests SET assistant_tool_names = ? "
                    "WHERE id = ? AND assistant_tool_names IS NULL",
                    updates,
                )
        except sqlite3.OperationalError:
            logger.debug("failed to backfill assistant_tool_names cache", exc_info=True)
            return


def _get_session_tool_counts(conn: sqlite3.Connection, session_id: str) -> list[dict[str, Any]]:
    """Return per-tool call counts for a session, sorted by count descending."""
    rows = conn.execute(
        """
        SELECT assistant_tool_names, assistant_tool_name
        FROM requests
        WHERE session_id = ?
          AND (
            (
              assistant_tool_names IS NOT NULL
              AND assistant_tool_names != ''
              AND assistant_tool_names != '[]'
            )
            OR COALESCE(assistant_tool_call_count, 0) > 0
            OR NULLIF(assistant_tool_name, '') IS NOT NULL
          )
        """,
        (session_id,),
    ).fetchall()
    counts: Counter[str] = Counter()
    for row in rows:
        raw_names = row["assistant_tool_names"]
        parsed: Any = None
        if isinstance(raw_names, str) and raw_names:
            try:
                parsed = json.loads(raw_names)
            except Exception:
                parsed = None
        if isinstance(parsed, list):
            for name in parsed:
                if isinstance(name, str) and name.strip():
                    counts[name.strip()] += 1
        else:
            fallback_name = row["assistant_tool_name"]
            if isinstance(fallback_name, str) and fallback_name.strip():
                counts[fallback_name.strip()] += 1
    return [
        {"name": name, "count": count}
        for name, count in sorted(
            counts.items(), key=lambda item: (-item[1], item[0].lower(), item[0])
        )
    ]


@router.get("/requests")
def get_requests(
    session_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    before_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return lightweight request rows for a session using keyset pagination."""
    if not session_id or not session_id.strip():
        raise HTTPException(status_code=400, detail="session_id is required")
    if status is not None and status != "" and status not in {"ok", "error"}:
        raise HTTPException(status_code=400, detail="status must be 'ok' or 'error'")

    clean_tool = tool_name.strip() if tool_name and tool_name.strip() else None

    clauses = ["session_id = ?"]
    params: list[Any] = [session_id]
    if before_id is not None:
        clauses.append("id < ?")
        params.append(before_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if clean_tool is not None:
        clauses.append(
            "("
            "(requests.assistant_tool_names IS NOT NULL AND requests.assistant_tool_names != '' "
            "AND EXISTS (SELECT 1 FROM json_each(requests.assistant_tool_names) WHERE value = ?)) "
            "OR ((requests.assistant_tool_names IS NULL OR requests.assistant_tool_names = '') "
            "AND requests.assistant_tool_name = ?)"
            ")"
        )
        params.extend([clean_tool, clean_tool])
    if q and q.strip():
        pat = f"%{_escape_like(q.strip())}%"
        clauses.append(
            "(model LIKE ? ESCAPE '\\' OR response_model LIKE ? ESCAPE '\\' "
            "OR api_request_id LIKE ? ESCAPE '\\' OR provider LIKE ? ESCAPE '\\')"
        )
        params.extend([pat, pat, pat, pat])

    has_filters = bool(status or clean_tool or (q and q.strip()))
    seq_expr = (
        "(SELECT COUNT(*) FROM requests r2 "
        "WHERE r2.session_id = requests.session_id AND r2.id <= requests.id) AS session_seq, "
        if has_filters
        else ""
    )
    sql = (
        f"SELECT {seq_expr}{_storage.LIGHTWEIGHT_COLUMNS} FROM requests "
        f"WHERE {' AND '.join(clauses)} "
        "ORDER BY id DESC LIMIT ?"
    )
    params.append(limit + 1)

    conn = _connect()
    try:
        _backfill_session_tool_names(conn, session_id)
        total_row = conn.execute(
            "SELECT COUNT(*) FROM requests WHERE session_id = ?", (session_id,)
        ).fetchone()
        total_count = int(total_row[0] or 0) if total_row else 0
        tool_counts = _get_session_tool_counts(conn, session_id)
        rows = conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        items = [dict(r) for r in rows[:limit]]
        if items and not has_filters:
            if before_id is None:
                top_seq = total_count
            else:
                top_row = conn.execute(
                    "SELECT COUNT(*) FROM requests WHERE session_id = ? AND id <= ?",
                    (session_id, items[0]["id"]),
                ).fetchone()
                top_seq = int(top_row[0] or 0) if top_row else len(items)
            for idx, item in enumerate(items):
                item["session_seq"] = max(1, top_seq - idx)
        _backfill_tool_call_summaries(conn, items)
        for item in items:
            if not item.get("assistant_tool_name"):
                item["assistant_tool_name"] = None
                item["assistant_tool_args"] = None
    finally:
        conn.close()

    return {
        "requests": items,
        "has_more": has_more,
        "total_count": total_count,
        "tool_counts": tool_counts,
    }


@router.get("/requests/{request_id}")
def get_request_detail(request_id: int) -> dict[str, Any]:
    """Return a full request row with parsed JSON payload columns."""
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Request not found")
        seq_row = conn.execute(
            "SELECT COUNT(*) FROM requests WHERE session_id = ? AND id <= ?",
            (row["session_id"], request_id),
        ).fetchone()
    finally:
        conn.close()

    detail = dict(row)
    detail["session_seq"] = max(1, int(seq_row[0] or 0)) if seq_row else 1
    if not detail.get("assistant_tool_name"):
        detail["assistant_tool_name"] = None
        detail["assistant_tool_args"] = None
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
                sid = session_id.strip()
                cur = conn.execute("DELETE FROM requests WHERE session_id = ?", (sid,))
                conn.execute("DELETE FROM session_titles WHERE session_id = ?", (sid,))
            else:
                cur = conn.execute("DELETE FROM requests")
                conn.execute("DELETE FROM session_titles")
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
