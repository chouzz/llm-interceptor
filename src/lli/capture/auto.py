"""Automatic session-ID-based concurrent capture controller."""

from __future__ import annotations

import functools
import queue
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from lli.capture.locks import SessionOwnershipLock
from lli.capture.manual import SessionContext
from lli.capture_sink import CaptureTicket
from lli.config import MaskingConfig, SessionConfig, get_default_trace_dir
from lli.db import TraceStore, resolve_db_path
from lli.logger import get_logger
from lli.session_resolver import ResolvedSession, SessionResolver, make_session_dir_name
from lli.timeutil import elapsed_seconds, parse_iso_datetime_aware

_MAX_SESSION_CLAIM_ATTEMPTS = 10_000


@dataclass
class AutoSessionState:
    """In-memory state for an automatically tracked capture session."""

    session_id: str
    canonical_key: str
    external_session_id: str | None
    agent: str
    rule: str
    match_source: str
    is_explicit: bool
    started_at: datetime
    last_activity_at: datetime
    allow_rollover: bool = False
    ended_at: datetime | None = None
    status: Literal["active", "closed"] = "active"
    next_seq: int = 1
    request_count: int = 0
    in_flight: int = 0
    resolved: ResolvedSession | None = None

    def to_meta_dict(self) -> dict[str, Any]:
        """Serialize session state into a metadata dictionary for SQLite upsert."""
        return {
            "session_id": self.session_id,
            "canonical_key": self.canonical_key,
            "external_session_id": self.external_session_id,
            "agent": self.agent,
            "rule": self.rule,
            "match_source": self.match_source,
            "capture_mode": "auto",
            "status": self.status,
            "started_at": self.started_at.isoformat(),
            "last_activity_at": self.last_activity_at.isoformat(),
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
        }


def should_rollover_session(
    state: AutoSessionState,
    resolved: ResolvedSession,
    now: datetime,
    fallback_idle_seconds: int,
) -> bool:
    """Return True when an idle fallback session should close and roll over."""
    if not (resolved.allow_rollover or state.allow_rollover):
        return False
    if state.in_flight != 0:
        return False
    return elapsed_seconds(now, state.last_activity_at) >= fallback_idle_seconds


def should_reap_idle_session(
    state: AutoSessionState,
    now: datetime,
    session_config: SessionConfig,
) -> bool:
    """Return True when an active auto session has exceeded its idle timeout."""
    if state.status != "active" or state.in_flight > 0:
        return False
    if state.is_explicit:
        timeout = session_config.idle_timeout_seconds
        if timeout <= 0:
            return False
    else:
        timeout = session_config.fallback_idle_seconds
    return elapsed_seconds(now, state.last_activity_at) >= timeout


class AutoSessionManager:
    """
    Concurrent multi-session controller for automatic watch mode.

    Routes requests to logical sessions using SessionResolver, assigns
    per-session sequence numbers at request start (preserving order across
    concurrent/out-of-order responses), and persists records asynchronously
    to SQLite via a sequential background writer thread.
    """

    def __init__(
        self,
        output_dir: str | Path | None = None,
        port: int = 9090,
        session_config: SessionConfig | None = None,
        *,
        masking_config: MaskingConfig | None = None,
        db_path: str | Path | None = None,
        save_raw_chunks: bool = False,
        capture_idle: bool = False,
        clock: Callable[[], datetime] | None = None,
        reaper_interval: float | None = None,
    ) -> None:
        self.output_dir = Path(output_dir).expanduser() if output_dir else get_default_trace_dir()
        self.port = port
        self.db_path = resolve_db_path(self.output_dir, db_path)
        self.save_raw_chunks = save_raw_chunks
        self.capture_idle = capture_idle
        self.session_config = session_config or SessionConfig()
        self.masking_config = masking_config
        self._now = clock or (lambda: datetime.now(timezone.utc))
        self.resolver = SessionResolver(
            self.session_config,
            masking_config=self.masking_config,
            clock=self._now,
        )
        self._logger = get_logger()

        self._lock = threading.Lock()
        self._sessions_by_key: dict[str, AutoSessionState] = {}
        self._sessions_by_id: dict[str, AutoSessionState] = {}
        self._session_locks: dict[str, SessionOwnershipLock] = {}

        self._store_lock = threading.Lock()
        self._store: TraceStore | None = None

        self._write_queue: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._writer_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._reaper_thread: threading.Thread | None = None

        if reaper_interval is not None:
            self._reaper_interval = max(0.05, reaper_interval)
        else:
            candidates = [self.session_config.fallback_idle_seconds]
            if self.session_config.idle_timeout_seconds > 0:
                candidates.append(self.session_config.idle_timeout_seconds)
            self._reaper_interval = min(5.0, max(0.5, min(candidates) / 4.0))

        self.output_dir.mkdir(parents=True, exist_ok=True)

    @property
    def watch_mode(self) -> str:
        """Watch capture mode identifier."""
        return "auto"

    def update_runtime_config(
        self,
        *,
        session_config: SessionConfig,
        masking_config: MaskingConfig,
        save_raw_chunks: bool,
        capture_idle: bool,
    ) -> None:
        """Hot-update session, masking, and storage flags without losing active state."""
        candidates = [session_config.fallback_idle_seconds]
        if session_config.idle_timeout_seconds > 0:
            candidates.append(session_config.idle_timeout_seconds)
        new_reaper_interval = min(5.0, max(0.5, min(candidates) / 4.0))

        self.resolver.update_config(session_config, masking_config=masking_config)
        with self._lock:
            self.session_config = session_config
            self.masking_config = masking_config
            self.save_raw_chunks = save_raw_chunks
            self.capture_idle = capture_idle
            self._reaper_interval = new_reaper_interval

    @property
    def store(self) -> TraceStore:
        """Return the active TraceStore, lazily opening it if accessed before initialize()."""
        with self._store_lock:
            if self._store is None:
                self._store = TraceStore(self.db_path)
            return self._store

    @property
    def active_session_ids(self) -> list[str]:
        """Sorted IDs of currently active auto-captured sessions."""
        with self._lock:
            return sorted(
                state.session_id
                for state in self._sessions_by_id.values()
                if state.status == "active"
            )

    @property
    def current_session(self) -> SessionContext | None:
        """Most recently active session as a SessionContext, or None if none active."""
        with self._lock:
            active = [s for s in self._sessions_by_id.values() if s.status == "active"]
            if not active:
                return None
            latest = max(active, key=lambda s: s.last_activity_at)
            return SessionContext(
                session_id=latest.session_id,
                start_time=latest.started_at,
                request_count=latest.request_count,
            )

    def initialize(self) -> None:
        """Open SQLite store, load existing explicit sessions for resume, and start threads."""
        self._stop_event.clear()
        with self._store_lock:
            if self._store is None:
                self._store = TraceStore(self.db_path)
        self._load_existing_explicit_sessions()

        self._writer_thread = threading.Thread(
            target=self._writer_loop,
            name="lli-auto-writer",
            daemon=True,
        )
        self._writer_thread.start()

        self._reaper_thread = threading.Thread(
            target=self._reaper_loop,
            name="lli-auto-reaper",
            daemon=True,
        )
        self._reaper_thread.start()
        self._logger.info("Initialized auto watch mode, database at %s", self.db_path)

    def _load_existing_explicit_sessions(self) -> None:
        """Load prior resumable auto sessions from SQLite so restarts resume cleanly."""
        if self._store is None:
            return

        now = self._now()
        for row in self._store.load_resumable_auto_sessions():
            session_id = str(row["id"])
            canonical_key = str(row["canonical_key"])
            raw_ext_id = row.get("external_session_id")
            has_ext_id = isinstance(raw_ext_id, str) and bool(raw_ext_id)
            ext_id = raw_ext_id if has_ext_id else None
            started_at = parse_iso_datetime_aware(row.get("started_at")) or now
            last_activity = parse_iso_datetime_aware(row.get("last_activity_at")) or started_at
            ended_at = parse_iso_datetime_aware(row.get("ended_at"))
            max_seq = int(row.get("max_seq") or 0)
            req_count = int(row.get("exchange_count") or 0)

            state = AutoSessionState(
                session_id=session_id,
                canonical_key=canonical_key,
                external_session_id=ext_id,
                agent=str(row.get("agent") or "auto"),
                rule=str(row.get("rule") or "unknown"),
                match_source=str(row.get("match_source") or "unknown"),
                is_explicit=has_ext_id,
                allow_rollover=False,
                started_at=started_at,
                last_activity_at=last_activity,
                ended_at=ended_at,
                status="closed",
                next_seq=max_seq + 1,
                request_count=req_count,
                in_flight=0,
            )
            self._sessions_by_key[canonical_key] = state
            # Preserve continuity for Hermes sessions saved via wildcard-header before
            # X-Hermes-Session-Id became a built-in rule.
            if canonical_key.startswith("wildcard:x-hermes-session-id:"):
                legacy_suffix = canonical_key.removeprefix("wildcard:x-hermes-session-id:")
                self._sessions_by_key.setdefault(f"hermes:{legacy_suffix}", state)
            self._sessions_by_id[session_id] = state

    def _evict_session_key_aliases(self, state: AutoSessionState) -> None:
        """Remove all canonical_key index entries (including legacy aliases) pointing to state."""
        for key in [k for k, v in self._sessions_by_key.items() if v is state]:
            self._sessions_by_key.pop(key, None)

    def _enqueue_task(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Queue a SQLite write task onto the sequential background writer."""
        self._write_queue.put(functools.partial(fn, *args, **kwargs))

    def _writer_loop(self) -> None:
        """Drain queued SQLite write tasks sequentially."""
        while True:
            task = self._write_queue.get()
            try:
                if task is None:
                    return
                task()
            except Exception as exc:
                self._logger.error("Auto-session write task failed: %s", exc)
            finally:
                self._write_queue.task_done()

    def _reaper_loop(self) -> None:
        """Periodically close idle auto sessions."""
        while not self._stop_event.wait(self._reaper_interval):
            try:
                self.reap_idle_sessions()
            except Exception as exc:
                self._logger.error("Idle session reaper error: %s", exc)

    def _claim_new_session_id_locked(
        self,
        now: datetime,
        agent: str,
        canonical_key: str,
        external_session_id: str | None,
        rule: str,
        match_source: str,
    ) -> str:
        """Generate and atomically claim a unique session ID in SQLite."""
        assert self._store is not None
        base_id = make_session_dir_name(now, agent, canonical_key)
        now_iso = now.isoformat()
        for attempt in range(_MAX_SESSION_CLAIM_ATTEMPTS):
            candidate = base_id if attempt == 0 else f"{base_id}_{attempt + 1}"
            if candidate in self._sessions_by_id:
                continue
            lock = SessionOwnershipLock.try_acquire(self.db_path, candidate)
            if lock is None:
                continue
            claimed = self._store.try_claim_auto_session(
                candidate,
                canonical_key=canonical_key,
                external_session_id=external_session_id,
                agent=agent,
                rule=rule,
                match_source=match_source,
                status="active",
                started_at=now_iso,
                last_activity_at=now_iso,
            )
            if claimed:
                self._session_locks[candidate] = lock
                return candidate
            lock.release()
        raise RuntimeError(
            f"Unable to claim a unique session ID for {base_id} "
            f"after {_MAX_SESSION_CLAIM_ATTEMPTS} attempts"
        )

    def on_request(
        self,
        url: str,
        raw_headers: Mapping[str, str],
        body: Any,
        request_record: dict[str, Any],
        *,
        masking_config: MaskingConfig | None = None,
    ) -> tuple[str | None, int | None]:
        """Resolve a request's session, assign sequence number, and enqueue SQLite write."""
        if self._store is None:
            raise RuntimeError("AutoSessionManager not initialized. Call initialize() first.")

        store = self._store
        now = self._now()
        with self._lock:
            resolved = self.resolver.resolve(url, raw_headers, body, masking_config=masking_config)
            if resolved is None:
                if self.capture_idle:
                    self._enqueue_task(
                        store.record_request,
                        dict(request_record),
                        session_id=None,
                    )
                return None, None

            state = self._sessions_by_key.get(resolved.canonical_key)
            if state is not None and should_rollover_session(
                state, resolved, now, self.session_config.fallback_idle_seconds
            ):
                state.status = "closed"
                state.ended_at = state.last_activity_at
                self._enqueue_task(
                    store.update_session_lifecycle,
                    state.session_id,
                    status="closed",
                    ended_at=state.ended_at.isoformat(),
                )
                self._sessions_by_key.pop(resolved.canonical_key, None)
                state = None

            if state is not None and state.session_id not in self._session_locks:
                lock = SessionOwnershipLock.try_acquire(self.db_path, state.session_id)
                if lock is None:
                    self._logger.warning(
                        "Session %s is owned by another active watch manager; "
                        "allocating a separate session",
                        state.session_id,
                    )
                    self._sessions_by_key.pop(resolved.canonical_key, None)
                    state = None
                else:
                    self._session_locks[state.session_id] = lock
                    max_seq, req_count = store.get_session_sequence_counters(state.session_id)
                    state.next_seq = max(state.next_seq, max_seq + 1)
                    state.request_count = max(state.request_count, req_count)

            if state is None:
                session_id = self._claim_new_session_id_locked(
                    now,
                    resolved.agent,
                    resolved.canonical_key,
                    resolved.external_session_id,
                    resolved.rule,
                    resolved.match_source,
                )
                state = AutoSessionState(
                    session_id=session_id,
                    canonical_key=resolved.canonical_key,
                    external_session_id=resolved.external_session_id,
                    agent=resolved.agent,
                    rule=resolved.rule,
                    match_source=resolved.match_source,
                    is_explicit=resolved.is_explicit,
                    allow_rollover=resolved.allow_rollover,
                    started_at=now,
                    last_activity_at=now,
                    resolved=resolved,
                )
                self._sessions_by_key[resolved.canonical_key] = state
                self._sessions_by_id[session_id] = state
            else:
                state.status = "active"
                state.ended_at = None
                state.resolved = resolved

            seq = state.next_seq
            state.next_seq += 1
            state.request_count += 1
            state.in_flight += 1
            if elapsed_seconds(now, state.last_activity_at) > 0:
                state.last_activity_at = now

            session_id = state.session_id
            meta_dict = state.to_meta_dict()
            req_payload = {"_session_id": session_id, **request_record}

            self._enqueue_task(
                store.record_request,
                req_payload,
                session_id=session_id,
                sequence_num=seq,
                auto_session_meta=meta_dict,
            )
            self.resolver.begin_request(resolved, at=now)

        return session_id, seq

    def on_response(
        self,
        session_id: str | None,
        seq: int | None,
        merged_response: dict[str, Any],
        *,
        raw_chunks: list[dict[str, Any]] | None = None,
        is_streaming: bool = False,
        chunk_count: int | None = None,
    ) -> None:
        """Enqueue SQLite update for a completed response."""
        if self._store is None:
            raise RuntimeError("AutoSessionManager not initialized. Call initialize() first.")

        store = self._store
        req_id = str(merged_response.get("request_id") or "")
        if session_id is None or seq is None:
            if self.capture_idle:
                self._enqueue_task(
                    store.record_response,
                    dict(merged_response),
                    request_id=req_id,
                    session_id=None,
                    raw_chunks=raw_chunks if self.save_raw_chunks else None,
                    is_streaming=is_streaming,
                    chunk_count=chunk_count,
                )
            return

        now = self._now()
        with self._lock:
            state = self._sessions_by_id.get(session_id)
            if state is None:
                return
            state.in_flight = max(0, state.in_flight - 1)
            if elapsed_seconds(now, state.last_activity_at) > 0:
                state.last_activity_at = now
            resolved_for_chain = state.resolved or ResolvedSession(
                canonical_key=state.canonical_key,
                external_session_id=state.external_session_id,
                agent=state.agent,
                rule=state.rule,
                match_source=state.match_source,
                is_explicit=state.is_explicit,
                allow_rollover=state.allow_rollover,
            )
            lifecycle = {
                "status": state.status,
                "last_activity_at": state.last_activity_at.isoformat(),
                "ended_at": state.ended_at.isoformat() if state.ended_at else None,
            }
            self._enqueue_task(
                store.record_response,
                dict(merged_response),
                request_id=req_id,
                session_id=session_id,
                sequence_num=seq,
                raw_chunks=raw_chunks if self.save_raw_chunks else None,
                is_streaming=is_streaming,
                chunk_count=chunk_count,
                auto_lifecycle=lifecycle,
            )
            self.resolver.record_response(merged_response.get("body"), resolved_for_chain, at=now)

    def on_flow_error(self, session_id: str | None) -> None:
        """Decrement in-flight counter when a flow fails before response completion."""
        if session_id is None:
            return
        with self._lock:
            state = self._sessions_by_id.get(session_id)
            if state is None:
                return
            state.in_flight = max(0, state.in_flight - 1)
            self.resolver.abort_request(state.resolved)

    def capture_request(
        self,
        url: str,
        raw_headers: Mapping[str, str],
        raw_body: Any,
        request_record: dict[str, Any],
        *,
        masking_config: MaskingConfig | None = None,
    ) -> CaptureTicket:
        """CaptureSink adapter: resolve session/sequence and enqueue request write."""
        session_id, seq = self.on_request(
            url,
            raw_headers,
            raw_body,
            request_record,
            masking_config=masking_config,
        )
        return CaptureTicket(
            request_id=str(request_record.get("id") or ""),
            session_id=session_id,
            sequence_num=seq,
        )

    def capture_response(
        self,
        ticket: CaptureTicket,
        response_record: dict[str, Any],
        *,
        raw_chunks: list[dict[str, Any]] | None = None,
        is_streaming: bool = False,
        chunk_count: int | None = None,
    ) -> None:
        """CaptureSink adapter: enqueue response write for a previously captured ticket."""
        self.on_response(
            ticket.session_id,
            ticket.sequence_num,
            response_record,
            raw_chunks=raw_chunks,
            is_streaming=is_streaming,
            chunk_count=chunk_count,
        )

    def capture_error(self, ticket: CaptureTicket) -> None:
        """CaptureSink adapter: release in-flight state on flow failure."""
        self.on_flow_error(ticket.session_id)

    def forget_session(self, session_id: str) -> None:
        """Evict a deleted session from memory, flush queued writes, and clear resolver state."""
        with self._lock:
            state = self._sessions_by_id.pop(session_id, None)
            if state is not None:
                self._evict_session_key_aliases(state)
                self.resolver.forget_canonical_key(state.canonical_key)

        self.flush(timeout=5.0)

        with self._lock:
            lock = self._session_locks.pop(session_id, None)
        if lock is not None:
            lock.release()

    def delete_session(self, session_id: str, *, timeout: float = 10.0) -> bool:
        """Evict memory/resolver state immediately and serialize DB deletion behind writes."""
        done = threading.Event()
        outcome: dict[str, Any] = {"deleted": False, "error": None}
        store = self.store

        def _delete_task() -> None:
            lock_to_release: SessionOwnershipLock | None = None
            try:
                outcome["deleted"] = store.delete_session(session_id)
            except BaseException as exc:
                outcome["error"] = exc
            finally:
                with self._lock:
                    lock_to_release = self._session_locks.pop(session_id, None)
                if lock_to_release is not None:
                    lock_to_release.release()
                done.set()

        with self._lock:
            state = self._sessions_by_id.pop(session_id, None)
            if state is not None:
                self._evict_session_key_aliases(state)
                self.resolver.forget_canonical_key(state.canonical_key)

            writer_alive = self._writer_thread is not None and self._writer_thread.is_alive()
            if writer_alive:
                self._write_queue.put(_delete_task)

        if writer_alive:
            if not done.wait(timeout=timeout):
                raise TimeoutError(f"Timed out waiting to delete session {session_id}")
        else:
            _delete_task()

        if outcome["error"] is not None:
            raise outcome["error"]
        return bool(outcome["deleted"])

    def reap_idle_sessions(self) -> list[str]:
        """Soft-close active sessions whose idle period has elapsed with no in-flight flows."""
        if self._store is None:
            return []

        store = self._store
        now = self._now()
        closed: list[str] = []
        with self._lock:
            for state in list(self._sessions_by_id.values()):
                if not should_reap_idle_session(state, now, self.session_config):
                    continue

                state.status = "closed"
                state.ended_at = now
                if state.allow_rollover and self._sessions_by_key.get(state.canonical_key) is state:
                    self._sessions_by_key.pop(state.canonical_key, None)

                self._enqueue_task(
                    store.update_session_lifecycle,
                    state.session_id,
                    status="closed",
                    ended_at=now.isoformat(),
                )
                closed.append(state.session_id)
        return closed

    def list_session_snapshots(self) -> list[dict[str, Any]]:
        """Return lightweight snapshots of tracked auto sessions for CLI status rendering."""
        with self._lock:
            snapshots: list[dict[str, Any]] = [
                {
                    "session_id": s.session_id,
                    "agent": s.agent,
                    "external_session_id": s.external_session_id,
                    "status": s.status,
                    "request_count": s.request_count,
                    "in_flight": s.in_flight,
                    "last_activity_at": s.last_activity_at,
                }
                for s in self._sessions_by_id.values()
            ]
        snapshots.sort(key=lambda item: item["last_activity_at"], reverse=True)
        return snapshots

    def flush(self, timeout: float = 10.0) -> None:
        """Wait until all queued SQLite writes complete or timeout expires."""
        deadline = time.monotonic() + timeout
        cond = self._write_queue.all_tasks_done
        with cond:
            while self._write_queue.unfinished_tasks > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._logger.warning("Timed out waiting for auto-session write queue to flush")
                    break
                cond.wait(timeout=remaining)

    def shutdown(self) -> None:
        """Stop reaper, mark active sessions closed, flush writer, and close store."""
        self._stop_event.set()
        if self._reaper_thread is not None and self._reaper_thread.is_alive():
            self._reaper_thread.join(timeout=2.0)
        self._reaper_thread = None

        now = self._now()
        if self._store is not None:
            store = self._store
            with self._lock:
                for state in self._sessions_by_id.values():
                    if state.status == "active":
                        state.status = "closed"
                        state.ended_at = now
                        self._enqueue_task(
                            store.update_session_lifecycle,
                            state.session_id,
                            status="closed",
                            ended_at=now.isoformat(),
                        )

        if self._writer_thread is not None:
            self._write_queue.put(None)
            self._writer_thread.join(timeout=10.0)
            self._writer_thread = None

        with self._lock:
            locks = list(self._session_locks.values())
            self._session_locks.clear()
        for lock in locks:
            lock.release()

        with self._store_lock:
            if self._store is not None:
                self._store.close()
                self._store = None
        self._logger.info("Auto watch mode shutdown complete")
