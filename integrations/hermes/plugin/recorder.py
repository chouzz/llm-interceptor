"""Observer hook recorder for Hermes llm-interceptor.

Hooks perform zero I/O: they capture shallow references in memory and hand
typed RequestRecord attempts to a bounded deque drained by a background
writer thread with instant wakeup and atexit flushing.
"""

from __future__ import annotations

import atexit
import contextvars
import dataclasses
import json
import logging
import sqlite3
import threading
import time
import weakref
from collections import deque
from collections.abc import Callable
from typing import Any

from . import storage

logger = logging.getLogger(storage.PLUGIN_ID)

PENDING_MAX_SIZE = 512
QUEUE_MAX_SIZE = 1000
BATCH_SIZE = 50
MAX_FLUSH_ATTEMPTS = 3
PRUNE_ROW_INTERVAL = 200
PRUNE_TIME_INTERVAL_SEC = 3600.0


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
    """Serialize a payload to JSON string, falling back safely if an object resists default=str."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception as exc:
        try:
            preview = repr(value)[:2000]
        except Exception:
            preview = f"<{type(value).__name__}>"
        return json.dumps({"__serialization_error": str(exc), "repr": preview}, ensure_ascii=False)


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
            logger.debug("failed to close probe connection", exc_info=True)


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


_SENSITIVE_PASSTHROUGH_KEYS = frozenset(
    {"api_key", "authorization", "proxy_authorization", "cookie", "set_cookie"}
)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower().replace("-", "_")
    return lowered in _SENSITIVE_PASSTHROUGH_KEYS or lowered.endswith("_api_key")


def _coerce_observer_value(value: Any, *, depth: int = 0) -> Any:
    """Convert raw Hermes hook passthrough objects to JSON-safe structures without 50k capping."""
    if depth > 10 or value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    if isinstance(value, dict):
        return {
            str(k): "<redacted>"
            if _is_sensitive_key(str(k))
            else _coerce_observer_value(v, depth=depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_coerce_observer_value(item, depth=depth + 1) for item in value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _coerce_observer_value(dataclasses.asdict(value), depth=depth + 1)
    for method in ("model_dump", "to_dict"):
        fn = getattr(value, method, None)
        if callable(fn):
            try:
                return _coerce_observer_value(fn(), depth=depth + 1)
            except Exception:
                pass
    raw_dict = getattr(value, "__dict__", None)
    if isinstance(raw_dict, dict):
        return _coerce_observer_value(
            {k: v for k, v in raw_dict.items() if not str(k).startswith("_")},
            depth=depth + 1,
        )
    return str(value)


def _has_truncated_string_marker(value: Any, *, depth: int = 0) -> bool:
    if depth > 6:
        return False
    if isinstance(value, str):
        return "...[truncated " in value
    if isinstance(value, dict):
        if value.get("_truncated") is True or "_truncated_items" in value:
            return True
        return any(_has_truncated_string_marker(v, depth=depth + 1) for v in value.values())
    if isinstance(value, list):
        return any(_has_truncated_string_marker(v, depth=depth + 1) for v in value[:50])
    return False


def _enrich_request_payload(row: storage.RequestRecord) -> Any:
    req = row.request
    has_observer = row.system_prompt is not None or row.request_messages is not None
    if not has_observer:
        return req

    sys_text = _coerce_observer_value(row.system_prompt) if row.system_prompt is not None else None
    needs_observer = (
        req is None
        or _has_truncated_string_marker(req)
        or (isinstance(sys_text, str) and len(sys_text) > 900)
    )
    if not needs_observer:
        return req

    observer: dict[str, Any] = {}
    if sys_text is not None:
        observer["system_prompt"] = sys_text
    if row.request_messages is not None:
        observer["messages"] = _coerce_observer_value(row.request_messages)

    if isinstance(req, dict):
        return {**req, "_hermes_observer": observer}
    return {"_hermes_observer": observer, **({"_raw_request": req} if req is not None else {})}


def _enrich_response_payload(row: storage.RequestRecord) -> Any:
    resp = row.response
    if row.assistant_message is None:
        return resp
    if resp is not None and not _has_truncated_string_marker(resp):
        return resp

    assistant_val = _coerce_observer_value(row.assistant_message)
    if isinstance(resp, dict):
        return {**resp, "_hermes_observer_assistant": assistant_val}
    return {
        "_hermes_observer_assistant": assistant_val,
        **({"_raw_response": resp} if resp is not None else {}),
    }


def _atexit_close(ref: weakref.ref[Recorder]) -> None:
    rec = ref()
    if rec is not None:
        rec.close(timeout=3.0)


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
        "system_prompt",
        "request_messages",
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
            storage.ensure_schema(conn)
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
        self._reported_dropped_pending = 0
        self._reported_dropped_rows = 0
        self._hook_counts: dict[str, int] = dict.fromkeys(storage.HOOK_NAMES, 0)
        self._reported_hook_counts: dict[str, int] = dict.fromkeys(storage.HOOK_NAMES, 0)
        self._rows_since_prune = 0
        self._last_prune = 0.0
        self._last_recorded_at = 0.0
        self._q: deque[storage.RequestRecord] = deque()
        self._cv = threading.Condition()
        self._stop = False
        self._thread: threading.Thread | None = None
        self._atexit_cb: Callable[[], None] | None = None

    def _bump_hook(self, hook_name: str) -> None:
        with self._plock:
            self._hook_counts[hook_name] = self._hook_counts.get(hook_name, 0) + 1

    def _buffer_pre_request(self, kwargs: dict[str, Any]) -> None:
        rid = kwargs.get("api_request_id")
        if not rid:
            return
        retry = int(kwargs.get("retry_count") or 0)
        key = f"{rid}:{retry}"
        snap = {field: kwargs.get(field) for field in self.PRE_FIELDS}
        with self._plock:
            if key in self._pending:
                return
            if len(self._pending) >= PENDING_MAX_SIZE:
                oldest_key = next(iter(self._pending))
                self._pending.pop(oldest_key, None)
                self._dropped_pending += 1
            self._pending[key] = snap

    # ---- Hook callbacks (zero I/O, fail-open) ----

    def on_pre_api_request(self, **kwargs: Any) -> None:
        """Buffer pre-request snapshot keyed by (api_request_id, retry_count)."""
        try:
            self._bump_hook("pre_api_request")
            self._buffer_pre_request(kwargs)
        except Exception as exc:
            storage.record_last_error(f"on_pre_api_request: {exc}")
            logger.debug("on_pre_api_request failed", exc_info=True)

    def on_post_api_request(self, **kwargs: Any) -> None:
        """Record a successful main-loop LLM API request."""
        try:
            self._bump_hook("post_api_request")
            self._finish(kwargs, status="ok", auxiliary=False)
        except Exception as exc:
            storage.record_last_error(f"on_post_api_request: {exc}")
            logger.debug("on_post_api_request failed", exc_info=True)

    def on_api_request_error(self, **kwargs: Any) -> None:
        """Record a failed main-loop LLM API attempt."""
        try:
            self._bump_hook("api_request_error")
            self._finish(kwargs, status="error", auxiliary=False)
        except Exception as exc:
            storage.record_last_error(f"on_api_request_error: {exc}")
            logger.debug("on_api_request_error failed", exc_info=True)

    def on_pre_auxiliary_call(self, **kwargs: Any) -> None:
        """Buffer pre-request snapshot for an auxiliary LLM call."""
        try:
            self._bump_hook("pre_auxiliary_call")
            if not self._cfg.get("record_auxiliary"):
                return
            self._buffer_pre_request(kwargs)
        except Exception as exc:
            storage.record_last_error(f"on_pre_auxiliary_call: {exc}")
            logger.debug("on_pre_auxiliary_call failed", exc_info=True)

    def on_post_auxiliary_call(self, **kwargs: Any) -> None:
        """Record a completed auxiliary LLM call when enabled."""
        try:
            self._bump_hook("post_auxiliary_call")
            err = kwargs.get("error") or kwargs.get("error_type")
            self._finish(kwargs, status="error" if err else "ok", auxiliary=True)
        except Exception as exc:
            storage.record_last_error(f"on_post_auxiliary_call: {exc}")
            logger.debug("on_post_auxiliary_call failed", exc_info=True)

    def _pop_pending(self, rid_str: str, retry_count: int) -> dict[str, Any]:
        if not rid_str:
            return {}
        with self._plock:
            snap = self._pending.pop(f"{rid_str}:{retry_count}", None)
            if snap is None:
                snap = self._pending.pop(f"{rid_str}:0", None)
            return snap if snap is not None else {}

    def _finish(self, kwargs: dict[str, Any], *, status: str, auxiliary: bool) -> None:
        if auxiliary and not self._cfg.get("record_auxiliary"):
            return
        rid = kwargs.get("api_request_id")
        rid_str = str(rid) if rid else ""
        retry_count = int(kwargs.get("retry_count") or 0)
        pre = self._pop_pending(rid_str, retry_count)

        merged: dict[str, Any] = dict(pre)
        for field in self.RUNTIME_FIELDS:
            if merged.get(field) is None:
                merged[field] = kwargs.get(field)

        request_payload = kwargs.get("request")
        if request_payload is None:
            request_payload = pre.get("request")

        inp, out = extract_tokens(kwargs.get("usage"))
        record = storage.RequestRecord(
            api_request_id=rid_str or f"anon-{time.time_ns()}",
            session_id=str(merged.get("session_id") or ""),
            turn_id=merged.get("turn_id"),
            task_id=merged.get("task_id"),
            platform=merged.get("platform"),
            provider=merged.get("provider"),
            model=merged.get("model"),
            response_model=kwargs.get("response_model"),
            base_url=merged.get("base_url"),
            api_mode=merged.get("api_mode"),
            status=status,
            started_at=kwargs.get("started_at"),
            ended_at=kwargs.get("ended_at"),
            first_chunk_at=kwargs.get("first_chunk_at"),
            duration_ms=_compute_duration_ms(kwargs),
            finish_reason=kwargs.get("finish_reason"),
            status_code=kwargs.get("status_code"),
            retry_count=retry_count,
            error=kwargs.get("error"),
            usage=kwargs.get("usage"),
            input_tokens=inp,
            output_tokens=out,
            approx_input_tokens=merged.get("approx_input_tokens"),
            message_count=merged.get("message_count"),
            tool_count=merged.get("tool_count"),
            api_call_count=merged.get("api_call_count"),
            assistant_tool_call_count=kwargs.get("assistant_tool_call_count"),
            assistant_content_chars=kwargs.get("assistant_content_chars"),
            is_auxiliary=int(auxiliary),
            aux_task=kwargs.get("aux_task") if auxiliary else None,
            request=request_payload,
            response=kwargs.get("response"),
            system_prompt=merged.get("system_prompt"),
            request_messages=merged.get("request_messages"),
            assistant_message=kwargs.get("assistant_message"),
        )
        self._enqueue(record)

    def _enqueue(self, record: storage.RequestRecord) -> None:
        with self._cv:
            if len(self._q) >= QUEUE_MAX_SIZE:
                self._q.popleft()
                self._dropped_rows += 1
                if self._dropped_rows == 1 or self._dropped_rows % 50 == 0:
                    logger.warning(
                        "%s queue full; dropped_rows=%d", storage.PLUGIN_ID, self._dropped_rows
                    )
            self._q.append(record)
            self._cv.notify()

    def _requeue_front(self, batch: list[storage.RequestRecord]) -> None:
        with self._cv:
            for item in reversed(batch):
                item.flush_attempts += 1
                if item.flush_attempts >= MAX_FLUSH_ATTEMPTS:
                    self._dropped_rows += 1
                    logger.warning(
                        "dropping record %s after %d failed flush attempts",
                        item.api_request_id,
                        item.flush_attempts,
                    )
                    continue
                if len(self._q) >= QUEUE_MAX_SIZE:
                    self._q.pop()
                    self._dropped_rows += 1
                self._q.appendleft(item)

    # ---- Background writer & lifecycle ----

    def start(self) -> None:
        """Start the background SQLite writer thread and register an atexit flush hook."""
        if self._thread is not None and self._thread.is_alive():
            return
        with self._cv:
            self._stop = False
        ctx = contextvars.copy_context()
        self._thread = threading.Thread(
            target=ctx.run,
            args=(self._writer_loop,),
            name=f"{storage.PLUGIN_ID}-writer",
            daemon=True,
        )
        self._thread.start()
        if self._atexit_cb is None:
            ref = weakref.ref(self)
            cb = lambda: _atexit_close(ref)  # noqa: E731
            self._atexit_cb = cb
            atexit.register(cb)

    def close(self, timeout: float = 3.0) -> None:
        """Wake the writer thread, flush queued records, and stop cleanly."""
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            self._thread = None
        if self._atexit_cb is not None:
            try:
                atexit.unregister(self._atexit_cb)
            except Exception:
                logger.debug("atexit unregister skipped", exc_info=True)
            self._atexit_cb = None

    def _pop_batch(self) -> list[storage.RequestRecord]:
        with self._cv:
            while not self._q and not self._stop:
                self._cv.wait(timeout=0.5)
            if not self._q:
                return []
            batch: list[storage.RequestRecord] = []
            while self._q and len(batch) < BATCH_SIZE:
                batch.append(self._q.popleft())
            return batch

    def _writer_loop(self) -> None:
        conn: sqlite3.Connection | None = None
        try:
            while True:
                batch = self._pop_batch()
                if not batch:
                    break
                try:
                    if conn is None:
                        conn = self._connect()
                        storage.ensure_schema(conn)
                    self._flush(conn, batch)
                    self._rows_since_prune += len(batch)
                    session_ids = sorted({r.session_id for r in batch if r.session_id})
                    storage.broadcast_event(
                        "request.recorded",
                        {"count": len(batch), "session_ids": session_ids},
                    )
                    self._maybe_prune(conn)
                except Exception as exc:
                    storage.record_last_error(f"writer flush: {exc}")
                    logger.warning(
                        "%s writer flush failed; re-queuing", storage.PLUGIN_ID, exc_info=True
                    )
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            logger.debug("failed to close broken writer connection", exc_info=True)
                        conn = None
                    self._requeue_front(batch)
                    with self._cv:
                        if self._stop and not self._q:
                            break
                        self._cv.wait(timeout=0.2)

            if self._unflushed_drop_deltas() != (0, 0) or any(
                v > 0 for v in self._unflushed_hook_deltas().values()
            ):
                try:
                    if conn is None:
                        conn = self._connect()
                        storage.ensure_schema(conn)
                    self._flush_meta_deltas(conn)
                except Exception as exc:
                    storage.record_last_error(f"final meta flush: {exc}")
                    logger.debug("failed to persist final counters", exc_info=True)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.debug("failed to close writer connection on exit", exc_info=True)

    def _unflushed_drop_deltas(self) -> tuple[int, int]:
        with self._plock:
            dp = max(0, self._dropped_pending - self._reported_dropped_pending)
        with self._cv:
            dr = max(0, self._dropped_rows - self._reported_dropped_rows)
        return dp, dr

    def _unflushed_hook_deltas(self) -> dict[str, int]:
        with self._plock:
            return {
                name: max(0, count - self._reported_hook_counts.get(name, 0))
                for name, count in self._hook_counts.items()
            }

    def _flush_meta_deltas(self, conn: sqlite3.Connection) -> None:
        dp, dr = self._unflushed_drop_deltas()
        hook_deltas = self._unflushed_hook_deltas()
        if dp == 0 and dr == 0 and not any(v > 0 for v in hook_deltas.values()):
            return
        with conn:
            storage.add_drop_counts(conn, dp, dr)
            storage.add_hook_counts(conn, hook_deltas)
        self._reported_dropped_pending += dp
        self._reported_dropped_rows += dr
        for name, delta in hook_deltas.items():
            self._reported_hook_counts[name] = self._reported_hook_counts.get(name, 0) + delta

    def _serialize_row(self, row: storage.RequestRecord, now: float) -> dict[str, Any]:
        ts = float(row.recorded_at) if row.recorded_at is not None else now
        enriched_response = _enrich_response_payload(row)
        tool_name = row.assistant_tool_name
        tool_args = row.assistant_tool_args
        if tool_name is None:
            tool_name, extracted_args = storage.extract_last_tool_call(enriched_response)
            if tool_args is None:
                tool_args = extracted_args
        tool_names = row.assistant_tool_names
        if tool_names is None:
            extracted_names = storage.extract_tool_call_names(enriched_response)
            if not extracted_names and tool_name and tool_name.strip():
                extracted_names = [tool_name.strip()]
            tool_names = json.dumps(extracted_names, ensure_ascii=False)
        return {
            "api_request_id": row.api_request_id,
            "session_id": row.session_id,
            "turn_id": row.turn_id,
            "task_id": row.task_id,
            "platform": row.platform,
            "provider": row.provider,
            "model": row.model,
            "response_model": row.response_model,
            "base_url": row.base_url,
            "api_mode": row.api_mode,
            "status": row.status,
            "started_at": row.started_at,
            "ended_at": row.ended_at,
            "first_chunk_at": row.first_chunk_at,
            "duration_ms": row.duration_ms,
            "finish_reason": row.finish_reason,
            "status_code": row.status_code,
            "retry_count": int(row.retry_count or 0),
            "error_json": to_json(row.error),
            "usage_json": to_json(row.usage),
            "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens,
            "approx_input_tokens": row.approx_input_tokens,
            "message_count": row.message_count,
            "tool_count": row.tool_count,
            "api_call_count": row.api_call_count,
            "assistant_tool_call_count": row.assistant_tool_call_count,
            "assistant_content_chars": row.assistant_content_chars,
            "assistant_tool_name": tool_name,
            "assistant_tool_args": tool_args,
            "assistant_tool_names": tool_names,
            "is_auxiliary": int(bool(row.is_auxiliary)),
            "aux_task": row.aux_task,
            "request_json": to_json(_enrich_request_payload(row)),
            "response_json": to_json(enriched_response),
            "recorded_at": ts,
        }

    def _flush(self, conn: sqlite3.Connection, batch: list[storage.RequestRecord]) -> None:
        if not batch:
            return
        now = time.time()
        payload = [self._serialize_row(row, now) for row in batch]
        dp, dr = self._unflushed_drop_deltas()
        hook_deltas = self._unflushed_hook_deltas()
        with conn:
            conn.executemany(storage.UPSERT_SQL, payload)
            if dp > 0 or dr > 0:
                storage.add_drop_counts(conn, dp, dr)
            if any(v > 0 for v in hook_deltas.values()):
                storage.add_hook_counts(conn, hook_deltas)
        self._reported_dropped_pending += dp
        self._reported_dropped_rows += dr
        for name, delta in hook_deltas.items():
            self._reported_hook_counts[name] = self._reported_hook_counts.get(name, 0) + delta
        self._last_recorded_at = max(float(p["recorded_at"]) for p in payload)
        logger.info("flushed %d request row(s) to SQLite", len(batch))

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
            storage.broadcast_event("data.pruned", {"deleted": deleted})

    def _prune(self, conn: sqlite3.Connection) -> int:
        max_rows = int(self._cfg.get("max_rows", 100000) or 0)
        retention_days = int(self._cfg.get("retention_days", 7) or 0)
        deleted = 0
        affected_sessions: set[str] = set()
        with conn:
            if max_rows > 0:
                affected_sessions.update(
                    str(r[0])
                    for r in conn.execute(
                        "SELECT DISTINCT session_id FROM requests WHERE id IN "
                        "(SELECT id FROM requests ORDER BY id DESC LIMIT -1 OFFSET ?)",
                        (max_rows,),
                    ).fetchall()
                    if r[0]
                )
                cur = conn.execute(
                    "DELETE FROM requests WHERE id IN "
                    "(SELECT id FROM requests ORDER BY id DESC LIMIT -1 OFFSET ?)",
                    (max_rows,),
                )
                deleted += max(0, cur.rowcount)
            if retention_days > 0:
                cutoff = time.time() - retention_days * 86400.0
                affected_sessions.update(
                    str(r[0])
                    for r in conn.execute(
                        "SELECT DISTINCT session_id FROM requests WHERE recorded_at < ?",
                        (cutoff,),
                    ).fetchall()
                    if r[0]
                )
                cur = conn.execute("DELETE FROM requests WHERE recorded_at < ?", (cutoff,))
                deleted += max(0, cur.rowcount)
            if deleted > 0:
                conn.execute(
                    "DELETE FROM session_titles WHERE NOT EXISTS "
                    "(SELECT 1 FROM requests r WHERE r.session_id = session_titles.session_id)"
                )
                if affected_sessions:
                    sids = sorted(affected_sessions)
                    for i in range(0, len(sids), 200):
                        chunk = sids[i : i + 200]
                        placeholders = ",".join("?" for _ in chunk)
                        conn.execute(
                            f"DELETE FROM session_titles WHERE is_hermes_title = 0 "
                            f"AND session_id IN ({placeholders})",
                            chunk,
                        )
        return deleted

    def stats(self) -> dict[str, Any]:
        """Return persisted + pending drop counters, hook counts, and current row count."""
        rows = 0
        db_dp = 0
        db_dr = 0
        db_hooks: dict[str, int] = dict.fromkeys(storage.HOOK_NAMES, 0)
        last_recorded = self._last_recorded_at
        try:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COUNT(*), MAX(recorded_at) FROM requests").fetchone()
                if row:
                    rows = int(row[0] or 0)
                    if row[1] is not None:
                        last_recorded = float(row[1])
                db_dp, db_dr = storage.read_drop_counts(conn)
                db_hooks = storage.read_hook_counts(conn)
            finally:
                conn.close()
        except Exception:
            logger.debug("stats query failed", exc_info=True)
        unflushed_dp, unflushed_dr = self._unflushed_drop_deltas()
        unflushed_hooks = self._unflushed_hook_deltas()
        hook_counts = {
            name: db_hooks.get(name, 0) + unflushed_hooks.get(name, 0)
            for name in storage.HOOK_NAMES
        }
        return {
            "dropped_pending": db_dp + unflushed_dp,
            "dropped_rows": db_dr + unflushed_dr,
            "rows": rows,
            "last_recorded_at": last_recorded or None,
            "hook_counts": hook_counts,
        }
