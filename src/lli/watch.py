"""
Watch mode for LLM Interceptor.

Provides continuous capture with session management:
- IDLE: Monitor traffic without session assignment
- RECORDING: Capture traffic with session ID injection
- PROCESSING: Extract, merge, and split session data
"""

from __future__ import annotations

import functools
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal, TextIO
from uuid import uuid4

from lli.config import MaskingConfig, SessionConfig, get_default_trace_dir
from lli.logger import get_logger
from lli.session_resolver import ResolvedSession, SessionResolver, make_session_dir_name

SESSION_METADATA_FILE = "session_meta.json"


class WatchState(Enum):
    """State machine states for watch mode."""

    IDLE = "IDLE"
    RECORDING = "RECORDING"
    PROCESSING = "PROCESSING"


@dataclass
class SessionContext:
    """
    Metadata for a recording session.

    Tracks the session ID, timestamps, and file offsets
    for extracting session data from the global log.
    """

    session_id: str
    start_time: datetime
    start_offset: int = 0
    end_offset: int = 0
    end_time: datetime | None = None
    request_count: int = 0

    @property
    def directory_name(self) -> str:
        """Generate directory name for this session."""
        return self.session_id


class GlobalLogger:
    """
    Thread-safe global log writer with offset tracking.

    Writes all captured traffic to a single JSONL file,
    providing methods to:
    - Write records with session ID injection
    - Track file position (byte offset)
    - Extract segments between two offsets
    """

    def __init__(self, filepath: str | Path):
        """
        Initialize the global logger.

        Args:
            filepath: Path to the global JSONL log file
        """
        self.filepath = Path(filepath)
        self._file: TextIO | None = None
        self._lock = threading.Lock()
        self._logger = get_logger()

        # Ensure parent directory exists
        self.filepath.parent.mkdir(parents=True, exist_ok=True)

    def open(self) -> None:
        """Open the log file for appending."""
        if self._file is None:
            self._file = open(self.filepath, "a", encoding="utf-8")
            self._logger.debug("Opened global log: %s", self.filepath)

    def close(self) -> None:
        """Close the log file."""
        if self._file:
            self._file.flush()
            self._file.close()
            self._file = None
            self._logger.debug("Closed global log: %s", self.filepath)

    def __enter__(self) -> GlobalLogger:
        """Context manager entry."""
        self.open()
        return self

    def __exit__(self, *args: object) -> None:
        """Context manager exit."""
        self.close()

    def write_record(self, data: dict[str, Any]) -> None:
        """
        Write a record to the global log.

        The record is immediately flushed to disk for durability.

        Args:
            data: Dictionary to write as JSON line
        """
        with self._lock:
            if self._file is None:
                raise RuntimeError("GlobalLogger not opened. Call open() first.")

            json_line = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            self._file.write(json_line + "\n")
            self._file.flush()

    def get_current_offset(self) -> int:
        """
        Get the current file position (byte offset).

        Returns:
            Current byte position at end of file
        """
        with self._lock:
            if self._file is None:
                raise RuntimeError("GlobalLogger not opened. Call open() first.")
            return self._file.tell()

    def extract_segment(
        self,
        start_offset: int,
        end_offset: int,
        dest_path: str | Path,
        filter_control_frames: bool = True,
    ) -> int:
        """
        Extract data between two offsets to a destination file.

        Uses file seek operations for efficient extraction without
        loading the entire log into memory.

        Args:
            start_offset: Starting byte position
            end_offset: Ending byte position
            dest_path: Path to write extracted data
            filter_control_frames: If True, skip control frames (_meta_type)

        Returns:
            Number of data records extracted
        """
        dest_path = Path(dest_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        record_count = 0

        with (
            open(self.filepath, encoding="utf-8") as src,
            open(dest_path, "w", encoding="utf-8") as dst,
        ):
            src.seek(start_offset)
            current_pos = start_offset

            while current_pos < end_offset:
                line = src.readline()
                if not line:
                    break

                current_pos = src.tell()

                # Skip empty lines
                line = line.strip()
                if not line:
                    continue

                # Filter control frames if requested
                if filter_control_frames and "_meta_type" in line:
                    continue

                # Write data line to destination
                dst.write(line + "\n")
                record_count += 1

        self._logger.info(
            "Extracted %d records from offset %d-%d to %s",
            record_count,
            start_offset,
            end_offset,
            dest_path,
        )

        return record_count


class WatchManager:
    """
    Main controller for watch mode operation.

    Manages the state machine and coordinates:
    - Session lifecycle (start/stop recording)
    - Global logger operations
    - Session data extraction and processing
    """

    def __init__(self, output_dir: str | Path | None = None, port: int = 9090):
        """
        Initialize the watch manager.

        Args:
            output_dir: Root directory for all output files (default: auto-detected)
            port: Proxy server port
        """
        self.output_dir = Path(output_dir) if output_dir else get_default_trace_dir()
        self.port = port
        self._logger = get_logger()
        self.is_auto_mode = False

        # State management
        self._state = WatchState.IDLE
        self._state_lock = threading.Lock()
        self._current_session: SessionContext | None = None
        self._session_seq = 1

        # Global log setup
        # Microsecond suffix keeps files distinct when multiple capture
        # processes (e.g. concurrent `lli run`) share the same output root.
        self._global_log_name = f"all_captured_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.jsonl"
        self._global_log_path = self.output_dir / self._global_log_name
        self._global_logger: GlobalLogger | None = None

        # Ensure output directory exists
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

    @property
    def active_session_ids(self) -> list[str]:
        """List of currently active session IDs."""
        session = self.current_session
        return [session.session_id] if session else []

    @property
    def global_log_path(self) -> Path:
        """Path to the global log file."""
        return self._global_log_path

    @property
    def next_session_id(self) -> int:
        """Next session sequence number."""
        return self._session_seq

    def initialize(self) -> None:
        """Initialize the global logger."""
        self._global_logger = GlobalLogger(self._global_log_path)
        self._global_logger.open()
        self._logger.info("Initialized watch mode, logging to %s", self._global_log_path)

    def shutdown(self) -> None:
        """Clean up resources."""
        if self._global_logger:
            self._global_logger.close()
            self._global_logger = None
        self._logger.info("Watch mode shutdown complete")

    def write_record(self, record: dict[str, Any], session_id: str | None = None) -> None:
        """
        Write a record to the global log with session ID injection.

        Args:
            record: Record data to write
            session_id: Optional session ID to override the current one.
                      Used for responses to requests that started in a previous session.
        """
        if not self._global_logger:
            raise RuntimeError("WatchManager not initialized. Call initialize() first.")

        # Inject session ID: use provided one, or current one, or None
        if session_id is None:
            session_id = self.current_session_id

        # Maintain per-session request count (for watch-mode status output).
        # Only count actual request records for the currently active recording session.
        if record.get("type") == "request":
            with self._state_lock:
                if (
                    self._state == WatchState.RECORDING
                    and self._current_session is not None
                    and session_id == self._current_session.session_id
                ):
                    self._current_session.request_count += 1

        record_with_session = {"_session_id": session_id, **record}

        self._global_logger.write_record(record_with_session)

    def start_recording(self) -> SessionContext:
        """
        Start a new recording session.

        Transitions from IDLE to RECORDING state.

        Returns:
            The newly created SessionContext

        Raises:
            RuntimeError: If not in IDLE state
        """
        with self._state_lock:
            if self._state != WatchState.IDLE:
                raise RuntimeError(f"Cannot start recording from {self._state} state")

            if not self._global_logger:
                raise RuntimeError("WatchManager not initialized")

            # Generate session ID (timestamp-based for easy identification).
            # A microsecond suffix makes IDs collision-proof even when several
            # capture processes record into the same output directory
            # concurrently (session directories are only created at processing
            # time, so a plain-second timestamp could collide).
            def _candidate_id(moment: datetime) -> str:
                return f"session_{moment.strftime('%Y%m%d_%H%M%S')}_{moment.microsecond:06d}"

            timestamp = datetime.now()
            session_id = _candidate_id(timestamp)

            while (self.output_dir / session_id).exists():
                from datetime import timedelta

                timestamp += timedelta(microseconds=1)
                session_id = _candidate_id(timestamp)

            # Write start marker
            start_marker = {
                "_meta_type": "session_start",
                "session_id": session_id,
                "timestamp": timestamp.isoformat(),
            }
            self._global_logger.write_record(start_marker)

            # Record offset AFTER the start marker
            start_offset = self._global_logger.get_current_offset()

            # Create session context
            session = SessionContext(
                session_id=session_id, start_time=timestamp, start_offset=start_offset
            )

            self._current_session = session
            self._state = WatchState.RECORDING

            self._logger.info("Started recording session: %s", session_id)
            return session

    def stop_recording(self) -> SessionContext:
        """
        Stop the current recording session.

        Transitions from RECORDING to PROCESSING state.

        Returns:
            The completed SessionContext with end offset

        Raises:
            RuntimeError: If not in RECORDING state
        """
        with self._state_lock:
            if self._state != WatchState.RECORDING:
                raise RuntimeError(f"Cannot stop recording from {self._state} state")

            if not self._global_logger or not self._current_session:
                raise RuntimeError("Invalid state: no active session")

            session = self._current_session

            # Record end offset BEFORE the end marker
            session.end_offset = self._global_logger.get_current_offset()
            session.end_time = datetime.now()

            # Write end marker
            end_marker = {
                "_meta_type": "session_end",
                "session_id": session.session_id,
                "timestamp": session.end_time.isoformat(),
            }
            self._global_logger.write_record(end_marker)

            self._state = WatchState.PROCESSING

            self._logger.info(
                "Stopped recording session: %s (offset %d-%d)",
                session.session_id,
                session.start_offset,
                session.end_offset,
            )
            return session

    def cancel_recording(self) -> SessionContext:
        """
        Cancel the current recording session without processing.

        Transitions from RECORDING back to IDLE state, clears the current
        session, and advances the session counter.

        Note:
            Captured traffic remains in the global log, but no session directory
            is created and no merge/split processing is performed.

        Returns:
            The cancelled SessionContext with end offset/time set.

        Raises:
            RuntimeError: If not in RECORDING state
        """
        with self._state_lock:
            if self._state != WatchState.RECORDING:
                raise RuntimeError(f"Cannot cancel recording from {self._state} state")

            if not self._global_logger or not self._current_session:
                raise RuntimeError("Invalid state: no active session")

            session = self._current_session

            # Record end offset/time at moment of cancellation
            session.end_offset = self._global_logger.get_current_offset()
            session.end_time = datetime.now()

            # Write cancel marker
            cancel_marker = {
                "_meta_type": "session_cancelled",
                "session_id": session.session_id,
                "timestamp": session.end_time.isoformat(),
            }
            self._global_logger.write_record(cancel_marker)

            # Transition back to IDLE without processing
            self._current_session = None
            self._session_seq += 1
            self._state = WatchState.IDLE

            self._logger.info(
                "Cancelled recording session: %s (offset %d-%d)",
                session.session_id,
                session.start_offset,
                session.end_offset,
            )
            return session

    def process_session(self, session: SessionContext) -> Path:
        """
        Process a completed session.

        Extracts session data, runs merge and split operations.
        Split output files are placed directly in the session directory.
        Transitions from PROCESSING to IDLE state.

        Args:
            session: The session to process

        Returns:
            Path to the session output directory

        Raises:
            RuntimeError: If not in PROCESSING state
        """
        with self._state_lock:
            if self._state != WatchState.PROCESSING:
                raise RuntimeError(f"Cannot process session from {self._state} state")

        if not self._global_logger:
            raise RuntimeError("WatchManager not initialized")

        # Create session directory
        session_dir = self.output_dir / session.directory_name
        session_dir.mkdir(parents=True, exist_ok=True)
        metadata_path = session_dir / SESSION_METADATA_FILE
        metadata_path.write_text(
            json.dumps(
                {
                    "session_id": session.session_id,
                    "started_at": session.start_time.isoformat(),
                    "ended_at": session.end_time.isoformat() if session.end_time else None,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        # Use temporary files for intermediate processing
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            raw_path = temp_path / "raw.jsonl"
            merged_path = temp_path / "merged.jsonl"

            # Extract raw data to temp file
            record_count = self._global_logger.extract_segment(
                session.start_offset, session.end_offset, raw_path, filter_control_frames=True
            )

            self._logger.info(
                "Extracted %d records for session %s", record_count, session.session_id
            )

            # Run merge and split if records exist
            if record_count > 0:
                from lli.merger import merge_streams

                try:
                    merge_stats = merge_streams(
                        raw_path, merged_path, session_id=session.session_id
                    )
                    self._logger.info(
                        "Merged %d requests (%d streaming, %d non-streaming)",
                        merge_stats["total_requests"],
                        merge_stats["streaming_requests"],
                        merge_stats["non_streaming_requests"],
                    )

                    # Run split - output directly to session directory
                    from lli.splitter import split_records

                    split_stats = split_records(merged_path, session_dir)
                    self._logger.info(
                        "Split into %d request files, %d response files",
                        split_stats["request_files"],
                        split_stats["response_files"],
                    )
                except Exception as e:
                    self._logger.error("Error processing session: %s", e)

        # Transition back to IDLE
        with self._state_lock:
            self._current_session = None
            self._session_seq += 1
            self._state = WatchState.IDLE

        self._logger.info("Session %s processing complete", session.session_id)
        return session_dir

    def get_session_dir(self, session: SessionContext) -> Path:
        """Get the output directory path for a session."""
        return self.output_dir / session.directory_name


_SPLIT_SEQ_RE = re.compile(r"^(\d+)_(request|response)_")


class _SessionDirLock:
    """Cross-process non-blocking advisory file lock for a session directory."""

    def __init__(self, file_obj: Any) -> None:
        self._file: Any = file_obj

    @classmethod
    def try_acquire(cls, lock_path: Path) -> _SessionDirLock | None:
        """Attempt to acquire an exclusive non-blocking lock on lock_path."""
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(lock_path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0, os.SEEK_END)
                if fh.tell() == 0:
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return cls(fh)
        except OSError:
            fh.close()
            return None

    def release(self) -> None:
        """Release the advisory lock and close the underlying handle."""
        if self._file is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                try:
                    self._file.seek(0)
                    msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None


def _scan_session_dir_counters(session_dir: Path) -> tuple[int, int]:
    """Return (max_seq, request_count) from split JSON files inside session_dir."""
    max_seq = 0
    req_count = 0
    if not session_dir.exists():
        return 0, 0
    for json_file in session_dir.glob("*.json"):
        match = _SPLIT_SEQ_RE.match(json_file.name)
        if not match:
            continue
        seq_num = int(match.group(1))
        if seq_num > max_seq:
            max_seq = seq_num
        if match.group(2) == "request":
            req_count += 1
    return max_seq, req_count


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Atomically write JSON to disk, retrying transient Windows file-lock errors."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
        for attempt in range(5):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.01)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _format_record_filename(seq: int, record_type: str, timestamp: Any) -> str:
    """Format split exchange filename matching RecordSplitter convention."""
    ts_str: str | None = None
    if isinstance(timestamp, str):
        ts = timestamp.rstrip("Z").replace("+00:00", "")
        if ts.endswith("Z"):
            ts = ts[:-1]
        try:
            ts_str = datetime.fromisoformat(ts).strftime("%Y-%m-%d_%H-%M-%S")
        except ValueError:
            ts_str = None
    elif isinstance(timestamp, datetime):
        ts_str = timestamp.strftime("%Y-%m-%d_%H-%M-%S")

    if ts_str is None:
        ts_str = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S")
    return f"{seq:03d}_{record_type}_{ts_str}.json"


def _parse_meta_datetime(raw: Any) -> datetime | None:
    """Parse an ISO datetime string from session_meta.json."""
    if not isinstance(raw, str) or not raw:
        return None
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def _elapsed_seconds(now: datetime, earlier: datetime) -> float:
    """Compute elapsed seconds safely across naive/aware datetimes."""
    if now.tzinfo is not None and earlier.tzinfo is None:
        earlier = earlier.replace(tzinfo=now.tzinfo)
    elif now.tzinfo is None and earlier.tzinfo is not None:
        earlier = earlier.replace(tzinfo=None)
    return (now - earlier).total_seconds()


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
    session_dir: Path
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
        """Serialize session state into session_meta.json payload."""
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


class AutoSessionManager:
    """
    Concurrent multi-session controller for automatic watch mode.

    Routes requests to logical sessions using SessionResolver, assigns
    per-session sequence numbers at request start (preserving order across
    concurrent/out-of-order responses), logs raw records to GlobalLogger,
    and materializes split JSON files asynchronously via a background writer.
    """

    def __init__(
        self,
        output_dir: str | Path | None = None,
        port: int = 9090,
        session_config: SessionConfig | None = None,
        masking_config: MaskingConfig | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        reaper_interval: float | None = None,
    ) -> None:
        self.output_dir = Path(output_dir) if output_dir else get_default_trace_dir()
        self.port = port
        self.session_config = session_config or SessionConfig()
        self.masking_config = masking_config
        self.is_auto_mode = True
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
        self._session_locks: dict[str, _SessionDirLock] = {}

        self._global_log_name = f"all_captured_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.jsonl"
        self._global_log_path = self.output_dir / self._global_log_name
        self._global_logger: GlobalLogger | None = None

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

    @property
    def global_log_path(self) -> Path:
        """Path to the global log file."""
        return self._global_log_path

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
        """Open global logger, load existing sessions for resume, and start background threads."""
        self._stop_event.clear()
        self._global_logger = GlobalLogger(self._global_log_path)
        self._global_logger.open()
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
        self._logger.info("Initialized auto watch mode, logging to %s", self._global_log_path)

    def _load_existing_explicit_sessions(self) -> None:
        """Scan output_dir for prior auto sessions with explicit IDs so restarts resume cleanly."""
        if not self.output_dir.exists():
            return

        now = self._now()
        for entry_dir in sorted(self.output_dir.iterdir()):
            if not entry_dir.is_dir() or not entry_dir.name.startswith("session_"):
                continue
            meta_path = entry_dir / SESSION_METADATA_FILE
            if not meta_path.exists():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                self._logger.debug("Skipping unreadable metadata %s: %s", meta_path, exc)
                continue

            if not isinstance(meta, dict) or meta.get("capture_mode") != "auto":
                continue

            ext_id = meta.get("external_session_id")
            canonical_key = meta.get("canonical_key")
            if not isinstance(canonical_key, str) or not canonical_key:
                continue
            has_ext_id = isinstance(ext_id, str) and bool(ext_id)
            if not has_ext_id and canonical_key != "fallback:unassigned":
                continue

            session_id = str(meta.get("session_id") or entry_dir.name)
            max_seq, req_count = _scan_session_dir_counters(entry_dir)

            started_at = _parse_meta_datetime(meta.get("started_at")) or now
            last_activity = _parse_meta_datetime(meta.get("last_activity_at")) or started_at
            ended_at = _parse_meta_datetime(meta.get("ended_at"))

            state = AutoSessionState(
                session_id=session_id,
                canonical_key=canonical_key,
                external_session_id=ext_id if has_ext_id else None,
                agent=str(meta.get("agent") or "auto"),
                rule=str(meta.get("rule") or "unknown"),
                match_source=str(meta.get("match_source") or "unknown"),
                is_explicit=has_ext_id,
                allow_rollover=False,
                session_dir=entry_dir,
                started_at=started_at,
                last_activity_at=last_activity,
                ended_at=ended_at,
                status="closed",
                next_seq=max_seq + 1,
                request_count=req_count,
                in_flight=0,
            )
            self._sessions_by_key[canonical_key] = state
            self._sessions_by_id[session_id] = state

    def _enqueue_json(self, path: Path, payload: dict[str, Any]) -> None:
        """Queue an atomic JSON write onto the sequential background writer."""
        self._write_queue.put(functools.partial(_atomic_write_json, path, payload))

    def _writer_loop(self) -> None:
        """Drain queued file-write tasks sequentially."""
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

    def _allocate_and_lock_session_locked(
        self, now: datetime, agent: str, canonical_key: str
    ) -> tuple[str, Path]:
        """Atomically create and lock a unique session directory under self._lock."""
        base_id = make_session_dir_name(now, agent, canonical_key)
        candidate = base_id
        suffix = 2
        while True:
            if candidate not in self._sessions_by_id:
                session_dir = self.output_dir / candidate
                try:
                    session_dir.mkdir(parents=True, exist_ok=False)
                except FileExistsError:
                    pass
                else:
                    lock = _SessionDirLock.try_acquire(session_dir / ".writer.lock")
                    if lock is not None:
                        self._session_locks[candidate] = lock
                        return candidate, session_dir
            candidate = f"{base_id}_{suffix}"
            suffix += 1

    def on_request(
        self,
        url: str,
        raw_headers: Mapping[str, str],
        body: Any,
        request_record: dict[str, Any],
        *,
        masking_config: MaskingConfig | None = None,
    ) -> tuple[str | None, int | None]:
        """Resolve a request's session, assign sequence ID, log globally, and enqueue write."""
        if not self._global_logger:
            raise RuntimeError("AutoSessionManager not initialized. Call initialize() first.")

        resolved = self.resolver.resolve(
            url, raw_headers, body, masking_config=masking_config
        )
        if resolved is None:
            self._global_logger.write_record({"_session_id": None, **request_record})
            return None, None

        now = self._now()
        with self._lock:
            state = self._sessions_by_key.get(resolved.canonical_key)
            if (
                state is not None
                and resolved.allow_rollover
                and state.in_flight == 0
                and _elapsed_seconds(now, state.last_activity_at)
                >= self.session_config.fallback_idle_seconds
            ):
                state.status = "closed"
                state.ended_at = state.last_activity_at
                closed_meta = state.to_meta_dict()
                closed_meta_path = state.session_dir / SESSION_METADATA_FILE
                self._enqueue_json(closed_meta_path, closed_meta)
                self._sessions_by_key.pop(resolved.canonical_key, None)
                state = None

            if state is not None and state.session_id not in self._session_locks:
                lock = _SessionDirLock.try_acquire(state.session_dir / ".writer.lock")
                if lock is None:
                    self._logger.warning(
                        "Session %s is locked by another watch process; "
                        "allocating separate session directory",
                        state.session_id,
                    )
                    self._sessions_by_key.pop(resolved.canonical_key, None)
                    state = None
                else:
                    self._session_locks[state.session_id] = lock
                    max_seq, req_count = _scan_session_dir_counters(state.session_dir)
                    state.next_seq = max(state.next_seq, max_seq + 1)
                    state.request_count = max(state.request_count, req_count)

            if state is None:
                session_id, session_dir = self._allocate_and_lock_session_locked(
                    now, resolved.agent, resolved.canonical_key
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
                    session_dir=session_dir,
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
            if _elapsed_seconds(now, state.last_activity_at) > 0:
                state.last_activity_at = now

            session_id = state.session_id
            session_dir = state.session_dir
            meta_dict = state.to_meta_dict()

            req_filename = _format_record_filename(seq, "request", request_record.get("timestamp"))
            req_path = session_dir / req_filename
            meta_path = session_dir / SESSION_METADATA_FILE
            req_payload = {"_session_id": session_id, **request_record}

            self._enqueue_json(req_path, req_payload)
            self._enqueue_json(meta_path, meta_dict)

        self.resolver.begin_request(resolved, at=now)
        self._global_logger.write_record(req_payload)
        return session_id, seq

    def on_response(
        self,
        session_id: str | None,
        seq: int | None,
        merged_response: dict[str, Any],
        *,
        raw_records: list[dict[str, Any]],
    ) -> None:
        """Log raw response records globally and enqueue materialized response JSON."""
        if not self._global_logger:
            raise RuntimeError("AutoSessionManager not initialized. Call initialize() first.")

        for raw in raw_records:
            self._global_logger.write_record({"_session_id": session_id, **raw})

        if session_id is None or seq is None:
            return

        now = self._now()
        resolved_for_chain: ResolvedSession | None = None
        with self._lock:
            state = self._sessions_by_id.get(session_id)
            if state is None:
                return
            state.in_flight = max(0, state.in_flight - 1)
            if _elapsed_seconds(now, state.last_activity_at) > 0:
                state.last_activity_at = now
            meta_dict = state.to_meta_dict()
            resolved_for_chain = state.resolved or ResolvedSession(
                canonical_key=state.canonical_key,
                external_session_id=state.external_session_id,
                agent=state.agent,
                rule=state.rule,
                match_source=state.match_source,
                is_explicit=state.is_explicit,
                allow_rollover=state.allow_rollover,
            )

            resp_filename = _format_record_filename(
                seq, "response", merged_response.get("timestamp")
            )
            resp_path = state.session_dir / resp_filename
            meta_path = state.session_dir / SESSION_METADATA_FILE
            resp_payload = dict(merged_response)

            self._enqueue_json(resp_path, resp_payload)
            self._enqueue_json(meta_path, meta_dict)

        self.resolver.record_response(merged_response.get("body"), resolved_for_chain, at=now)

    def on_flow_error(self, session_id: str | None) -> None:
        """Decrement in-flight counter when a flow fails before response completion."""
        if session_id is None:
            return
        resolved_to_abort: ResolvedSession | None = None
        with self._lock:
            state = self._sessions_by_id.get(session_id)
            if state is None:
                return
            state.in_flight = max(0, state.in_flight - 1)
            resolved_to_abort = state.resolved
        self.resolver.abort_request(resolved_to_abort)

    def reap_idle_sessions(self) -> list[str]:
        """Soft-close active sessions whose idle period has elapsed with no in-flight flows."""
        now = self._now()
        closed: list[str] = []
        with self._lock:
            for state in list(self._sessions_by_id.values()):
                if state.status != "active" or state.in_flight > 0:
                    continue
                if state.allow_rollover:
                    timeout = self.session_config.fallback_idle_seconds
                else:
                    timeout = self.session_config.idle_timeout_seconds
                    if timeout <= 0:
                        continue

                if _elapsed_seconds(now, state.last_activity_at) < timeout:
                    continue

                state.status = "closed"
                state.ended_at = now
                if (
                    state.allow_rollover
                    and self._sessions_by_key.get(state.canonical_key) is state
                ):
                    self._sessions_by_key.pop(state.canonical_key, None)

                meta_dict = state.to_meta_dict()
                meta_path = state.session_dir / SESSION_METADATA_FILE
                self._enqueue_json(meta_path, meta_dict)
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
        """Wait until all queued file writes complete or timeout expires."""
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
        """Stop reaper, finalize active session metadata, flush writer, and close global log."""
        self._stop_event.set()
        if self._reaper_thread is not None and self._reaper_thread.is_alive():
            self._reaper_thread.join(timeout=2.0)
        self._reaper_thread = None

        now = self._now()
        with self._lock:
            for state in self._sessions_by_id.values():
                if state.status == "active":
                    state.status = "closed"
                    state.ended_at = now
                    meta_dict = state.to_meta_dict()
                    meta_path = state.session_dir / SESSION_METADATA_FILE
                    self._enqueue_json(meta_path, meta_dict)

        if self._writer_thread is not None:
            self._write_queue.put(None)
            self._writer_thread.join(timeout=10.0)
            self._writer_thread = None

        with self._lock:
            locks = list(self._session_locks.values())
            self._session_locks.clear()
        for lock in locks:
            lock.release()

        if self._global_logger:
            self._global_logger.close()
            self._global_logger = None
        self._logger.info("Auto watch mode shutdown complete")
