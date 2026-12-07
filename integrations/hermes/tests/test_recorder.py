"""Unit tests for plugin.recorder and plugin.storage."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
from plugin import storage
from plugin.recorder import Recorder, extract_tokens, resolve_db_path


@pytest.fixture()
def db(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(tmp_path / "test.db"), check_same_thread=False)
    yield conn
    conn.close()


def _pre(rid: str = "r1", **over: Any) -> dict[str, Any]:
    kw: dict[str, Any] = {
        "session_id": "s1",
        "task_id": None,
        "turn_id": "t1",
        "api_request_id": rid,
        "platform": "desktop",
        "model": "m1",
        "provider": "p1",
        "base_url": "http://localhost:8000",
        "api_mode": "openai",
        "api_call_count": 1,
        "message_count": 2,
        "tool_count": 0,
        "approx_input_tokens": 10,
        "request": {"method": "POST", "body": {"messages": [{"role": "user", "content": "hi"}]}},
    }
    kw.update(over)
    return kw


def _post(rid: str = "r1", **over: Any) -> dict[str, Any]:
    kw: dict[str, Any] = {
        "api_request_id": rid,
        "started_at": 100.0,
        "ended_at": 103.5,
        "first_chunk_at": 100.4,
        "api_duration": 3.5,
        "finish_reason": "stop",
        "response_model": "m1",
        "usage": {"input_tokens": 11, "output_tokens": 4},
        "assistant_content_chars": 42,
        "assistant_tool_call_count": 0,
        "response": {"model": "m1", "assistant_message": {"role": "assistant", "content": "ok"}},
    }
    kw.update(over)
    return kw


def _make_recorder(
    db_conn_or_path: sqlite3.Connection | str,
    config: dict[str, Any] | None = None,
) -> Recorder:
    cfg = config or {"retention_days": 7, "max_rows": 100000, "record_auxiliary": False}
    if isinstance(db_conn_or_path, str):

        def factory() -> sqlite3.Connection:
            return sqlite3.connect(db_conn_or_path, check_same_thread=False)

    else:
        storage.ensure_schema(db_conn_or_path)

        def factory() -> sqlite3.Connection:
            return db_conn_or_path

    rec = Recorder.__new__(Recorder)
    rec._init_state(factory, config=cfg)
    return rec


def test_extract_tokens_anthropic_shape() -> None:
    assert extract_tokens({"input_tokens": 5, "output_tokens": 6}) == (5, 6)


def test_extract_tokens_openai_shape() -> None:
    assert extract_tokens({"prompt_tokens": 7, "completion_tokens": 8}) == (7, 8)


def test_extract_tokens_none_and_bad() -> None:
    assert extract_tokens(None) == (None, None)
    assert extract_tokens("bad") == (None, None)


def test_ddl_creates_tables_and_indexes(db: sqlite3.Connection) -> None:
    storage.ensure_schema(db)
    names = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")
    }
    assert {"requests", "recorder_meta", "idx_req_session", "idx_req_recorded"} <= names
    cols = {r[1] for r in db.execute("PRAGMA table_info(requests)")}
    assert set(storage.COLUMNS) | {"id"} == cols


def test_post_merges_pre_snapshot(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _make_recorder(db)
    caught: list[storage.RequestRecord] = []
    monkeypatch.setattr(rec, "_enqueue", caught.append)

    rec.on_pre_api_request(**_pre())
    rec.on_post_api_request(**_post())

    assert len(caught) == 1
    row = caught[0]
    assert row.status == "ok"
    assert row.request["body"]["messages"] == [{"role": "user", "content": "hi"}]
    assert row.input_tokens == 11
    assert row.output_tokens == 4
    assert row.duration_ms == 3500.0
    assert row.first_chunk_at == 100.4


def test_post_without_pre_still_records(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _make_recorder(db)
    caught: list[storage.RequestRecord] = []
    monkeypatch.setattr(rec, "_enqueue", caught.append)

    rec.on_post_api_request(
        **_post("r-missing-pre"),
        session_id="s2",
        model="gpt-4",
        provider="openai",
        platform="telegram",
        api_mode="chat_completions",
    )

    assert len(caught) == 1
    row = caught[0]
    assert row.api_request_id == "r-missing-pre"
    assert row.session_id == "s2"
    assert row.model == "gpt-4"
    assert row.platform == "telegram"
    assert row.status == "ok"


def test_error_hook_status(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _make_recorder(db)
    caught: list[storage.RequestRecord] = []
    monkeypatch.setattr(rec, "_enqueue", caught.append)

    rec.on_pre_api_request(**_pre("r-err"))
    rec.on_api_request_error(
        api_request_id="r-err",
        started_at=100.0,
        ended_at=101.2,
        api_duration=1.2,
        status_code=429,
        retry_count=1,
        error={"type": "RateLimitError", "message": "too many requests"},
    )

    assert len(caught) == 1
    row = caught[0]
    assert row.status == "error"
    assert row.status_code == 429
    assert row.retry_count == 1
    assert row.error == {"type": "RateLimitError", "message": "too many requests"}


def test_retries_preserve_earlier_attempts(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db)
    caught: list[storage.RequestRecord] = []
    rec._enqueue = caught.append  # type: ignore[method-assign]

    # Retry 0 fails, Retry 1 fails, Retry 2 succeeds with the same api_request_id
    rec.on_pre_api_request(**_pre("turn-1:api:1", retry_count=0))
    rec.on_api_request_error(
        api_request_id="turn-1:api:1",
        retry_count=0,
        status_code=429,
        error={"type": "RateLimit", "message": "limit"},
    )
    rec.on_pre_api_request(**_pre("turn-1:api:1", retry_count=1))
    rec.on_api_request_error(
        api_request_id="turn-1:api:1",
        retry_count=1,
        status_code=503,
        error={"type": "ServerError", "message": "unavailable"},
    )
    rec.on_pre_api_request(**_pre("turn-1:api:1", retry_count=2))
    rec.on_post_api_request(**_post("turn-1:api:1", retry_count=2))

    rec._flush(db, caught)
    rows = db.execute(
        "SELECT id, retry_count, status, status_code FROM requests ORDER BY id ASC"
    ).fetchall()
    assert [(r[1], r[2], r[3]) for r in rows] == [
        (0, "error", 429),
        (1, "error", 503),
        (2, "ok", None),
    ]
    first_id = rows[0][0]

    # Updating retry 2 in place does not alter earlier attempt ids
    rec._flush(db, [caught[2]])
    rows_after = db.execute(
        "SELECT id, retry_count, status FROM requests ORDER BY id ASC"
    ).fetchall()
    assert rows_after[0][0] == first_id
    assert len(rows_after) == 3


def test_aux_dropped_when_disabled(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _make_recorder(db, config={"record_auxiliary": False})
    caught: list[storage.RequestRecord] = []
    monkeypatch.setattr(rec, "_enqueue", caught.append)

    rec.on_pre_auxiliary_call(**_pre("aux-1"), aux_task="title_generation")
    rec.on_post_auxiliary_call(**_post("aux-1"), aux_task="title_generation")

    assert caught == []


def test_aux_kept_and_error_status_when_enabled(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _make_recorder(db, config={"record_auxiliary": True})
    caught: list[storage.RequestRecord] = []
    monkeypatch.setattr(rec, "_enqueue", caught.append)

    rec.on_pre_auxiliary_call(**_pre("aux-ok"), aux_task="title_generation")
    rec.on_post_auxiliary_call(**_post("aux-ok"), aux_task="title_generation")

    rec.on_pre_auxiliary_call(**_pre("aux-err"), aux_task="compression")
    rec.on_post_auxiliary_call(
        **_post("aux-err"),
        aux_task="compression",
        error="TimeoutError: timed out",
        error_type="TimeoutError",
    )

    assert len(caught) == 2
    assert caught[0].is_auxiliary == 1
    assert caught[0].aux_task == "title_generation"
    assert caught[0].status == "ok"
    assert caught[1].is_auxiliary == 1
    assert caught[1].aux_task == "compression"
    assert caught[1].status == "error"


def test_pending_bounded(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db)
    for i in range(600):
        rec.on_pre_api_request(**_pre(f"r-{i}"))
    assert len(rec._pending) <= 512
    assert rec._dropped_pending == 600 - 512


def test_queue_overflow_drops_oldest(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db)
    for i in range(1005):
        rec._enqueue(storage.RequestRecord(api_request_id=f"r-{i}", session_id="s1"))
    assert len(rec._q) == 1000
    assert rec._dropped_rows == 5


def test_flush_inserts_and_serializes_rows(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db)

    class BadStr:
        def __str__(self) -> str:
            raise RuntimeError("boom str")

        def __repr__(self) -> str:
            return "<BadStr>"

    row = storage.RequestRecord(
        api_request_id="r-flush",
        session_id="s1",
        status="ok",
        started_at=100.0,
        ended_at=102.0,
        first_chunk_at=100.5,
        duration_ms=2000.0,
        finish_reason="stop",
        response_model="m1",
        usage={"input_tokens": 11, "output_tokens": 4, "cache_read_tokens": 2},
        input_tokens=11,
        output_tokens=4,
        request={"method": "POST", "body": {"messages": [{"role": "user", "content": "hi"}]}},
        response={"bad": BadStr()},
    )
    rec._flush(db, [row])

    fetched = db.execute("SELECT * FROM requests").fetchall()
    assert len(fetched) == 1
    col_map = dict(zip(storage.COLUMNS, fetched[0][1:], strict=True))
    assert col_map["api_request_id"] == "r-flush"
    assert json.loads(col_map["request_json"])["body"]["messages"][0]["content"] == "hi"
    assert json.loads(col_map["usage_json"])["cache_read_tokens"] == 2
    assert json.loads(col_map["response_json"])["__serialization_error"] == "boom str"


def test_failed_flush_requeues_batch_and_persists_on_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = str(tmp_path / "retry_flush.db")
    rec = Recorder(
        lambda: sqlite3.connect(db_path, check_same_thread=False),
        config={"retention_days": 7, "max_rows": 100, "record_auxiliary": False},
    )
    orig_flush = rec._flush
    calls = 0

    def flaky_flush(conn: sqlite3.Connection, batch: list[storage.RequestRecord]) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise sqlite3.OperationalError("database is locked")
        orig_flush(conn, batch)

    monkeypatch.setattr(rec, "_flush", flaky_flush)
    rec.start()
    try:
        rec.on_pre_api_request(**_pre("r-requeue"))
        rec.on_post_api_request(**_post("r-requeue"))
        rec.close(timeout=3.0)
    finally:
        rec.close()

    conn = sqlite3.connect(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
    finally:
        conn.close()
    assert calls >= 2
    assert count == 1


def test_prune_by_max_rows(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db, config={"retention_days": 7, "max_rows": 3, "record_auxiliary": False})
    now = time.time()
    rows = [
        storage.RequestRecord(api_request_id=f"r-{i}", session_id="s1", recorded_at=now + i)
        for i in range(5)
    ]
    rec._flush(db, rows)
    deleted = rec._prune(db)
    assert deleted == 2
    remaining = [r[0] for r in db.execute("SELECT api_request_id FROM requests ORDER BY id ASC")]
    assert remaining == ["r-2", "r-3", "r-4"]


def test_prune_by_age(db: sqlite3.Connection) -> None:
    cfg = {"retention_days": 7, "max_rows": 100, "record_auxiliary": False}
    rec = _make_recorder(db, config=cfg)
    now = time.time()
    rec._flush(
        db,
        [
            storage.RequestRecord(
                api_request_id="old", session_id="s1", recorded_at=now - 8 * 86400
            ),
            storage.RequestRecord(api_request_id="fresh", session_id="s1", recorded_at=now),
        ],
    )
    deleted = rec._prune(db)
    assert deleted == 1
    remaining = [r[0] for r in db.execute("SELECT api_request_id FROM requests")]
    assert remaining == ["fresh"]


def test_prune_removes_orphaned_session_titles(db: sqlite3.Connection) -> None:
    cfg = {"retention_days": 7, "max_rows": 1, "record_auxiliary": False}
    rec = _make_recorder(db, config=cfg)
    now = time.time()
    rec._flush(
        db,
        [
            storage.RequestRecord(api_request_id="old", session_id="s-old", recorded_at=now),
            storage.RequestRecord(api_request_id="new", session_id="s-new", recorded_at=now + 1),
        ],
    )
    with db:
        db.executemany(
            "INSERT INTO session_titles (session_id, title, is_hermes_title, updated_at) "
            "VALUES (?, ?, ?, ?)",
            [("s-old", "Old Title", 1, now), ("s-new", "New Title", 1, now)],
        )
    deleted = rec._prune(db)
    assert deleted == 1
    cached = [r[0] for r in db.execute("SELECT session_id FROM session_titles").fetchall()]
    assert cached == ["s-new"]


def test_prune_invalidates_fallback_title_when_session_partially_pruned(
    db: sqlite3.Connection,
) -> None:
    cfg = {"retention_days": 7, "max_rows": 100, "record_auxiliary": False}
    rec = _make_recorder(db, config=cfg)
    now = time.time()
    rec._flush(
        db,
        [
            storage.RequestRecord(
                api_request_id="k-old", session_id="s-keep", recorded_at=now - 8 * 86400
            ),
            storage.RequestRecord(api_request_id="k-new", session_id="s-keep", recorded_at=now),
            storage.RequestRecord(
                api_request_id="h-old", session_id="s-hermes", recorded_at=now - 8 * 86400
            ),
            storage.RequestRecord(api_request_id="h-new", session_id="s-hermes", recorded_at=now),
        ],
    )
    with db:
        db.executemany(
            "INSERT INTO session_titles (session_id, title, is_hermes_title, updated_at) "
            "VALUES (?, ?, ?, ?)",
            [
                ("s-keep", "Expired prompt snippet", 0, now),
                ("s-hermes", "Hermes AI Title", 1, now),
            ],
        )
    deleted = rec._prune(db)
    assert deleted == 2
    rows = {
        r[0]: r[1] for r in db.execute("SELECT session_id, title FROM session_titles").fetchall()
    }
    assert "s-keep" not in rows
    assert rows["s-hermes"] == "Hermes AI Title"


def test_close_flushes_immediately_and_persists_drops(tmp_path: Path) -> None:
    db_path = str(tmp_path / "writer.db")
    rec = Recorder(
        lambda: sqlite3.connect(db_path, check_same_thread=False),
        config={"retention_days": 7, "max_rows": 100, "record_auxiliary": False},
    )
    rec.start()
    rec.on_pre_api_request(**_pre("r-thread"))
    rec.on_post_api_request(**_post("r-thread"))
    rec._dropped_pending += 2
    t0 = time.monotonic()
    rec.close(timeout=2.0)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0

    conn = sqlite3.connect(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
        dp, dr = storage.read_drop_counts(conn)
    finally:
        conn.close()
    assert count == 1
    assert dp == 2
    assert dr == 0


def test_broadcast_isolated_and_fires_when_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "hermes_cli.plugin_events", None)
    storage.broadcast_event("request.recorded", {"count": 1, "session_ids": ["s1"]})

    events: list[tuple[str, str, dict[str, Any]]] = []
    fake_mod = types.ModuleType("hermes_cli.plugin_events")
    fake_mod.broadcast_plugin_event = (  # type: ignore[attr-defined]
        lambda pid, ev, payload: events.append((pid, ev, payload))
    )
    monkeypatch.setitem(sys.modules, "hermes_cli.plugin_events", fake_mod)
    storage.broadcast_event("request.recorded", {"count": 1, "session_ids": ["s1"]})
    assert events == [("llm-interceptor", "request.recorded", {"count": 1, "session_ids": ["s1"]})]


def test_resolve_db_path(tmp_path: Path) -> None:
    target = tmp_path / "resolved.db"
    resolved = resolve_db_path(lambda: sqlite3.connect(str(target)))
    assert Path(resolved) == target


def test_hook_counts_persisted_and_reported_in_stats(tmp_path: Path) -> None:
    db_path = str(tmp_path / "hooks.db")
    rec = Recorder(
        lambda: sqlite3.connect(db_path, check_same_thread=False),
        config={"retention_days": 7, "max_rows": 100, "record_auxiliary": False},
    )
    rec.start()
    rec.on_pre_api_request(**_pre("r-h1"))
    rec.on_post_api_request(**_post("r-h1"))
    rec.on_api_request_error(**_pre("r-h2"), error="boom")
    rec.close(timeout=2.0)

    conn = sqlite3.connect(db_path)
    try:
        counts = storage.read_hook_counts(conn)
    finally:
        conn.close()
    assert counts["pre_api_request"] == 1
    assert counts["post_api_request"] == 1
    assert counts["api_request_error"] == 1
    assert rec.stats()["hook_counts"]["post_api_request"] == 1


def test_logging_tail_and_last_error(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "plugin.log"
    configured = storage.configure_plugin_logging(log_file)
    assert configured == log_file

    import logging

    logger = logging.getLogger(storage.PLUGIN_ID)
    logger.info("line-1 diagnostic check")
    logger.warning("line-2 diagnostic check")
    for handler in logger.handlers:
        handler.flush()

    tail = storage.read_log_tail(log_file, lines=5)
    assert any("line-1 diagnostic check" in line for line in tail)
    assert any("line-2 diagnostic check" in line for line in tail)

    storage.record_last_error("sample failure")
    assert storage.get_last_error() == "sample failure"


def test_observer_passthrough_preserves_untruncated_prompt_messages_and_assistant(
    db: sqlite3.Connection,
) -> None:
    rec = _make_recorder(db)
    full_system = "S" * 3500
    full_messages = [
        {"role": "system", "content": full_system},
        {"role": "user", "content": "Inspect tool payload"},
    ]

    class FakeAssistantMsg:
        def __init__(self) -> None:
            self.role = "assistant"
            self.content = "Complete untruncated reply"
            self.tool_calls = [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": "{}"},
                }
            ]

    rec.on_pre_api_request(
        **_pre(
            "r-obs",
            request={"_truncated": True, "original_type": "dict", "preview": '{"method": "POST"'},
        ),
        system_prompt=full_system,
        request_messages=full_messages,
    )
    rec.on_post_api_request(
        **_post(
            "r-obs",
            response={"_truncated": True, "original_type": "dict", "preview": '{"model": "m1"'},
        ),
        assistant_message=FakeAssistantMsg(),
    )

    row = rec._q[0]
    serialized = rec._serialize_row(row, 1234.0)
    req = json.loads(serialized["request_json"])
    resp = json.loads(serialized["response_json"])
    assert req["_truncated"] is True
    assert req["_hermes_observer"]["system_prompt"] == full_system
    assert req["_hermes_observer"]["messages"][1]["content"] == "Inspect tool payload"
    assert resp["_truncated"] is True
    assert resp["_hermes_observer_assistant"]["content"] == "Complete untruncated reply"
    assert resp["_hermes_observer_assistant"]["tool_calls"][0]["function"]["name"] == "read_file"


def test_observer_passthrough_skips_duplication_when_request_is_small_and_untruncated(
    db: sqlite3.Connection,
) -> None:
    rec = _make_recorder(db)
    rec.on_pre_api_request(
        **_pre("r-small", request={"body": {"messages": [{"role": "user", "content": "hi"}]}}),
        system_prompt="short sys",
        request_messages=[{"role": "user", "content": "hi"}],
    )
    rec.on_post_api_request(**_post("r-small"))
    serialized = rec._serialize_row(rec._q[0], 1234.0)
    req = json.loads(serialized["request_json"])
    assert "_hermes_observer" not in req


def test_extract_last_tool_call_variants_and_schema_migration(tmp_path: Path) -> None:
    # OpenAI chat completions: picks last tool call and formats JSON arguments
    name, args = storage.extract_last_tool_call(
        {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {"function": {"name": "search", "arguments": '{"q":"a"}'}},
                            {"function": {"name": "terminal", "arguments": '{"cmd":"ls -la"}'}},
                        ],
                    }
                }
            ]
        }
    )
    assert name == "terminal"
    assert args == '{\n  "cmd": "ls -la"\n}'

    # Anthropic tool_use blocks
    name_a, args_a = storage.extract_last_tool_call(
        {
            "content": [
                {"type": "text", "text": "Checking..."},
                {"type": "tool_use", "id": "tu_1", "name": "read_file", "input": {"path": "a.py"}},
            ]
        }
    )
    assert name_a == "read_file"
    assert args_a == '{\n  "path": "a.py"\n}'

    # OpenAI Responses API function_call
    name_r, args_r = storage.extract_last_tool_call(
        {
            "output": [
                {"type": "function_call", "name": "web_search", "arguments": '{"query":"hermes"}'}
            ]
        }
    )
    assert name_r == "web_search"
    assert args_r == '{\n  "query": "hermes"\n}'

    # Legacy table missing assistant_tool_name / assistant_tool_args is migrated in place
    legacy_db = sqlite3.connect(str(tmp_path / "legacy.db"))
    try:
        legacy_db.execute(
            "CREATE TABLE requests ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "api_request_id TEXT NOT NULL, "
            "session_id TEXT NOT NULL, "
            "platform TEXT, "
            "model TEXT, "
            "status TEXT NOT NULL DEFAULT 'ok', "
            "input_tokens INTEGER, "
            "output_tokens INTEGER, "
            "retry_count INTEGER NOT NULL DEFAULT 0, "
            "is_auxiliary INTEGER NOT NULL DEFAULT 0, "
            "recorded_at REAL NOT NULL"
            ")"
        )
        storage.ensure_schema(legacy_db)
        cols = {r[1] for r in legacy_db.execute("PRAGMA table_info(requests)").fetchall()}
        assert {"assistant_tool_name", "assistant_tool_args"} <= cols
    finally:
        legacy_db.close()


def test_recorder_serializes_last_tool_call_from_observer_assistant(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db)
    rec.on_pre_api_request(**_pre("r-tool-summary"))
    rec.on_post_api_request(
        **_post(
            "r-tool-summary",
            assistant_tool_call_count=1,
            response={
                "_truncated": True,
                "preview": '{"model":"m1"}',
            },
        ),
        assistant_message={
            "role": "assistant",
            "tool_calls": [{"function": {"name": "write_file", "arguments": '{"path":"note.md"}'}}],
        },
    )
    serialized = rec._serialize_row(rec._q[0], 1234.0)
    assert serialized["assistant_tool_name"] == "write_file"
    assert serialized["assistant_tool_args"] == '{\n  "path": "note.md"\n}'


def test_extract_last_tool_call_recovers_truncated_preview_and_handles_concurrent_upgrade(
    tmp_path: Path,
) -> None:
    partial_preview = (
        '{"model": "m1", "assistant_message": {"role": "assistant", '
        '"tool_calls": [{"id": "tc_1", "function": {"name": "terminal", '
        '"arguments": "{\\"cmd\\":\\"pwd\\"}"}}]}, '
        '"usage": {"prompt_tokens": 1'
    )
    name, args = storage.extract_last_tool_call(
        {"_truncated": True, "original_type": "dict", "preview": partial_preview}
    )
    assert name == "terminal"
    assert args == '{\n  "cmd": "pwd"\n}'

    # Calling ensure_schema twice or with concurrent connections tolerates an existing column
    db_file = tmp_path / "concurrent_upgrade.db"
    c1 = sqlite3.connect(str(db_file))
    c2 = sqlite3.connect(str(db_file))
    try:
        c1.execute(
            "CREATE TABLE requests ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "api_request_id TEXT NOT NULL, "
            "session_id TEXT NOT NULL, "
            "platform TEXT, "
            "model TEXT, "
            "status TEXT NOT NULL DEFAULT 'ok', "
            "input_tokens INTEGER, "
            "output_tokens INTEGER, "
            "retry_count INTEGER NOT NULL DEFAULT 0, "
            "is_auxiliary INTEGER NOT NULL DEFAULT 0, "
            "recorded_at REAL NOT NULL"
            ")"
        )
        c1.commit()
        storage.ensure_schema(c1)
        storage.ensure_schema(c2)
        cols = {r[1] for r in c2.execute("PRAGMA table_info(requests)").fetchall()}
        assert {"assistant_tool_name", "assistant_tool_args"} <= cols
    finally:
        c1.close()
        c2.close()
