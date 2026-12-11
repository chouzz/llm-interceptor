"""Unit tests for plugin.dashboard.plugin_api FastAPI routes."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from plugin import storage
from plugin.dashboard import plugin_api
from plugin.recorder import Recorder


@pytest.fixture()
def api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, str]:
    db_path = str(tmp_path / "api_test.db")
    conn = sqlite3.connect(db_path, check_same_thread=False)
    storage.ensure_schema(conn)
    conn.close()

    def test_connect() -> sqlite3.Connection:
        c = sqlite3.connect(db_path, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    monkeypatch.setattr(plugin_api, "_connect", test_connect)
    monkeypatch.setattr(plugin_api, "_read_statusbar_chip_setting", lambda: True)

    app = FastAPI()
    app.include_router(plugin_api.router, prefix="/api/plugins/llm-interceptor")
    return TestClient(app), db_path


def _seed_row(db_path: str, **overrides: Any) -> int:
    now = time.time()
    defaults: dict[str, Any] = {
        "api_request_id": f"req-{overrides.get('id_suffix', now)}",
        "session_id": "sess-1",
        "turn_id": "turn-1",
        "task_id": None,
        "platform": "desktop",
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
        "response_model": "claude-sonnet-4-6",
        "base_url": "https://api.anthropic.com",
        "api_mode": "anthropic_messages",
        "status": "ok",
        "started_at": now,
        "ended_at": now + 1.5,
        "first_chunk_at": now + 0.3,
        "duration_ms": 1500.0,
        "finish_reason": "stop",
        "status_code": None,
        "retry_count": 0,
        "error_json": None,
        "usage_json": json.dumps({"input_tokens": 100, "output_tokens": 25}),
        "input_tokens": 100,
        "output_tokens": 25,
        "approx_input_tokens": 90,
        "message_count": 2,
        "tool_count": 3,
        "api_call_count": 1,
        "assistant_tool_call_count": 0,
        "assistant_content_chars": 50,
        "assistant_tool_name": None,
        "assistant_tool_args": None,
        "assistant_tool_names": None,
        "is_auxiliary": 0,
        "aux_task": None,
        "request_json": json.dumps({"method": "POST", "body": {"messages": []}}),
        "response_json": json.dumps({"model": "claude-sonnet-4-6"}),
        "recorded_at": now,
    }
    defaults.pop("id_suffix", None)
    defaults.update({k: v for k, v in overrides.items() if k in storage.COLUMNS})
    sql = (
        f"INSERT INTO requests ({', '.join(storage.COLUMNS)}) "
        f"VALUES ({', '.join(':' + c for c in storage.COLUMNS)})"
    )
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(sql, defaults)
        conn.commit()
        return int(cur.lastrowid or 0)
    finally:
        conn.close()


def test_health_returns_counts_and_cross_process_drops(api_client: tuple[TestClient, str]) -> None:
    client, db_path = api_client
    _seed_row(db_path, api_request_id="r1")
    _seed_row(db_path, api_request_id="r2")

    # Simulate another process (e.g. hermes chat / gateway) flushing drop counts to SQLite
    rec = Recorder(
        lambda: sqlite3.connect(db_path, check_same_thread=False),
        config={"retention_days": 7, "max_rows": 100, "record_auxiliary": False},
    )
    rec._dropped_pending = 3
    rec._dropped_rows = 4
    rec.start()
    rec.on_post_api_request(api_request_id="r3", session_id="sess-1")
    rec.close(timeout=2.0)

    resp = client.get("/api/plugins/llm-interceptor/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["rows"] == 3
    assert body["db_bytes"] > 0
    assert body["dropped_pending"] == 3
    assert body["dropped_rows"] == 4
    assert body["statusbar_chip"] is True


def test_sessions_empty_and_aggregated(api_client: tuple[TestClient, str]) -> None:
    client, db_path = api_client
    empty = client.get("/api/plugins/llm-interceptor/sessions")
    assert empty.status_code == 200
    assert empty.json() == {"sessions": []}

    _seed_row(
        db_path,
        api_request_id="s1-1",
        session_id="sess-old",
        model="m-a",
        input_tokens=10,
        output_tokens=5,
        recorded_at=100.0,
    )
    _seed_row(
        db_path,
        api_request_id="s2-1",
        session_id="sess-new",
        platform="telegram",
        model="m-b",
        input_tokens=30,
        output_tokens=7,
        recorded_at=200.0,
    )
    _seed_row(
        db_path,
        api_request_id="s2-2",
        session_id="sess-new",
        platform="telegram",
        model="m-c",
        status="error",
        input_tokens=20,
        output_tokens=3,
        recorded_at=300.0,
    )

    resp = client.get("/api/plugins/llm-interceptor/sessions")
    assert resp.status_code == 200
    sessions = resp.json()["sessions"]
    assert [s["session_id"] for s in sessions] == ["sess-new", "sess-old"]
    newest = sessions[0]
    assert newest["platform"] == "telegram"
    assert set(newest["models"]) == {"m-b", "m-c"}
    assert newest["request_count"] == 2
    assert newest["error_count"] == 1
    assert newest["input_tokens"] == 50
    assert newest["output_tokens"] == 10
    assert newest["first_at"] == 200.0
    assert newest["last_at"] == 300.0


def test_requests_filtering_pagination_and_validation(api_client: tuple[TestClient, str]) -> None:
    client, db_path = api_client
    missing = client.get("/api/plugins/llm-interceptor/requests")
    assert missing.status_code == 400

    bad_status = client.get("/api/plugins/llm-interceptor/requests?session_id=s1&status=bogus")
    assert bad_status.status_code == 400

    id1 = _seed_row(db_path, api_request_id="r-1", session_id="s1", model="glm-5", status="ok")
    id2 = _seed_row(
        db_path, api_request_id="r-2", session_id="s1", model="claude-4", status="error"
    )
    id3 = _seed_row(db_path, api_request_id="r-3", session_id="s1", model="glm-5", status="ok")

    page1 = client.get("/api/plugins/llm-interceptor/requests?session_id=s1&limit=2")
    assert page1.status_code == 200
    data1 = page1.json()
    assert [r["id"] for r in data1["requests"]] == [id3, id2]
    assert data1["has_more"] is True
    assert "request_json" not in data1["requests"][0]

    page2 = client.get(
        f"/api/plugins/llm-interceptor/requests?session_id=s1&limit=2&before_id={id2}"
    )
    assert page2.status_code == 200
    data2 = page2.json()
    assert [r["id"] for r in data2["requests"]] == [id1]
    assert data2["has_more"] is False

    filtered = client.get(
        "/api/plugins/llm-interceptor/requests?session_id=s1&status=error&q=claude"
    )
    assert [r["id"] for r in filtered.json()["requests"]] == [id2]


def test_requests_per_session_seq_and_total_count(api_client: tuple[TestClient, str]) -> None:
    client, db_path = api_client
    # Seed earlier rows in another session so s2 starts at a higher global id
    for i in range(4):
        _seed_row(db_path, api_request_id=f"other-{i}", session_id="s-other", status="ok")

    r1 = _seed_row(db_path, api_request_id="s2-1", session_id="s2", status="ok")
    r2 = _seed_row(db_path, api_request_id="s2-2", session_id="s2", status="error")
    r3 = _seed_row(db_path, api_request_id="s2-3", session_id="s2", status="ok")
    assert r1 > 4

    p1 = client.get("/api/plugins/llm-interceptor/requests?session_id=s2&limit=2").json()
    assert p1["total_count"] == 3
    assert [(r["id"], r["session_seq"]) for r in p1["requests"]] == [(r3, 3), (r2, 2)]

    p2 = client.get(
        f"/api/plugins/llm-interceptor/requests?session_id=s2&limit=2&before_id={r2}"
    ).json()
    assert [(r["id"], r["session_seq"]) for r in p2["requests"]] == [(r1, 1)]

    err_only = client.get("/api/plugins/llm-interceptor/requests?session_id=s2&status=error").json()
    assert err_only["total_count"] == 3
    assert [(r["id"], r["session_seq"]) for r in err_only["requests"]] == [(r2, 2)]

    detail = client.get(f"/api/plugins/llm-interceptor/requests/{r2}").json()
    assert detail["session_seq"] == 2


def test_request_detail_parses_json_and_handles_corrupt_and_404(
    api_client: tuple[TestClient, str],
) -> None:
    client, db_path = api_client
    assert client.get("/api/plugins/llm-interceptor/requests/999").status_code == 404

    row_id = _seed_row(
        db_path,
        api_request_id="r-bad-json",
        request_json="{not-valid-json",
        response_json=json.dumps({"model": "m1"}),
    )
    resp = client.get(f"/api/plugins/llm-interceptor/requests/{row_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["request_json"] == {"__parse_error": True, "raw": "{not-valid-json"}
    assert body["response_json"] == {"model": "m1"}
    assert body["usage_json"] == {"input_tokens": 100, "output_tokens": 25}


def test_stats_window_aggregation(
    api_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = api_client
    monkeypatch.setattr(plugin_api.time, "time", lambda: 2_000_000.0)

    _seed_row(
        db_path,
        api_request_id="recent-ok",
        model="m1",
        status="ok",
        input_tokens=100,
        output_tokens=20,
        duration_ms=1000.0,
        recorded_at=1_999_000.0,
    )
    _seed_row(
        db_path,
        api_request_id="recent-err",
        model="m1",
        status="error",
        input_tokens=50,
        output_tokens=0,
        duration_ms=3000.0,
        recorded_at=1_999_500.0,
    )
    _seed_row(
        db_path,
        api_request_id="too-old",
        model="m2",
        status="ok",
        input_tokens=999,
        output_tokens=999,
        recorded_at=1_000_000.0,
    )

    assert client.get("/api/plugins/llm-interceptor/stats?window=1y").status_code == 400
    resp = client.get("/api/plugins/llm-interceptor/stats?window=24h")
    assert resp.status_code == 200
    stats = resp.json()
    assert stats["totals"]["requests"] == 2
    assert stats["totals"]["errors"] == 1
    assert stats["totals"]["input_tokens"] == 150
    assert stats["totals"]["output_tokens"] == 20
    assert stats["totals"]["avg_duration_ms"] == 1000.0
    assert len(stats["by_model"]) == 1
    assert stats["by_model"][0]["model"] == "m1"


def test_delete_data_by_session_and_all(
    api_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = api_client
    events: list[tuple[str, str, dict[str, Any]]] = []
    fake_mod = types.ModuleType("hermes_cli.plugin_events")
    fake_mod.broadcast_plugin_event = (  # type: ignore[attr-defined]
        lambda pid, ev, payload: events.append((pid, ev, payload))
    )
    monkeypatch.setitem(sys.modules, "hermes_cli.plugin_events", fake_mod)

    _seed_row(db_path, api_request_id="d1", session_id="s1")
    _seed_row(db_path, api_request_id="d2", session_id="s2")

    res1 = client.delete("/api/plugins/llm-interceptor/data?session_id=s1")
    assert res1.status_code == 200
    assert res1.json() == {"deleted": 1}

    res2 = client.delete("/api/plugins/llm-interceptor/data")
    assert res2.status_code == 200
    assert res2.json() == {"deleted": 1}
    assert events == [
        ("llm-interceptor", "data.pruned", {"deleted": 1}),
        ("llm-interceptor", "data.pruned", {"deleted": 1}),
    ]


def test_health_diagnostics_fields_and_diagnostics_route(
    api_client: tuple[TestClient, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = api_client
    log_file = tmp_path / "plugin.log"
    log_file.write_text("2026-01-01 INFO first\n2026-01-01 INFO second\n", encoding="utf-8")

    monkeypatch.setattr(
        plugin_api._storage,
        "resolve_plugin_paths",
        lambda: {"data_dir": str(tmp_path), "db_path": db_path, "log_path": str(log_file)},
    )
    monkeypatch.setattr(plugin_api._storage, "get_last_error", lambda: "warn-sample")

    rec = Recorder(
        lambda: sqlite3.connect(db_path, check_same_thread=False),
        config={"retention_days": 7, "max_rows": 100, "record_auxiliary": False},
    )
    rec.start()
    rec.on_pre_api_request(api_request_id="diag-1", session_id="s-diag")
    rec.on_post_api_request(api_request_id="diag-1", session_id="s-diag")
    rec.close(timeout=2.0)

    health_resp = client.get("/api/plugins/llm-interceptor/health")
    assert health_resp.status_code == 200
    health = health_resp.json()
    assert isinstance(health["pid"], int)
    assert health["db_path"] == db_path
    assert health["log_path"] == str(log_file)
    assert health["last_error"] == "warn-sample"
    assert health["hook_counts"]["post_api_request"] >= 1

    diag_resp = client.get("/api/plugins/llm-interceptor/diagnostics?lines=1")
    assert diag_resp.status_code == 200
    diag = diag_resp.json()
    assert diag["health"]["rows"] == 1
    assert diag["health"]["payload_max_chars"]
    assert diag["log_tail"] == ["2026-01-01 INFO second"]


def test_session_titles_from_hermes_store_and_truncated_fallback(
    api_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = api_client
    _seed_row(
        db_path,
        api_request_id="t-1",
        session_id="sess-hermes-title",
        request_json=json.dumps({"body": {"messages": [{"role": "user", "content": "ignored"}]}}),
        recorded_at=300.0,
    )
    _seed_row(
        db_path,
        api_request_id="t-2",
        session_id="sess-truncated-user",
        request_json=json.dumps(
            {
                "_truncated": True,
                "original_type": "dict",
                "preview": (
                    '{"method": "POST", "body": {"messages": ['
                    '{"role": "system", "content": "sys"}, '
                    '{"role": "user", "content": "Help debug Windows plugin truncation'
                ),
            }
        ),
        recorded_at=200.0,
    )
    _seed_row(
        db_path,
        api_request_id="t-3",
        session_id="sess-normal-user",
        request_json=json.dumps(
            {
                "body": {
                    "messages": [
                        {"role": "system", "content": "sys"},
                        {"role": "user", "content": "Explain Hermes hook architecture"},
                    ]
                }
            }
        ),
        recorded_at=100.0,
    )
    _seed_row(
        db_path,
        api_request_id="t-4",
        session_id="sess-large-payload",
        request_json=json.dumps(
            {
                "body": {
                    "system": "A" * 70000,
                    "messages": [{"role": "user", "content": "Title after 70k system prompt"}],
                }
            }
        ),
        recorded_at=90.0,
    )
    _seed_row(
        db_path,
        api_request_id="t-5",
        session_id="sess-text-block-preview",
        request_json=json.dumps(
            {
                "_truncated": True,
                "original_type": "dict",
                "preview": (
                    '{"method": "POST", "body": {"messages": ['
                    '{"role": "user", "content": [{"type": "image"}, '
                    '{"type": "text", "text": "Explain this image block'
                ),
            }
        ),
        recorded_at=80.0,
    )

    monkeypatch.setattr(
        plugin_api,
        "_read_hermes_session_titles",
        lambda _ids: {"sess-hermes-title": "Title from Hermes StateDB"},
    )

    resp = client.get("/api/plugins/llm-interceptor/sessions")
    assert resp.status_code == 200
    by_id = {s["session_id"]: s["title"] for s in resp.json()["sessions"]}
    assert by_id["sess-hermes-title"] == "Title from Hermes StateDB"
    assert by_id["sess-truncated-user"] == "Help debug Windows plugin truncation"
    assert by_id["sess-normal-user"] == "Explain Hermes hook architecture"
    assert by_id["sess-large-payload"] == "Title after 70k system prompt"
    assert by_id["sess-text-block-preview"] == "Explain this image block"


def test_session_titles_cached_and_revalidated_after_ttl(
    api_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = api_client
    _seed_row(
        db_path,
        api_request_id="c-1",
        session_id="sess-cached",
        request_json=json.dumps(
            {"body": {"messages": [{"role": "user", "content": "Initial user"}]}}
        ),
        recorded_at=100.0,
    )

    now = 1_000.0
    calls = 0
    hermes_title: str | None = None

    def fake_hermes_titles(target_ids: set[str]) -> dict[str, str]:
        nonlocal calls
        calls += 1
        if hermes_title and "sess-cached" in target_ids:
            return {"sess-cached": hermes_title}
        return {}

    monkeypatch.setattr(plugin_api, "_read_hermes_session_titles", fake_hermes_titles)
    monkeypatch.setattr(plugin_api.time, "time", lambda: now)

    r1 = client.get("/api/plugins/llm-interceptor/sessions")
    assert r1.status_code == 200
    assert r1.json()["sessions"][0]["title"] == "Initial user"
    assert calls == 1

    # Immediate poll hits SQLite session_titles cache without re-opening Hermes store
    now += 5.0
    r2 = client.get("/api/plugins/llm-interceptor/sessions")
    assert r2.json()["sessions"][0]["title"] == "Initial user"
    assert calls == 1

    # Once fallback TTL expires and Hermes generates an AI title, it refreshes seamlessly
    now += 25.0
    hermes_title = "Generated Hermes Title"
    r3 = client.get("/api/plugins/llm-interceptor/sessions")
    assert r3.json()["sessions"][0]["title"] == "Generated Hermes Title"
    assert calls == 2

    # Deleting session data cleans up session_titles cache cleanly
    del_resp = client.delete("/api/plugins/llm-interceptor/data?session_id=sess-cached")
    assert del_resp.status_code == 200
    conn = sqlite3.connect(db_path)
    try:
        remaining = conn.execute("SELECT COUNT(*) FROM session_titles").fetchone()[0]
    finally:
        conn.close()
    assert remaining == 0


def test_resolve_titles_does_not_restore_cleared_session(
    api_client: tuple[TestClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _client, db_path = api_client
    _seed_row(
        db_path,
        api_request_id="race-1",
        session_id="sess-cleared",
        request_json=json.dumps({"body": {"messages": [{"role": "user", "content": "Sensitive"}]}}),
        recorded_at=100.0,
    )

    def delete_during_hermes_lookup(_target_ids: set[str]) -> dict[str, str]:
        # Simulate DELETE /data committing before _resolve_session_titles persists cache
        other_conn = sqlite3.connect(db_path)
        try:
            with other_conn:
                other_conn.execute("DELETE FROM requests WHERE session_id = 'sess-cleared'")
        finally:
            other_conn.close()
        return {"sess-cleared": "Should Not Persist"}

    monkeypatch.setattr(plugin_api, "_read_hermes_session_titles", delete_during_hermes_lookup)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        plugin_api._resolve_session_titles(conn, ["sess-cleared"])
        count = conn.execute(
            "SELECT COUNT(*) FROM session_titles WHERE session_id = 'sess-cleared'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == 0


def test_requests_backfills_last_tool_name_and_args_for_legacy_rows(
    api_client: tuple[TestClient, str],
) -> None:
    client, db_path = api_client
    _seed_row(
        db_path,
        api_request_id="legacy-empty-tool",
        session_id="sess-tools",
        assistant_tool_call_count=1,
        assistant_tool_name=None,
        assistant_tool_args=None,
        response_json=json.dumps({"model": "m1"}),
        recorded_at=90.0,
    )
    _seed_row(
        db_path,
        api_request_id="legacy-multi-tool",
        session_id="sess-tools",
        assistant_tool_call_count=2,
        assistant_tool_name=None,
        assistant_tool_args=None,
        response_json=json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "search_files",
                                        "arguments": '{"q":"foo"}',
                                    },
                                },
                                {
                                    "id": "call_2",
                                    "type": "function",
                                    "function": {
                                        "name": "read_file",
                                        "arguments": '{"path":"README.md","line":1}',
                                    },
                                },
                            ],
                        }
                    }
                ]
            }
        ),
        recorded_at=100.0,
    )

    resp = client.get("/api/plugins/llm-interceptor/requests?session_id=sess-tools")
    assert resp.status_code == 200
    rows = resp.json()["requests"]
    assert rows[0]["assistant_tool_name"] == "read_file"
    assert '"path": "README.md"' in rows[0]["assistant_tool_args"]
    assert rows[1]["assistant_tool_name"] is None
    assert rows[1]["assistant_tool_args"] is None

    # Verify both rows were persisted (second row uses '' sentinel to avoid rescanning)
    conn = sqlite3.connect(db_path)
    try:
        saved = conn.execute(
            "SELECT api_request_id, assistant_tool_name FROM requests ORDER BY id DESC"
        ).fetchall()
    finally:
        conn.close()
    assert saved == [("legacy-multi-tool", "read_file"), ("legacy-empty-tool", "")]


def test_requests_tool_counts_and_tool_name_filter(
    api_client: tuple[TestClient, str],
) -> None:
    client, db_path = api_client
    _seed_row(
        db_path,
        api_request_id="req-multi-1",
        session_id="sess-tool-filter",
        assistant_tool_call_count=3,
        assistant_tool_name=None,
        response_json=json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "type": "function",
                                    "function": {"name": "read_file", "arguments": "{}"},
                                },
                                {
                                    "id": "c2",
                                    "type": "function",
                                    "function": {"name": "grep", "arguments": "{}"},
                                },
                                {
                                    "id": "c3",
                                    "type": "function",
                                    "function": {"name": "read_file", "arguments": "{}"},
                                },
                            ],
                        }
                    }
                ]
            }
        ),
        recorded_at=100.0,
    )
    _seed_row(
        db_path,
        api_request_id="req-single-2",
        session_id="sess-tool-filter",
        assistant_tool_call_count=1,
        assistant_tool_name=None,
        response_json=json.dumps(
            {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "terminal",
                        "input": {"command": "ls"},
                    },
                ]
            }
        ),
        recorded_at=110.0,
    )
    _seed_row(
        db_path,
        api_request_id="req-single-3",
        session_id="sess-tool-filter",
        assistant_tool_call_count=1,
        assistant_tool_name=None,
        response_json=json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "c4",
                                    "type": "function",
                                    "function": {"name": "terminal", "arguments": "{}"},
                                },
                            ],
                        }
                    }
                ]
            }
        ),
        recorded_at=120.0,
    )
    _seed_row(
        db_path,
        api_request_id="req-no-tools",
        session_id="sess-tool-filter",
        assistant_tool_call_count=0,
        response_json=json.dumps(
            {"choices": [{"message": {"role": "assistant", "content": "done"}}]}
        ),
        recorded_at=130.0,
    )

    resp_all = client.get("/api/plugins/llm-interceptor/requests?session_id=sess-tool-filter")
    assert resp_all.status_code == 200
    body_all = resp_all.json()
    assert body_all["total_count"] == 4
    assert body_all["tool_counts"] == [
        {"name": "read_file", "count": 2},
        {"name": "terminal", "count": 2},
        {"name": "grep", "count": 1},
    ]

    # Filtering by grep must match req-multi-1 even though grep was not the last tool call
    resp_grep = client.get(
        "/api/plugins/llm-interceptor/requests?session_id=sess-tool-filter&tool_name=grep"
    )
    assert resp_grep.status_code == 200
    body_grep = resp_grep.json()
    assert [r["api_request_id"] for r in body_grep["requests"]] == ["req-multi-1"]
    assert body_grep["requests"][0]["session_seq"] == 1
    assert body_grep["total_count"] == 4
    assert body_grep["tool_counts"] == body_all["tool_counts"]

    # Filtering by terminal returns both terminal requests
    resp_term = client.get(
        "/api/plugins/llm-interceptor/requests?session_id=sess-tool-filter&tool_name=terminal"
    )
    assert resp_term.status_code == 200
    assert [r["api_request_id"] for r in resp_term.json()["requests"]] == [
        "req-single-3",
        "req-single-2",
    ]

