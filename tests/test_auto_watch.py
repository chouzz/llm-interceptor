from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

from click.testing import CliRunner
from mitmproxy import http

from lli.cli import _parse_session_header_option, main
from lli.config import FilterConfig, LLIConfig, MaskingConfig, SessionConfig
from lli.filters import URLFilter
from lli.proxy import WatchAddon
from lli.storage import read_jsonl
from lli.watch import AutoSessionManager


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

            session_dirs = sorted(p for p in tmp_path.iterdir() if p.is_dir())
            assert len(session_dirs) == 2

            by_ext_id: dict[str, Path] = {}
            for sdir in session_dirs:
                meta = json.loads((sdir / "session_meta.json").read_text(encoding="utf-8"))
                by_ext_id[meta["external_session_id"]] = sdir
                assert meta["agent"] == "claude-code"
                assert meta["capture_mode"] == "auto"

            dir_a = by_ext_id["session-aaa-111"]
            dir_b = by_ext_id["session-bbb-222"]
            assert len(list(dir_a.glob("*_request_*.json"))) == 2
            assert len(list(dir_a.glob("*_response_*.json"))) == 2
            assert len(list(dir_b.glob("*_request_*.json"))) == 1
            assert len(list(dir_b.glob("*_response_*.json"))) == 1
        finally:
            mgr.shutdown()

    def test_out_of_order_responses_within_same_session_stay_paired(
        self, tmp_path: Path
    ) -> None:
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

            session_dirs = [p for p in tmp_path.iterdir() if p.is_dir()]
            assert len(session_dirs) == 1
            sdir = session_dirs[0]

            req1 = json.loads(next(sdir.glob("001_request_*.json")).read_text(encoding="utf-8"))
            resp1 = json.loads(next(sdir.glob("001_response_*.json")).read_text(encoding="utf-8"))
            req2 = json.loads(next(sdir.glob("002_request_*.json")).read_text(encoding="utf-8"))
            resp2 = json.loads(next(sdir.glob("002_response_*.json")).read_text(encoding="utf-8"))

            assert req1["body"]["messages"][0]["content"] == "first"
            assert resp1["request_id"] == req1["id"]
            assert resp1["body"]["choices"][0]["message"]["content"] == "resp-first"

            assert req2["body"]["messages"][0]["content"] == "second"
            assert resp2["request_id"] == req2["id"]
            assert resp2["body"]["choices"][0]["message"]["content"] == "resp-second"
        finally:
            mgr.shutdown()

    def test_streaming_sse_materialized_immediately_and_logged_globally(
        self, tmp_path: Path
    ) -> None:
        mgr = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
        mgr.initialize()
        try:
            config = LLIConfig()
            addon = WatchAddon(config, mgr, URLFilter(config.filter))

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

            sdir = next(p for p in tmp_path.iterdir() if p.is_dir())
            r1 = json.loads(next(sdir.glob("001_response_*.json")).read_text(encoding="utf-8"))
            r2 = json.loads(next(sdir.glob("002_response_*.json")).read_text(encoding="utf-8"))
            assert r1["body"]["content"][0]["text"] == "Hello world"
            assert r2["body"]["choices"][0]["message"]["content"] == "Hi there"

            global_records = read_jsonl(mgr.global_log_path)
            types = {rec["type"] for rec in global_records}
            assert {"request", "response_chunk", "response_meta"} <= types
        finally:
            mgr.shutdown()

    def test_restart_resumes_explicit_session_directory(self, tmp_path: Path) -> None:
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

        # New watch process on the same directory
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

            session_dirs = [p for p in tmp_path.iterdir() if p.is_dir()]
            assert len(session_dirs) == 1
            sdir = session_dirs[0]
            assert len(list(sdir.glob("001_request_*.json"))) == 1
            assert len(list(sdir.glob("002_request_*.json"))) == 1
            assert len(list(sdir.glob("002_response_*.json"))) == 1
            meta = json.loads((sdir / "session_meta.json").read_text(encoding="utf-8"))
            assert meta["status"] == "active"
            assert meta["ended_at"] is None
        finally:
            mgr2.shutdown()

    def test_idle_reaper_soft_closes_explicit_and_rolls_over_fallback(
        self, tmp_path: Path
    ) -> None:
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

            # New fallback request must open a brand new directory
            f_fb2 = _make_flow(
                "https://api.openai.com/v1/chat/completions",
                {"X-snap-traceid": "trace-2", "User-Agent": "gw/JS 6.34.0"},
                {"messages": [{"role": "user", "content": "fb2"}]},
            )
            addon.request(f_fb2)
            addon.response(f_fb2)
            mgr.flush()
            assert len([p for p in tmp_path.iterdir() if p.is_dir()]) == 3

            # Advance past idle_timeout_seconds (100s) to close explicit session
            clock.advance(120)
            closed_2 = mgr.reap_idle_sessions()
            mgr.flush()
            assert len(closed_2) == 2
            assert mgr.active_session_ids == []

            # Explicit session reactivates in the same directory when resumed later
            f_exp2 = _make_flow(
                "https://api.anthropic.com/v1/messages",
                {"X-Claude-Code-Session-Id": "exp-1"},
                {"messages": [{"role": "user", "content": "back"}]},
            )
            addon.request(f_exp2)
            addon.response(f_exp2)
            mgr.flush()
            assert len([p for p in tmp_path.iterdir() if p.is_dir()]) == 3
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

    def test_magic_mock_watch_manager_stays_on_legacy_path(self) -> None:
        mock_mgr = MagicMock()
        mock_mgr.current_session_id = "manual-sess"
        config = LLIConfig()
        addon = WatchAddon(config, mock_mgr, URLFilter(config.filter))
        assert addon._is_auto_mode() is False

        flow = _make_flow(
            "https://api.anthropic.com/v1/messages",
            {"X-Claude-Code-Session-Id": "ignored"},
            {"messages": []},
        )
        addon.request(flow)
        addon.response(flow)
        assert not mock_mgr.on_request.called
        assert mock_mgr.write_record.call_count == 2

    def test_concurrent_watch_managers_do_not_overwrite_same_session(
        self, tmp_path: Path
    ) -> None:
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

            session_dirs = sorted(p for p in tmp_path.iterdir() if p.is_dir())
            assert len(session_dirs) == 3
            for sdir in session_dirs:
                assert len(list(sdir.glob("001_request_*.json"))) == 1
        finally:
            mgr2.shutdown()
            mgr1.shutdown()

    def test_unassigned_fallback_stays_in_single_directory_across_idle(
        self, tmp_path: Path
    ) -> None:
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

            session_dirs = [p for p in tmp_path.iterdir() if p.is_dir()]
            assert len(session_dirs) == 1
            assert len(list(session_dirs[0].glob("*_request_*.json"))) == 2
        finally:
            mgr.shutdown()

    def test_sensitive_session_source_is_masked_in_saved_session_meta(
        self, tmp_path: Path
    ) -> None:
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

            sdir = next(p for p in tmp_path.iterdir() if p.is_dir())
            meta_text = (sdir / "session_meta.json").read_text(encoding="utf-8")
            assert secret not in meta_text
            meta = json.loads(meta_text)
            assert meta["external_session_id"].startswith("***MASKED***:")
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

            sdirs = sorted(p for p in tmp_path.iterdir() if p.is_dir())
            assert len(sdirs) == 2
            counts = sorted(len(list(d.glob("*_request_*.json"))) for d in sdirs)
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

            sdirs = [p for p in tmp_path.iterdir() if p.is_dir()]
            assert len(sdirs) == 1
            assert len(list(sdirs[0].glob("*_request_*.json"))) == 2
            assert len(list(sdirs[0].glob("*_response_*.json"))) == 2
            meta = json.loads((sdirs[0] / "session_meta.json").read_text(encoding="utf-8"))
            assert meta["rule"] == "fallback:conversation_prefix"
            assert mgr.global_log_path is not None
            entries = read_jsonl(mgr.global_log_path)
            assert len([e for e in entries if e.get("type") == "request"]) == 2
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

            sdirs = sorted(p for p in tmp_path.iterdir() if p.is_dir())
            assert len(sdirs) == 2
            counts = sorted(len(list(d.glob("*_request_*.json"))) for d in sdirs)
            assert counts == [1, 3]
        finally:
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

    def test_parse_session_header_option(self) -> None:
        rule_plain = _parse_session_header_option("X-Custom-Session-Id")
        assert rule_plain.name == "x-custom-session-id"
        assert rule_plain.header == "X-Custom-Session-Id"

        rule_named = _parse_session_header_option("snapengine:X-Snap-Session")
        assert rule_named.name == "snapengine"
        assert rule_named.header == "X-Snap-Session"
