"""SQLite storage layer for LLM Interceptor."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from lli.config import get_default_trace_dir
from lli.logger import get_logger
from lli.metadata import (
    extract_client_session_id,
    parse_iso_datetime,
    parse_session_timestamp,
    parse_split_filename_timestamp,
)
from lli.providers import (
    detect_provider,
    extract_cache_tokens,
    extract_request_model,
    extract_request_tool_names,
    extract_response_model,
    extract_response_tool_names,
    extract_response_usage_dict,
    extract_system_prompt_key,
    normalize_usage_metrics,
)

DEFAULT_DB_FILENAME = "lli.db"
SCHEMA_VERSION = 2

_DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS sessions (
        id                  TEXT PRIMARY KEY,
        source              TEXT NOT NULL DEFAULT 'watch',
        capture_mode        TEXT,
        status              TEXT NOT NULL DEFAULT 'active',
        canonical_key       TEXT,
        external_session_id TEXT,
        agent               TEXT,
        rule                TEXT,
        match_source        TEXT,
        started_at          TEXT NOT NULL,
        last_activity_at    TEXT,
        ended_at            TEXT,
        duration_ms         INTEGER NOT NULL DEFAULT 0,
        request_count       INTEGER NOT NULL DEFAULT 0,
        failed_count        INTEGER NOT NULL DEFAULT 0,
        total_latency_ms    REAL NOT NULL DEFAULT 0.0,
        total_input_tokens  INTEGER NOT NULL DEFAULT 0,
        total_output_tokens INTEGER NOT NULL DEFAULT 0,
        total_tokens        INTEGER NOT NULL DEFAULT 0,
        label               TEXT,
        command_json        TEXT,
        exit_code           INTEGER,
        interrupted         INTEGER NOT NULL DEFAULT 0,
        proxy_port          INTEGER,
        lli_version         TEXT,
        note                TEXT NOT NULL DEFAULT '',
        created_at          REAL NOT NULL,
        updated_at          REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_sessions_started ON sessions(started_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_label ON sessions(label)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_canonical_key ON sessions(canonical_key)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_external_id ON sessions(external_session_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_agent ON sessions(agent)",
    """
    CREATE TABLE IF NOT EXISTS exchanges (
        id                  TEXT PRIMARY KEY,
        session_id          TEXT REFERENCES sessions(id) ON DELETE CASCADE,
        sequence_num        INTEGER NOT NULL,
        sequence_id         TEXT NOT NULL,
        timestamp           TEXT NOT NULL,
        response_timestamp  TEXT,
        method              TEXT NOT NULL DEFAULT 'POST',
        url                 TEXT NOT NULL DEFAULT '',
        provider            TEXT NOT NULL DEFAULT 'unknown',
        model               TEXT NOT NULL DEFAULT 'unknown-model',
        response_model      TEXT,
        status_code         INTEGER,
        latency_ms          REAL NOT NULL DEFAULT 0.0,
        is_streaming        INTEGER NOT NULL DEFAULT 0,
        has_response        INTEGER NOT NULL DEFAULT 0,
        chunk_count         INTEGER NOT NULL DEFAULT 0,
        error               TEXT,
        system_prompt_key   TEXT NOT NULL DEFAULT '',
        tool_names_json     TEXT NOT NULL DEFAULT '[]',
        input_tokens        INTEGER,
        output_tokens       INTEGER,
        total_tokens        INTEGER,
        cache_read_tokens   INTEGER,
        cache_write_tokens  INTEGER,
        client_session_id   TEXT,
        note                TEXT NOT NULL DEFAULT '',
        created_at          REAL NOT NULL
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_exchanges_session_seq
    ON exchanges(session_id, sequence_num) WHERE session_id IS NOT NULL
    """,
    "CREATE INDEX IF NOT EXISTS idx_exchanges_session_seq_id ON exchanges(session_id, sequence_id)",
    "CREATE INDEX IF NOT EXISTS idx_exchanges_timestamp ON exchanges(timestamp DESC)",
    "CREATE INDEX IF NOT EXISTS idx_exchanges_model ON exchanges(model)",
    "CREATE INDEX IF NOT EXISTS idx_exchanges_client_session ON exchanges(client_session_id)",
    """
    CREATE TABLE IF NOT EXISTS exchange_payloads (
        exchange_id       TEXT PRIMARY KEY REFERENCES exchanges(id) ON DELETE CASCADE,
        request_json      TEXT,
        response_json     TEXT,
        payload_encoding  TEXT NOT NULL DEFAULT 'json'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS raw_chunks (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        exchange_id  TEXT NOT NULL REFERENCES exchanges(id) ON DELETE CASCADE,
        chunk_index  INTEGER NOT NULL,
        timestamp    TEXT NOT NULL,
        content_json TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_raw_chunks_exchange ON raw_chunks(exchange_id, chunk_index)",
)

_VISIBLE_SESSION_CLAUSE = (
    "status != 'cancelled' AND (status IN ('completed', 'closed', 'active') OR request_count > 0)"
)


def resolve_db_path(
    output_dir: str | Path | None = None,
    db_path: str | Path | None = None,
) -> Path:
    """Resolve the SQLite database path from explicit db_path or output_dir."""
    if db_path is not None:
        raw = str(db_path).strip()
        if raw:
            return Path(raw).expanduser()
    base = Path(output_dir).expanduser() if output_dir is not None else get_default_trace_dir()
    return base / DEFAULT_DB_FILENAME


def _json_dumps(value: Any) -> str:
    """Serialize any payload to UTF-8 JSON text safely."""
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except TypeError:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _json_loads_safe(raw: str | None) -> Any:
    """Decode JSON string, returning None if absent or invalid."""
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _dedupe_strs(items: list[str]) -> list[str]:
    """Deduplicate strings while preserving insertion order."""
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _safe_int(value: Any) -> int | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return int(value)
    return None


def _safe_float(value: Any) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _format_filename_ts(timestamp: Any) -> str:
    dt = parse_iso_datetime(timestamp)
    if dt is not None:
        return dt.strftime("%Y-%m-%d_%H-%M-%S")
    return datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S")


_EXPORT_META_FILES = frozenset({"session_meta.json", "run_meta.json", "annotations.json"})


def _parse_split_file(file_path: Path) -> tuple[str, str] | None:
    if file_path.name in _EXPORT_META_FILES:
        return None
    parts = file_path.stem.split("_")
    if len(parts) < 2:
        return None
    seq_id, record_type = parts[0], parts[1]
    if record_type not in {"request", "response"}:
        return None
    return seq_id, record_type


def _clean_export_dir(out_dir: Path) -> None:
    """Remove prior LLI session-export artifacts from out_dir before overwriting."""
    for entry in list(out_dir.iterdir()):
        if entry.is_file() and (
            entry.name in _EXPORT_META_FILES or _parse_split_file(entry) is not None
        ):
            entry.unlink()

    split_dir = out_dir / "split_output"
    if split_dir.is_dir():
        for entry in list(split_dir.iterdir()):
            if entry.is_file() and _parse_split_file(entry) is not None:
                entry.unlink()
        if not any(split_dir.iterdir()):
            split_dir.rmdir()


def is_legacy_session_dir(path: Path) -> bool:
    """Return True if path looks like a legacy captured session directory."""
    if not path.is_dir():
        return False
    for marker in ("session_meta.json", "run_meta.json", "annotations.json"):
        if (path / marker).exists():
            return True
    split_dir = path / "split_output"
    if split_dir.is_dir() and any(split_dir.glob("*.json")):
        return True
    if parse_session_timestamp(path.name) is not None:
        return True
    return any(path.glob("*.json"))


_is_legacy_session_dir = is_legacy_session_dir


def _read_json_file(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


class TraceStore:
    """Thread-safe and process-safe SQLite store for LLI sessions and exchanges."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self._logger = get_logger()
        self._init_schema()

    def __enter__(self) -> TraceStore:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        """Close any store-level resources (connections are short-lived per operation)."""
        return None

    def _open_raw_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with self._write_lock:
            conn = self._open_raw_connection()
            try:
                version_row = conn.execute("PRAGMA user_version").fetchone()
                current_version = int(version_row[0]) if version_row else 0
                if current_version == 0:
                    page_count_row = conn.execute("PRAGMA page_count").fetchone()
                    if page_count_row and int(page_count_row[0]) == 0:
                        conn.execute("PRAGMA auto_vacuum = INCREMENTAL")

                try:
                    conn.execute("PRAGMA journal_mode = WAL")
                except sqlite3.OperationalError:
                    # Another process may hold the lock briefly during concurrent startup
                    pass

                conn.execute("BEGIN IMMEDIATE")
                try:
                    v_row = conn.execute("PRAGMA user_version").fetchone()
                    db_version = int(v_row[0]) if v_row else 0
                    if db_version < 1:
                        for stmt in _DDL_STATEMENTS:
                            conn.execute(stmt)
                    if db_version < 2:
                        self._migrate_v2_anthropic_total_tokens(conn)
                    if db_version < SCHEMA_VERSION:
                        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            finally:
                conn.close()

    @staticmethod
    def _migrate_v2_anthropic_total_tokens(conn: sqlite3.Connection) -> None:
        """Backfill Anthropic cache tokens into saved exchange and session total_tokens."""
        cursor = conn.execute(
            """
            UPDATE exchanges
            SET total_tokens = COALESCE(input_tokens, 0)
                             + COALESCE(output_tokens, 0)
                             + COALESCE(cache_read_tokens, 0)
                             + COALESCE(cache_write_tokens, 0)
            WHERE provider = 'anthropic'
              AND total_tokens = COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)
              AND (COALESCE(cache_read_tokens, 0) > 0 OR COALESCE(cache_write_tokens, 0) > 0)
            """
        )
        if cursor.rowcount > 0:
            conn.execute(
                """
                UPDATE sessions
                SET total_tokens = COALESCE(
                    (SELECT SUM(COALESCE(e.total_tokens, 0))
                     FROM exchanges e
                     WHERE e.session_id = sessions.id),
                    0
                )
                WHERE id IN (
                    SELECT DISTINCT session_id FROM exchanges
                    WHERE provider = 'anthropic' AND session_id IS NOT NULL
                )
                """
            )

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        if write:
            with self._write_lock:
                conn = self._open_raw_connection()
                try:
                    conn.execute("PRAGMA synchronous = NORMAL")
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        yield conn
                        if conn.in_transaction:
                            conn.execute("COMMIT")
                    except Exception:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
                finally:
                    conn.close()
        else:
            conn = self._open_raw_connection()
            try:
                yield conn
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Session lifecycle
    # ------------------------------------------------------------------

    def session_exists(self, session_id: str) -> bool:
        """Return True if a session row with this ID exists."""
        with self._connection(write=False) as conn:
            row = conn.execute(
                "SELECT 1 FROM sessions WHERE id = ? LIMIT 1",
                (session_id,),
            ).fetchone()
            return row is not None

    def create_session(
        self,
        session_id: str,
        *,
        source: str = "watch",
        capture_mode: str | None = None,
        status: str = "recording",
        started_at: str | None = None,
        last_activity_at: str | None = None,
        ended_at: str | None = None,
        canonical_key: str | None = None,
        external_session_id: str | None = None,
        agent: str | None = None,
        rule: str | None = None,
        match_source: str | None = None,
        label: str | None = None,
        command: list[str] | None = None,
        proxy_port: int | None = None,
        lli_version: str | None = None,
    ) -> None:
        """Create a new session row in SQLite."""
        now_iso = started_at or datetime.now(timezone.utc).isoformat()
        now_ts = time.time()
        cmd_json = _json_dumps(command) if command is not None else None
        with self._connection(write=True) as conn:
            conn.execute(
                """
                INSERT INTO sessions (
                    id, source, capture_mode, status,
                    canonical_key, external_session_id, agent, rule, match_source,
                    started_at, last_activity_at, ended_at,
                    label, command_json, proxy_port, lli_version,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    source,
                    capture_mode,
                    status,
                    canonical_key,
                    external_session_id,
                    agent,
                    rule,
                    match_source,
                    now_iso,
                    last_activity_at or now_iso,
                    ended_at,
                    label,
                    cmd_json,
                    proxy_port,
                    lli_version,
                    now_ts,
                    now_ts,
                ),
            )

    def ensure_session(
        self,
        session_id: str,
        *,
        source: str = "auto",
        capture_mode: str | None = "auto",
        status: str = "active",
        started_at: str | None = None,
    ) -> None:
        """Ensure a session row exists without overwriting existing metadata."""
        now_iso = started_at or datetime.now(timezone.utc).isoformat()
        now_ts = time.time()
        with self._connection(write=True) as conn:
            self._ensure_session_conn(
                conn,
                session_id,
                source=source,
                capture_mode=capture_mode,
                status=status,
                started_at=now_iso,
                now_ts=now_ts,
            )

    def _ensure_session_conn(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        *,
        source: str = "auto",
        capture_mode: str | None = None,
        status: str = "active",
        started_at: str | None = None,
        now_ts: float | None = None,
    ) -> None:
        ts_iso = started_at or datetime.now(timezone.utc).isoformat()
        ts_num = now_ts if now_ts is not None else time.time()
        conn.execute(
            """
            INSERT OR IGNORE INTO sessions (
                id, source, capture_mode, status, started_at, last_activity_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, source, capture_mode, status, ts_iso, ts_iso, ts_num, ts_num),
        )

    def upsert_auto_session(
        self,
        session_id: str,
        *,
        canonical_key: str,
        external_session_id: str | None,
        agent: str,
        rule: str,
        match_source: str,
        status: str,
        started_at: str,
        last_activity_at: str,
        ended_at: str | None = None,
    ) -> None:
        """Insert or update lifecycle metadata for an auto-captured session."""
        now_ts = time.time()
        with self._connection(write=True) as conn:
            self._upsert_auto_session_conn(
                conn,
                session_id=session_id,
                canonical_key=canonical_key,
                external_session_id=external_session_id,
                agent=agent,
                rule=rule,
                match_source=match_source,
                status=status,
                started_at=started_at,
                last_activity_at=last_activity_at,
                ended_at=ended_at,
                now_ts=now_ts,
            )

    def _upsert_auto_session_conn(
        self,
        conn: sqlite3.Connection,
        *,
        session_id: str,
        canonical_key: str,
        external_session_id: str | None,
        agent: str,
        rule: str,
        match_source: str,
        status: str,
        started_at: str,
        last_activity_at: str,
        ended_at: str | None,
        now_ts: float,
    ) -> None:
        conn.execute(
            """
            INSERT INTO sessions (
                id, source, capture_mode, status,
                canonical_key, external_session_id, agent, rule, match_source,
                started_at, last_activity_at, ended_at,
                created_at, updated_at
            ) VALUES (?, 'auto', 'auto', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                capture_mode = 'auto',
                status = excluded.status,
                canonical_key = excluded.canonical_key,
                external_session_id = excluded.external_session_id,
                agent = excluded.agent,
                rule = excluded.rule,
                match_source = excluded.match_source,
                last_activity_at = excluded.last_activity_at,
                ended_at = excluded.ended_at,
                updated_at = excluded.updated_at
            """,
            (
                session_id,
                status,
                canonical_key,
                external_session_id,
                agent,
                rule,
                match_source,
                started_at,
                last_activity_at,
                ended_at,
                now_ts,
                now_ts,
            ),
        )

    def update_session_lifecycle(
        self,
        session_id: str,
        *,
        status: str,
        last_activity_at: str | None = None,
        ended_at: str | None = None,
    ) -> None:
        """Update lifecycle status/timestamps for an existing session."""
        now_ts = time.time()
        with self._connection(write=True) as conn:
            self._update_session_lifecycle_conn(
                conn,
                session_id,
                status=status,
                last_activity_at=last_activity_at,
                ended_at=ended_at,
                now_ts=now_ts,
            )

    def _update_session_lifecycle_conn(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        *,
        status: str,
        last_activity_at: str | None = None,
        ended_at: str | None = None,
        now_ts: float,
    ) -> None:
        if last_activity_at is not None:
            conn.execute(
                """
                UPDATE sessions
                SET status = ?, last_activity_at = ?, ended_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, last_activity_at, ended_at, now_ts, session_id),
            )
        else:
            conn.execute(
                """
                UPDATE sessions
                SET status = ?, ended_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, ended_at, now_ts, session_id),
            )

    def try_claim_auto_session(
        self,
        session_id: str,
        *,
        canonical_key: str,
        external_session_id: str | None,
        agent: str,
        rule: str,
        match_source: str,
        status: str,
        started_at: str,
        last_activity_at: str,
    ) -> bool:
        """Atomically claim a new auto-session ID; return False if ID already exists."""
        now_ts = time.time()
        with self._connection(write=True) as conn:
            try:
                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, source, capture_mode, status,
                        canonical_key, external_session_id, agent, rule, match_source,
                        started_at, last_activity_at, created_at, updated_at
                    ) VALUES (?, 'auto', 'auto', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        status,
                        canonical_key,
                        external_session_id,
                        agent,
                        rule,
                        match_source,
                        started_at,
                        last_activity_at,
                        now_ts,
                        now_ts,
                    ),
                )
                return True
            except sqlite3.IntegrityError:
                return False

    def get_session_sequence_counters(self, session_id: str) -> tuple[int, int]:
        """Return (max_sequence_num, exchange_count) for session_id."""
        with self._connection(write=False) as conn:
            row = conn.execute(
                """
                SELECT COALESCE(MAX(sequence_num), 0) AS max_seq,
                       COUNT(id) AS exchange_count
                FROM exchanges
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
            if row is None:
                return 0, 0
            return int(row["max_seq"] or 0), int(row["exchange_count"] or 0)

    def load_resumable_auto_sessions(self) -> list[dict[str, Any]]:
        """Load prior resumable auto sessions (including crash-left active and unassigned)."""
        with self._connection(write=False) as conn:
            rows = conn.execute(
                """
                SELECT
                    s.id,
                    s.canonical_key,
                    s.external_session_id,
                    s.agent,
                    s.rule,
                    s.match_source,
                    s.started_at,
                    s.last_activity_at,
                    s.ended_at,
                    s.status,
                    COALESCE(MAX(e.sequence_num), 0) AS max_seq,
                    COUNT(e.id) AS exchange_count
                FROM sessions s
                LEFT JOIN exchanges e ON e.session_id = s.id
                WHERE s.capture_mode = 'auto'
                  AND s.canonical_key IS NOT NULL
                  AND (
                      s.external_session_id IS NOT NULL
                      OR s.canonical_key = 'fallback:unassigned'
                  )
                  AND s.status IN ('closed', 'active')
                GROUP BY s.id
                ORDER BY s.started_at ASC, s.id ASC
                """
            ).fetchall()
            return [dict(row) for row in rows]

    def finish_session(
        self,
        session_id: str,
        *,
        ended_at: str | None = None,
        status: str = "completed",
    ) -> None:
        """Finalize a session and recompute its aggregated statistics."""
        end_iso = ended_at or datetime.now(timezone.utc).isoformat()
        now_ts = time.time()
        with self._connection(write=True) as conn:
            conn.execute(
                """
                UPDATE sessions
                SET status = ?, ended_at = ?, last_activity_at = COALESCE(last_activity_at, ?),
                    updated_at = ?
                WHERE id = ?
                """,
                (status, end_iso, end_iso, now_ts, session_id),
            )
            self._recompute_session_stats(conn, session_id)

    def cancel_session(self, session_id: str, *, ended_at: str | None = None) -> None:
        """Mark a recording session as cancelled (hidden from Web UI, kept in DB)."""
        end_iso = ended_at or datetime.now(timezone.utc).isoformat()
        now_ts = time.time()
        with self._connection(write=True) as conn:
            conn.execute(
                """
                UPDATE sessions
                SET status = 'cancelled', ended_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (end_iso, now_ts, session_id),
            )

    def update_run_metadata(
        self,
        session_id: str,
        *,
        command: list[str],
        label: str | None,
        started_at: str,
        ended_at: str,
        duration_seconds: float,
        exit_code: int,
        interrupted: bool,
        proxy_port: int,
        lli_version: str,
    ) -> None:
        """Persist `lli run` execution metadata on the session row."""
        now_ts = time.time()
        duration_ms = max(int(round(duration_seconds * 1000)), 0)
        with self._connection(write=True) as conn:
            conn.execute(
                """
                UPDATE sessions
                SET source = 'run',
                    capture_mode = 'run',
                    label = ?,
                    command_json = ?,
                    started_at = ?,
                    ended_at = ?,
                    duration_ms = ?,
                    exit_code = ?,
                    interrupted = ?,
                    proxy_port = ?,
                    lli_version = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    label,
                    _json_dumps(command),
                    started_at,
                    ended_at,
                    duration_ms,
                    exit_code,
                    1 if interrupted else 0,
                    proxy_port,
                    lli_version,
                    now_ts,
                    session_id,
                ),
            )

    def delete_session(self, session_id: str) -> bool:
        """Delete a session and cascade-delete all its exchanges, payloads, and chunks."""
        with self._connection(write=True) as conn:
            cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Exchange recording
    # ------------------------------------------------------------------

    def _extract_request_fields(self, record: dict[str, Any]) -> dict[str, Any]:
        url = str(record.get("url") or "")
        method = str(record.get("method") or "POST")
        headers = record.get("headers")
        body = record.get("body")
        timestamp = str(record.get("timestamp") or datetime.now(timezone.utc).isoformat())

        provider = detect_provider(body, url)
        raw_model = extract_request_model(body, url) if isinstance(body, dict) else None
        model = raw_model or "unknown-model"
        system_prompt_key = extract_system_prompt_key(body, url) if isinstance(body, dict) else ""
        tool_names = (
            _dedupe_strs(extract_request_tool_names(body, url)) if isinstance(body, dict) else []
        )
        raw_usage = record.get("usage")
        usage = normalize_usage_metrics(raw_usage)
        cache_read, cache_write = extract_cache_tokens(raw_usage)
        client_session_id = extract_client_session_id(headers)

        return {
            "timestamp": timestamp,
            "method": method,
            "url": url,
            "provider": provider,
            "model": model,
            "system_prompt_key": system_prompt_key,
            "tool_names": tool_names,
            "input_tokens": usage.input_tokens if usage is not None else None,
            "output_tokens": usage.output_tokens if usage is not None else None,
            "total_tokens": usage.total_tokens if usage is not None else None,
            "cache_read_tokens": cache_read,
            "cache_write_tokens": cache_write,
            "client_session_id": client_session_id,
        }

    def _extract_response_fields(self, record: dict[str, Any]) -> dict[str, Any]:
        status_code = _safe_int(record.get("status_code"))
        latency_ms = _safe_float(record.get("latency_ms"))
        timestamp = str(record.get("timestamp") or datetime.now(timezone.utc).isoformat())
        body = record.get("body")
        resp_model = extract_response_model(body) if isinstance(body, dict | list) else None
        raw_usage = extract_response_usage_dict(body) if isinstance(body, dict | list) else None
        usage = normalize_usage_metrics(raw_usage)
        cache_read, cache_write = extract_cache_tokens(raw_usage)
        tool_names = (
            _dedupe_strs(extract_response_tool_names(body)) if isinstance(body, dict | list) else []
        )

        error_val = record.get("error")
        error_text: str | None = None
        if error_val is not None:
            error_text = error_val if isinstance(error_val, str) else _json_dumps(error_val)
        elif isinstance(body, dict) and body.get("error") is not None:
            err_obj = body["error"]
            error_text = err_obj if isinstance(err_obj, str) else _json_dumps(err_obj)

        return {
            "response_timestamp": timestamp,
            "status_code": status_code,
            "latency_ms": latency_ms if latency_ms is not None else 0.0,
            "response_model": resp_model,
            "tool_names": tool_names,
            "input_tokens": usage.input_tokens if usage is not None else None,
            "output_tokens": usage.output_tokens if usage is not None else None,
            "total_tokens": usage.total_tokens if usage is not None else None,
            "cache_read_tokens": cache_read,
            "cache_write_tokens": cache_write,
            "error": error_text,
        }

    def record_request(
        self,
        record: dict[str, Any],
        *,
        session_id: str | None = None,
        sequence_num: int | None = None,
        auto_session_meta: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        """Record an outgoing LLM request into `exchanges` and `exchange_payloads`."""
        exchange_id = str(record.get("id") or record.get("request_id") or uuid4())
        fields = self._extract_request_fields(record)
        req_json = _json_dumps(record)
        now_ts = time.time()

        with self._connection(write=True) as conn:
            if session_id is not None:
                if auto_session_meta is not None:
                    self._upsert_auto_session_conn(
                        conn,
                        session_id=session_id,
                        canonical_key=str(auto_session_meta["canonical_key"]),
                        external_session_id=auto_session_meta.get("external_session_id"),
                        agent=str(auto_session_meta["agent"]),
                        rule=str(auto_session_meta["rule"]),
                        match_source=str(auto_session_meta["match_source"]),
                        status=str(auto_session_meta.get("status") or "active"),
                        started_at=str(auto_session_meta["started_at"]),
                        last_activity_at=str(auto_session_meta["last_activity_at"]),
                        ended_at=auto_session_meta.get("ended_at"),
                        now_ts=now_ts,
                    )
                else:
                    self._ensure_session_conn(
                        conn,
                        session_id,
                        started_at=fields["timestamp"],
                        now_ts=now_ts,
                    )

                if sequence_num is None:
                    row = conn.execute(
                        "SELECT COALESCE(MAX(sequence_num), 0) + 1 "
                        "FROM exchanges WHERE session_id = ?",
                        (session_id,),
                    ).fetchone()
                    sequence_num = int(row[0]) if row else 1
                sequence_id = f"{sequence_num:03d}"
            else:
                sequence_num = 0
                sequence_id = "000"

            conn.execute(
                """
                INSERT INTO exchanges (
                    id, session_id, sequence_num, sequence_id,
                    timestamp, method, url, provider, model,
                    system_prompt_key, tool_names_json,
                    input_tokens, output_tokens, total_tokens,
                    cache_read_tokens, cache_write_tokens,
                    client_session_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    exchange_id,
                    session_id,
                    sequence_num,
                    sequence_id,
                    fields["timestamp"],
                    fields["method"],
                    fields["url"],
                    fields["provider"],
                    fields["model"],
                    fields["system_prompt_key"],
                    _json_dumps(fields["tool_names"]),
                    fields["input_tokens"],
                    fields["output_tokens"],
                    fields["total_tokens"],
                    fields["cache_read_tokens"],
                    fields["cache_write_tokens"],
                    fields["client_session_id"],
                    now_ts,
                ),
            )
            conn.execute(
                """
                INSERT INTO exchange_payloads (exchange_id, request_json, payload_encoding)
                VALUES (?, ?, 'json')
                """,
                (exchange_id, req_json),
            )

            if session_id is not None:
                self._increment_session_stats(
                    conn,
                    session_id,
                    delta_requests=1,
                    delta_input_tokens=int(fields["input_tokens"] or 0),
                    delta_output_tokens=int(fields["output_tokens"] or 0),
                    delta_total_tokens=int(fields["total_tokens"] or 0),
                    event_timestamp=fields["timestamp"],
                    now_ts=now_ts,
                )

        return exchange_id, sequence_id

    def record_response(
        self,
        record: dict[str, Any],
        *,
        request_id: str,
        session_id: str | None = None,
        sequence_num: int | None = None,
        raw_chunks: list[dict[str, Any]] | None = None,
        is_streaming: bool = False,
        chunk_count: int | None = None,
        auto_lifecycle: dict[str, Any] | None = None,
    ) -> None:
        """Update an exchange with its captured response and optional raw SSE chunks."""
        fields = self._extract_response_fields(record)
        resp_json = _json_dumps(record)
        eff_chunk_count = (
            chunk_count
            if chunk_count is not None
            else (len(raw_chunks) if raw_chunks is not None else 0)
        )
        now_ts = time.time()

        delta_requests = 0
        delta_failed = 0
        delta_latency_ms = 0.0
        delta_input_tokens = 0
        delta_output_tokens = 0
        delta_total_tokens = 0

        with self._connection(write=True) as conn:
            existing = conn.execute(
                """
                SELECT id, session_id, model, tool_names_json,
                       input_tokens, output_tokens, total_tokens,
                       cache_read_tokens, cache_write_tokens,
                       has_response, status_code, latency_ms
                FROM exchanges
                WHERE id = ?
                """,
                (request_id,),
            ).fetchone()

            if existing is not None:
                exchange_id = str(existing["id"])
                effective_session_id = (
                    str(existing["session_id"]) if existing["session_id"] is not None else None
                )
                existing_tools = _json_loads_safe(existing["tool_names_json"])
                merged_tools = _dedupe_strs(
                    [
                        *(existing_tools if isinstance(existing_tools, list) else []),
                        *fields["tool_names"],
                    ]
                )
                current_model = str(existing["model"] or "unknown-model")
                new_model = (
                    fields["response_model"]
                    if current_model == "unknown-model" and fields["response_model"]
                    else current_model
                )
                if fields["total_tokens"] is not None or fields["input_tokens"] is not None:
                    inp_tok = fields["input_tokens"]
                    out_tok = fields["output_tokens"]
                    tot_tok = fields["total_tokens"]
                else:
                    inp_tok = existing["input_tokens"]
                    out_tok = existing["output_tokens"]
                    tot_tok = existing["total_tokens"]

                cache_r = (
                    fields["cache_read_tokens"]
                    if fields["cache_read_tokens"] is not None
                    else existing["cache_read_tokens"]
                )
                cache_w = (
                    fields["cache_write_tokens"]
                    if fields["cache_write_tokens"] is not None
                    else existing["cache_write_tokens"]
                )

                old_failed = (
                    1
                    if int(existing["has_response"] or 0) == 1
                    and (existing["status_code"] is None or int(existing["status_code"]) >= 400)
                    else 0
                )
                new_failed = (
                    1 if (fields["status_code"] is None or int(fields["status_code"]) >= 400) else 0
                )
                delta_failed = new_failed - old_failed
                delta_latency_ms = float(fields["latency_ms"]) - float(
                    existing["latency_ms"] or 0.0
                )
                delta_input_tokens = int(inp_tok or 0) - int(existing["input_tokens"] or 0)
                delta_output_tokens = int(out_tok or 0) - int(existing["output_tokens"] or 0)
                delta_total_tokens = int(tot_tok or 0) - int(existing["total_tokens"] or 0)

                conn.execute(
                    """
                    UPDATE exchanges
                    SET response_timestamp = ?,
                        model = ?,
                        response_model = ?,
                        status_code = ?,
                        latency_ms = ?,
                        is_streaming = ?,
                        has_response = 1,
                        chunk_count = ?,
                        error = COALESCE(?, error),
                        tool_names_json = ?,
                        input_tokens = ?,
                        output_tokens = ?,
                        total_tokens = ?,
                        cache_read_tokens = ?,
                        cache_write_tokens = ?
                    WHERE id = ?
                    """,
                    (
                        fields["response_timestamp"],
                        new_model,
                        fields["response_model"],
                        fields["status_code"],
                        fields["latency_ms"],
                        1 if is_streaming else 0,
                        eff_chunk_count,
                        fields["error"],
                        _json_dumps(merged_tools),
                        inp_tok,
                        out_tok,
                        tot_tok,
                        cache_r,
                        cache_w,
                        exchange_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO exchange_payloads (exchange_id, response_json, payload_encoding)
                    VALUES (?, ?, 'json')
                    ON CONFLICT(exchange_id) DO UPDATE SET
                        response_json = excluded.response_json
                    """,
                    (exchange_id, resp_json),
                )
            elif session_id is not None:
                self._ensure_session_conn(
                    conn,
                    session_id,
                    started_at=fields["response_timestamp"],
                    now_ts=now_ts,
                )
                if sequence_num is not None:
                    taken = conn.execute(
                        "SELECT 1 FROM exchanges WHERE session_id = ? AND sequence_num = ? LIMIT 1",
                        (session_id, sequence_num),
                    ).fetchone()
                    if taken is not None:
                        sequence_num = None
                if sequence_num is None:
                    row = conn.execute(
                        "SELECT COALESCE(MAX(sequence_num), 0) + 1 "
                        "FROM exchanges WHERE session_id = ?",
                        (session_id,),
                    ).fetchone()
                    sequence_num = int(row[0]) if row else 1
                sequence_id = f"{sequence_num:03d}"
                exchange_id = request_id or str(uuid4())
                effective_session_id = session_id

                delta_requests = 1
                delta_failed = (
                    1 if (fields["status_code"] is None or int(fields["status_code"]) >= 400) else 0
                )
                delta_latency_ms = float(fields["latency_ms"])
                delta_input_tokens = int(fields["input_tokens"] or 0)
                delta_output_tokens = int(fields["output_tokens"] or 0)
                delta_total_tokens = int(fields["total_tokens"] or 0)

                conn.execute(
                    """
                    INSERT INTO exchanges (
                        id, session_id, sequence_num, sequence_id,
                        timestamp, response_timestamp, method, url, provider,
                        model, response_model, status_code, latency_ms,
                        is_streaming, has_response, chunk_count, error,
                        tool_names_json, input_tokens, output_tokens, total_tokens,
                        cache_read_tokens, cache_write_tokens, created_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, 'POST', '', 'unknown',
                        ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        exchange_id,
                        session_id,
                        sequence_num,
                        sequence_id,
                        fields["response_timestamp"],
                        fields["response_timestamp"],
                        fields["response_model"] or "unknown-model",
                        fields["response_model"],
                        fields["status_code"],
                        fields["latency_ms"],
                        1 if is_streaming else 0,
                        eff_chunk_count,
                        fields["error"],
                        _json_dumps(fields["tool_names"]),
                        fields["input_tokens"],
                        fields["output_tokens"],
                        fields["total_tokens"],
                        fields["cache_read_tokens"],
                        fields["cache_write_tokens"],
                        now_ts,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO exchange_payloads (exchange_id, response_json, payload_encoding)
                    VALUES (?, ?, 'json')
                    """,
                    (exchange_id, resp_json),
                )
            else:
                self._logger.warning(
                    "Orphan response %s ignored (no matching request or session_id)",
                    request_id[:8],
                )
                return

            if raw_chunks:
                chunk_rows = [
                    (
                        exchange_id,
                        int(chunk.get("chunk_index", idx)),
                        str(chunk.get("timestamp") or fields["response_timestamp"]),
                        _json_dumps(chunk.get("content")),
                    )
                    for idx, chunk in enumerate(raw_chunks)
                ]
                conn.executemany(
                    """
                    INSERT INTO raw_chunks (exchange_id, chunk_index, timestamp, content_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    chunk_rows,
                )

            if auto_lifecycle is not None and effective_session_id is not None:
                self._update_session_lifecycle_conn(
                    conn,
                    effective_session_id,
                    status=str(auto_lifecycle["status"]),
                    last_activity_at=auto_lifecycle.get("last_activity_at"),
                    ended_at=auto_lifecycle.get("ended_at"),
                    now_ts=now_ts,
                )

            if effective_session_id is not None:
                self._increment_session_stats(
                    conn,
                    effective_session_id,
                    delta_requests=delta_requests,
                    delta_failed=delta_failed,
                    delta_latency_ms=delta_latency_ms,
                    delta_input_tokens=delta_input_tokens,
                    delta_output_tokens=delta_output_tokens,
                    delta_total_tokens=delta_total_tokens,
                    event_timestamp=fields["response_timestamp"],
                    now_ts=now_ts,
                )

    def _increment_session_stats(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        *,
        delta_requests: int = 0,
        delta_failed: int = 0,
        delta_latency_ms: float = 0.0,
        delta_input_tokens: int = 0,
        delta_output_tokens: int = 0,
        delta_total_tokens: int = 0,
        event_timestamp: str | None = None,
        now_ts: float | None = None,
    ) -> None:
        session_row = conn.execute(
            "SELECT started_at, duration_ms FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session_row is None:
            return

        new_duration_ms = int(session_row["duration_ms"] or 0)
        if event_timestamp is not None:
            started_dt = parse_iso_datetime(session_row["started_at"])
            event_dt = parse_iso_datetime(event_timestamp)
            if started_dt is not None and event_dt is not None:
                new_duration_ms = max(
                    new_duration_ms,
                    int((event_dt - started_dt).total_seconds() * 1000),
                )

        conn.execute(
            """
            UPDATE sessions
            SET request_count = MAX(request_count + ?, 0),
                failed_count = MAX(failed_count + ?, 0),
                total_latency_ms = total_latency_ms + ?,
                total_input_tokens = total_input_tokens + ?,
                total_output_tokens = total_output_tokens + ?,
                total_tokens = total_tokens + ?,
                duration_ms = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                delta_requests,
                delta_failed,
                delta_latency_ms,
                delta_input_tokens,
                delta_output_tokens,
                delta_total_tokens,
                new_duration_ms,
                now_ts if now_ts is not None else time.time(),
                session_id,
            ),
        )

    def _recompute_session_stats(self, conn: sqlite3.Connection, session_id: str) -> None:
        session_row = conn.execute(
            "SELECT started_at, ended_at FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session_row is None:
            return

        agg = conn.execute(
            """
            SELECT
                COUNT(*) AS request_count,
                SUM(CASE
                    WHEN has_response = 1 AND (status_code IS NULL OR status_code >= 400)
                    THEN 1 ELSE 0
                END) AS failed_count,
                SUM(COALESCE(latency_ms, 0.0)) AS total_latency_ms,
                SUM(COALESCE(input_tokens, 0)) AS total_input_tokens,
                SUM(COALESCE(output_tokens, 0)) AS total_output_tokens,
                SUM(COALESCE(total_tokens, 0)) AS total_tokens,
                MIN(timestamp) AS min_ts,
                MAX(COALESCE(response_timestamp, timestamp)) AS max_ts
            FROM exchanges
            WHERE session_id = ?
            """,
            (session_id,),
        ).fetchone()

        request_count = int(agg["request_count"] or 0) if agg else 0
        failed_count = int(agg["failed_count"] or 0) if agg else 0
        total_latency_ms = float(agg["total_latency_ms"] or 0.0) if agg else 0.0
        total_input_tokens = int(agg["total_input_tokens"] or 0) if agg else 0
        total_output_tokens = int(agg["total_output_tokens"] or 0) if agg else 0
        total_tokens = int(agg["total_tokens"] or 0) if agg else 0

        started_dt = parse_iso_datetime(session_row["started_at"])
        ended_dt = parse_iso_datetime(session_row["ended_at"])
        min_ex_dt = parse_iso_datetime(agg["min_ts"]) if agg else None
        max_ex_dt = parse_iso_datetime(agg["max_ts"]) if agg else None

        earliest_candidates = [dt for dt in (started_dt, min_ex_dt) if dt is not None]
        earliest = min(earliest_candidates) if earliest_candidates else None
        latest = max_ex_dt

        if earliest is not None and latest is not None:
            duration_ms = max(int((latest - earliest).total_seconds() * 1000), 0)
        elif started_dt is not None and ended_dt is not None:
            duration_ms = max(int((ended_dt - started_dt).total_seconds() * 1000), 0)
        else:
            duration_ms = 0

        conn.execute(
            """
            UPDATE sessions
            SET request_count = ?,
                failed_count = ?,
                total_latency_ms = ?,
                total_input_tokens = ?,
                total_output_tokens = ?,
                total_tokens = ?,
                duration_ms = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                request_count,
                failed_count,
                total_latency_ms,
                total_input_tokens,
                total_output_tokens,
                total_tokens,
                duration_ms,
                time.time(),
                session_id,
            ),
        )

    # ------------------------------------------------------------------
    # Query API (FastAPI server & CLI)
    # ------------------------------------------------------------------

    def has_sessions(self) -> bool:
        """Return True if any non-cancelled visible session exists."""
        with self._connection(write=False) as conn:
            row = conn.execute(
                f"SELECT 1 FROM sessions WHERE {_VISIBLE_SESSION_CLAUSE} LIMIT 1"
            ).fetchone()
            return row is not None

    def list_sessions(self, *, include_cancelled: bool = False) -> list[dict[str, Any]]:
        """List sessions sorted by (started_at timestamp, id)."""
        where = "1=1" if include_cancelled else _VISIBLE_SESSION_CLAUSE
        with self._connection(write=False) as conn:
            rows = conn.execute(f"SELECT * FROM sessions WHERE {where}").fetchall()

        items = [dict(row) for row in rows]
        items.sort(
            key=lambda item: (
                parse_iso_datetime(item.get("started_at"))
                or parse_session_timestamp(str(item["id"]))
                or datetime.min,
                str(item["id"]),
            )
        )
        return items

    def get_session(
        self,
        session_id: str,
        *,
        include_cancelled: bool = False,
    ) -> dict[str, Any] | None:
        """Fetch a single session row by ID."""
        where = "id = ?" if include_cancelled else f"id = ? AND {_VISIBLE_SESSION_CLAUSE}"
        with self._connection(write=False) as conn:
            row = conn.execute(f"SELECT * FROM sessions WHERE {where}", (session_id,)).fetchone()
            return dict(row) if row is not None else None

    def get_session_exchanges(self, session_id: str) -> list[dict[str, Any]]:
        """Fetch lightweight exchange metadata rows for a session (without payloads)."""
        with self._connection(write=False) as conn:
            rows = conn.execute(
                """
                SELECT
                    id, session_id, sequence_num, sequence_id,
                    timestamp, response_timestamp, method, url,
                    provider, model, response_model, status_code,
                    latency_ms, is_streaming, has_response, chunk_count,
                    error, system_prompt_key, tool_names_json,
                    input_tokens, output_tokens, total_tokens,
                    cache_read_tokens, cache_write_tokens,
                    client_session_id, note
                FROM exchanges
                WHERE session_id = ?
                ORDER BY sequence_num ASC, created_at ASC
                """,
                (session_id,),
            ).fetchall()

        exchanges: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            tools = _json_loads_safe(item.pop("tool_names_json", "[]"))
            item["tool_names"] = tools if isinstance(tools, list) else []
            exchanges.append(item)
        return exchanges

    def get_exchange_detail(
        self,
        session_id: str,
        sequence_id: str,
    ) -> dict[str, Any] | None:
        """Fetch normalized metadata and full JSON payloads for one exchange."""
        with self._connection(write=False) as conn:
            row = conn.execute(
                """
                SELECT
                    e.id, e.sequence_id, e.provider, e.model,
                    e.system_prompt_key, e.tool_names_json,
                    e.input_tokens, e.output_tokens, e.total_tokens,
                    p.request_json, p.response_json
                FROM exchanges e
                LEFT JOIN exchange_payloads p ON p.exchange_id = e.id
                WHERE e.session_id = ? AND e.sequence_id = ?
                LIMIT 1
                """,
                (session_id, sequence_id),
            ).fetchone()
        if row is None:
            return None

        req = _json_loads_safe(row["request_json"])
        resp = _json_loads_safe(row["response_json"])
        tools = _json_loads_safe(row["tool_names_json"])
        return {
            "id": str(row["id"]),
            "sequence_id": str(row["sequence_id"]),
            "provider": str(row["provider"] or "unknown"),
            "model": str(row["model"] or "unknown-model"),
            "system_prompt_key": str(row["system_prompt_key"] or ""),
            "tool_names": tools if isinstance(tools, list) else [],
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "total_tokens": row["total_tokens"],
            "request": req if isinstance(req, dict) else None,
            "response": resp if isinstance(resp, dict) else None,
        }

    def get_exchange_payload(
        self,
        session_id: str,
        sequence_id: str,
    ) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None] | None:
        """Fetch full request/response JSON payloads for one exchange."""
        with self._connection(write=False) as conn:
            row = conn.execute(
                """
                SELECT e.id, p.request_json, p.response_json
                FROM exchanges e
                LEFT JOIN exchange_payloads p ON p.exchange_id = e.id
                WHERE e.session_id = ? AND e.sequence_id = ?
                LIMIT 1
                """,
                (session_id, sequence_id),
            ).fetchone()
        if row is None:
            return None

        req = _json_loads_safe(row["request_json"])
        resp = _json_loads_safe(row["response_json"])
        return (
            str(row["id"]),
            req if isinstance(req, dict) else None,
            resp if isinstance(resp, dict) else None,
        )

    def get_session_pairs(self, session_id: str) -> list[dict[str, Any]]:
        """Fetch all request/response pairs for a session (used by `/api/active`)."""
        with self._connection(write=False) as conn:
            rows = conn.execute(
                """
                SELECT e.id, e.sequence_id, p.request_json, p.response_json
                FROM exchanges e
                LEFT JOIN exchange_payloads p ON p.exchange_id = e.id
                WHERE e.session_id = ?
                ORDER BY e.sequence_num ASC, e.created_at ASC
                """,
                (session_id,),
            ).fetchall()

        pairs: list[dict[str, Any]] = []
        for row in rows:
            req = _json_loads_safe(row["request_json"])
            resp = _json_loads_safe(row["response_json"])
            pairs.append(
                {
                    "id": str(row["id"]),
                    "sequence_id": str(row["sequence_id"]),
                    "request": req if isinstance(req, dict) else None,
                    "response": resp if isinstance(resp, dict) else None,
                }
            )
        return pairs

    def get_annotations(self, session_id: str) -> dict[str, Any] | None:
        """Return annotations for a session, or None if session does not exist."""
        with self._connection(write=False) as conn:
            session_row = conn.execute(
                f"SELECT note FROM sessions WHERE id = ? AND {_VISIBLE_SESSION_CLAUSE}",
                (session_id,),
            ).fetchone()
            if session_row is None:
                return None

            ex_rows = conn.execute(
                """
                SELECT sequence_id, note
                FROM exchanges
                WHERE session_id = ? AND note != ''
                ORDER BY sequence_num ASC
                """,
                (session_id,),
            ).fetchall()

        return {
            "session_note": str(session_row["note"] or ""),
            "requests": {str(r["sequence_id"]): str(r["note"]) for r in ex_rows if r["note"]},
        }

    def save_annotations(
        self,
        session_id: str,
        session_note: str,
        requests: dict[str, str],
    ) -> bool:
        """Persist session and per-exchange annotations inside one transaction."""
        now_ts = time.time()
        with self._connection(write=True) as conn:
            exists = conn.execute(
                f"SELECT 1 FROM sessions WHERE id = ? AND {_VISIBLE_SESSION_CLAUSE}",
                (session_id,),
            ).fetchone()
            if exists is None:
                return False

            conn.execute(
                "UPDATE sessions SET note = ?, updated_at = ? WHERE id = ?",
                (session_note, now_ts, session_id),
            )
            conn.execute(
                "UPDATE exchanges SET note = '' WHERE session_id = ? AND note != ''",
                (session_id,),
            )
            for seq_id, note in requests.items():
                if note:
                    conn.execute(
                        "UPDATE exchanges SET note = ? WHERE session_id = ? AND sequence_id = ?",
                        (note, session_id, str(seq_id)),
                    )
        return True

    def get_stats(self) -> dict[str, Any]:
        """Compute aggregate database statistics for `lli stats`."""
        with self._connection(write=False) as conn:
            sess_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_sessions,
                    SUM(CASE WHEN status != 'cancelled' THEN 1 ELSE 0 END) AS visible_sessions,
                    SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_sessions
                FROM sessions
                """
            ).fetchone()
            ex_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_exchanges,
                    SUM(CASE WHEN has_response = 0 THEN 1 ELSE 0 END) AS orphan_exchanges,
                    SUM(CASE
                        WHEN has_response = 1 AND (status_code IS NULL OR status_code >= 400)
                        THEN 1 ELSE 0
                    END) AS failed_exchanges,
                    SUM(COALESCE(input_tokens, 0)) AS input_tokens,
                    SUM(COALESCE(output_tokens, 0)) AS output_tokens,
                    SUM(COALESCE(total_tokens, 0)) AS total_tokens,
                    SUM(COALESCE(latency_ms, 0.0)) AS total_latency_ms
                FROM exchanges
                """
            ).fetchone()
            source_rows = conn.execute(
                "SELECT source, COUNT(*) AS cnt FROM sessions GROUP BY source ORDER BY cnt DESC"
            ).fetchall()
            model_rows = conn.execute(
                """
                SELECT model, COUNT(*) AS cnt, SUM(COALESCE(total_tokens, 0)) AS tokens
                FROM exchanges
                GROUP BY model
                ORDER BY cnt DESC, model ASC
                LIMIT 10
                """
            ).fetchall()
            raw_chunk_row = conn.execute("SELECT COUNT(*) AS cnt FROM raw_chunks").fetchone()

        db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {
            "db_path": str(self.db_path),
            "db_bytes": db_bytes,
            "sessions_total": int(sess_row["total_sessions"] or 0) if sess_row else 0,
            "sessions_visible": int(sess_row["visible_sessions"] or 0) if sess_row else 0,
            "sessions_cancelled": int(sess_row["cancelled_sessions"] or 0) if sess_row else 0,
            "sessions_by_source": {str(r["source"]): int(r["cnt"]) for r in source_rows},
            "exchanges_total": int(ex_row["total_exchanges"] or 0) if ex_row else 0,
            "exchanges_orphan": int(ex_row["orphan_exchanges"] or 0) if ex_row else 0,
            "exchanges_failed": int(ex_row["failed_exchanges"] or 0) if ex_row else 0,
            "input_tokens": int(ex_row["input_tokens"] or 0) if ex_row else 0,
            "output_tokens": int(ex_row["output_tokens"] or 0) if ex_row else 0,
            "total_tokens": int(ex_row["total_tokens"] or 0) if ex_row else 0,
            "total_latency_ms": float(ex_row["total_latency_ms"] or 0.0) if ex_row else 0.0,
            "raw_chunks_total": int(raw_chunk_row["cnt"] or 0) if raw_chunk_row else 0,
            "top_models": [
                {
                    "model": str(r["model"]),
                    "count": int(r["cnt"]),
                    "total_tokens": int(r["tokens"] or 0),
                }
                for r in model_rows
            ],
        }

    # ------------------------------------------------------------------
    # Legacy JSON directory import / export
    # ------------------------------------------------------------------

    def import_legacy_path(
        self,
        source_path: str | Path,
        *,
        overwrite: bool = False,
    ) -> dict[str, int]:
        """Import legacy session directories (or a traces root) into SQLite."""
        root = Path(source_path)
        if not root.exists():
            raise FileNotFoundError(f"Import source does not exist: {root}")

        if is_legacy_session_dir(root):
            session_dirs = [root]
        else:
            session_dirs = [
                p for p in sorted(root.iterdir()) if p.is_dir() and is_legacy_session_dir(p)
            ]

        stats = {
            "sessions_imported": 0,
            "sessions_skipped": 0,
            "exchanges_imported": 0,
            "annotations_imported": 0,
            "errors": 0,
        }

        for session_dir in session_dirs:
            try:
                outcome = self._import_single_session_dir(session_dir, overwrite=overwrite)
                if outcome["skipped"]:
                    stats["sessions_skipped"] += 1
                else:
                    stats["sessions_imported"] += 1
                    stats["exchanges_imported"] += outcome["exchanges"]
                    stats["annotations_imported"] += outcome["annotations"]
            except Exception as exc:
                self._logger.error("Failed to import session %s: %s", session_dir, exc)
                stats["errors"] += 1

        return stats

    def _import_single_session_dir(
        self,
        session_dir: Path,
        *,
        overwrite: bool,
    ) -> dict[str, Any]:
        session_id = session_dir.name
        session_meta_raw = _read_json_file(session_dir / "session_meta.json")
        session_meta = session_meta_raw if isinstance(session_meta_raw, dict) else {}

        run_meta_raw = _read_json_file(session_dir / "run_meta.json")
        run_meta = run_meta_raw if isinstance(run_meta_raw, dict) else {}

        ann_raw = _read_json_file(session_dir / "annotations.json")
        annotations = ann_raw if isinstance(ann_raw, dict) else {}

        split_subdir = session_dir / "split_output"
        if split_subdir.is_dir() and any(split_subdir.glob("*.json")):
            target_dir = split_subdir
        else:
            target_dir = session_dir

        pairs: dict[str, dict[str, Any]] = {}
        earliest_ts: datetime | None = parse_iso_datetime(
            session_meta.get("started_at")
        ) or parse_iso_datetime(run_meta.get("started_at"))
        oldest_file_ts: datetime | None = None
        oldest_mtime: datetime | None = None

        def _nat_key(p: Path) -> tuple[int, str]:
            name = p.name
            digits = ""
            for ch in name:
                if ch.isdigit():
                    digits += ch
                else:
                    break
            return (int(digits), name) if digits else (999999, name)

        for file_path in sorted(target_dir.glob("*.json"), key=_nat_key):
            parsed = _parse_split_file(file_path)
            if parsed is None:
                continue
            seq_id, record_type = parsed
            entry = pairs.setdefault(seq_id, {"request": None, "response": None})

            try:
                mtime = datetime.fromtimestamp(file_path.stat().st_mtime)
                if oldest_mtime is None or mtime < oldest_mtime:
                    oldest_mtime = mtime
            except OSError:
                pass

            fn_ts = parse_split_filename_timestamp(file_path.name)
            if fn_ts is not None:
                if earliest_ts is None or fn_ts < earliest_ts:
                    earliest_ts = fn_ts
                if oldest_file_ts is None or fn_ts < oldest_file_ts:
                    oldest_file_ts = fn_ts

            payload = _read_json_file(file_path)
            if not isinstance(payload, dict):
                continue

            rec_ts = parse_iso_datetime(payload.get("timestamp"))
            if rec_ts is not None and (earliest_ts is None or rec_ts < earliest_ts):
                earliest_ts = rec_ts

            entry[record_type] = payload

        if earliest_ts is None:
            earliest_ts = (
                oldest_file_ts
                or parse_session_timestamp(session_id)
                or oldest_mtime
                or datetime.fromtimestamp(session_dir.stat().st_mtime)
            )

        started_at_iso = (
            session_meta.get("started_at") or run_meta.get("started_at") or earliest_ts.isoformat()
        )
        ended_at_iso = session_meta.get("ended_at") or run_meta.get("ended_at")
        last_activity_iso = session_meta.get("last_activity_at") or ended_at_iso or started_at_iso

        if run_meta:
            source = "run"
            capture_mode = "run"
            status = str(session_meta.get("status") or "completed")
        elif session_meta.get("capture_mode") == "auto":
            source = "auto"
            capture_mode = "auto"
            status = str(session_meta.get("status") or "closed")
        else:
            source = "import"
            capture_mode = (
                str(session_meta["capture_mode"])
                if isinstance(session_meta.get("capture_mode"), str)
                else "manual"
            )
            status = str(session_meta.get("status") or "completed")

        session_note = str(annotations.get("session_note") or "")
        req_notes_raw = annotations.get("requests")
        req_notes: dict[str, str] = (
            {str(k): str(v) for k, v in req_notes_raw.items() if v}
            if isinstance(req_notes_raw, dict)
            else {}
        )

        with self._connection(write=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM sessions WHERE id = ? LIMIT 1", (session_id,)
            ).fetchone()
            if exists is not None:
                if not overwrite:
                    return {"skipped": True, "exchanges": 0, "annotations": 0}
                conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

            now_ts = time.time()
            cmd_val = run_meta.get("command")
            conn.execute(
                """
                INSERT INTO sessions (
                    id, source, capture_mode, status,
                    canonical_key, external_session_id, agent, rule, match_source,
                    started_at, last_activity_at, ended_at,
                    label, command_json, exit_code, interrupted, proxy_port, lli_version,
                    note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    source,
                    capture_mode,
                    status,
                    session_meta.get("canonical_key"),
                    session_meta.get("external_session_id"),
                    session_meta.get("agent"),
                    session_meta.get("rule"),
                    session_meta.get("match_source"),
                    str(started_at_iso),
                    str(last_activity_iso) if last_activity_iso else None,
                    str(ended_at_iso) if ended_at_iso else None,
                    run_meta.get("label"),
                    _json_dumps(cmd_val) if cmd_val is not None else None,
                    _safe_int(run_meta.get("exit_code")),
                    1 if run_meta.get("interrupted") else 0,
                    _safe_int(run_meta.get("proxy_port")),
                    run_meta.get("lli_version"),
                    session_note,
                    now_ts,
                    now_ts,
                ),
            )

            exchanges_count = 0
            sorted_pairs = sorted(
                pairs.items(),
                key=lambda item: (0, int(item[0])) if item[0].isdigit() else (1, item[0]),
            )
            fallback_seq = 1
            for seq_id, pair in sorted_pairs:
                req = pair["request"]
                resp = pair["response"]
                if req is None and resp is None:
                    continue

                seq_num = int(seq_id) if seq_id.isdigit() else fallback_seq
                fallback_seq = max(fallback_seq, seq_num) + 1

                raw_eid = (
                    (req.get("id") or req.get("request_id") if isinstance(req, dict) else None)
                    or (resp.get("request_id") if isinstance(resp, dict) else None)
                    or str(uuid4())
                )
                exchange_id = str(raw_eid)
                dup = conn.execute(
                    "SELECT 1 FROM exchanges WHERE id = ? LIMIT 1", (exchange_id,)
                ).fetchone()
                if dup is not None:
                    exchange_id = f"{session_id}:{seq_id}:{exchange_id}"
                    dup2 = conn.execute(
                        "SELECT 1 FROM exchanges WHERE id = ? LIMIT 1", (exchange_id,)
                    ).fetchone()
                    if dup2 is not None:
                        exchange_id = f"{exchange_id}:{uuid4().hex[:8]}"

                req_fields = (
                    self._extract_request_fields(req)
                    if isinstance(req, dict)
                    else {
                        "timestamp": str(
                            (resp.get("timestamp") if isinstance(resp, dict) else None)
                            or started_at_iso
                        ),
                        "method": "POST",
                        "url": "",
                        "provider": "unknown",
                        "model": "unknown-model",
                        "system_prompt_key": "",
                        "tool_names": [],
                        "input_tokens": None,
                        "output_tokens": None,
                        "total_tokens": None,
                        "cache_read_tokens": None,
                        "cache_write_tokens": None,
                        "client_session_id": None,
                    }
                )
                resp_fields = (
                    self._extract_response_fields(resp) if isinstance(resp, dict) else None
                )

                model = req_fields["model"]
                tools = list(req_fields["tool_names"])
                inp_tok = req_fields["input_tokens"]
                out_tok = req_fields["output_tokens"]
                tot_tok = req_fields["total_tokens"]
                cache_r = req_fields["cache_read_tokens"]
                cache_w = req_fields["cache_write_tokens"]

                if resp_fields is not None:
                    if model == "unknown-model" and resp_fields["response_model"]:
                        model = resp_fields["response_model"]
                    tools = _dedupe_strs([*tools, *resp_fields["tool_names"]])
                    if (
                        resp_fields["total_tokens"] is not None
                        or resp_fields["input_tokens"] is not None
                    ):
                        inp_tok = resp_fields["input_tokens"]
                        out_tok = resp_fields["output_tokens"]
                        tot_tok = resp_fields["total_tokens"]
                    if resp_fields["cache_read_tokens"] is not None:
                        cache_r = resp_fields["cache_read_tokens"]
                    if resp_fields["cache_write_tokens"] is not None:
                        cache_w = resp_fields["cache_write_tokens"]

                ex_note = req_notes.get(seq_id, "")
                conn.execute(
                    """
                    INSERT INTO exchanges (
                        id, session_id, sequence_num, sequence_id,
                        timestamp, response_timestamp, method, url, provider,
                        model, response_model, status_code, latency_ms,
                        is_streaming, has_response, chunk_count, error,
                        system_prompt_key, tool_names_json,
                        input_tokens, output_tokens, total_tokens,
                        cache_read_tokens, cache_write_tokens,
                        client_session_id, note, created_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        0, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        exchange_id,
                        session_id,
                        seq_num,
                        seq_id,
                        req_fields["timestamp"],
                        resp_fields["response_timestamp"] if resp_fields else None,
                        req_fields["method"],
                        req_fields["url"],
                        req_fields["provider"],
                        model,
                        resp_fields["response_model"] if resp_fields else None,
                        resp_fields["status_code"] if resp_fields else None,
                        resp_fields["latency_ms"] if resp_fields else 0.0,
                        1 if resp_fields is not None else 0,
                        resp_fields["error"] if resp_fields else None,
                        req_fields["system_prompt_key"],
                        _json_dumps(tools),
                        inp_tok,
                        out_tok,
                        tot_tok,
                        cache_r,
                        cache_w,
                        req_fields["client_session_id"],
                        ex_note,
                        now_ts,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO exchange_payloads (
                        exchange_id, request_json, response_json, payload_encoding
                    ) VALUES (?, ?, ?, 'json')
                    """,
                    (
                        exchange_id,
                        _json_dumps(req) if isinstance(req, dict) else None,
                        _json_dumps(resp) if isinstance(resp, dict) else None,
                    ),
                )
                exchanges_count += 1

            self._recompute_session_stats(conn, session_id)
            raw_run_duration = run_meta.get("duration_seconds")
            if (
                isinstance(raw_run_duration, int | float)
                and not isinstance(raw_run_duration, bool)
                and raw_run_duration >= 0
            ):
                conn.execute(
                    "UPDATE sessions SET duration_ms = ? WHERE id = ?",
                    (max(int(round(float(raw_run_duration) * 1000)), 0), session_id),
                )
            ann_count = (1 if session_note else 0) + len(req_notes)

        return {"skipped": False, "exchanges": exchanges_count, "annotations": ann_count}

    def export_session_to_dir(
        self,
        session_id: str,
        dest_dir: str | Path,
        *,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Export a SQLite session back into classic JSON directory format."""
        session = self.get_session(session_id, include_cancelled=True)
        if session is None:
            raise KeyError(f"Session not found: {session_id}")

        out_dir = Path(dest_dir)
        if out_dir.exists() and not out_dir.is_dir():
            raise FileExistsError(f"Export destination exists and is not a directory: {out_dir}")
        if out_dir.exists() and any(out_dir.iterdir()):
            if not overwrite:
                raise FileExistsError(
                    f"Export destination is not empty: {out_dir}. "
                    "Pass --overwrite to replace previous export files."
                )
            _clean_export_dir(out_dir)

        with self._connection(write=False) as conn:
            rows = conn.execute(
                """
                SELECT e.sequence_id, e.timestamp, e.response_timestamp, e.note,
                       p.request_json, p.response_json
                FROM exchanges e
                LEFT JOIN exchange_payloads p ON p.exchange_id = e.id
                WHERE e.session_id = ?
                ORDER BY e.sequence_num ASC, e.created_at ASC
                """,
                (session_id,),
            ).fetchall()

        out_dir.mkdir(parents=True, exist_ok=True)

        session_meta: dict[str, Any] = {
            "session_id": session["id"],
            "started_at": session["started_at"],
            "ended_at": session["ended_at"],
            "status": session.get("status"),
        }
        if session.get("capture_mode") is not None:
            session_meta["capture_mode"] = session.get("capture_mode")
        if session.get("capture_mode") == "auto" or any(
            session.get(k) is not None
            for k in ("canonical_key", "external_session_id", "agent", "rule", "match_source")
        ):
            session_meta.update(
                {
                    "canonical_key": session.get("canonical_key"),
                    "external_session_id": session.get("external_session_id"),
                    "agent": session.get("agent"),
                    "rule": session.get("rule"),
                    "match_source": session.get("match_source"),
                    "capture_mode": session.get("capture_mode") or "auto",
                    "status": session.get("status"),
                    "last_activity_at": session.get("last_activity_at"),
                }
            )
        (out_dir / "session_meta.json").write_text(
            json.dumps(session_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        if session.get("source") == "run" or session.get("command_json") is not None:
            cmd = _json_loads_safe(session.get("command_json"))
            run_meta = {
                "lli_version": session.get("lli_version"),
                "command": cmd if isinstance(cmd, list) else [],
                "label": session.get("label"),
                "started_at": session.get("started_at"),
                "ended_at": session.get("ended_at"),
                "duration_seconds": float(session.get("duration_ms") or 0) / 1000.0,
                "exit_code": session.get("exit_code"),
                "interrupted": bool(session.get("interrupted")),
                "session_id": session["id"],
                "requests_captured": int(session.get("request_count") or 0),
                "proxy_port": session.get("proxy_port"),
            }
            (out_dir / "run_meta.json").write_text(
                json.dumps(run_meta, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        req_notes = {str(r["sequence_id"]): str(r["note"]) for r in rows if r["note"]}
        session_note = str(session.get("note") or "")
        if session_note or req_notes:
            (out_dir / "annotations.json").write_text(
                json.dumps(
                    {"session_note": session_note, "requests": req_notes},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

        request_files = 0
        response_files = 0
        for row in rows:
            seq_id = str(row["sequence_id"])
            req = _json_loads_safe(row["request_json"])
            if isinstance(req, dict):
                req_ts = _format_filename_ts(req.get("timestamp") or row["timestamp"])
                req_path = out_dir / f"{seq_id}_request_{req_ts}.json"
                req_path.write_text(
                    json.dumps(req, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                request_files += 1

            resp = _json_loads_safe(row["response_json"])
            if isinstance(resp, dict):
                resp_ts = _format_filename_ts(
                    resp.get("timestamp") or row["response_timestamp"] or row["timestamp"]
                )
                resp_path = out_dir / f"{seq_id}_response_{resp_ts}.json"
                resp_path.write_text(
                    json.dumps(resp, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                response_files += 1

        return {
            "session_id": session["id"],
            "request_files": request_files,
            "response_files": response_files,
            "output_dir": str(out_dir),
        }
