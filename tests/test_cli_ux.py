from __future__ import annotations

import json
import shlex
import threading
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from click.testing import CliRunner

import lli.proxy
import lli.server
import lli.watch
from lli.cli import _count_legacy_session_dirs, _warn_legacy_sessions_if_empty, console, main
from lli.db import TraceStore


def _create_legacy_session_dir(
    parent: Path,
    name: str = "session_20260801_100000_000001",
    *,
    meta_filename: str = "session_meta.json",
) -> Path:
    session_dir = parent / name
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / meta_filename).write_text(
        json.dumps({"session_id": name, "started_at": "2026-08-01T10:00:00Z"}),
        encoding="utf-8",
    )
    return session_dir


def _seed_visible_session(db_path: Path, session_id: str = "seeded-session-1") -> None:
    store = TraceStore(db_path)
    try:
        store.create_session(session_id, started_at="2026-12-08T12:00:00Z")
        store.finish_session(session_id)
    finally:
        store.close()


def _mock_watch_runtime(
    monkeypatch: pytest.MonkeyPatch,
    *,
    capture_managers: list[lli.watch.AutoSessionManager] | None = None,
    capture_configs: list[Any] | None = None,
) -> None:
    proxy_started = threading.Event()
    server_started = threading.Event()

    orig_init = lli.watch.AutoSessionManager.__init__

    def _spy_init(self: lli.watch.AutoSessionManager, *args: Any, **kwargs: Any) -> None:
        orig_init(self, *args, **kwargs)
        if capture_managers is not None:
            capture_managers.append(self)

    def _fake_create_watch_master(config: Any, watch_manager: Any) -> tuple[MagicMock, MagicMock]:
        if capture_configs is not None:
            capture_configs.append(config)
        master = MagicMock()
        master.run = AsyncMock(return_value=None)
        proxy_started.set()
        return master, MagicMock()

    def _fake_run_server(*args: Any, **kwargs: Any) -> None:
        server_started.set()

    def _fake_auto_loop(watch_manager: Any, stop_event: threading.Event) -> None:
        proxy_started.wait(timeout=5.0)
        server_started.wait(timeout=5.0)

    monkeypatch.setattr(lli.watch.AutoSessionManager, "__init__", _spy_init)
    monkeypatch.setattr(lli.proxy, "create_watch_master", _fake_create_watch_master)
    monkeypatch.setattr(lli.server, "run_server", _fake_run_server)
    monkeypatch.setattr("lli.cli._is_port_in_use", lambda host, port: False)
    monkeypatch.setattr("lli.cli._run_auto_watch_loop", _fake_auto_loop)


class TestWatchFallbackOption:
    """Tests for `lli watch --fallback` CLI option."""

    @pytest.mark.parametrize(
        "strategy",
        ["conversation_prefix", "idle_window", "unassigned", "ignore"],
    )
    def test_watch_accepts_valid_fallback_strategies(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        strategy: str,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg_config"))
        monkeypatch.delenv("LLI_DB_PATH", raising=False)
        monkeypatch.delenv("LLI_SESSION_MODE", raising=False)

        captured_managers: list[lli.watch.AutoSessionManager] = []
        captured_configs: list[Any] = []
        _mock_watch_runtime(
            monkeypatch,
            capture_managers=captured_managers,
            capture_configs=captured_configs,
        )

        out_dir = tmp_path / "traces"
        runner = CliRunner()
        result = runner.invoke(
            main,
            ["watch", "--output-dir", str(out_dir), "--fallback", strategy],
        )

        assert result.exit_code == 0, result.output
        assert len(captured_managers) == 1
        assert captured_managers[0].session_config.fallback == strategy
        assert len(captured_configs) == 1
        assert captured_configs[0].session.fallback == strategy
        assert f"fallback: {strategy}" in result.output

    def test_watch_rejects_invalid_fallback_strategy(self, tmp_path: Path) -> None:
        runner = CliRunner()
        result = runner.invoke(
            main,
            ["watch", "--output-dir", str(tmp_path / "traces"), "--fallback", "bogus"],
        )

        assert result.exit_code != 0
        assert "Invalid value for '--fallback'" in result.output


class TestLegacyMigrationHints:
    """Tests for legacy JSON session directory detection and migration notices."""

    def test_count_legacy_session_dirs(self, tmp_path: Path) -> None:
        missing = tmp_path / "does_not_exist"
        assert _count_legacy_session_dirs(missing) == 0

        not_a_dir = tmp_path / "some_file.txt"
        not_a_dir.write_text("hi", encoding="utf-8")
        assert _count_legacy_session_dirs(not_a_dir) == 0

        traces_dir = tmp_path / "traces"
        traces_dir.mkdir()
        (traces_dir / "lli.db").write_text("", encoding="utf-8")
        (traces_dir / "all_captured_20261208.jsonl").write_text("", encoding="utf-8")
        (traces_dir / "empty_subdir").mkdir()
        assert _count_legacy_session_dirs(traces_dir) == 0

        _create_legacy_session_dir(traces_dir, "session_20260801_100000_000001")
        _create_legacy_session_dir(
            traces_dir,
            "run_20260801_110000_codex",
            meta_filename="run_meta.json",
        )
        assert _count_legacy_session_dirs(traces_dir) == 2

    def test_warn_legacy_sessions_if_empty_prints_only_when_needed(
        self,
        tmp_path: Path,
    ) -> None:
        traces_dir = tmp_path / "traces"
        traces_dir.mkdir()
        db_path = traces_dir / "lli.db"

        store = TraceStore(db_path)
        try:
            # 1) Empty DB, no legacy folders -> silent
            with console.capture() as cap_no_legacy:
                _warn_legacy_sessions_if_empty(traces_dir, store)
            assert cap_no_legacy.get() == ""

            # 2) Empty DB, 1 legacy folder -> singular yellow notice
            _create_legacy_session_dir(traces_dir, "session_20260801_100000_000001")
            with console.capture() as cap_one:
                _warn_legacy_sessions_if_empty(traces_dir, store)
            msg_one = cap_one.get()
            assert "1 legacy JSON session folder" in msg_one
            assert str(traces_dir) in msg_one
            assert str(db_path) in msg_one
            assert f"lli import {traces_dir} --db {db_path}" in msg_one

            # 3) Empty DB, 2 legacy folders -> plural yellow notice
            _create_legacy_session_dir(traces_dir, "session_20260801_100500_000002")
            with console.capture() as cap_two:
                _warn_legacy_sessions_if_empty(traces_dir, store)
            msg_two = cap_two.get()
            assert "2 legacy JSON session folders" in msg_two
            assert f"lli import {traces_dir} --db {db_path}" in msg_two

            # 4) DB already has sessions -> silent even with legacy folders present
            store.create_session("existing-s1", started_at="2026-12-08T12:00:00Z")
            store.finish_session("existing-s1")
            with console.capture() as cap_non_empty:
                _warn_legacy_sessions_if_empty(traces_dir, store)
            assert cap_non_empty.get() == ""
        finally:
            store.close()

    def test_serve_prints_legacy_migration_hint_when_db_empty(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg_config"))
        monkeypatch.delenv("LLI_DB_PATH", raising=False)
        monkeypatch.setattr("lli.cli._is_port_in_use", lambda host, port: False)
        monkeypatch.setattr(lli.server, "run_server", lambda provider, host, port: None)

        traces_dir = tmp_path / "traces"
        _create_legacy_session_dir(traces_dir, "session_20260801_100000_000001")
        custom_db = tmp_path / "viewer store" / "custom.db"

        runner = CliRunner()
        res_empty = runner.invoke(
            main,
            ["serve", "--output-dir", str(traces_dir), "--db", str(custom_db)],
        )
        assert res_empty.exit_code == 0, res_empty.output
        assert "1 legacy JSON session folder" in res_empty.output
        assert (
            f"lli import {shlex.quote(str(traces_dir))} --db {shlex.quote(str(custom_db))}"
            in res_empty.output
        )

        # Once custom DB has a session, serve stays quiet about legacy folders
        _seed_visible_session(custom_db)
        res_seeded = runner.invoke(
            main,
            ["serve", "--output-dir", str(traces_dir), "--db", str(custom_db)],
        )
        assert res_seeded.exit_code == 0, res_seeded.output
        assert "lli import" not in res_seeded.output

    def test_migration_hints_quote_spaces_and_handle_unreadable_dirs(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        spaced_traces = tmp_path / "my traces"
        _create_legacy_session_dir(spaced_traces, "session_20260801_100000_000001")
        spaced_db = tmp_path / "my db" / "viewer.db"

        store = TraceStore(spaced_db)
        try:
            with console.capture() as cap:
                _warn_legacy_sessions_if_empty(spaced_traces, store)
            out = cap.get()
            assert (
                f"lli import {shlex.quote(str(spaced_traces))} --db {shlex.quote(str(spaced_db))}"
                in out
            )
        finally:
            store.close()

        # Unreadable trace directory must never crash _count_legacy_session_dirs or lli serve.
        orig_iterdir = Path.iterdir

        def _deny_spaced(path_self: Path) -> Any:
            if path_self == spaced_traces:
                raise PermissionError("mock permission denied")
            return orig_iterdir(path_self)

        monkeypatch.setattr(Path, "iterdir", _deny_spaced)
        assert _count_legacy_session_dirs(spaced_traces) == 0

        monkeypatch.setattr("lli.cli._is_port_in_use", lambda host, port: False)
        monkeypatch.setattr(lli.server, "run_server", lambda provider, host, port: None)
        runner = CliRunner()
        res_serve = runner.invoke(
            main,
            ["serve", "--output-dir", str(spaced_traces), "--db", str(spaced_db)],
        )
        assert res_serve.exit_code == 0, res_serve.output

    def test_watch_prints_legacy_migration_hint_when_db_empty(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg_config"))
        monkeypatch.delenv("LLI_DB_PATH", raising=False)
        monkeypatch.delenv("LLI_SESSION_MODE", raising=False)
        _mock_watch_runtime(monkeypatch)

        traces_dir = tmp_path / "traces"
        _create_legacy_session_dir(traces_dir, "session_20260801_100000_000001")
        _create_legacy_session_dir(traces_dir, "session_20260801_100500_000002")

        runner = CliRunner()
        res_empty = runner.invoke(main, ["watch", "--output-dir", str(traces_dir)])
        assert res_empty.exit_code == 0, res_empty.output
        assert "2 legacy JSON session folders" in res_empty.output
        assert f"lli import {traces_dir}" in res_empty.output

        _seed_visible_session(traces_dir / "lli.db")
        res_seeded = runner.invoke(main, ["watch", "--output-dir", str(traces_dir)])
        assert res_seeded.exit_code == 0, res_seeded.output
        assert "lli import" not in res_seeded.output


class TestResplitImportTip:
    """Tests for `lli resplit` SQLite import reminder."""

    def test_resplit_prints_import_tip_when_sessions_created(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        raw_log = tmp_path / "capture.jsonl"
        out_dir = tmp_path / "resplit out"
        raw_log.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "type": "request",
                            "id": "req-1",
                            "timestamp": "2026-12-08T12:00:00+00:00",
                            "method": "POST",
                            "url": "https://api.anthropic.com/v1/messages",
                            "headers": {"X-Claude-Code-Session-Id": "claude-1"},
                            "body": {
                                "model": "claude-sonnet-4-5",
                                "messages": [{"role": "user", "content": "hi"}],
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "type": "response",
                            "request_id": "req-1",
                            "timestamp": "2026-12-08T12:00:01+00:00",
                            "status_code": 200,
                            "latency_ms": 100.0,
                            "body": {"content": [{"type": "text", "text": "hello"}]},
                        }
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["resplit", "--input", str(raw_log), "--output-dir", str(out_dir)],
        )

        assert result.exit_code == 0, result.output
        assert "Sessions saved under:" in result.output
        assert f"lli import {shlex.quote(str(out_dir))}" in result.output
        assert "lli.db" in result.output
        assert "lli stats" in result.output

    def test_resplit_omits_import_tip_when_zero_sessions_created(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        raw_log = tmp_path / "empty_capture.jsonl"
        out_dir = tmp_path / "resplit_empty"
        raw_log.write_text(
            json.dumps({"_meta_type": "session_start", "session_id": "ignored"}) + "\n",
            encoding="utf-8",
        )

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["resplit", "--input", str(raw_log), "--output-dir", str(out_dir)],
        )

        assert result.exit_code == 0, result.output
        assert "Sessions saved under:" in result.output
        assert "lli import" not in result.output
