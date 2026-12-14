from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner
from mitmproxy import http

from lli.cli import _parse_session_header_option, main
from lli.config import FilterConfig, LLIConfig, MaskingConfig, SessionConfig
from lli.db import TraceStore
from lli.filters import URLFilter
from lli.proxy import WatchAddon
from lli.watch import _IN_PROCESS_SESSION_LOCKS, AutoSessionManager, _SessionOwnershipLock


class FakeClock:
    """Deterministic clock for testing idle timeouts and fallback rollover."""

    def __init__(self, initial: datetime | None = None) -> None:
        self.now = initial or datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


def _make_flow(
    url: str,
    headers: dict[str, str],
    body: dict[str, object],
    *,
    resp_headers: dict[str, str] | None = None,
    resp_content: bytes = (
        b'{"id":"msg_1","type":"message","content":[{"type":"text","text":"ok"}]}'
    ),
    status_code: int = 200,
) -> MagicMock:
    flow = MagicMock()
    flow.request.pretty_url = url
    flow.request.method = "POST"
    req_hdrs = http.Headers([(b"Content-Type", b"application/json")])
    for k, v in headers.items():
        req_hdrs[k] = v
    flow.request.headers = req_hdrs
    flow.request.content = json.dumps(body).encode("utf-8")
    flow.response.status_code = status_code
    r_hdrs = http.Headers()
    for k, v in (resp_headers or {"Content-Type": "application/json"}).items():
        r_hdrs[k] = v
    flow.response.headers = r_hdrs
    flow.response.content = resp_content
    return flow


class TestAutoSessionManager:
    """Test concurrent multi-session routing, ordering, streaming, resume, and reaping."""

    def test_interleaved_concurrent_claude_sessions(self, tmp_path: Path) -> None:
        mgr = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
        mgr.initialize()
        try:
            config = LLIConfig(
                filter=FilterConfig(include_patterns=[r".*api\.anthropic\.com.*"]),
            )
            addon = WatchAddon(config, mgr, URLFilter(config.filter))

            flow_a1 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "session-aaa-111"},
                {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "A1"}]},
            )
            flow_b1 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "session-bbb-222"},
                {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "B1"}]},
            )
            flow_a2 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "session-aaa-111"},
                {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "A2"}]},
            )

            addon.request(flow_a1)
            addon.request(flow_b1)
            addon.request(flow_a2)
            addon.response(flow_b1)
            addon.response(flow_a2)
            addon.response(flow_a1)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 2

            by_ext_id: dict[str, dict[str, object]] = {}
            for s in sessions:
                by_ext_id[str(s["external_session_id"])] = s
                assert s["agent"] == "claude-code"
                assert s["capture_mode"] == "auto"

            sess_a = by_ext_id["session-aaa-111"]
            sess_b = by_ext_id["session-bbb-222"]
            ex_a = mgr.store.get_session_exchanges(str(sess_a["id"]))
            ex_b = mgr.store.get_session_exchanges(str(sess_b["id"]))
            assert len(ex_a) == 2
            assert all(e["has_response"] for e in ex_a)
            assert len(ex_b) == 1
            assert all(e["has_response"] for e in ex_b)
        finally:
            mgr.shutdown()

    def test_out_of_order_responses_within_same_session_stay_paired(self, tmp_path: Path) -> None:
        mgr = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
        mgr.initialize()
        try:
            config = LLIConfig(
                filter=FilterConfig(include_patterns=[r".*api\.openai\.com.*"]),
            )
            addon = WatchAddon(config, mgr, URLFilter(config.filter))

            headers = {"X-Claude-Code-Session-Id": "same-sess-xyz"}
            flow1 = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                headers,
                {"model": "gpt-4o", "messages": [{"role": "user", "content": "first"}]},
                resp_content=b'{"choices":[{"message":{"role":"assistant","content":"resp-first"}}]}',
            )
            flow2 = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                headers,
                {"model": "gpt-4o", "messages": [{"role": "user", "content": "second"}]},
                resp_content=b'{"choices":[{"message":{"role":"assistant","content":"resp-second"}}]}',
            )

            addon.request(flow1)
            addon.request(flow2)
            # Second finishes before first!
            addon.response(flow2)
            addon.response(flow1)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 1
            sid = str(sessions[0]["id"])

            pair1 = mgr.store.get_exchange_payload(sid, "001")
            pair2 = mgr.store.get_exchange_payload(sid, "002")
            assert pair1 is not None and pair2 is not None
            _, req1, resp1 = pair1
            _, req2, resp2 = pair2
            assert req1 is not None and resp1 is not None
            assert req2 is not None and resp2 is not None

            assert req1["body"]["messages"][0]["content"] == "first"
            assert resp1["request_id"] == req1["id"]
            assert resp1["body"]["choices"][0]["message"]["content"] == "resp-first"

            assert req2["body"]["messages"][0]["content"] == "second"
            assert resp2["request_id"] == req2["id"]
            assert resp2["body"]["choices"][0]["message"]["content"] == "resp-second"
        finally:
            mgr.shutdown()

    def test_streaming_sse_materialized_immediately_and_raw_chunks_opt_in(
        self, tmp_path: Path
    ) -> None:
        anthropic_sse = (
            b"event: message_start\n"
            b'data: {"type":"message_start","message":{"id":"msg_1",'
            b'"model":"claude-sonnet-4-5","role":"assistant","usage":{"input_tokens":10}}}\n\n'
            b"event: content_block_start\n"
            b'data: {"type":"content_block_start","index":0,'
            b'"content_block":{"type":"text","text":""}}\n\n'
            b"event: content_block_delta\n"
            b'data: {"type":"content_block_delta","index":0,'
            b'"delta":{"type":"text_delta","text":"Hello "}}\n\n'
            b"event: content_block_delta\n"
            b'data: {"type":"content_block_delta","index":0,'
            b'"delta":{"type":"text_delta","text":"world"}}\n\n'
            b"event: message_delta\n"
            b'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
            b'"usage":{"output_tokens":5}}\n\n'
        )
        openai_sse = (
            b'data: {"id":"chatcmpl-1","model":"gpt-4o","choices":[{"index":0,'
            b'"delta":{"role":"assistant","content":"Hi "}}]}\n\n'
            b'data: {"id":"chatcmpl-1","model":"gpt-4o","choices":[{"index":0,'
            b'"delta":{"content":"there"},"finish_reason":"stop"}]}\n\n'
            b"data: [DONE]\n\n"
        )

        # Default: save_raw_chunks=False
        mgr = AutoSessionManager(output_dir=tmp_path / "default", reaper_interval=60.0)
        mgr.initialize()
        try:
            config = LLIConfig()
            addon = WatchAddon(config, mgr, URLFilter(config.filter))

            f_ant = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "stream-s1"},
                {"model": "claude-sonnet-4-5", "messages": []},
                resp_headers={"Content-Type": "text/event-stream"},
                resp_content=anthropic_sse,
            )
            f_oai = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                {"X-Claude-Code-Session-Id": "stream-s1"},
                {"model": "gpt-4o", "messages": []},
                resp_headers={"Content-Type": "text/event-stream"},
                resp_content=openai_sse,
            )

            addon.request(f_ant)
            addon.response(f_ant)
            addon.request(f_oai)
            addon.response(f_oai)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 1
            sid = str(sessions[0]["id"])
            p1 = mgr.store.get_exchange_payload(sid, "001")
            p2 = mgr.store.get_exchange_payload(sid, "002")
            assert p1 is not None and p1[2] is not None
            assert p2 is not None and p2[2] is not None
            assert p1[2]["body"]["content"][0]["text"] == "Hello world"
            assert p2[2]["body"]["choices"][0]["message"]["content"] == "Hi there"
            assert mgr.store.get_stats()["raw_chunks_total"] == 0
        finally:
            mgr.shutdown()

        # Opt-in: save_raw_chunks=True
        mgr_raw = AutoSessionManager(
            output_dir=tmp_path / "raw",
            save_raw_chunks=True,
            reaper_interval=60.0,
        )
        mgr_raw.initialize()
        try:
            config = LLIConfig()
            addon = WatchAddon(config, mgr_raw, URLFilter(config.filter))
            f_ant2 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "stream-s2"},
                {"model": "claude-sonnet-4-5", "messages": []},
                resp_headers={"Content-Type": "text/event-stream"},
                resp_content=anthropic_sse,
            )
            addon.request(f_ant2)
            addon.response(f_ant2)
            mgr_raw.flush()
            assert mgr_raw.store.get_stats()["raw_chunks_total"] == 5
        finally:
            mgr_raw.shutdown()

    def test_restart_resumes_explicit_session_from_sqlite(self, tmp_path: Path) -> None:
        clock = FakeClock()
        mgr1 = AutoSessionManager(output_dir=tmp_path, clock=clock, reaper_interval=60.0)
        mgr1.initialize()
        config = LLIConfig()
        addon1 = WatchAddon(config, mgr1, URLFilter(config.filter))
        f1 = _make_flow(
            "https://api.anthropic.com/v1/messages",
            {"X-Claude-Code-Session-Id": "resume-me-uuid"},
            {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "turn 1"}]},
        )
        addon1.request(f1)
        addon1.response(f1)
        mgr1.shutdown()

        # New watch process on the same SQLite DB
        clock.advance(600)
        mgr2 = AutoSessionManager(output_dir=tmp_path, clock=clock, reaper_interval=60.0)
        mgr2.initialize()
        try:
            addon2 = WatchAddon(config, mgr2, URLFilter(config.filter))
            f2 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "resume-me-uuid"},
                {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "turn 2"}]},
            )
            addon2.request(f2)
            addon2.response(f2)
            mgr2.flush()

            sessions = mgr2.store.list_sessions()
            assert len(sessions) == 1
            session = sessions[0]
            assert session["status"] == "active"
            assert session["ended_at"] is None
            exchanges = mgr2.store.get_session_exchanges(str(session["id"]))
            assert [e["sequence_id"] for e in exchanges] == ["001", "002"]
            assert all(e["has_response"] for e in exchanges)
        finally:
            mgr2.shutdown()

    def test_restart_resumes_legacy_wildcard_hermes_session(self, tmp_path: Path) -> None:
        clock = FakeClock()
        mgr1 = AutoSessionManager(output_dir=tmp_path, clock=clock, reaper_interval=60.0)
        mgr1.initialize()
        # Simulate a session recorded before X-Hermes-Session-Id became a built-in rule.
        legacy_id = "session_20261214_025730_hermes_7f53e46c"
        mgr1.store.upsert_auto_session(
            session_id=legacy_id,
            canonical_key="wildcard:x-hermes-session-id:gwk_upgrade_123",
            external_session_id="gwk_upgrade_123",
            agent="hermes",
            rule="wildcard-header",
            match_source="header:x-hermes-session-id",
            started_at=clock().isoformat(),
            last_activity_at=clock().isoformat(),
            status="closed",
            ended_at=clock().isoformat(),
        )
        mgr1.store.record_request(
            {
                "id": "legacy-ex-1",
                "timestamp": clock().isoformat(),
                "method": "POST",
                "url": "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions",
                "provider": "openai_chat",
                "model": "glm-5.4",
                "request": {"headers": {"x-hermes-session-id": "gwk_upgrade_123"}, "body": {}},
                "response": {"status_code": 200, "headers": {}, "body": {}},
            },
            session_id=legacy_id,
            sequence_num=1,
        )
        mgr1.shutdown()

        clock.advance(600)
        config = LLIConfig()
        config.filter.include_globs.append("*open.bigmodel.cn*")
        mgr2 = AutoSessionManager(output_dir=tmp_path, clock=clock, reaper_interval=60.0)
        mgr2.initialize()
        try:
            addon2 = WatchAddon(config, mgr2, URLFilter(config.filter))
            f2 = _make_flow(
                "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions",
                {"X-Hermes-Session-Id": "gwk_upgrade_123"},
                {"model": "glm-5.4", "messages": [{"role": "user", "content": "turn 2"}]},
            )
            addon2.request(f2)
            addon2.response(f2)
            mgr2.flush()

            sessions = mgr2.store.list_sessions()
            assert len(sessions) == 1
            assert sessions[0]["id"] == legacy_id
            exchanges = mgr2.store.get_session_exchanges(legacy_id)
            assert [e["sequence_id"] for e in exchanges] == ["001", "002"]
        finally:
            mgr2.shutdown()

    def test_idle_reaper_soft_closes_explicit_and_rolls_over_fallback(self, tmp_path: Path) -> None:
        clock = FakeClock()
        cfg = SessionConfig(idle_timeout_seconds=100, fallback_idle_seconds=50)
        mgr = AutoSessionManager(
            output_dir=tmp_path,
            session_config=cfg,
            clock=clock,
            reaper_interval=60.0,
        )
        mgr.initialize()
        try:
            config = LLIConfig(session=cfg)
            addon = WatchAddon(config, mgr, URLFilter(config.filter))

            f_exp = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "exp-1"},
                {"messages": [{"role": "user", "content": "hi"}]},
            )
            f_fb1 = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                {"X-snap-traceid": "trace-1", "User-Agent": "gw/JS 6.34.0"},
                {"messages": [{"role": "user", "content": "fb1"}]},
            )

            addon.request(f_exp)
            addon.response(f_exp)
            addon.request(f_fb1)
            addon.response(f_fb1)
            mgr.flush()

            assert len(mgr.active_session_ids) == 2

            # Advance past fallback_idle_seconds (50s) but below idle_timeout_seconds (100s)
            clock.advance(60)
            closed_1 = mgr.reap_idle_sessions()
            mgr.flush()
            assert len(closed_1) == 1
            assert len(mgr.active_session_ids) == 1

            # New fallback request must open a brand new session row
            f_fb2 = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                {"X-snap-traceid": "trace-2", "User-Agent": "gw/JS 6.34.0"},
                {"messages": [{"role": "user", "content": "fb2"}]},
            )
            addon.request(f_fb2)
            addon.response(f_fb2)
            mgr.flush()
            assert len(mgr.store.list_sessions()) == 3

            # Advance past idle_timeout_seconds (100s) to close explicit session
            clock.advance(120)
            closed_2 = mgr.reap_idle_sessions()
            mgr.flush()
            assert len(closed_2) == 2
            assert mgr.active_session_ids == []

            # Explicit session reactivates in the same SQLite session when resumed later
            f_exp2 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "exp-1"},
                {"messages": [{"role": "user", "content": "back"}]},
            )
            addon.request(f_exp2)
            addon.response(f_exp2)
            mgr.flush()
            assert len(mgr.store.list_sessions()) == 3
            assert len(mgr.active_session_ids) == 1
        finally:
            mgr.shutdown()

    def test_flow_error_decrements_inflight_so_reaper_can_close(self, tmp_path: Path) -> None:
        clock = FakeClock()
        cfg = SessionConfig(idle_timeout_seconds=10)
        mgr = AutoSessionManager(
            output_dir=tmp_path,
            session_config=cfg,
            clock=clock,
            reaper_interval=60.0,
        )
        mgr.initialize()
        try:
            config = LLIConfig(session=cfg)
            addon = WatchAddon(config, mgr, URLFilter(config.filter))

            f_err = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "err-sess"},
                {"messages": []},
            )
            addon.request(f_err)
            clock.advance(20)
            # Still in_flight=1 so reaper must NOT close yet
            assert mgr.reap_idle_sessions() == []

            addon.error(f_err)
            closed = mgr.reap_idle_sessions()
            assert len(closed) == 1
        finally:
            mgr.shutdown()

    @pytest.mark.parametrize("streaming", [True, False])
    def test_response_parse_exception_releases_inflight_and_allows_idle_reap(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        streaming: bool,
    ) -> None:
        clock = FakeClock()
        cfg = SessionConfig(
            fallback="conversation_prefix",
            fallback_idle_seconds=30,
            idle_timeout_seconds=60,
        )
        mgr = AutoSessionManager(
            output_dir=tmp_path,
            session_config=cfg,
            clock=clock,
            reaper_interval=60.0,
        )
        mgr.initialize()
        try:
            config = LLIConfig(session=cfg, filter=FilterConfig(include_patterns=[r".*"]))
            addon = WatchAddon(config, mgr, URLFilter(config.filter))
            url = "https://api.openai.com/v1/chat/completions"
            headers = {"User-Agent": "gw/JS 6.34.0"}
            body = {"messages": [{"role": "user", "content": "parse fail turn"}]}

            flow = _make_flow(
                url,
                headers,
                body,
                resp_headers=(
                    {"Content-Type": "text/event-stream"}
                    if streaming
                    else {"Content-Type": "application/json"}
                ),
                resp_content=b'data: {"id":"1"}\n\n' if streaming else b'{"id":"1"}',
            )
            addon.request(flow)

            assert len(mgr.active_session_ids) == 1
            sid = mgr.active_session_ids[0]
            state = mgr._sessions_by_id[sid]
            prefix_entry = mgr.resolver._prefix_tracker._entries[state.canonical_key]
            assert state.in_flight == 1
            assert prefix_entry.in_flight == 1

            def _raise(*_args: object, **_kwargs: object) -> object:
                raise RuntimeError("simulated parse/merge failure")

            if streaming:
                monkeypatch.setattr(addon, "_parse_sse_body", _raise)
            else:
                monkeypatch.setattr("lli.proxy.normalize_non_streaming_response", _raise)

            addon.response(flow)

            assert state.in_flight == 0
            assert prefix_entry.in_flight == 0
            assert addon.in_flight_count() == 0

            # Still below fallback_idle_seconds -> stays active
            clock.advance(20)
            assert mgr.reap_idle_sessions() == []

            # Past fallback_idle_seconds -> closes cleanly and allows prefix rollover
            clock.advance(20)
            assert mgr.reap_idle_sessions() == [sid]
            mgr.flush()
            assert mgr.active_session_ids == []

            follow_up = _make_flow(
                url,
                headers,
                {
                    "messages": [
                        {"role": "user", "content": "parse fail turn"},
                        {"role": "assistant", "content": "recovered"},
                        {"role": "user", "content": "next turn"},
                    ]
                },
            )
            addon.request(follow_up)
            addon.response(follow_up)
            mgr.flush()
            assert len(mgr.store.list_sessions()) == 2
        finally:
            mgr.shutdown()

    def test_concurrent_watch_managers_do_not_overwrite_same_session(self, tmp_path: Path) -> None:
        mgr1 = AutoSessionManager(output_dir=tmp_path, port=9090, reaper_interval=60.0)
        mgr2 = AutoSessionManager(output_dir=tmp_path, port=9091, reaper_interval=60.0)
        mgr1.initialize()
        mgr2.initialize()
        try:
            config = LLIConfig()
            addon1 = WatchAddon(config, mgr1, URLFilter(config.filter))
            addon2 = WatchAddon(config, mgr2, URLFilter(config.filter))

            f1 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "shared-concurrent-uuid"},
                {"messages": [{"role": "user", "content": "from-mgr1"}]},
            )
            f2 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "shared-concurrent-uuid"},
                {"messages": [{"role": "user", "content": "from-mgr2"}]},
            )

            addon1.request(f1)
            addon1.response(f1)
            mgr1.flush()

            # Re-initializing a third manager while mgr1 is active must NOT overwrite
            mgr3 = AutoSessionManager(output_dir=tmp_path, port=9092, reaper_interval=60.0)
            mgr3.initialize()
            try:
                addon3 = WatchAddon(config, mgr3, URLFilter(config.filter))
                addon2.request(f2)
                addon2.response(f2)
                addon3.request(
                    _make_flow(
                        "https://api.anthropic.com/v1/messages",
                        {"X-Claude-Code-Session-Id": "shared-concurrent-uuid"},
                        {"messages": [{"role": "user", "content": "from-mgr3"}]},
                    )
                )
                mgr2.flush()
                mgr3.flush()
            finally:
                mgr3.shutdown()

            sessions = mgr1.store.list_sessions()
            assert len(sessions) == 3
            for s in sessions:
                exchanges = mgr1.store.get_session_exchanges(str(s["id"]))
                assert len(exchanges) == 1
                assert exchanges[0]["sequence_id"] == "001"
        finally:
            mgr2.shutdown()
            mgr1.shutdown()

    def test_unassigned_fallback_stays_in_single_session_across_idle(self, tmp_path: Path) -> None:
        clock = FakeClock()
        cfg = SessionConfig(
            fallback="unassigned",
            fallback_idle_seconds=30,
            idle_timeout_seconds=60,
        )
        mgr = AutoSessionManager(
            output_dir=tmp_path,
            session_config=cfg,
            clock=clock,
            reaper_interval=60.0,
        )
        mgr.initialize()
        try:
            config = LLIConfig(session=cfg)
            addon = WatchAddon(config, mgr, URLFilter(config.filter))

            f1 = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                {"X-snap-traceid": "trace-a"},
                {"messages": [{"role": "user", "content": "u1"}]},
            )
            addon.request(f1)
            addon.response(f1)
            mgr.flush()

            clock.advance(120)
            mgr.reap_idle_sessions()
            mgr.flush()

            f2 = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                {"X-snap-traceid": "trace-b"},
                {"messages": [{"role": "user", "content": "u2"}]},
            )
            addon.request(f2)
            addon.response(f2)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 1
            assert len(mgr.store.get_session_exchanges(str(sessions[0]["id"]))) == 2
        finally:
            mgr.shutdown()

    def test_sensitive_session_source_is_masked_in_sqlite_session(self, tmp_path: Path) -> None:
        masking = MaskingConfig(sensitive_body_fields=["metadata.user_id"])
        mgr = AutoSessionManager(
            output_dir=tmp_path,
            masking_config=masking,
            reaper_interval=60.0,
        )
        mgr.initialize()
        try:
            config = LLIConfig(masking=masking)
            addon = WatchAddon(config, mgr, URLFilter(config.filter))
            secret = "99999999-aaaa-bbbb-cccc-111111111111"
            flow = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {},
                {"metadata": {"user_id": f"user_1_session_{secret}"}},
            )
            addon.request(flow)
            addon.response(flow)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 1
            assert str(sessions[0]["external_session_id"]).startswith("***MASKED***:")

            conn = sqlite3.connect(str(mgr.db_path))
            try:
                raw_row = conn.execute(
                    "SELECT canonical_key, external_session_id FROM sessions WHERE id = ?",
                    (sessions[0]["id"],),
                ).fetchone()
            finally:
                conn.close()
            assert raw_row is not None
            assert secret not in str(raw_row[0])
            assert secret not in str(raw_row[1])
        finally:
            mgr.shutdown()

    def test_interleaved_snapengine_prefix_end_to_end(self, tmp_path: Path) -> None:
        clock = FakeClock()
        cfg = SessionConfig(fallback="conversation_prefix", fallback_idle_seconds=180)
        mgr = AutoSessionManager(
            output_dir=tmp_path,
            session_config=cfg,
            clock=clock,
            reaper_interval=60.0,
        )
        mgr.initialize()
        try:
            config = LLIConfig(session=cfg, filter=FilterConfig(include_patterns=[r".*"]))
            addon = WatchAddon(config, mgr, URLFilter(config.filter))
            url = "https://snapengine.example.com/api/v2/chat/completions"
            headers_base = {"User-Agent": "gw/JS 6.34.0"}

            fa1 = _make_flow(
                url,
                {**headers_base, "X-snap-traceid": "trace-a1"},
                {"messages": [{"role": "user", "content": "topic alpha"}]},
            )
            fb1 = _make_flow(
                url,
                {**headers_base, "X-snap-traceid": "trace-b1"},
                {"messages": [{"role": "user", "content": "topic beta"}]},
            )
            fa2 = _make_flow(
                url,
                {**headers_base, "X-snap-traceid": "trace-a2"},
                {
                    "messages": [
                        {"role": "user", "content": "topic alpha"},
                        {"role": "assistant", "content": "ans alpha"},
                        {"role": "user", "content": "follow up alpha"},
                    ]
                },
            )
            for flow in (fa1, fb1, fa2):
                addon.request(flow)
                addon.response(flow)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 2
            counts = sorted(len(mgr.store.get_session_exchanges(str(s["id"]))) for s in sessions)
            assert counts == [1, 2]
        finally:
            mgr.shutdown()

    def test_responses_previous_response_id_end_to_end(self, tmp_path: Path) -> None:
        clock = FakeClock()
        cfg = SessionConfig(fallback="conversation_prefix", fallback_idle_seconds=180)
        mgr = AutoSessionManager(
            output_dir=tmp_path,
            session_config=cfg,
            clock=clock,
            reaper_interval=60.0,
        )
        mgr.initialize()
        try:
            config = LLIConfig(session=cfg, filter=FilterConfig(include_patterns=[r".*"]))
            addon = WatchAddon(config, mgr, URLFilter(config.filter))
            url = "https://api.openai.com/v1/responses"
            headers = {"User-Agent": "codex/1.0"}

            f1 = _make_flow(
                url,
                headers,
                {"input": [{"role": "user", "content": "start task"}]},
                resp_content=b'{"id":"resp_turn1_xyz","object":"response","output":[]}',
            )
            addon.request(f1)
            addon.response(f1)

            f2 = _make_flow(
                url,
                headers,
                {"previous_response_id": "resp_turn1_xyz", "input": "continue"},
                resp_content=b'{"id":"resp_turn2_xyz","object":"response","output":[]}',
            )
            addon.request(f2)
            addon.response(f2)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 1
            sid = str(sessions[0]["id"])
            assert sessions[0]["rule"] == "fallback:conversation_prefix"
            exchanges = mgr.store.get_session_exchanges(sid)
            assert len(exchanges) == 2
            for seq_id in ("001", "002"):
                pair = mgr.store.get_exchange_payload(sid, seq_id)
                assert pair is not None and pair[1] is not None and pair[2] is not None
        finally:
            mgr.shutdown()

    def test_long_running_reply_and_flow_error_with_conversation_prefix(
        self, tmp_path: Path
    ) -> None:
        clock = FakeClock()
        cfg = SessionConfig(
            fallback="conversation_prefix",
            fallback_idle_seconds=180,
            idle_timeout_seconds=180,
        )
        mgr = AutoSessionManager(
            output_dir=tmp_path,
            session_config=cfg,
            clock=clock,
            reaper_interval=60.0,
        )
        mgr.initialize()
        try:
            config = LLIConfig(session=cfg, filter=FilterConfig(include_patterns=[r".*"]))
            addon = WatchAddon(config, mgr, URLFilter(config.filter))
            url = "https://snapengine.example.com/api/v2/chat/completions"
            headers = {"User-Agent": "gw/JS 6.34.0"}

            # Turn 1 starts at t=0 and replies slowly after 240s (>180s window)
            f1 = _make_flow(
                url,
                headers,
                {"messages": [{"role": "user", "content": "step 1"}]},
            )
            addon.request(f1)
            clock.advance(240)
            addon.response(f1)

            # Turn 2 arrives 10s after Turn 1 finishes (t=250s) -> same session
            clock.advance(10)
            f2 = _make_flow(
                url,
                headers,
                {
                    "messages": [
                        {"role": "user", "content": "step 1"},
                        {"role": "assistant", "content": "done"},
                        {"role": "user", "content": "step 2"},
                    ]
                },
            )
            addon.request(f2)
            addon.response(f2)

            # Turn 3 errors after 10s (t=260s) -> releases in_flight in prefix tracker too
            clock.advance(10)
            f3 = _make_flow(
                url,
                headers,
                {
                    "messages": [
                        {"role": "user", "content": "step 1"},
                        {"role": "assistant", "content": "done"},
                        {"role": "user", "content": "step 2"},
                        {"role": "assistant", "content": "ok"},
                        {"role": "user", "content": "step 3"},
                    ]
                },
            )
            addon.request(f3)
            addon.error(f3)

            # After another 240s (t=500s > 180s), prefix tracker allows idle rollover
            clock.advance(240)
            f4 = _make_flow(
                url,
                headers,
                {
                    "messages": [
                        {"role": "user", "content": "step 1"},
                        {"role": "assistant", "content": "done"},
                        {"role": "user", "content": "step 2"},
                        {"role": "assistant", "content": "ok"},
                        {"role": "user", "content": "step 3"},
                        {"role": "assistant", "content": "recovered"},
                        {"role": "user", "content": "step 4"},
                    ]
                },
            )
            addon.request(f4)
            addon.response(f4)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 2
            counts = sorted(len(mgr.store.get_session_exchanges(str(s["id"]))) for s in sessions)
            assert counts == [1, 3]
        finally:
            mgr.shutdown()

    def test_concurrent_resume_acquires_exclusive_ownership_without_mixing_pairs(
        self, tmp_path: Path
    ) -> None:
        config = LLIConfig()
        mgr1 = AutoSessionManager(output_dir=tmp_path, port=9090, reaper_interval=60.0)
        mgr1.initialize()
        addon1 = WatchAddon(config, mgr1, URLFilter(config.filter))
        f1 = _make_flow(
            "https://api.anthropic.com/v1/messages",
            {"X-Claude-Code-Session-Id": "shared-resume-uuid"},
            {"messages": [{"role": "user", "content": "turn-1"}]},
            resp_content=b'{"id":"m1","content":[{"type":"text","text":"ans-1"}]}',
        )
        addon1.request(f1)
        addon1.response(f1)
        mgr1.shutdown()

        # Two new managers initialize concurrently and both see the closed session.
        mgr_a = AutoSessionManager(output_dir=tmp_path, port=9091, reaper_interval=60.0)
        mgr_b = AutoSessionManager(output_dir=tmp_path, port=9092, reaper_interval=60.0)
        mgr_a.initialize()
        mgr_b.initialize()
        try:
            addon_a = WatchAddon(config, mgr_a, URLFilter(config.filter))
            addon_b = WatchAddon(config, mgr_b, URLFilter(config.filter))

            f_a = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "shared-resume-uuid"},
                {"messages": [{"role": "user", "content": "from-mgr-a"}]},
                resp_content=b'{"id":"m2","content":[{"type":"text","text":"ans-a"}]}',
            )
            f_b = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "shared-resume-uuid"},
                {"messages": [{"role": "user", "content": "from-mgr-b"}]},
                resp_content=b'{"id":"m3","content":[{"type":"text","text":"ans-b"}]}',
            )

            addon_a.request(f_a)
            addon_b.request(f_b)
            addon_b.response(f_b)
            addon_a.response(f_a)
            mgr_a.flush()
            mgr_b.flush()

            sessions = mgr_a.store.list_sessions()
            assert len(sessions) == 2
            resumed, branched = sorted(
                sessions,
                key=lambda item: int(item["request_count"]),
                reverse=True,
            )
            assert int(resumed["request_count"]) == 2
            assert int(branched["request_count"]) == 1

            p_a = mgr_a.store.get_exchange_payload(str(resumed["id"]), "002")
            p_b = mgr_a.store.get_exchange_payload(str(branched["id"]), "001")
            assert p_a is not None and p_a[1] is not None and p_a[2] is not None
            assert p_b is not None and p_b[1] is not None and p_b[2] is not None
            assert p_a[1]["body"]["messages"][0]["content"] == "from-mgr-a"
            assert p_a[2]["body"]["content"][0]["text"] == "ans-a"
            assert p_b[1]["body"]["messages"][0]["content"] == "from-mgr-b"
            assert p_b[2]["body"]["content"][0]["text"] == "ans-b"
        finally:
            mgr_b.shutdown()
            mgr_a.shutdown()

    def test_crash_recovery_resumes_active_session_from_sqlite(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "lli.db")
        try:
            store.record_request(
                {
                    "type": "request",
                    "id": "crash-req-1",
                    "timestamp": "2026-12-08T12:00:00Z",
                    "url": "https://api.anthropic.com/v1/messages",
                    "body": {"model": "claude-sonnet-4-5", "messages": [{"content": "crashed"}]},
                },
                session_id="session_20261208_120000_crash",
                sequence_num=1,
                auto_session_meta={
                    "session_id": "session_20261208_120000_crash",
                    "canonical_key": "claude-code:crash-uuid",
                    "external_session_id": "crash-uuid",
                    "agent": "claude-code",
                    "rule": "claude-code",
                    "match_source": "header:x-claude-code-session-id",
                    "status": "active",
                    "started_at": "2026-12-08T12:00:00Z",
                    "last_activity_at": "2026-12-08T12:00:00Z",
                },
            )
        finally:
            store.close()

        mgr = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
        mgr.initialize()
        try:
            config = LLIConfig()
            addon = WatchAddon(config, mgr, URLFilter(config.filter))
            f2 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "crash-uuid"},
                {"messages": [{"role": "user", "content": "recovered"}]},
            )
            addon.request(f2)
            addon.response(f2)
            mgr.flush()

            sessions = mgr.store.list_sessions()
            assert len(sessions) == 1
            assert sessions[0]["id"] == "session_20261208_120000_crash"
            exchanges = mgr.store.get_session_exchanges("session_20261208_120000_crash")
            assert [e["sequence_id"] for e in exchanges] == ["001", "002"]
        finally:
            mgr.shutdown()

    def test_unassigned_fallback_resumes_across_clean_restart(self, tmp_path: Path) -> None:
        cfg = SessionConfig(fallback="unassigned")
        config = LLIConfig(session=cfg)

        mgr1 = AutoSessionManager(output_dir=tmp_path, session_config=cfg, reaper_interval=60.0)
        mgr1.initialize()
        addon1 = WatchAddon(config, mgr1, URLFilter(config.filter))
        f1 = _make_flow(
            "https://api.openai.com/v1/chat/completions",
            {"X-Trace": "a"},
            {"messages": [{"role": "user", "content": "u1"}]},
        )
        addon1.request(f1)
        addon1.response(f1)
        mgr1.shutdown()

        mgr2 = AutoSessionManager(output_dir=tmp_path, session_config=cfg, reaper_interval=60.0)
        mgr2.initialize()
        try:
            addon2 = WatchAddon(config, mgr2, URLFilter(config.filter))
            f2 = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                {"X-Trace": "b"},
                {"messages": [{"role": "user", "content": "u2"}]},
            )
            addon2.request(f2)
            addon2.response(f2)
            mgr2.flush()

            sessions = mgr2.store.list_sessions()
            assert len(sessions) == 1
            exchanges = mgr2.store.get_session_exchanges(str(sessions[0]["id"]))
            assert [e["sequence_id"] for e in exchanges] == ["001", "002"]
        finally:
            mgr2.shutdown()

    def test_lock_permission_error_propagates_and_does_not_freeze_capture(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unwritable_root = tmp_path / "unwritable-locks"
        monkeypatch.setattr("lli.watch._lock_root_dir", lambda: unwritable_root)

        def _deny_mkdir(self: Path, *args: object, **kwargs: object) -> None:
            raise PermissionError("mock permission denied")

        monkeypatch.setattr(Path, "mkdir", _deny_mkdir)

        db_path = tmp_path / "lli.db"
        with pytest.raises(PermissionError):
            _SessionOwnershipLock.try_acquire(db_path, "perm-check-session")

        assert (str(db_path.resolve()), "perm-check-session") not in _IN_PROCESS_SESSION_LOCKS

        # Now ensure WatchAddon fails open without hanging when lock root raises PermissionError.
        monkeypatch.undo()
        mgr = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
        mgr.initialize()
        monkeypatch.setattr("lli.watch._lock_root_dir", lambda: unwritable_root)
        monkeypatch.setattr(Path, "mkdir", _deny_mkdir)
        try:
            config = LLIConfig()
            addon = WatchAddon(config, mgr, URLFilter(config.filter))
            flow = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "perm-fail-open"},
                {"messages": [{"role": "user", "content": "hello"}]},
            )
            addon.request(flow)
            addon.response(flow)
            mgr.flush()
            assert mgr.store.list_sessions() == []
        finally:
            monkeypatch.undo()
            mgr.shutdown()


class TestWatchCLISessionOptions:
    """Test CLI watch flags and config output for session mode."""

    def test_auto_and_manual_mutually_exclusive(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["watch", "--auto", "--manual"])
        assert result.exit_code != 0
        assert "--auto and --manual cannot be used together" in result.output

    def test_config_show_displays_session_section(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["config", "--show"])
        assert result.exit_code == 0
        assert "Session Detection:" in result.output
        assert "Mode: auto" in result.output
        assert "Database path:" in result.output

    def test_parse_session_header_option(self) -> None:
        rule_plain = _parse_session_header_option("X-Custom-Session-Id")
        assert rule_plain.name == "x-custom-session-id"
        assert rule_plain.header == "X-Custom-Session-Id"

        rule_named = _parse_session_header_option("snapengine:X-Snap-Session")
        assert rule_named.name == "snapengine"
        assert rule_named.header == "X-Snap-Session"
