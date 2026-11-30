"""Observer hook recorder for Hermes llm-inspector.

Hooks perform zero I/O: they capture shallow references in memory and hand
completed rows to a bounded queue drained by a single background writer thread.
"""

from __future__ import annotations

import contextvars
import json
import logging
import queue
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("llm-inspector")

PLUGIN_ID = "llm-inspector"
PENDING_MAX_SIZE = 512
QUEUE_MAX_SIZE = 1000
BATCH_SIZE = 50
PRUNE_ROW_INTERVAL = 200
PRUNE_TIME_INTERVAL_SEC = 3600.0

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

DDL = """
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

_INSERT_SQL = (
    f"INSERT OR REPLACE INTO requests ({', '.join(COLUMNS)}) "
    f"VALUES ({', '.join(':' + c for c in COLUMNS)})"
)


def _to_int(raw: Any) -> int | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return int(raw)
    return None


def extract_tokens(usage: Any) -> tuple[int | None, int | None]:
    """Extract normalized (input_tokens, output_tokens) from Anthropic or OpenAI usage dicts."""
    if not isinstance(usage, dict):
        return (None, None)
    raw_in = usage.get("input_tokens", usage.get("prompt_tokens"))
    raw_out = usage.get("output_tokens", usage.get("completion_tokens"))
    return (_to_int(raw_in), _to_int(raw_out))


def to_json(value: Any) -> str | None:
    """Serialize a payload to JSON string using default=str for SDK objects."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create the requests table/indexes and migrate missing columns if needed."""
    conn.executescript(DDL)
    existing = {row[1] for row in conn.execute("PRAGMA table_info(requests)").fetchall()}
    if "first_chunk_at" not in existing:
        conn.execute("ALTER TABLE requests ADD COLUMN first_chunk_at REAL")
    conn.commit()


def resolve_db_path(factory: Callable[[], sqlite3.Connection]) -> str:
    """Resolve the underlying SQLite file path from a connection factory."""
    conn = factory()
    try:
        row = conn.execute("PRAGMA database_list").fetchone()
        return str(row[2]) if row and len(row) > 2 else ""
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _compute_duration_ms(kw: dict[str, Any]) -> float | None:
    api_duration = kw.get("api_duration")
    if isinstance(api_duration, (int, float)) and not isinstance(api_duration, bool):
        return float(api_duration) * 1000.0
    started = kw.get("started_at")
    ended = kw.get("ended_at")
    if (
        isinstance(started, (int, float))
        and isinstance(ended, (int, float))
        and not isinstance(started, bool)
        and not isinstance(ended, bool)
    ):
        return max(0.0, (float(ended) - float(started)) * 1000.0)
    return None


class Recorder:
    """Buffered, non-blocking observer hook recorder backed by SQLite."""

    PRE_FIELDS: tuple[str, ...] = (
        "session_id",
        "task_id",
        "turn_id",
        "api_request_id",
        "platform",
        "model",
        "provider",
        "base_url",
        "api_mode",
        "api_call_count",
        "message_count",
        "tool_count",
        "approx_input_tokens",
        "request",
    )
    RUNTIME_FIELDS: tuple[str, ...] = (
        "session_id",
        "task_id",
        "turn_id",
        "platform",
        "model",
        "provider",
        "base_url",
        "api_mode",
        "api_call_count",
        "message_count",
        "tool_count",
    )

    def __init__(
        self,
        connect: Callable[[], sqlite3.Connection],
        *,
        config: dict[str, Any],
        config_refresh: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._init_state(connect, config=config, config_refresh=config_refresh)
        conn = connect()
        try:
            ensure_schema(conn)
        finally:
            conn.close()

    def _init_state(
        self,
        connect: Callable[[], sqlite3.Connection],
        *,
        config: dict[str, Any],
        config_refresh: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._connect = connect
        self._cfg = dict(config)
        self._config_refresh = config_refresh
        self._pending: dict[str, dict[str, Any]] = {}
        self._plock = threading.Lock()
        self._dropped_pending = 0
        self._dropped_rows = 0
        self._rows_since_prune = 0
        self._last_prune = 0.0
        self._last_recorded_at = 0.0
        self._q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=QUEUE_MAX_SIZE)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- Hook callbacks (zero I/O, fail-open) ----

    def on_pre_api_request(self, **kwargs: Any) -> None:
        """Buffer pre-request snapshot keyed by api_request_id."""
        try:
            rid = kwargs.get("api_request_id")
            if not rid:
                return
            rid_str = str(rid)
            snap = {field: kwargs.get(field) for field in self.PRE_FIELDS}
            with self._plock:
                if rid_str in self._pending:
                    return
                if len(self._pending) >= PENDING_MAX_SIZE:
                    oldest_key = next(iter(self._pending))
                    self._pending.pop(oldest_key, None)
                    self._dropped_pending += 1
                self._pending[rid_str] = snap
        except Exception:
            logger.debug("on_pre_api_request failed", exc_info=True)

    def on_post_api_request(self, **kwargs: Any) -> None:
        """Record a successful main-loop LLM API request."""
        try:
            self._finish(kwargs, status="ok", auxiliary=False)
        except Exception:
            logger.debug("on_post_api_request failed", exc_info=True)

    def on_api_request_error(self, **kwargs: Any) -> None:
        """Record a failed main-loop LLM API request."""
        try:
            self._finish(kwargs, status="error", auxiliary=False)
        except Exception:
            logger.debug("on_api_request_error failed", exc_info=True)

    def on_pre_auxiliary_call(self, **kwargs: Any) -> None:
        """Buffer pre-request snapshot for an auxiliary LLM call."""
        if not self._cfg.get("record_auxiliary"):
            return
        self.on_pre_api_request(**kwargs)

    def on_post_auxiliary_call(self, **kwargs: Any) -> None:
        """Record a completed auxiliary LLM call when enabled."""
        try:
            err = kwargs.get("error") or kwargs.get("error_type")
            self._finish(kwargs, status="error" if err else "ok", auxiliary=True)
        except Exception:
            logger.debug("on_post_auxiliary_call failed", exc_info=True)

    def _finish(self, kwargs: dict[str, Any], *, status: str, auxiliary: bool) -> None:
        if auxiliary and not self._cfg.get("record_auxiliary"):
            return
        rid = kwargs.get("api_request_id")
        rid_str = str(rid) if rid else ""
        with self._plock:
            pre = self._pending.pop(rid_str, {}) if rid_str else {}

        row: dict[str, Any] = dict(pre)
        for field in self.RUNTIME_FIELDS:
            if row.get(field) is None:
                row[field] = kwargs.get(field)

        if not row.get("api_request_id"):
            row["api_request_id"] = rid_str or f"anon-{time.time_ns()}"
        if row.get("session_id") is None:
            row["session_id"] = ""

        row.update(
            {
                "status": status,
                "started_at": kwargs.get("started_at"),
                "ended_at": kwargs.get("ended_at"),
                "first_chunk_at": kwargs.get("first_chunk_at"),
                "duration_ms": _compute_duration_ms(kwargs),
                "finish_reason": kwargs.get("finish_reason"),
                "response_model": kwargs.get("response_model"),
                "status_code": kwargs.get("status_code"),
                "retry_count": kwargs.get("retry_count"),
                "error": kwargs.get("error"),
                "usage": kwargs.get("usage"),
                "assistant_tool_call_count": kwargs.get("assistant_tool_call_count"),
                "assistant_content_chars": kwargs.get("assistant_content_chars"),
                "response": kwargs.get("response"),
                "is_auxiliary": int(auxiliary),
                "aux_task": kwargs.get("aux_task") if auxiliary else None,
            }
        )
        if kwargs.get("request") is not None:
            row["request"] = kwargs["request"]

        inp, out = extract_tokens(kwargs.get("usage"))
        row["input_tokens"] = inp
        row["output_tokens"] = out
        self._enqueue(row)

    def _enqueue(self, row: dict[str, Any]) -> None:
        try:
            self._q.put_nowait(row)
        except queue.Full:
            try:
                self._q.get_nowait()
            except queue.Empty:
                pass
            self._dropped_rows += 1
            if self._dropped_rows == 1 or self._dropped_rows % 50 == 0:
                logger.warning("llm-inspector queue full; dropped_rows=%d", self._dropped_rows)
            try:
                self._q.put_nowait(row)
            except queue.Full:
                pass

    # ---- Background writer & lifecycle ----

    def start(self) -> None:
        """Start the background SQLite writer thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        ctx = contextvars.copy_context()
        self._thread = threading.Thread(
            target=ctx.run,
            args=(self._writer_loop,),
            name="llm-inspector-writer",
            daemon=True,
        )
        self._thread.start()

    def close(self, timeout: float = 3.0) -> None:
        """Signal the writer thread to drain queued rows and stop."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _writer_loop(self) -> None:
        conn: sqlite3.Connection | None = None
        try:
            while not self._stop.is_set() or not self._q.empty():
                batch: list[dict[str, Any]] = []
                try:
                    first = self._q.get(timeout=0.5)
                    batch.append(first)
                except queue.Empty:
                    continue

                while len(batch) < BATCH_SIZE:
                    try:
                        batch.append(self._q.get_nowait())
                    except queue.Empty:
                        break

                try:
                    if conn is None:
                        conn = self._connect()
                        ensure_schema(conn)
                    self._flush(conn, batch)
                    self._rows_since_prune += len(batch)
                    session_ids = sorted(
                        {str(r.get("session_id") or "") for r in batch if r.get("session_id")}
                    )
                    self._broadcast(
                        "request.recorded",
                        {"count": len(batch), "session_ids": session_ids},
                    )
                    self._maybe_prune(conn)
                except Exception:
                    logger.warning("llm-inspector writer flush failed", exc_info=True)
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
                        conn = None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _serialize_row(self, row: dict[str, Any], now: float) -> dict[str, Any]:
        recorded_at = row.get("recorded_at")
        ts = float(recorded_at) if isinstance(recorded_at, (int, float)) else now
        params: dict[str, Any] = {col: row.get(col) for col in COLUMNS}
        params["session_id"] = str(params["session_id"] or "")
        params["status"] = str(params["status"] or "ok")
        params["is_auxiliary"] = int(bool(params["is_auxiliary"]))
        params["error_json"] = (
            row["error_json"] if row.get("error_json") is not None else to_json(row.get("error"))
        )
        params["usage_json"] = (
            row["usage_json"] if row.get("usage_json") is not None else to_json(row.get("usage"))
        )
        params["request_json"] = (
            row["request_json"]
            if row.get("request_json") is not None
            else to_json(row.get("request"))
        )
        params["response_json"] = (
            row["response_json"]
            if row.get("response_json") is not None
            else to_json(row.get("response"))
        )
        params["recorded_at"] = ts
        return params

    def _flush(self, conn: sqlite3.Connection, batch: list[dict[str, Any]]) -> None:
        if not batch:
            return
        now = time.time()
        payload = [self._serialize_row(row, now) for row in batch]
        with conn:
            conn.executemany(_INSERT_SQL, payload)
        self._last_recorded_at = max(float(p["recorded_at"]) for p in payload)

    def _maybe_prune(self, conn: sqlite3.Connection) -> None:
        now = time.time()
        if (
            self._rows_since_prune < PRUNE_ROW_INTERVAL
            and (now - self._last_prune) < PRUNE_TIME_INTERVAL_SEC
        ):
            return
        if self._config_refresh is not None:
            try:
                self._cfg.update(self._config_refresh())
            except Exception:
                logger.debug("config refresh failed during prune", exc_info=True)
        deleted = self._prune(conn)
        self._rows_since_prune = 0
        self._last_prune = now
        if deleted > 0:
            self._broadcast("data.pruned", {"deleted": deleted})

    def _prune(self, conn: sqlite3.Connection) -> int:
        max_rows = int(self._cfg.get("max_rows", 100000) or 0)
        retention_days = int(self._cfg.get("retention_days", 7) or 0)
        deleted = 0
        with conn:
            if max_rows > 0:
                cur = conn.execute(
                    "DELETE FROM requests WHERE id IN "
                    "(SELECT id FROM requests ORDER BY id DESC LIMIT -1 OFFSET ?)",
                    (max_rows,),
                )
                deleted += max(0, cur.rowcount)
            if retention_days > 0:
                cutoff = time.time() - retention_days * 86400.0
                cur = conn.execute("DELETE FROM requests WHERE recorded_at < ?", (cutoff,))
                deleted += max(0, cur.rowcount)
        return deleted

    def _broadcast(self, event: str, payload: dict[str, Any]) -> None:
        try:
            from hermes_cli.plugin_events import broadcast_plugin_event
        except Exception:
            return
        try:
            broadcast_plugin_event(PLUGIN_ID, event, payload)
        except Exception:
            logger.debug("broadcast failed for %s (expected outside serve)", event)

    def stats(self) -> dict[str, Any]:
        """Return recorder queue/drop counters and current persisted row count."""
        rows = 0
        last_recorded = self._last_recorded_at
        try:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COUNT(*), MAX(recorded_at) FROM requests").fetchone()
                if row:
                    rows = int(row[0] or 0)
                    if row[1] is not None:
                        last_recorded = float(row[1])
            finally:
                conn.close()
        except Exception:
            logger.debug("stats query failed", exc_info=True)
        return {
            "dropped_pending": self._dropped_pending,
            "dropped_rows": self._dropped_rows,
            "rows": rows,
            "last_recorded_at": last_recorded or None,
        }
