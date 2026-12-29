"""Manual watch mode (`WatchManager`) and `lli run` session controller."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from lli.capture_sink import CaptureTicket
from lli.config import MaskingConfig, get_default_trace_dir
from lli.db import TraceStore, resolve_db_path
from lli.logger import get_logger


class WatchState(Enum):
    """State machine states for manual watch mode."""

    IDLE = "IDLE"
    RECORDING = "RECORDING"
    PROCESSING = "PROCESSING"


@dataclass
class SessionContext:
    """Metadata for an active recording session."""

    session_id: str
    start_time: datetime
    end_time: datetime | None = None
    request_count: int = 0


class WatchManager:
    """
    Main controller for manual watch mode and `lli run` capture.

    Manages the IDLE/RECORDING/PROCESSING state machine and persists
    captured sessions and exchanges into SQLite via TraceStore.
    """

    def __init__(
        self,
        output_dir: str | Path | None = None,
        port: int = 9090,
        *,
        db_path: str | Path | None = None,
        save_raw_chunks: bool = False,
        capture_idle: bool = False,
    ) -> None:
        """Initialize the watch manager."""
        self.output_dir = Path(output_dir).expanduser() if output_dir else get_default_trace_dir()
        self.port = port
        self.db_path = resolve_db_path(self.output_dir, db_path)
        self.save_raw_chunks = save_raw_chunks
        self.capture_idle = capture_idle
        self._logger = get_logger()

        self._state = WatchState.IDLE
        self._state_lock = threading.Lock()
        self._current_session: SessionContext | None = None
        self._session_seq = 1

        self._store_lock = threading.Lock()
        self._store: TraceStore | None = None

        self.output_dir.mkdir(parents=True, exist_ok=True)

    @property
    def state(self) -> WatchState:
        """Current state of the watch manager."""
        with self._state_lock:
            return self._state

    @property
    def current_session(self) -> SessionContext | None:
        """Currently active session, or None if idle."""
        with self._state_lock:
            return self._current_session

    @property
    def current_session_id(self) -> str | None:
        """ID of current session, or None if idle."""
        session = self.current_session
        return session.session_id if session else None

    @property
    def watch_mode(self) -> str:
        """Watch capture mode identifier."""
        return "manual"

    def update_runtime_config(
        self,
        *,
        save_raw_chunks: bool,
        capture_idle: bool,
    ) -> None:
        """Hot-update storage flags for manual watch mode."""
        self.save_raw_chunks = save_raw_chunks
        self.capture_idle = capture_idle

    @property
    def active_session_ids(self) -> list[str]:
        """List of currently active session IDs."""
        session = self.current_session
        return [session.session_id] if session else []

    @property
    def next_session_id(self) -> int:
        """Next session sequence number."""
        return self._session_seq

    @property
    def store(self) -> TraceStore:
        """Return the active TraceStore, lazily opening it if accessed before initialize()."""
        with self._store_lock:
            if self._store is None:
                self._store = TraceStore(self.db_path)
            return self._store

    def initialize(self) -> None:
        """Initialize the SQLite trace store."""
        with self._store_lock:
            if self._store is None:
                self._store = TraceStore(self.db_path)
        self._logger.info("Initialized trace store at %s", self.db_path)

    def shutdown(self) -> None:
        """Clean up resources."""
        with self._store_lock:
            if self._store is not None:
                self._store.close()
                self._store = None
        self._logger.info("Trace store shutdown complete")

    def record_request(
        self,
        record: dict[str, Any],
        session_id: str | None = None,
    ) -> tuple[str, str] | None:
        """Persist an intercepted request record to SQLite."""
        if self._store is None:
            raise RuntimeError("WatchManager not initialized. Call initialize() first.")

        target_session_id = session_id if session_id is not None else self.current_session_id
        if target_session_id is None and not self.capture_idle:
            return None

        if target_session_id is not None:
            with self._state_lock:
                if (
                    self._state == WatchState.RECORDING
                    and self._current_session is not None
                    and target_session_id == self._current_session.session_id
                ):
                    self._current_session.request_count += 1

        return self._store.record_request(record, session_id=target_session_id)

    def record_response(
        self,
        record: dict[str, Any],
        *,
        request_id: str,
        session_id: str | None = None,
        raw_chunks: list[dict[str, Any]] | None = None,
        is_streaming: bool = False,
        chunk_count: int | None = None,
    ) -> None:
        """Persist an intercepted response record to SQLite."""
        if self._store is None:
            raise RuntimeError("WatchManager not initialized. Call initialize() first.")

        if session_id is None and not self.capture_idle:
            return

        self._store.record_response(
            record,
            request_id=request_id,
            session_id=session_id,
            raw_chunks=raw_chunks if self.save_raw_chunks else None,
            is_streaming=is_streaming,
            chunk_count=chunk_count,
        )

    def capture_request(
        self,
        url: str,
        raw_headers: Mapping[str, str],
        raw_body: Any,
        request_record: dict[str, Any],
        *,
        masking_config: MaskingConfig | None = None,
    ) -> CaptureTicket:
        """CaptureSink adapter: record a request under the current manual session."""
        del url, raw_headers, raw_body, masking_config
        session_id = self.current_session_id
        req_id = str(request_record.get("id") or "")
        try:
            self.record_request(request_record, session_id=session_id)
        except Exception as exc:
            self._logger.error("Failed to record request %s: %s", req_id[:8], exc)
        return CaptureTicket(
            request_id=req_id,
            session_id=session_id,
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
        """CaptureSink adapter: record a response for a previously captured ticket."""
        self.record_response(
            response_record,
            request_id=ticket.request_id,
            session_id=ticket.session_id,
            raw_chunks=raw_chunks,
            is_streaming=is_streaming,
            chunk_count=chunk_count,
        )

    def capture_error(self, ticket: CaptureTicket) -> None:
        """CaptureSink adapter: manual mode tracks no per-flow in-flight counter."""
        del ticket

    def start_recording(self, *, source: str = "watch") -> SessionContext:
        """
        Start a new recording session.

        Transitions from IDLE to RECORDING state.
        """
        with self._state_lock:
            if self._state != WatchState.IDLE:
                raise RuntimeError(f"Cannot start recording from {self._state} state")

            if self._store is None:
                raise RuntimeError("WatchManager not initialized")

            def _candidate_id(moment: datetime) -> str:
                return f"session_{moment.strftime('%Y%m%d_%H%M%S')}_{moment.microsecond:06d}"

            timestamp = datetime.now(timezone.utc)
            capture_mode = "run" if source == "run" else "manual"
            while True:
                session_id = _candidate_id(timestamp)
                if self._store.session_exists(session_id):
                    timestamp += timedelta(microseconds=1)
                    continue
                try:
                    self._store.create_session(
                        session_id,
                        source=source,
                        capture_mode=capture_mode,
                        status="recording",
                        started_at=timestamp.isoformat(),
                    )
                    break
                except sqlite3.IntegrityError:
                    timestamp += timedelta(microseconds=1)

            session = SessionContext(session_id=session_id, start_time=timestamp)
            self._current_session = session
            self._state = WatchState.RECORDING

            self._logger.info("Started recording session: %s", session_id)
            return session

    def stop_recording(self) -> SessionContext:
        """Stop the current recording session (RECORDING -> PROCESSING)."""
        with self._state_lock:
            if self._state != WatchState.RECORDING:
                raise RuntimeError(f"Cannot stop recording from {self._state} state")

            if self._store is None or self._current_session is None:
                raise RuntimeError("Invalid state: no active session")

            session = self._current_session
            session.end_time = datetime.now(timezone.utc)
            self._state = WatchState.PROCESSING

            self._logger.info("Stopped recording session: %s", session.session_id)
            return session

    def cancel_recording(self) -> SessionContext:
        """Cancel the current recording session (RECORDING -> IDLE)."""
        with self._state_lock:
            if self._state != WatchState.RECORDING:
                raise RuntimeError(f"Cannot cancel recording from {self._state} state")

            if self._store is None or self._current_session is None:
                raise RuntimeError("Invalid state: no active session")

            session = self._current_session
            session.end_time = datetime.now(timezone.utc)
            self._store.cancel_session(session.session_id, ended_at=session.end_time.isoformat())

            self._current_session = None
            self._session_seq += 1
            self._state = WatchState.IDLE

            self._logger.info("Cancelled recording session: %s", session.session_id)
            return session

    def process_session(self, session: SessionContext) -> Path:
        """Finalize a completed session in SQLite and return the database path."""
        with self._state_lock:
            if self._state != WatchState.PROCESSING:
                raise RuntimeError(f"Cannot process session from {self._state} state")

        if self._store is None:
            raise RuntimeError("WatchManager not initialized")

        end_iso = session.end_time.isoformat() if session.end_time else None
        self._store.finish_session(session.session_id, ended_at=end_iso, status="completed")

        with self._state_lock:
            self._current_session = None
            self._session_seq += 1
            self._state = WatchState.IDLE

        self._logger.info("Session %s processing complete", session.session_id)
        return self.db_path
