from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import lli.server
from lli.cli import _warn_legacy_sessions_if_empty, console, main
from lli.config import get_default_lli_dir, get_default_trace_dir, load_config
from lli.db import TraceStore, resolve_db_path
from lli.server import StaticTracesProvider
from lli.watch import AutoSessionManager, WatchManager


def _isolate_home_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg_config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg_cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    for var in (
        "LLI_PROXY_HOST",
        "LLI_PROXY_PORT",
        "LLI_UPSTREAM_CA_CERT",
        "LLI_NO_PROXY",
        "LLI_INCLUDE_PATTERNS",
        "LLI_DB_PATH",
        "LLI_SAVE_RAW_CHUNKS",
        "LLI_CAPTURE_IDLE",
        "LLI_OUTPUT_FILE",
        "LLI_LOG_LEVEL",
        "LLI_SESSION_MODE",
    ):
        monkeypatch.delenv(var, raising=False)
    return fake_home


def _create_legacy_session(parent: Path, name: str = "session_20260801_100000_000001") -> None:
    session_dir = parent / name
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "session_meta.json").write_text(
        json.dumps({"session_id": name, "started_at": "2026-08-01T10:00:00Z"}),
        encoding="utf-8",
    )


class TestDefaultHomeLliDir:
    """Tests for unified ~/.lli database and config discovery across platforms."""

    @pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
    def test_default_trace_dir_uses_home_lli_even_with_cwd_traces(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        platform: str,
    ) -> None:
        fake_home = _isolate_home_and_env(tmp_path, monkeypatch)
        (tmp_path / "traces").mkdir()
        monkeypatch.setattr("lli.config.sys.platform", platform)

        expected = fake_home / ".lli"
        assert get_default_lli_dir() == expected
        assert get_default_trace_dir() == expected
        assert resolve_db_path() == expected / "lli.db"

    def test_resolve_db_path_expands_tilde_and_respects_overrides(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_home = _isolate_home_and_env(tmp_path, monkeypatch)

        assert resolve_db_path(db_path="~/.lli/custom.db") == fake_home / ".lli" / "custom.db"
        assert resolve_db_path(output_dir="~/alt-traces") == fake_home / "alt-traces" / "lli.db"

        custom_db = tmp_path / "explicit" / "override.db"
        assert resolve_db_path(output_dir=tmp_path / "ignored", db_path=custom_db) == custom_db

    def test_load_config_precedence_with_home_lli(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_home = _isolate_home_and_env(tmp_path, monkeypatch)

        xdg_cfg_dir = tmp_path / "xdg_config" / "lli"
        xdg_cfg_dir.mkdir(parents=True)
        (xdg_cfg_dir / "config.toml").write_text("[proxy]\nport = 7001\n", encoding="utf-8")

        # 1) Falls back to XDG when neither ./lli.* nor ~/.lli/config.* exists
        assert load_config().proxy.port == 7001

        # 2) ~/.lli/config.* overrides XDG config
        lli_dir = fake_home / ".lli"
        lli_dir.mkdir(parents=True)
        (lli_dir / "config.yaml").write_text("proxy:\n  port: 7002\n", encoding="utf-8")
        assert load_config().proxy.port == 7002

        (lli_dir / "config.toml").write_text("[proxy]\nport = 7003\n", encoding="utf-8")
        assert load_config().proxy.port == 7003

        # 3) ./lli.toml overrides ~/.lli/config.*
        (tmp_path / "lli.toml").write_text("[proxy]\nport = 7004\n", encoding="utf-8")
        assert load_config().proxy.port == 7004

        # 4) Explicit config path overrides ./lli.toml
        explicit_cfg = tmp_path / "explicit.toml"
        explicit_cfg.write_text("[proxy]\nport = 7005\n", encoding="utf-8")
        assert load_config(explicit_cfg).proxy.port == 7005

        # 5) Env var overrides loaded config file
        monkeypatch.setenv("LLI_PROXY_PORT", "7006")
        assert load_config(explicit_cfg).proxy.port == 7006

    def test_cwd_traces_migration_hint_with_default_home_db(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_home = _isolate_home_and_env(tmp_path, monkeypatch)
        monkeypatch.setattr("lli.cli._is_port_in_use", lambda host, port: False)

        served_dbs: list[Path] = []

        def _fake_run_server(provider: Any, host: str, port: int) -> None:
            served_dbs.append(provider.db_path)

        monkeypatch.setattr(lli.server, "run_server", _fake_run_server)

        cwd_traces = tmp_path / "traces"
        _create_legacy_session(cwd_traces, "session_20260801_100000_000001")
        default_db = fake_home / ".lli" / "lli.db"

        runner = CliRunner()
        res = runner.invoke(main, ["serve"])
        assert res.exit_code == 0, res.output
        assert served_dbs == [default_db]
        assert not (cwd_traces / "lli.db").exists()
        assert "1 legacy JSON session folder" in res.output
        assert (
            f"lli import {shlex.quote(str(cwd_traces))} --db {shlex.quote(str(default_db))}"
            in res.output
        )

        # Custom --output-dir must NOT scan CWD ./traces
        custom_dir = tmp_path / "custom_empty"
        custom_dir.mkdir()
        store = TraceStore(custom_dir / "lli.db")
        try:
            with console.capture() as cap:
                _warn_legacy_sessions_if_empty(custom_dir, store)
            assert cap.get() == ""
        finally:
            store.close()

        # Once ~/.lli/lli.db has a session, serve stops warning about ./traces
        store = TraceStore(default_db)
        try:
            store.create_session("s1", started_at="2026-12-09T00:00:00Z")
            store.finish_session("s1")
        finally:
            store.close()

        res_after = runner.invoke(main, ["serve"])
        assert res_after.exit_code == 0, res_after.output
        assert "lli import" not in res_after.output

    def test_tilde_output_dir_consistent_across_managers_and_cli(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_home = _isolate_home_and_env(tmp_path, monkeypatch)

        watch_mgr = WatchManager(output_dir="~/manual_caps")
        assert watch_mgr.output_dir == fake_home / "manual_caps"
        assert watch_mgr.db_path == fake_home / "manual_caps" / "lli.db"

        auto_mgr = AutoSessionManager(output_dir="~/auto_caps")
        assert auto_mgr.output_dir == fake_home / "auto_caps"
        assert auto_mgr.db_path == fake_home / "auto_caps" / "lli.db"

        provider = StaticTracesProvider(output_dir="~/serve_caps")
        try:
            assert provider.output_dir == fake_home / "serve_caps"
            assert provider.db_path == fake_home / "serve_caps" / "lli.db"
        finally:
            provider.close()

        assert not (tmp_path / "~").exists()

        tilde_legacy = fake_home / "tilde_legacy"
        _create_legacy_session(tilde_legacy, "session_20260801_100000_000001")
        monkeypatch.setattr("lli.cli._is_port_in_use", lambda host, port: False)

        served_dbs: list[Path] = []

        def _fake_run_server(srv_provider: Any, host: str, port: int) -> None:
            served_dbs.append(srv_provider.db_path)

        monkeypatch.setattr(lli.server, "run_server", _fake_run_server)

        runner = CliRunner()
        res = runner.invoke(main, ["serve", "-o", "~/tilde_legacy"])
        assert res.exit_code == 0, res.output
        assert served_dbs == [tilde_legacy / "lli.db"]
        assert not (tmp_path / "~").exists()
        assert "1 legacy JSON session folder" in res.output
        assert str(tilde_legacy) in res.output

        home_cfg = fake_home / "my_cfg.toml"
        home_cfg.write_text("[proxy]\nport = 7788\n", encoding="utf-8")
        assert load_config("~/my_cfg.toml").proxy.port == 7788
