"""Shared SQLite schema, typed row model, logging, and plugin storage helpers."""

from __future__ import annotations

import logging
import logging.handlers
import sqlite3
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

logger = logging.getLogger("llm-interceptor")

PLUGIN_ID = "llm-interceptor"
PLUGIN_VERSION = "0.1.0"
LOG_FILENAME = "plugin.log"
LOG_MAX_BYTES = 512 * 1024
LOG_BACKUP_COUNT = 2

HOOK_NAMES: tuple[str, ...] = (
    "pre_api_request",
    "post_api_request",
    "api_request_error",
    "pre_auxiliary_call",
    "post_auxiliary_call",
)

_ERROR_LOCK = threading.Lock()
_LAST_ERROR: str | None = None

COLUMNS: tuple[str, ...] = (
    "api_request_id",
    "session_id",
    "turn_id",
    "task_id",
    "platform",
    "provider",
    "model",
    "response_model",
    "base_url",
    "api_mode",
    "status",
    "started_at",
    "ended_at",
    "first_chunk_at",
    "duration_ms",
    "finish_reason",
    "status_code",
    "retry_count",
    "error_json",
    "usage_json",
    "input_tokens",
    "output_tokens",
    "approx_input_tokens",
    "message_count",
    "tool_count",
    "api_call_count",
    "assistant_tool_call_count",
    "assistant_content_chars",
    "is_auxiliary",
    "aux_task",
    "request_json",
    "response_json",
    "recorded_at",
)

LIGHTWEIGHT_COLUMNS = (
    "id, api_request_id, session_id, turn_id, task_id, platform, provider, "
    "model, response_model, api_mode, status, started_at, ended_at, first_chunk_at, "
    "duration_ms, finish_reason, status_code, retry_count, input_tokens, output_tokens, "
    "approx_input_tokens, message_count, tool_count, api_call_count, "
    "assistant_tool_call_count, assistant_content_chars, is_auxiliary, aux_task, recorded_at"
)

DDL = """
CREATE TABLE IF NOT EXISTS requests (
  id                        INTEGER PRIMARY KEY AUTOINCREMENT,
  api_request_id            TEXT NOT NULL,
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
  retry_count               INTEGER NOT NULL DEFAULT 0,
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
  recorded_at               REAL NOT NULL,
  UNIQUE(api_request_id, retry_count)
);
CREATE INDEX IF NOT EXISTS idx_req_session         ON requests(session_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_req_recorded        ON requests(recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_req_session_summary ON requests(
  session_id, recorded_at, platform, model, status, input_tokens, output_tokens
);

CREATE TABLE IF NOT EXISTS session_titles (
  session_id      TEXT PRIMARY KEY,
  title           TEXT,
  is_hermes_title INTEGER NOT NULL DEFAULT 0,
  updated_at      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS recorder_meta (
  key   TEXT PRIMARY KEY,
  value INTEGER NOT NULL DEFAULT 0
);
"""

_UPDATE_COLS = [c for c in COLUMNS if c not in {"api_request_id", "retry_count"}]
UPSERT_SQL = (
    f"INSERT INTO requests ({', '.join(COLUMNS)}) "
    f"VALUES ({', '.join(':' + c for c in COLUMNS)}) "
    "ON CONFLICT(api_request_id, retry_count) DO UPDATE SET "
    + ", ".join(f"{c} = excluded.{c}" for c in _UPDATE_COLS)
)


@dataclass
class RequestRecord:
    """In-memory captured attempt waiting to be serialized and flushed to SQLite."""

    api_request_id: str
    session_id: str = ""
    turn_id: str | None = None
    task_id: str | None = None
    platform: str | None = None
    provider: str | None = None
    model: str | None = None
    response_model: str | None = None
    base_url: str | None = None
    api_mode: str | None = None
    status: str = "ok"
    started_at: float | None = None
    ended_at: float | None = None
    first_chunk_at: float | None = None
    duration_ms: float | None = None
    finish_reason: str | None = None
    status_code: int | None = None
    retry_count: int = 0
    error: Any = None
    usage: Any = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    approx_input_tokens: int | None = None
    message_count: int | None = None
    tool_count: int | None = None
    api_call_count: int | None = None
    assistant_tool_call_count: int | None = None
    assistant_content_chars: int | None = None
    is_auxiliary: int = 0
    aux_task: str | None = None
    request: Any = None
    response: Any = None
    recorded_at: float | None = None
    flush_attempts: int = 0
    # Transient untruncated observer passthroughs (serialized in background writer thread)
    system_prompt: Any = None
    request_messages: Any = None
    assistant_message: Any = None


def record_last_error(message: str) -> None:
    """Record the latest plugin runtime error in memory for diagnostics."""
    global _LAST_ERROR
    with _ERROR_LOCK:
        _LAST_ERROR = message


def get_last_error() -> str | None:
    """Return the latest in-process plugin runtime error, if any."""
    with _ERROR_LOCK:
        return _LAST_ERROR


def resolve_plugin_paths() -> dict[str, str]:
    """Resolve the plugin's data directory, SQLite path, and log file path."""
    try:
        from plugins.plugin_storage import plugin_data_dir

        data_dir = Path(plugin_data_dir(PLUGIN_ID))
    except Exception:
        return {"data_dir": "", "db_path": "", "log_path": ""}
    return {
        "data_dir": str(data_dir),
        "db_path": str(data_dir / "data.db"),
        "log_path": str(data_dir / LOG_FILENAME),
    }


def configure_plugin_logging(log_path: Path | None = None) -> Path | None:
    """Attach a rotating file handler to the plugin logger (idempotent, fail-open)."""
    try:
        target = log_path
        if target is None:
            resolved = resolve_plugin_paths().get("log_path")
            if not resolved:
                return None
            target = Path(resolved)
        target.parent.mkdir(parents=True, exist_ok=True)
        resolved_str = str(target.resolve())

        plugin_logger = logging.getLogger(PLUGIN_ID)
        if plugin_logger.level == logging.NOTSET or plugin_logger.level > logging.INFO:
            plugin_logger.setLevel(logging.INFO)

        for existing in plugin_logger.handlers:
            base = getattr(existing, "baseFilename", None)
            if base and str(Path(base).resolve()) == resolved_str:
                return target

        handler = logging.handlers.RotatingFileHandler(
            resolved_str,
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        handler.setLevel(logging.INFO)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] pid=%(process)d %(message)s")
        )
        plugin_logger.addHandler(handler)
        return target
    except Exception:
        return None


def read_log_tail(log_path: str | Path | None, lines: int = 80) -> list[str]:
    """Read up to the last N lines from plugin.log safely."""
    if not log_path:
        return []
    path = Path(log_path)
    if not path.is_file():
        return []
    limit = max(1, min(lines, 500))
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            return [line.rstrip("\r\n") for line in deque(fh, maxlen=limit)]
    except Exception as exc:
        logger.debug("failed to read log tail from %s: %s", path, exc)
        return []


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create tables and indexes idempotently."""
    conn.executescript(DDL)
    conn.commit()


def connect_plugin_db(*, row_factory: Any = None) -> sqlite3.Connection:
    """Open a profile-scoped SQLite connection to the plugin database."""
    from plugins.plugin_storage import plugin_db

    conn = cast(sqlite3.Connection, plugin_db(PLUGIN_ID))
    conn.execute("PRAGMA busy_timeout=3000")
    if row_factory is not None:
        conn.row_factory = row_factory
    return conn


def broadcast_event(event: str, payload: dict[str, Any]) -> None:
    """Emit a plugin event to connected Desktop clients (no-op outside serve)."""
    try:
        from hermes_cli.plugin_events import broadcast_plugin_event
    except Exception:
        return
    try:
        broadcast_plugin_event(PLUGIN_ID, event, payload)
    except Exception:
        logger.debug("broadcast failed for %s (expected outside serve)", event, exc_info=True)


def _increment_meta_counts(conn: sqlite3.Connection, pairs: dict[str, int]) -> None:
    for key, delta in pairs.items():
        if delta > 0:
            conn.execute(
                "INSERT INTO recorder_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = value + excluded.value",
                (key, delta),
            )


def add_drop_counts(conn: sqlite3.Connection, dropped_pending: int, dropped_rows: int) -> None:
    """Atomically accumulate cross-process drop counters inside an open transaction."""
    _increment_meta_counts(
        conn,
        {"dropped_pending": dropped_pending, "dropped_rows": dropped_rows},
    )


def add_hook_counts(conn: sqlite3.Connection, hook_deltas: dict[str, int]) -> None:
    """Atomically accumulate per-hook invocation counts inside an open transaction."""
    _increment_meta_counts(conn, {f"hook:{k}": v for k, v in hook_deltas.items() if v > 0})


def read_drop_counts(conn: sqlite3.Connection) -> tuple[int, int]:
    """Read persisted cross-process drop counters from SQLite."""
    rows = conn.execute(
        "SELECT key, value FROM recorder_meta WHERE key IN ('dropped_pending', 'dropped_rows')"
    ).fetchall()
    counts = {row[0]: int(row[1] or 0) for row in rows}
    return counts.get("dropped_pending", 0), counts.get("dropped_rows", 0)


def read_hook_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Read persisted per-hook invocation counts from SQLite."""
    rows = conn.execute("SELECT key, value FROM recorder_meta WHERE key LIKE 'hook:%'").fetchall()
    out = dict.fromkeys(HOOK_NAMES, 0)
    for key, val in rows:
        name = str(key).removeprefix("hook:")
        out[name] = int(val or 0)
    return out
