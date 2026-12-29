"""Tests for the SQLite TraceStore storage layer and end-to-end SQLite capture."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from mitmproxy import http

from lli.config import LLIConfig
from lli.db import SCHEMA_VERSION, TraceStore
from lli.filters import URLFilter
from lli.proxy import WatchAddon
from lli.watch import WatchManager


def _make_sse_flow(
    url: str,
    body: dict[str, object],
    sse_bytes: bytes,
    headers: dict[str, str] | None = None,
) -> MagicMock:
    flow = MagicMock()
    flow.request.pretty_url = url
    flow.request.method = "POST"
    req_hdrs = http.Headers([(b"Content-Type", b"application/json")])
    for k, v in (headers or {}).items():
        req_hdrs[k] = v
    flow.request.headers = req_hdrs
    flow.request.content = json.dumps(body).encode("utf-8")
    flow.response.status_code = 200
    flow.response.headers = http.Headers([(b"Content-Type", b"text/event-stream")])
    flow.response.content = sse_bytes
    return flow


class TestTraceStoreSchemaAndBasics:
    """Schema version, WAL mode, cascade delete, and multi-provider metadata."""

    def test_schema_version_and_wal_mode(self, tmp_path: Path) -> None:
        db_path = tmp_path / "lli.db"
        store = TraceStore(db_path)
        try:
            conn = sqlite3.connect(str(db_path))
            try:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
            finally:
                conn.close()

            assert version == SCHEMA_VERSION
            assert str(mode).lower() == "wal"
            assert {"sessions", "exchanges", "exchange_payloads", "raw_chunks"} <= tables
        finally:
            store.close()

    def test_multi_provider_recording_and_metadata_extraction(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "lli.db")
        try:
            sid = "session_20261208_120000_000001"
            store.create_session(sid, source="watch", capture_mode="manual", status="recording")

            # 1. Anthropic with cache tokens + X-Claude-Code-Session-Id
            store.record_request(
                {
                    "type": "request",
                    "id": "req-ant",
                    "timestamp": "2026-12-08T12:00:00Z",
                    "method": "POST",
                    "url": "https://api.anthropic.com/v1/messages",
                    "headers": {
                        "X-Claude-Code-Session-Id": "126a9410-d031-4d97-bb40-d3cccef40ceb",
                    },
                    "body": {
                        "model": "claude-sonnet-4-5",
                        "system": "Be helpful",
                        "messages": [{"role": "user", "content": "hi"}],
                    },
                },
                session_id=sid,
            )
            store.record_response(
                {
                    "type": "response",
                    "request_id": "req-ant",
                    "timestamp": "2026-12-08T12:00:02Z",
                    "status_code": 200,
                    "latency_ms": 250.0,
                    "body": {
                        "type": "message",
                        "content": [
                            {"type": "tool_use", "id": "t1", "name": "read_file", "input": {}},
                        ],
                        "usage": {
                            "input_tokens": 100,
                            "output_tokens": 50,
                            "cache_read_input_tokens": 20,
                            "cache_creation_input_tokens": 10,
                        },
                    },
                },
                request_id="req-ant",
                session_id=sid,
            )

            # 2. OpenAI Responses API
            store.record_request(
                {
                    "type": "request",
                    "id": "req-resp",
                    "timestamp": "2026-12-08T12:00:03Z",
                    "method": "POST",
                    "url": "https://api.openai.com/v1/responses",
                    "headers": {},
                    "body": {
                        "model": "gpt-5-mini",
                        "instructions": "Review code",
                        "input": "check main.py",
                        "tools": [{"type": "function", "name": "grep"}],
                    },
                },
                session_id=sid,
            )
            store.record_response(
                {
                    "type": "response",
                    "request_id": "req-resp",
                    "timestamp": "2026-12-08T12:00:04Z",
                    "status_code": 200,
                    "latency_ms": 150.0,
                    "body": {
                        "object": "response",
                        "output": [{"type": "function_call", "name": "grep", "arguments": "{}"}],
                        "usage": {
                            "input_tokens": 40,
                            "output_tokens": 15,
                            "total_tokens": 55,
                            "input_tokens_details": {"cached_tokens": 12},
                        },
                    },
                },
                request_id="req-resp",
                session_id=sid,
            )

            # 3. Gemini AI Studio (URL model + response modelVersion + thoughts tokens)
            store.record_request(
                {
                    "type": "request",
                    "id": "req-gem",
                    "timestamp": "2026-12-08T12:00:05Z",
                    "method": "POST",
                    "url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse",
                    "headers": {},
                    "body": {
                        "systemInstruction": {"parts": [{"text": "You are Gemini"}]},
                        "contents": [{"role": "user", "parts": [{"text": "hello"}]}],
                    },
                },
                session_id=sid,
            )
            store.record_response(
                {
                    "type": "response",
                    "request_id": "req-gem",
                    "timestamp": "2026-12-08T12:00:07Z",
                    "status_code": 200,
                    "latency_ms": 300.0,
                    "body": {
                        "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                        "usageMetadata": {
                            "promptTokenCount": 30,
                            "candidatesTokenCount": 10,
                            "thoughtsTokenCount": 5,
                            "cachedContentTokenCount": 8,
                            "totalTokenCount": 45,
                        },
                        "modelVersion": "gemini-2.5-pro-001",
                    },
                },
                request_id="req-gem",
                session_id=sid,
            )
            store.finish_session(sid, ended_at="2026-12-08T12:00:07Z")

            session = store.get_session(sid)
            assert session is not None
            assert session["request_count"] == 3
            assert session["failed_count"] == 0
            assert session["total_latency_ms"] == 700.0
            assert session["total_tokens"] == 180 + 55 + 45
            assert session["duration_ms"] == 7000

            exchanges = store.get_session_exchanges(sid)
            assert [e["sequence_id"] for e in exchanges] == ["001", "002", "003"]

            assert exchanges[0]["provider"] == "anthropic"
            assert exchanges[0]["total_tokens"] == 180
            assert exchanges[0]["client_session_id"] == "126a9410-d031-4d97-bb40-d3cccef40ceb"
            assert exchanges[0]["cache_read_tokens"] == 20
            assert exchanges[0]["cache_write_tokens"] == 10
            assert exchanges[0]["tool_names"] == ["read_file"]

            assert exchanges[1]["provider"] == "openai_responses"
            assert exchanges[1]["tool_names"] == ["grep"]  # deduplicated
            assert exchanges[1]["cache_read_tokens"] == 12

            assert exchanges[2]["provider"] == "gemini"
            assert exchanges[2]["model"] == "gemini-2.5-pro"
            assert exchanges[2]["response_model"] == "gemini-2.5-pro-001"
            assert exchanges[2]["output_tokens"] == 15
            assert exchanges[2]["cache_read_tokens"] == 8
        finally:
            store.close()

    def test_uuid_sessions_interleaved_and_cascade_delete(self, tmp_path: Path) -> None:
        db_path = tmp_path / "lli.db"
        store = TraceStore(db_path)
        try:
            uuid_a = "126a9410-d031-4d97-bb40-d3cccef40ceb"
            uuid_b = "9999aaaa-bbbb-cccc-dddd-000011112222"

            _, seq_a1 = store.record_request(
                {
                    "type": "request",
                    "id": "r-a1",
                    "timestamp": "2026-12-08T12:00:00Z",
                    "method": "POST",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-sonnet-4-5", "messages": []},
                },
                session_id=uuid_a,
            )
            _, seq_b1 = store.record_request(
                {
                    "type": "request",
                    "id": "r-b1",
                    "timestamp": "2026-12-08T12:00:01Z",
                    "method": "POST",
                    "url": "https://api.openai.com/v1/chat/completions",
                    "body": {"model": "gpt-4o", "messages": []},
                },
                session_id=uuid_b,
            )
            _, seq_a2 = store.record_request(
                {
                    "type": "request",
                    "id": "r-a2",
                    "timestamp": "2026-12-08T12:00:02Z",
                    "method": "POST",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-sonnet-4-5", "messages": []},
                },
                session_id=uuid_a,
            )

            assert (seq_a1, seq_b1, seq_a2) == ("001", "001", "002")

            store.record_response(
                {
                    "type": "response",
                    "request_id": "r-a1",
                    "status_code": 200,
                    "latency_ms": 10.0,
                    "body": {},
                },
                request_id="r-a1",
                session_id=uuid_a,
                raw_chunks=[
                    {"chunk_index": 0, "timestamp": "2026-12-08T12:00:00Z", "content": {"x": 1}}
                ],
                is_streaming=True,
            )

            assert store.delete_session(uuid_a) is True
            assert store.get_session(uuid_a) is None
            assert store.get_session(uuid_b) is not None

            conn = sqlite3.connect(str(db_path))
            try:
                assert (
                    conn.execute(
                        "SELECT COUNT(*) FROM exchanges WHERE session_id = ?",
                        (uuid_a,),
                    ).fetchone()[0]
                    == 0
                )
                assert (
                    conn.execute(
                        "SELECT COUNT(*) FROM exchange_payloads "
                        "WHERE exchange_id IN ('r-a1', 'r-a2')"
                    ).fetchone()[0]
                    == 0
                )
                assert conn.execute("SELECT COUNT(*) FROM raw_chunks").fetchone()[0] == 0
                assert (
                    conn.execute(
                        "SELECT COUNT(*) FROM exchanges WHERE session_id = ?",
                        (uuid_b,),
                    ).fetchone()[0]
                    == 1
                )
            finally:
                conn.close()
        finally:
            store.close()

    def test_idle_traffic_flag_and_annotations_roundtrip(self, tmp_path: Path) -> None:
        mgr_skip = WatchManager(output_dir=tmp_path / "skip", capture_idle=False)
        mgr_skip.initialize()
        try:
            assert (
                mgr_skip.record_request(
                    {"type": "request", "id": "idle-1", "url": "https://x.test"}
                )
                is None
            )
            assert mgr_skip.store.get_stats()["exchanges_total"] == 0
        finally:
            mgr_skip.shutdown()

        mgr_keep = WatchManager(output_dir=tmp_path / "keep", capture_idle=True)
        mgr_keep.initialize()
        try:
            res = mgr_keep.record_request(
                {"type": "request", "id": "idle-2", "url": "https://x.test", "method": "POST"}
            )
            assert res == ("idle-2", "000")
            mgr_keep.record_response(
                {"type": "response", "request_id": "idle-2", "status_code": 200, "latency_ms": 5.0},
                request_id="idle-2",
                session_id=None,
            )
            assert mgr_keep.store.get_stats()["exchanges_total"] == 1

            sess = mgr_keep.start_recording()
            mgr_keep.record_request({"type": "request", "id": "rec-1", "url": "https://x.test"})
            mgr_keep.stop_recording()
            mgr_keep.process_session(sess)

            assert mgr_keep.store.save_annotations(
                sess.session_id, "my session note", {"001": "first call"}
            )
            loaded = mgr_keep.store.get_annotations(sess.session_id)
            assert loaded == {"session_note": "my session note", "requests": {"001": "first call"}}
        finally:
            mgr_keep.shutdown()


class TestRawChunksAndLegacyImportExport:
    """Raw SSE chunks opt-in flag and legacy JSON import/export roundtrip."""

    def test_raw_chunks_opt_in_via_watch_addon(self, tmp_path: Path) -> None:
        sse = (
            b"event: message_start\n"
            b'data: {"type":"message_start","message":{"id":"m1",'
            b'"model":"claude-sonnet-4-5","role":"assistant","usage":{"input_tokens":5}}}\n\n'
            b"event: content_block_start\n"
            b'data: {"type":"content_block_start","index":0,'
            b'"content_block":{"type":"text","text":""}}\n\n'
            b"event: content_block_delta\n"
            b'data: {"type":"content_block_delta","index":0,'
            b'"delta":{"type":"text_delta","text":"hi"}}\n\n'
        )
        config = LLIConfig()

        # Default: save_raw_chunks=False -> 0 raw_chunks rows, zero JSONL files
        mgr_off = WatchManager(output_dir=tmp_path / "off", save_raw_chunks=False)
        mgr_off.initialize()
        try:
            sess = mgr_off.start_recording()
            addon = WatchAddon(config, mgr_off, URLFilter(config.filter))
            flow = _make_sse_flow(
                "https://api.anthropic.com/v1/messages",
                {"model": "claude-sonnet-4-5", "messages": []},
                sse,
            )
            addon.request(flow)
            addon.response(flow)
            mgr_off.stop_recording()
            mgr_off.process_session(sess)

            assert mgr_off.store.get_stats()["raw_chunks_total"] == 0
            assert list((tmp_path / "off").glob("*.jsonl")) == []
            exchanges = mgr_off.store.get_session_exchanges(sess.session_id)
            assert len(exchanges) == 1
            assert exchanges[0]["chunk_count"] == 3
            payload = mgr_off.store.get_exchange_payload(sess.session_id, "001")
            assert payload is not None and payload[2] is not None
            assert payload[2]["body"]["content"][0]["text"] == "hi"
        finally:
            mgr_off.shutdown()

        # Opt-in: save_raw_chunks=True -> raw_chunks stored
        mgr_on = WatchManager(output_dir=tmp_path / "on", save_raw_chunks=True)
        mgr_on.initialize()
        try:
            sess = mgr_on.start_recording()
            addon = WatchAddon(config, mgr_on, URLFilter(config.filter))
            flow = _make_sse_flow(
                "https://api.anthropic.com/v1/messages",
                {"model": "claude-sonnet-4-5", "messages": []},
                sse,
            )
            addon.request(flow)
            addon.response(flow)
            mgr_on.stop_recording()
            mgr_on.process_session(sess)

            assert mgr_on.store.get_stats()["raw_chunks_total"] == 3
        finally:
            mgr_on.shutdown()

    def test_import_and_export_roundtrip(self, tmp_path: Path) -> None:
        legacy_root = tmp_path / "legacy"
        sdir = legacy_root / "session_20260101_120000_claude-code_deadbeef"
        sdir.mkdir(parents=True)
        (sdir / "session_meta.json").write_text(
            json.dumps(
                {
                    "session_id": sdir.name,
                    "canonical_key": "claude-code:ext-123",
                    "external_session_id": "ext-123",
                    "agent": "claude-code",
                    "rule": "claude-code",
                    "match_source": "header:X-Claude-Code-Session-Id",
                    "capture_mode": "auto",
                    "status": "closed",
                    "started_at": "2026-01-01T12:00:00Z",
                    "ended_at": "2026-01-01T12:00:05Z",
                }
            ),
            encoding="utf-8",
        )
        (sdir / "annotations.json").write_text(
            json.dumps({"session_note": "imported note", "requests": {"001": "first"}}),
            encoding="utf-8",
        )
        (sdir / "001_request_2026-01-01_12-00-00.json").write_text(
            json.dumps(
                {
                    "type": "request",
                    "id": "imp-req-1",
                    "timestamp": "2026-01-01T12:00:00Z",
                    "method": "POST",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-sonnet-4-5", "messages": []},
                }
            ),
            encoding="utf-8",
        )
        (sdir / "001_response_2026-01-01_12-00-02.json").write_text(
            json.dumps(
                {
                    "type": "response",
                    "request_id": "imp-req-1",
                    "timestamp": "2026-01-01T12:00:02Z",
                    "status_code": 200,
                    "latency_ms": 200.0,
                    "body": {
                        "content": [{"type": "text", "text": "hello"}],
                        "usage": {"input_tokens": 5, "output_tokens": 3},
                    },
                }
            ),
            encoding="utf-8",
        )

        # Also a legacy split_output run session
        run_dir = legacy_root / "custom-run-folder"
        (run_dir / "split_output").mkdir(parents=True)
        (run_dir / "run_meta.json").write_text(
            json.dumps(
                {
                    "lli_version": "2.10.0",
                    "command": ["claude", "-p", "hi"],
                    "label": "bench",
                    "started_at": "2026-01-02T10:00:00",
                    "ended_at": "2026-01-02T10:00:03",
                    "duration_seconds": 3.0,
                    "exit_code": 0,
                    "interrupted": False,
                    "proxy_port": 12345,
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "split_output" / "001_request_2026-01-02_10-00-00.json").write_text(
            json.dumps(
                {
                    "type": "request",
                    "id": "imp-req-2",
                    "timestamp": "2026-01-02T10:00:00Z",
                    "method": "POST",
                    "url": "https://api.openai.com/v1/chat/completions",
                    "body": {"model": "gpt-4o", "messages": []},
                }
            ),
            encoding="utf-8",
        )

        store = TraceStore(tmp_path / "lli.db")
        try:
            res1 = store.import_legacy_path(legacy_root)
            assert res1["sessions_imported"] == 2
            assert res1["exchanges_imported"] == 2
            assert res1["errors"] == 0

            # Second run skips existing idempotently
            res2 = store.import_legacy_path(legacy_root, overwrite=False)
            assert res2["sessions_skipped"] == 2
            assert res2["sessions_imported"] == 0

            # Overwrite re-imports cleanly
            res3 = store.import_legacy_path(legacy_root, overwrite=True)
            assert res3["sessions_imported"] == 2

            # Export back out and re-import into a fresh DB
            export_dir = tmp_path / "exported" / sdir.name
            exp_stats = store.export_session_to_dir(sdir.name, export_dir)
            assert exp_stats["request_files"] == 1
            assert exp_stats["response_files"] == 1
            assert (export_dir / "session_meta.json").is_file()
            assert (export_dir / "annotations.json").is_file()

            exp_run_dir = tmp_path / "exported" / "custom-run-folder"
            store.export_session_to_dir("custom-run-folder", exp_run_dir)
            assert (exp_run_dir / "run_meta.json").is_file()

            store2 = TraceStore(tmp_path / "roundtrip.db")
            try:
                rt = store2.import_legacy_path(tmp_path / "exported")
                assert rt["sessions_imported"] == 2
                s_rt = store2.get_session(sdir.name)
                assert s_rt is not None
                assert s_rt["external_session_id"] == "ext-123"
                assert s_rt["total_tokens"] == 8
                assert store2.get_annotations(sdir.name) == {
                    "session_note": "imported note",
                    "requests": {"001": "first"},
                }
            finally:
                store2.close()
        finally:
            store.close()


class TestSQLiteConcurrency:
    """Multi-thread and multi-process WAL safety."""

    def test_multithread_writers_and_reader(self, tmp_path: Path) -> None:
        db_path = tmp_path / "lli.db"
        store = TraceStore(db_path)
        errors: list[Exception] = []

        def _worker(idx: int) -> None:
            try:
                sid = f"thread-sess-{idx}"
                for n in range(10):
                    rid = f"req-{idx}-{n}"
                    store.record_request(
                        {
                            "type": "request",
                            "id": rid,
                            "timestamp": "2026-12-08T12:00:00Z",
                            "method": "POST",
                            "url": "https://api.anthropic.com/v1/messages",
                            "body": {"model": "claude-sonnet-4-5", "messages": []},
                        },
                        session_id=sid,
                    )
                    store.record_response(
                        {
                            "type": "response",
                            "request_id": rid,
                            "status_code": 200,
                            "latency_ms": 5.0,
                            "body": {},
                        },
                        request_id=rid,
                        session_id=sid,
                    )
            except Exception as exc:
                errors.append(exc)

        try:
            threads = [threading.Thread(target=_worker, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

            assert errors == []
            sessions = store.list_sessions()
            assert len(sessions) == 4
            assert all(s["request_count"] == 10 for s in sessions)
        finally:
            store.close()

    def test_multiprocess_concurrent_writers(self, tmp_path: Path) -> None:
        db_path = tmp_path / "shared.db"
        script = (
            "import sys; from lli.db import TraceStore; "
            "store = TraceStore(sys.argv[1]); "
            "sid = f'proc-{sys.argv[2]}'; "
            "[store.record_request({'type': 'request', 'id': f'{sid}-{i}', "
            "'timestamp': '2026-12-08T12:00:00Z', 'url': 'https://api.openai.com/v1/responses', "
            "'body': {'model': 'gpt-5-mini', 'input': 'hi'}}, session_id=sid) for i in range(5)]; "
            "store.close()"
        )
        procs = [
            subprocess.Popen([sys.executable, "-c", script, str(db_path), str(i)]) for i in range(4)
        ]
        for proc in procs:
            assert proc.wait(timeout=15) == 0

        store = TraceStore(db_path)
        try:
            sessions = store.list_sessions()
            assert len(sessions) == 4
            assert all(s["request_count"] == 5 for s in sessions)
        finally:
            store.close()


class TestSQLiteCLICommands:
    """CLI smoke tests for import, export, stats, and lli_report.py SQLite support."""

    def test_cli_import_stats_export_and_report_script(self, tmp_path: Path) -> None:
        from click.testing import CliRunner

        from lli.cli import main

        legacy_dir = tmp_path / "legacy_traces"
        sdir = legacy_dir / "session_20260801_100000_000001"
        sdir.mkdir(parents=True)
        (sdir / "session_meta.json").write_text(
            json.dumps(
                {
                    "session_id": sdir.name,
                    "started_at": "2026-08-01T10:00:00Z",
                    "ended_at": "2026-08-01T10:00:03Z",
                }
            ),
            encoding="utf-8",
        )
        (sdir / "001_request_2026-08-01_10-00-00.json").write_text(
            json.dumps(
                {
                    "type": "request",
                    "id": "cli-req-1",
                    "timestamp": "2026-08-01T10:00:00Z",
                    "method": "POST",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-sonnet-4-5", "messages": []},
                }
            ),
            encoding="utf-8",
        )
        (sdir / "001_response_2026-08-01_10-00-02.json").write_text(
            json.dumps(
                {
                    "type": "response",
                    "request_id": "cli-req-1",
                    "timestamp": "2026-08-01T10:00:02Z",
                    "status_code": 200,
                    "latency_ms": 120.0,
                    "body": {
                        "content": [{"type": "text", "text": "ok"}],
                        "usage": {"input_tokens": 11, "output_tokens": 7},
                    },
                }
            ),
            encoding="utf-8",
        )

        db_path = tmp_path / "lli.db"
        runner = CliRunner()

        res_imp = runner.invoke(main, ["import", str(legacy_dir), "--db", str(db_path)])
        assert res_imp.exit_code == 0, res_imp.output
        assert db_path.is_file()

        res_stats = runner.invoke(main, ["stats", str(db_path)])
        assert res_stats.exit_code == 0, res_stats.output
        assert "claude-sonnet-4-5" in res_stats.output

        exported_dir = tmp_path / "exported"
        res_exp = runner.invoke(
            main,
            ["export", sdir.name, "-o", str(exported_dir), "--db", str(db_path)],
        )
        assert res_exp.exit_code == 0, res_exp.output
        assert (exported_dir / "session_meta.json").is_file()
        assert len(list(exported_dir.glob("001_request_*.json"))) == 1
        assert len(list(exported_dir.glob("001_response_*.json"))) == 1

        report_script = (
            Path(__file__).resolve().parents[1]
            / ".agents"
            / "skills"
            / "lli-trace-analysis"
            / "scripts"
            / "lli_report.py"
        )
        proc = subprocess.run(
            [sys.executable, str(report_script), str(db_path), "--format", "json", "--exchanges"],
            capture_output=True,
            text=True,
            check=True,
        )
        report = json.loads(proc.stdout)
        assert len(report) == 1
        assert report[0]["session"] == sdir.name
        assert report[0]["totals"]["total"] == 18


class TestGreptileReviewRegressions:
    """Regression tests covering PR #117 Greptile review findings."""

    def test_record_response_does_not_pair_by_sequence_on_mismatched_request_id(
        self, tmp_path: Path
    ) -> None:
        store = TraceStore(tmp_path / "lli.db")
        try:
            store.create_session("s1", started_at="2026-12-08T12:00:00Z")
            store.record_request(
                {
                    "type": "request",
                    "id": "req-1",
                    "timestamp": "2026-12-08T12:00:00Z",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-sonnet-4-5", "messages": []},
                },
                session_id="s1",
                sequence_num=1,
            )
            store.record_response(
                {
                    "type": "response",
                    "request_id": "req-missing",
                    "timestamp": "2026-12-08T12:00:01Z",
                    "status_code": 500,
                    "latency_ms": 25.0,
                    "body": {"error": "mismatched"},
                },
                request_id="req-missing",
                session_id="s1",
                sequence_num=1,
            )

            p1 = store.get_exchange_payload("s1", "001")
            assert p1 is not None
            assert p1[0] == "req-1"
            assert p1[1] is not None and p1[1]["id"] == "req-1"
            assert p1[2] is None

            p2 = store.get_exchange_payload("s1", "002")
            assert p2 is not None
            assert p2[0] == "req-missing"
            assert p2[1] is None
            assert p2[2] is not None and p2[2]["request_id"] == "req-missing"
        finally:
            store.close()

    def test_update_run_metadata_and_import_preserve_full_run_duration(
        self, tmp_path: Path
    ) -> None:
        db_path = tmp_path / "lli.db"
        store = TraceStore(db_path)
        try:
            store.create_session("run-s1", source="run", started_at="2026-12-08T12:00:00Z")
            store.record_request(
                {
                    "type": "request",
                    "id": "r1",
                    "timestamp": "2026-12-08T12:00:00Z",
                    "url": "https://api.openai.com/v1/chat/completions",
                    "body": {"model": "gpt-4o", "messages": []},
                },
                session_id="run-s1",
            )
            store.record_response(
                {
                    "type": "response",
                    "request_id": "r1",
                    "timestamp": "2026-12-08T12:00:00.500000+00:00",
                    "status_code": 200,
                    "latency_ms": 500.0,
                    "body": {"usage": {"prompt_tokens": 10, "completion_tokens": 5}},
                },
                request_id="r1",
                session_id="run-s1",
            )
            store.finish_session("run-s1", ended_at="2026-12-08T12:00:12.345000+00:00")
            store.update_run_metadata(
                "run-s1",
                command=["claude", "-p", "hi"],
                label="full-dur",
                started_at="2026-12-08T12:00:00Z",
                ended_at="2026-12-08T12:00:12.345000+00:00",
                duration_seconds=12.345,
                exit_code=0,
                interrupted=False,
                proxy_port=9090,
                lli_version="0.1.0",
            )
            sess = store.get_session("run-s1")
            assert sess is not None
            assert sess["duration_ms"] == 12345

            export_dir = tmp_path / "exported" / "run-s1"
            store.export_session_to_dir("run-s1", export_dir)
        finally:
            store.close()

        fresh = TraceStore(tmp_path / "fresh.db")
        try:
            fresh.import_legacy_path(export_dir)
            imported = fresh.get_session("run-s1")
            assert imported is not None
            assert imported["duration_ms"] == 12345
        finally:
            fresh.close()

    def test_incremental_stats_match_full_recompute(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "lli.db")
        try:
            store.create_session("inc-s1", started_at="2026-12-08T12:00:00Z")
            store.record_request(
                {
                    "type": "request",
                    "id": "e1",
                    "timestamp": "2026-12-08T12:00:01Z",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-sonnet-4-5", "messages": []},
                },
                session_id="inc-s1",
            )
            store.record_response(
                {
                    "type": "response",
                    "request_id": "e1",
                    "timestamp": "2026-12-08T12:00:02.500000+00:00",
                    "status_code": 200,
                    "latency_ms": 150.0,
                    "body": {"usage": {"input_tokens": 100, "output_tokens": 25}},
                },
                request_id="e1",
                session_id="inc-s1",
            )
            store.record_request(
                {
                    "type": "request",
                    "id": "e2",
                    "timestamp": "2026-12-08T12:00:03Z",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-sonnet-4-5", "messages": []},
                },
                session_id="inc-s1",
            )
            store.record_response(
                {
                    "type": "response",
                    "request_id": "e2",
                    "timestamp": "2026-12-08T12:00:04Z",
                    "status_code": 502,
                    "latency_ms": 50.0,
                    "body": {"error": "bad gateway"},
                },
                request_id="e2",
                session_id="inc-s1",
            )
            # Update e2 from 502 -> 200 to verify delta adjustment in incremental stats.
            store.record_response(
                {
                    "type": "response",
                    "request_id": "e2",
                    "timestamp": "2026-12-08T12:00:05Z",
                    "status_code": 200,
                    "latency_ms": 80.0,
                    "body": {"usage": {"input_tokens": 40, "output_tokens": 10}},
                },
                request_id="e2",
                session_id="inc-s1",
            )

            before_recompute = store.get_session("inc-s1")
            assert before_recompute is not None
            store.finish_session("inc-s1", ended_at="2026-12-08T12:00:05Z")
            after_recompute = store.get_session("inc-s1")
            assert after_recompute is not None

            for field in (
                "request_count",
                "failed_count",
                "total_latency_ms",
                "total_input_tokens",
                "total_output_tokens",
                "total_tokens",
                "duration_ms",
            ):
                assert before_recompute[field] == after_recompute[field]
        finally:
            store.close()

    def test_export_and_import_preserve_cancelled_status(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "src.db")
        try:
            store.create_session("cancel-s1", started_at="2026-12-08T12:00:00Z")
            store.record_request(
                {
                    "type": "request",
                    "id": "c1",
                    "timestamp": "2026-12-08T12:00:00Z",
                    "url": "https://api.openai.com/v1/chat/completions",
                    "body": {"model": "gpt-4o", "messages": []},
                },
                session_id="cancel-s1",
            )
            store.cancel_session("cancel-s1", ended_at="2026-12-08T12:00:05Z")

            export_dir = tmp_path / "exported" / "cancel-s1"
            store.export_session_to_dir("cancel-s1", export_dir)
        finally:
            store.close()

        fresh_db = tmp_path / "fresh.db"
        fresh = TraceStore(fresh_db)
        try:
            fresh.import_legacy_path(export_dir)
            assert fresh.list_sessions() == []
            cancelled = fresh.get_session("cancel-s1", include_cancelled=True)
            assert cancelled is not None
            assert cancelled["status"] == "cancelled"
        finally:
            fresh.close()

    def test_cli_stats_and_serve_respect_configured_db_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from click.testing import CliRunner

        from lli.cli import main

        custom_db = tmp_path / "custom" / "configured.db"
        store = TraceStore(custom_db)
        try:
            store.create_session("cfg-s1", started_at="2026-12-08T12:00:00Z")
            store.record_request(
                {
                    "type": "request",
                    "id": "cfg-r1",
                    "timestamp": "2026-12-08T12:00:00Z",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-opus-configured", "messages": []},
                },
                session_id="cfg-s1",
            )
            store.finish_session("cfg-s1")
        finally:
            store.close()

        monkeypatch.setenv("LLI_DB_PATH", str(custom_db))
        runner = CliRunner()

        res_stats = runner.invoke(main, ["stats"])
        assert res_stats.exit_code == 0, res_stats.output
        assert "claude-opus-configured" in res_stats.output

        captured_providers: list[object] = []

        def _fake_run_server(provider: object, host: str = "127.0.0.1", port: int = 48080) -> None:
            captured_providers.append(provider)

        with (
            patch("lli.cli._is_port_in_use", return_value=False),
            patch("lli.server.run_server", side_effect=_fake_run_server),
        ):
            res_serve = runner.invoke(main, ["serve", "--output-dir", str(tmp_path / "ignored")])

        assert res_serve.exit_code == 0, res_serve.output
        assert len(captured_providers) == 1
        assert getattr(captured_providers[0], "db_path", None) == custom_db

    def test_export_rejects_nonempty_dir_and_overwrite_cleans_stale_files(
        self, tmp_path: Path
    ) -> None:
        from click.testing import CliRunner

        from lli.cli import main

        db_path = tmp_path / "lli.db"
        store = TraceStore(db_path)
        try:
            # Session A: run session with annotations and 2 exchanges.
            store.create_session("sess-a", source="run", started_at="2026-12-08T12:00:00Z")
            for seq, rid in enumerate(("a1", "a2"), start=1):
                store.record_request(
                    {
                        "type": "request",
                        "id": rid,
                        "timestamp": f"2026-12-08T12:00:0{seq}Z",
                        "url": "https://api.anthropic.com/v1/messages",
                        "body": {"model": "claude-sonnet-4-5", "messages": []},
                    },
                    session_id="sess-a",
                    sequence_num=seq,
                )
                store.record_response(
                    {
                        "type": "response",
                        "request_id": rid,
                        "timestamp": f"2026-12-08T12:00:0{seq}Z",
                        "status_code": 200,
                        "latency_ms": 10.0,
                        "body": {"content": [{"type": "text", "text": f"resp-{seq}"}]},
                    },
                    request_id=rid,
                    session_id="sess-a",
                )
            store.finish_session("sess-a")
            store.update_run_metadata(
                "sess-a",
                command=["claude", "-p", "a"],
                label="run-a",
                started_at="2026-12-08T12:00:00Z",
                ended_at="2026-12-08T12:00:05Z",
                duration_seconds=5.0,
                exit_code=0,
                interrupted=False,
                proxy_port=9090,
                lli_version="0.1.0",
            )
            store.save_annotations("sess-a", "note A", {"001": "a-note"})

            # Session B: plain manual session with 1 exchange, no run_meta, no annotations.
            store.create_session("sess-b", source="watch", started_at="2026-12-08T12:10:00Z")
            store.record_request(
                {
                    "type": "request",
                    "id": "b1",
                    "timestamp": "2026-12-08T12:10:00Z",
                    "url": "https://api.openai.com/v1/chat/completions",
                    "body": {"model": "gpt-4o", "messages": []},
                },
                session_id="sess-b",
                sequence_num=1,
            )
            store.record_response(
                {
                    "type": "response",
                    "request_id": "b1",
                    "timestamp": "2026-12-08T12:10:01Z",
                    "status_code": 200,
                    "latency_ms": 12.0,
                    "body": {"choices": [{"message": {"content": "resp-b"}}]},
                },
                request_id="b1",
                session_id="sess-b",
            )
            store.finish_session("sess-b")

            export_dir = tmp_path / "exported_shared"
            store.export_session_to_dir("sess-a", export_dir)
            assert (export_dir / "run_meta.json").is_file()
            assert (export_dir / "annotations.json").is_file()

            with pytest.raises(FileExistsError):
                store.export_session_to_dir("sess-b", export_dir)

            # Overwriting with session B must purge A's stale files.
            store.export_session_to_dir("sess-b", export_dir, overwrite=True)
            assert not (export_dir / "run_meta.json").exists()
            assert not (export_dir / "annotations.json").exists()
            assert len(list(export_dir.glob("001_request_*.json"))) == 1
            assert len(list(export_dir.glob("002_*"))) == 0
        finally:
            store.close()

        # Re-importing the overwritten directory must yield only session B.
        reimported_db = tmp_path / "reimported.db"
        reimp = TraceStore(reimported_db)
        try:
            imp_dir = tmp_path / "import_root"
            imp_dir.mkdir()
            target_b = imp_dir / "sess-b"
            export_dir.rename(target_b)
            res = reimp.import_legacy_path(target_b)
            assert res["exchanges_imported"] == 1
            sess = reimp.get_session("sess-b")
            assert sess is not None
            assert sess["note"] == ""
            assert sess["command_json"] is None
        finally:
            reimp.close()

        # Verify CLI `lli export` refuses non-empty target unless `--overwrite` is passed.
        cli_out = tmp_path / "cli_export"
        runner = CliRunner()
        r1 = runner.invoke(main, ["export", "sess-a", "-o", str(cli_out), "--db", str(db_path)])
        assert r1.exit_code == 0, r1.output

        r2 = runner.invoke(main, ["export", "sess-b", "-o", str(cli_out), "--db", str(db_path)])
        assert r2.exit_code != 0
        assert "not empty" in r2.output.lower()

        r3 = runner.invoke(
            main,
            ["export", "sess-b", "-o", str(cli_out), "--db", str(db_path), "--overwrite"],
        )
        assert r3.exit_code == 0, r3.output
        assert not (cli_out / "run_meta.json").exists()

    @pytest.mark.parametrize(
        "name",
        [
            "http_request.py",
            "sample_response.txt",
            "001_request_notes.txt",
            "abc_request_2026.json",
            "001_request.json",
            "001_request_.json",
            "001_other_2026.json",
        ],
    )
    def test_parse_split_file_rejects_non_export_names(self, name: str) -> None:
        from lli.export import parse_split_file

        assert parse_split_file(Path(name)) is None

    def test_parse_split_file_accepts_export_name(self) -> None:
        from lli.export import parse_split_file

        assert parse_split_file(Path("001_request_2026-12-25_08-00-00.json")) == (
            "001",
            "request",
        )
        assert parse_split_file(Path("002_response_2026-12-25_08-00-01.json")) == (
            "002",
            "response",
        )

    def test_export_overwrite_preserves_unrelated_files(self, tmp_path: Path) -> None:
        db_path = tmp_path / "lli.db"
        store = TraceStore(db_path)
        try:
            store.create_session("sess-a", source="watch", started_at="2026-12-08T12:00:00Z")
            store.record_request(
                {
                    "type": "request",
                    "id": "a1",
                    "timestamp": "2026-12-08T12:00:00Z",
                    "url": "https://api.openai.com/v1/chat/completions",
                    "body": {"model": "gpt-4o", "messages": []},
                },
                session_id="sess-a",
                sequence_num=1,
            )
            store.finish_session("sess-a")

            export_dir = tmp_path / "out"
            export_dir.mkdir()
            old_export = export_dir / "999_request_2026-01-01_00-00-00.json"
            old_export.write_text("{}", encoding="utf-8")
            unrelated_files = {
                export_dir / "http_request.py": "# keep me\n",
                export_dir / "sample_response.txt": "keep me\n",
                export_dir / "001_request_notes.txt": "keep me\n",
                export_dir / "abc_request_2026.json": "{}",
                export_dir / "001_request.json": "{}",
            }
            for path, content in unrelated_files.items():
                path.write_text(content, encoding="utf-8")

            store.export_session_to_dir("sess-a", export_dir, overwrite=True)

            assert not old_export.exists()
            assert len(list(export_dir.glob("001_request_*.json"))) == 1
            for path, content in unrelated_files.items():
                assert path.is_file()
                assert path.read_text(encoding="utf-8") == content
        finally:
            store.close()


def test_normalize_usage_metrics_includes_anthropic_cache_tokens() -> None:
    from lli.metadata import normalize_usage_metrics

    # Anthropic omits total_tokens and excludes cache tokens from input_tokens
    ant = normalize_usage_metrics(
        {
            "input_tokens": 100,
            "output_tokens": 40,
            "cache_read_input_tokens": 64,
            "cache_creation_input_tokens": 16,
        }
    )
    assert ant is not None
    assert ant.input_tokens == 100
    assert ant.output_tokens == 40
    assert ant.total_tokens == 220

    # OpenAI / Gemini already include cached tokens in total_tokens / totalTokenCount
    oai = normalize_usage_metrics(
        {
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "total_tokens": 140,
            "prompt_tokens_details": {"cached_tokens": 64},
        }
    )
    assert oai is not None
    assert oai.total_tokens == 140


def test_watch_manager_neutral_trace_store_logs(tmp_path: Path, capsys) -> None:
    from lli.watch import WatchManager

    mgr = WatchManager(db_path=tmp_path / "lli.db")
    mgr.initialize()
    mgr.shutdown()

    err = capsys.readouterr().err
    assert "Initialized trace store at" in err
    assert "Trace store shutdown complete" in err
    assert "watch mode" not in err.lower()


def test_v2_migration_backfills_anthropic_cache_tokens(tmp_path: Path) -> None:
    import sqlite3

    db_path = tmp_path / "legacy_v1.db"
    store = TraceStore(db_path)
    store.close()

    # Simulate a v1 database with an Anthropic exchange whose total_tokens omitted cache tokens
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO sessions (
                id, started_at, status, request_count, total_tokens, created_at, updated_at
            )
            VALUES ('sess-v1', '2026-12-08T12:00:00Z', 'completed', 1, 140, 1.0, 1.0)
            """
        )
        conn.execute(
            """
            INSERT INTO exchanges (
                id, session_id, sequence_num, sequence_id, timestamp, provider,
                input_tokens, output_tokens, total_tokens,
                cache_read_tokens, cache_write_tokens, created_at
            )
            VALUES ('ex-1', 'sess-v1', 1, '001', '2026-12-08T12:00:00Z', 'anthropic',
                    100, 40, 140, 64, 16, 1.0)
            """
        )
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    finally:
        conn.close()

    migrated = TraceStore(db_path)
    try:
        sess = migrated.get_session("sess-v1")
        assert sess is not None
        assert sess["total_tokens"] == 220

        exchanges = migrated.get_session_exchanges("sess-v1")
        assert len(exchanges) == 1
        assert exchanges[0]["total_tokens"] == 220
    finally:
        migrated.close()


def test_v3_migration_backfills_response_tool_calls(tmp_path: Path) -> None:
    import sqlite3

    db_path = tmp_path / "legacy_v2.db"
    resp_record = {
        "type": "response",
        "request_id": "ex-v2",
        "status_code": 200,
        "body": {
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "read_file",
                    "input": {"path": "README.md"},
                }
            ]
        },
    }

    # Build a genuine v2 schema fixture WITHOUT response_tool_calls_json
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE sessions (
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
                note                TEXT NOT NULL DEFAULT '',
                meta_json           TEXT NOT NULL DEFAULT '{}',
                created_at          REAL NOT NULL,
                updated_at          REAL NOT NULL
            );
            CREATE TABLE exchanges (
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
            );
            CREATE TABLE exchange_payloads (
                exchange_id       TEXT PRIMARY KEY REFERENCES exchanges(id) ON DELETE CASCADE,
                request_json      TEXT,
                response_json     TEXT,
                payload_encoding  TEXT NOT NULL DEFAULT 'json'
            );
            """
        )
        conn.execute(
            """
            INSERT INTO sessions (
                id, started_at, status, request_count, total_tokens, created_at, updated_at
            )
            VALUES ('sess-v2', '2026-12-08T12:00:00Z', 'completed', 1, 0, 1.0, 1.0)
            """
        )
        conn.execute(
            """
            INSERT INTO exchanges (
                id, session_id, sequence_num, sequence_id, timestamp, provider,
                has_response, created_at
            )
            VALUES ('ex-v2', 'sess-v2', 1, '001', '2026-12-08T12:00:00Z', 'anthropic', 1, 1.0)
            """
        )
        conn.execute(
            """
            INSERT INTO exchange_payloads (exchange_id, response_json, payload_encoding)
            VALUES ('ex-v2', ?, 'json')
            """,
            (json.dumps(resp_record),),
        )
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
    finally:
        conn.close()

    migrated = TraceStore(db_path)
    try:
        # Verify column was added by ALTER TABLE
        check_conn = sqlite3.connect(db_path)
        try:
            cols = {row[1] for row in check_conn.execute("PRAGMA table_info(exchanges)").fetchall()}
            assert "response_tool_calls_json" in cols
        finally:
            check_conn.close()

        exchanges = migrated.get_session_exchanges("sess-v2")
        assert len(exchanges) == 1
        assert exchanges[0]["response_tool_calls"] == [
            {
                "name": "read_file",
                "id": "toolu_1",
                "args_preview": '{"path": "README.md"}',
            }
        ]
    finally:
        migrated.close()
