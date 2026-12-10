"""Tests for the CaptureSink seam and shared timeutil helpers."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from lli.capture_sink import CaptureSink, CaptureTicket
from lli.config import LLIConfig, MaskingConfig
from lli.filters import URLFilter
from lli.proxy import WatchAddon
from lli.timeutil import elapsed_seconds, parse_iso_datetime_aware
from lli.watch import AutoSessionManager, WatchManager


class _FakeSink:
    """Minimal CaptureSink adapter for testing WatchAddon in isolation."""

    def __init__(self, *, fail_response: bool = False) -> None:
        self.fail_response = fail_response
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.responses: list[tuple[CaptureTicket, dict[str, Any], bool]] = []
        self.errors: list[CaptureTicket] = []

    def capture_request(
        self,
        url: str,
        raw_headers: Mapping[str, str],
        raw_body: Any,
        request_record: dict[str, Any],
        *,
        masking_config: MaskingConfig | None = None,
    ) -> CaptureTicket:
        del raw_headers, raw_body, masking_config
        self.requests.append((url, request_record))
        return CaptureTicket(
            request_id=str(request_record["id"]),
            session_id="fake-session",
            sequence_num=len(self.requests),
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
        del raw_chunks, chunk_count
        if self.fail_response:
            raise RuntimeError("boom")
        self.responses.append((ticket, response_record, is_streaming))

    def capture_error(self, ticket: CaptureTicket) -> None:
        self.errors.append(ticket)


def _make_flow(url: str = "https://api.openai.com/v1/chat/completions") -> MagicMock:
    flow = MagicMock()
    flow.request.pretty_url = url
    flow.request.method = "POST"
    flow.request.headers = {"content-type": "application/json"}
    flow.request.content = b'{"model":"gpt-4o","messages":[]}'
    flow.response.status_code = 200
    flow.response.headers = {"content-type": "application/json"}
    flow.response.content = b'{"id":"resp_1","choices":[]}'
    return flow


def test_managers_implement_capture_sink(tmp_path: Path) -> None:
    manual = WatchManager(output_dir=tmp_path)
    auto = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
    assert isinstance(manual, CaptureSink)
    assert isinstance(auto, CaptureSink)


def test_watch_addon_hands_off_ticket_and_cleans_up() -> None:
    sink = _FakeSink()
    config = LLIConfig()
    addon = WatchAddon(config, sink, URLFilter(config.filter))
    flow = _make_flow()

    addon.request(flow)
    assert addon.in_flight_count() == 1
    assert len(sink.requests) == 1

    addon.response(flow)
    assert addon.in_flight_count() == 0
    assert len(sink.responses) == 1
    ticket, resp, is_streaming = sink.responses[0]
    assert ticket.session_id == "fake-session"
    assert ticket.sequence_num == 1
    assert resp["status_code"] == 200
    assert is_streaming is False
    assert sink.errors == []


def test_watch_addon_calls_capture_error_on_flow_error() -> None:
    sink = _FakeSink()
    config = LLIConfig()
    addon = WatchAddon(config, sink, URLFilter(config.filter))
    flow = _make_flow()

    addon.request(flow)
    addon.error(flow)
    assert addon.in_flight_count() == 0
    assert len(sink.errors) == 1
    assert sink.errors[0].session_id == "fake-session"


def test_watch_addon_calls_capture_error_when_response_fails() -> None:
    sink = _FakeSink(fail_response=True)
    config = LLIConfig()
    addon = WatchAddon(config, sink, URLFilter(config.filter))
    flow = _make_flow()

    addon.request(flow)
    addon.response(flow)
    assert addon.in_flight_count() == 0
    assert len(sink.errors) == 1
    assert sink.errors[0].session_id == "fake-session"


def test_watch_addon_ignores_unmatched_url() -> None:
    sink = _FakeSink()
    config = LLIConfig()
    addon = WatchAddon(config, sink, URLFilter(config.filter))
    flow = _make_flow("https://example.com/health")

    addon.request(flow)
    addon.response(flow)
    assert addon.in_flight_count() == 0
    assert sink.requests == []
    assert sink.responses == []
    assert sink.errors == []


def test_timeutil_helpers() -> None:
    dt = parse_iso_datetime_aware("2026-12-10T10:00:00Z")
    assert dt == datetime(2026, 12, 10, 10, 0, 0, tzinfo=timezone.utc)
    assert parse_iso_datetime_aware("not-a-date") is None
    assert parse_iso_datetime_aware(None) is None

    aware_later = datetime(2026, 12, 10, 10, 1, 0, tzinfo=timezone.utc)
    naive_earlier = datetime(2026, 12, 10, 10, 0, 0)
    assert elapsed_seconds(aware_later, naive_earlier) == 60.0
    assert elapsed_seconds(naive_earlier, aware_later) == -60.0


def test_manual_watch_recovers_response_after_request_write_failure(
    tmp_path: Path, monkeypatch: Any
) -> None:
    mgr = WatchManager(output_dir=tmp_path, capture_idle=False)
    mgr.initialize()
    try:
        session = mgr.start_recording()
        config = LLIConfig()
        addon = WatchAddon(config, mgr, URLFilter(config.filter))
        flow = _make_flow()

        def _fail_record_request(*args: Any, **kwargs: Any) -> Any:
            del args, kwargs
            raise RuntimeError("transient sqlite write error")

        monkeypatch.setattr(mgr, "record_request", _fail_record_request)
        addon.request(flow)
        assert addon.in_flight_count() == 1

        monkeypatch.undo()
        addon.response(flow)
        assert addon.in_flight_count() == 0

        exchanges = mgr.store.get_session_exchanges(session.session_id)
        assert len(exchanges) == 1
        assert exchanges[0]["has_response"] == 1
        assert exchanges[0]["status_code"] == 200
    finally:
        mgr.shutdown()
