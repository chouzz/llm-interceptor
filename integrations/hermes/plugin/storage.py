"""Shared SQLite schema, typed row model, logging, and plugin storage helpers."""

from __future__ import annotations

import json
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
    "assistant_tool_name",
    "assistant_tool_args",
    "assistant_tool_names",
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
    "assistant_tool_call_count, assistant_content_chars, assistant_tool_name, "
    "assistant_tool_args, is_auxiliary, aux_task, recorded_at"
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
  assistant_tool_name       TEXT,
  assistant_tool_args       TEXT,
  assistant_tool_names      TEXT,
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
    assistant_tool_name: str | None = None
    assistant_tool_args: str | None = None
    assistant_tool_names: str | None = None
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


_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("assistant_tool_name", "TEXT"),
    ("assistant_tool_args", "TEXT"),
    ("assistant_tool_names", "TEXT"),
)


def _format_tool_args_preview(raw_args: Any, *, max_chars: int = 2000) -> str | None:
    if raw_args is None:
        return None
    text: str
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if not stripped:
            return "{}"
        text = stripped
        if stripped[0] in "{[":
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, (dict, list)):
                    text = json.dumps(parsed, ensure_ascii=False, indent=2, allow_nan=False)
            except Exception:
                text = stripped
    else:
        try:
            text = json.dumps(raw_args, ensure_ascii=False, indent=2, default=str, allow_nan=False)
        except Exception:
            text = str(raw_args)

    if len(text) > max_chars:
        return text[:max_chars].rstrip() + "\n...[truncated]"
    return text


def _collect_tool_calls_from_node(node: Any) -> list[tuple[str, Any]]:
    if not isinstance(node, dict):
        return []
    found: list[tuple[str, Any]] = []

    content = node.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = block.get("name")
                if isinstance(name, str) and name.strip():
                    found.append((name.strip(), block.get("input")))

    tool_calls = node.get("tool_calls")
    if isinstance(tool_calls, list):
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else None
            raw_name = fn.get("name") if fn else tc.get("name")
            if isinstance(raw_name, str) and raw_name.strip():
                raw_args = (
                    fn.get("arguments")
                    if fn and "arguments" in fn
                    else tc.get("arguments", tc.get("input"))
                )
                found.append((raw_name.strip(), raw_args))

    output = node.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            if item_type == "function_call":
                raw_name = item.get("name")
                if isinstance(raw_name, str) and raw_name.strip():
                    found.append((raw_name.strip(), item.get("arguments", item.get("input"))))
            elif item_type == "message":
                found.extend(_collect_tool_calls_from_node(item))

    return found


def _strip_trailing_broken_escape(prefix: str) -> str:
    backslashes = 0
    for ch in reversed(prefix):
        if ch == "\\":
            backslashes += 1
        else:
            break
    out = prefix[:-1] if backslashes % 2 == 1 else prefix
    idx = out.rfind("\\u")
    if idx != -1 and len(out) - idx <= 6:
        tail = out[idx + 2 :]
        if len(tail) < 4 and all(c in "0123456789abcdefABCDEF" for c in tail):
            prev_bs = 0
            for ch in reversed(out[:idx]):
                if ch == "\\":
                    prev_bs += 1
                else:
                    break
            if prev_bs % 2 == 0:
                out = out[:idx]
    return out


def _recover_truncated_json(preview: str) -> Any | None:
    """Repair truncated JSON object/array previews so complete leading fields remain readable."""
    trimmed = preview.lstrip()
    if not trimmed or trimmed[0] not in "{[":
        return None
    try:
        return json.loads(trimmed)
    except Exception:
        pass

    stack: list[dict[str, Any]] = []
    in_string = False
    str_start = -1
    escaped = False
    i = 0
    n = len(trimmed)

    def mark_value_done(idx: int) -> None:
        if not stack:
            return
        top = stack[-1]
        if top["stage"] in {"value", "value_or_end"}:
            top["stage"] = "comma_or_end"
            top["edge"] = idx + 1

    while i < n:
        ch = trimmed[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
                if stack:
                    top = stack[-1]
                    if top["stage"] in {"key", "key_or_end"}:
                        top["stage"] = "colon"
                        top["edge"] = i + 1
                    elif top["stage"] in {"value", "value_or_end"}:
                        top["stage"] = "comma_or_end"
                        top["edge"] = i + 1
            i += 1
            continue

        if ch in " \t\n\r":
            i += 1
            continue

        if ch == '"':
            in_string = True
            str_start = i
            if stack:
                top = stack[-1]
                if top["stage"] == "key_or_end":
                    top["stage"] = "key"
                elif top["stage"] == "value_or_end":
                    top["stage"] = "value"
            i += 1
            continue

        if ch in "{[":
            stack.append(
                {
                    "kind": ch,
                    "stage": "key_or_end" if ch == "{" else "value_or_end",
                    "edge": i + 1,
                }
            )
            i += 1
            continue

        if ch in "}]":
            if stack:
                stack.pop()
                mark_value_done(i)
            i += 1
            continue

        if ch == ":":
            if stack and stack[-1]["stage"] == "colon":
                stack[-1]["stage"] = "value_or_end"
            i += 1
            continue

        if ch == ",":
            if stack:
                top = stack[-1]
                top["stage"] = "key" if top["kind"] == "{" else "value"
                top["edge"] = i
            i += 1
            continue

        prim_start = i
        while i < n and trimmed[i] not in " \t\n\r,]}:{}":
            i += 1
        if i < n:
            mark_value_done(i)
            continue

        raw_prim = trimmed[prim_start:]
        is_complete = raw_prim in {"true", "false", "null"}
        if not is_complete:
            try:
                float(raw_prim)
                is_complete = not raw_prim.endswith((".", "e", "E", "+", "-"))
            except ValueError:
                is_complete = False
        repaired = trimmed if is_complete else f"{trimmed[:prim_start]}null"
        repaired += "".join("}" if frame["kind"] == "{" else "]" for frame in reversed(stack))
        try:
            return json.loads(repaired)
        except Exception:
            return None

    out = trimmed
    last_frame = stack[-1] if stack else None
    if in_string:
        if last_frame and last_frame["stage"] in {"key_or_end", "key"}:
            out = trimmed[: min(str_start, last_frame["edge"])]
            if out.endswith(","):
                out = out[:-1]
        else:
            out = _strip_trailing_broken_escape(trimmed) + '"'
    elif last_frame:
        if last_frame["stage"] == "colon":
            out += ": null"
        elif last_frame["stage"] == "value":
            if last_frame["kind"] == "{":
                out += "null"
            else:
                out = trimmed[: last_frame["edge"]]
        elif last_frame["stage"] == "key":
            out = trimmed[: last_frame["edge"]]

    out += "".join("}" if frame["kind"] == "{" else "]" for frame in reversed(stack))
    try:
        return json.loads(out)
    except Exception:
        return None


def _extract_tool_calls(response_payload: Any) -> list[tuple[str, Any]]:
    payload = response_payload
    if isinstance(payload, str):
        payload = _recover_truncated_json(payload)
    if not isinstance(payload, dict):
        return []

    candidates: list[Any] = []
    if isinstance(payload.get("_hermes_observer_assistant"), dict):
        candidates.append(payload["_hermes_observer_assistant"])
    if isinstance(payload.get("assistant_message"), dict):
        candidates.append(payload["assistant_message"])
    choices = payload.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        msg = choices[0].get("message")
        if isinstance(msg, dict):
            candidates.append(msg)
    candidates.append(payload)

    for node in candidates:
        calls = _collect_tool_calls_from_node(node)
        if calls:
            return calls

    if payload.get("_truncated") is True and isinstance(payload.get("preview"), str):
        recovered = _recover_truncated_json(payload["preview"])
        if isinstance(recovered, dict):
            return _extract_tool_calls(recovered)
    return []


def extract_last_tool_call(
    response_payload: Any, *, max_args_chars: int = 2000
) -> tuple[str | None, str | None]:
    """Extract (name, formatted_args_preview) of the last tool call in a response payload."""
    calls = _extract_tool_calls(response_payload)
    if not calls:
        return (None, None)
    name, raw_args = calls[-1]
    return (name, _format_tool_args_preview(raw_args, max_chars=max_args_chars))


def extract_tool_call_names(response_payload: Any) -> list[str]:
    """Extract all tool call names in call order from a response payload."""
    return [name for name, _ in _extract_tool_calls(response_payload)]


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create tables and indexes idempotently and migrate missing columns safely."""
    conn.executescript(DDL)
    existing = {str(row[1]) for row in conn.execute("PRAGMA table_info(requests)").fetchall()}
    missing = [(c, t) for c, t in _MIGRATION_COLUMNS if c not in existing]
    if missing:
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(requests)").fetchall()
            }
            for col_name, col_type in missing:
                if col_name not in existing:
                    try:
                        conn.execute(f"ALTER TABLE requests ADD COLUMN {col_name} {col_type}")
                    except sqlite3.OperationalError as exc:
                        if "duplicate column name" not in str(exc).lower():
                            raise
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise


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
