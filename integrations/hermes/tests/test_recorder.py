"""Unit tests for plugin.recorder."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
from plugin.recorder import COLUMNS, DDL, Recorder, extract_tokens, resolve_db_path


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
        db_conn_or_path.executescript(DDL)
        db_conn_or_path.commit()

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


def test_ddl_creates_table_and_indexes(db: sqlite3.Connection) -> None:
    db.executescript(DDL)
    names = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")
    }
    assert {"requests", "idx_req_session", "idx_req_recorded"} <= names
    cols = {r[1] for r in db.execute("PRAGMA table_info(requests)")}
    assert set(COLUMNS) | {"id"} == cols


def test_post_merges_pre_snapshot(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _make_recorder(db)
    caught: list[dict[str, Any]] = []
    monkeypatch.setattr(rec, "_enqueue", caught.append)

    rec.on_pre_api_request(**_pre())
    rec.on_post_api_request(**_post())

    assert len(caught) == 1
    row = caught[0]
    assert row["status"] == "ok"
    assert row["request"]["body"]["messages"] == [{"role": "user", "content": "hi"}]
    assert row["input_tokens"] == 11
    assert row["output_tokens"] == 4
    assert row["duration_ms"] == 3500.0
    assert row["first_chunk_at"] == 100.4


def test_post_without_pre_still_records(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _make_recorder(db)
    caught: list[dict[str, Any]] = []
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
    assert row["api_request_id"] == "r-missing-pre"
    assert row["session_id"] == "s2"
    assert row["model"] == "gpt-4"
    assert row["platform"] == "telegram"
    assert row["status"] == "ok"


def test_error_hook_status(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _make_recorder(db)
    caught: list[dict[str, Any]] = []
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
    assert row["status"] == "error"
    assert row["status_code"] == 429
    assert row["retry_count"] == 1
    assert row["error"] == {"type": "RateLimitError", "message": "too many requests"}


def test_aux_dropped_when_disabled(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _make_recorder(db, config={"record_auxiliary": False})
    caught: list[dict[str, Any]] = []
    monkeypatch.setattr(rec, "_enqueue", caught.append)

    rec.on_pre_auxiliary_call(**_pre("aux-1"), aux_task="title_generation")
    rec.on_post_auxiliary_call(**_post("aux-1"), aux_task="title_generation")

    assert caught == []


def test_aux_kept_and_error_status_when_enabled(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _make_recorder(db, config={"record_auxiliary": True})
    caught: list[dict[str, Any]] = []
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
    assert caught[0]["is_auxiliary"] == 1
    assert caught[0]["aux_task"] == "title_generation"
    assert caught[0]["status"] == "ok"
    assert caught[1]["is_auxiliary"] == 1
    assert caught[1]["aux_task"] == "compression"
    assert caught[1]["status"] == "error"


def test_pending_bounded(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db)
    for i in range(600):
        rec.on_pre_api_request(**_pre(f"r-{i}"))
    assert len(rec._pending) <= 512
    assert rec._dropped_pending == 600 - 512


def test_queue_overflow_drops_oldest(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db)
    for i in range(1005):
        rec._enqueue({"api_request_id": f"r-{i}", "session_id": "s1", "status": "ok"})
    assert rec._q.qsize() == 1000
    assert rec._dropped_rows == 5


def test_flush_inserts_and_serializes_rows(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db)
    row = {
        **_pre("r-flush"),
        "status": "ok",
        "started_at": 100.0,
        "ended_at": 102.0,
        "first_chunk_at": 100.5,
        "duration_ms": 2000.0,
        "finish_reason": "stop",
        "response_model": "m1",
        "usage": {"input_tokens": 11, "output_tokens": 4, "cache_read_tokens": 2},
        "input_tokens": 11,
        "output_tokens": 4,
        "assistant_content_chars": 10,
        "assistant_tool_call_count": 0,
        "response": {"model": "m1", "assistant_message": {"role": "assistant", "content": "ok"}},
        "error": None,
        "is_auxiliary": 0,
        "aux_task": None,
    }
    rec._flush(db, [row])

    # Verify INSERT OR REPLACE updates existing api_request_id without duplicating
    row_updated = dict(row, duration_ms=2500.0)
    rec._flush(db, [row_updated])

    fetched = db.execute("SELECT * FROM requests").fetchall()
    assert len(fetched) == 1
    col_map = dict(zip(COLUMNS, fetched[0][1:], strict=True))
    assert col_map["api_request_id"] == "r-flush"
    assert col_map["session_id"] == "s1"
    assert col_map["duration_ms"] == 2500.0
    assert col_map["first_chunk_at"] == 100.5
    assert json.loads(col_map["request_json"])["body"]["messages"][0]["content"] == "hi"
    assert json.loads(col_map["usage_json"])["cache_read_tokens"] == 2
    assert json.loads(col_map["response_json"])["assistant_message"]["content"] == "ok"


def test_prune_by_max_rows(db: sqlite3.Connection) -> None:
    rec = _make_recorder(db, config={"retention_days": 7, "max_rows": 3, "record_auxiliary": False})
    now = time.time()
    rows = [
        {
            "api_request_id": f"r-{i}",
            "session_id": "s1",
            "status": "ok",
            "recorded_at": now + i,
        }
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
            {
                "api_request_id": "old",
                "session_id": "s1",
                "status": "ok",
                "recorded_at": now - 8 * 86400,
            },
            {"api_request_id": "fresh", "session_id": "s1", "status": "ok", "recorded_at": now},
        ],
    )
    deleted = rec._prune(db)
    assert deleted == 1
    remaining = [r[0] for r in db.execute("SELECT api_request_id FROM requests")]
    assert remaining == ["fresh"]


def test_writer_thread_roundtrip(tmp_path: Path) -> None:
    db_path = str(tmp_path / "writer.db")
    rec = Recorder(
        lambda: sqlite3.connect(db_path, check_same_thread=False),
        config={"retention_days": 7, "max_rows": 100, "record_auxiliary": False},
    )
    rec.start()
    try:
        rec.on_pre_api_request(**_pre("r-thread"))
        rec.on_post_api_request(**_post("r-thread"))
        deadline = time.time() + 5.0
        count = 0
        while time.time() < deadline:
            conn = sqlite3.connect(db_path)
            count = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
            conn.close()
            if count:
                break
            time.sleep(0.05)
        assert count == 1
        stats = rec.stats()
        assert stats["rows"] == 1
        assert stats["dropped_pending"] == 0
        assert stats["dropped_rows"] == 0
        assert stats["last_recorded_at"] > 0
    finally:
        rec.close()


def test_broadcast_isolated_and_fires_when_present(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _make_recorder(db)
    # 1. Missing hermes_cli.plugin_events never raises
    monkeypatch.setitem(sys.modules, "hermes_cli.plugin_events", None)
    rec._broadcast("request.recorded", {"count": 1, "session_ids": ["s1"]})

    # 2. Present module receives event
    events: list[tuple[str, str, dict[str, Any]]] = []
    fake_mod = types.ModuleType("hermes_cli.plugin_events")
    fake_mod.broadcast_plugin_event = lambda pid, ev, payload: events.append((pid, ev, payload))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hermes_cli.plugin_events", fake_mod)
    rec._broadcast("request.recorded", {"count": 1, "session_ids": ["s1"]})
    assert events == [("llm-inspector", "request.recorded", {"count": 1, "session_ids": ["s1"]})]


def test_resolve_db_path(tmp_path: Path) -> None:
    target = tmp_path / "resolved.db"
    resolved = resolve_db_path(lambda: sqlite3.connect(str(target)))
    assert Path(resolved) == target
