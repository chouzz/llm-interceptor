from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lli.server import StaticTracesProvider, create_app
from lli.watch import AutoSessionManager, WatchManager


def test_api_status_reports_output_dir_and_no_sessions(tmp_path: Path) -> None:
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        app = create_app(watch_manager)
        client = TestClient(app)

        res = client.get("/api/status")
        assert res.status_code == 200
        payload = res.json()

        assert payload["output_dir"] == str(tmp_path)
        assert payload["has_sessions"] is False
        assert payload["active"] is False
        assert payload["session_id"] is None
        assert payload["mode"] == "manual"
        assert isinstance(payload["version"], str) and len(payload["version"]) > 0
        assert payload["commit"] is None or isinstance(payload["commit"], str)
    finally:
        watch_manager.shutdown()


def test_api_status_reports_active_recording(tmp_path: Path) -> None:
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        watch_manager.start_recording()
        app = create_app(watch_manager)
        client = TestClient(app)

        res = client.get("/api/status")
        assert res.status_code == 200
        payload = res.json()

        assert payload["output_dir"] == str(tmp_path)
        assert payload["active"] is True
        assert payload["session_id"] is not None
    finally:
        watch_manager.shutdown()


def test_api_status_reports_has_sessions_when_completed_session_exists(tmp_path: Path) -> None:
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        watch_manager.store.create_session(
            "session_20260101_000000",
            source="watch",
            capture_mode="manual",
            status="completed",
            started_at="2026-01-01T00:00:00Z",
        )
        app = create_app(watch_manager)
        client = TestClient(app)

        res = client.get("/api/status")
        assert res.status_code == 200
        payload = res.json()

        assert payload["has_sessions"] is True
        assert payload["active"] is False
    finally:
        watch_manager.shutdown()


def test_api_status_reports_auto_mode_and_active_sessions(tmp_path: Path) -> None:
    auto_mgr = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
    auto_mgr.initialize()
    try:
        sid, _ = auto_mgr.on_request(
            "https://api.anthropic.com/v1/messages",
            {"X-Claude-Code-Session-Id": "status-sess-1"},
            {"messages": []},
            {"type": "request", "id": "req-1", "timestamp": "2026-12-08T12:00:00Z"},
        )
        auto_mgr.flush()
        assert sid is not None

        app = create_app(auto_mgr)
        client = TestClient(app)

        res = client.get("/api/status")
        assert res.status_code == 200
        payload = res.json()

        assert payload["mode"] == "auto"
        assert payload["active"] is True
        assert payload["session_id"] == sid
        assert payload["active_sessions"] == [sid]
        assert payload["has_sessions"] is True
    finally:
        auto_mgr.shutdown()


def test_api_status_static_provider_reports_auto_mode(tmp_path: Path) -> None:
    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        app = create_app(provider)
        client = TestClient(app)

        res = client.get("/api/status")
        assert res.status_code == 200
        payload = res.json()

        assert payload["output_dir"] == str(tmp_path)
        assert payload["has_sessions"] is False
        assert payload["active"] is False
        assert payload["session_id"] is None
        assert payload["active_sessions"] == []
        assert payload["mode"] == "auto"
        assert payload["is_default_output_dir"] is False
    finally:
        provider.close()


def test_api_status_reports_is_default_output_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    default_provider = StaticTracesProvider()
    try:
        res_default = TestClient(create_app(default_provider)).get("/api/status")
        assert res_default.status_code == 200
        assert res_default.json()["is_default_output_dir"] is True
    finally:
        default_provider.close()

    custom_lli_dir = tmp_path / "project" / ".lli"
    custom_provider = StaticTracesProvider(output_dir=custom_lli_dir)
    try:
        res_custom = TestClient(create_app(custom_provider)).get("/api/status")
        assert res_custom.status_code == 200
        assert res_custom.json()["output_dir"] == str(custom_lli_dir)
        assert res_custom.json()["is_default_output_dir"] is False
    finally:
        custom_provider.close()
