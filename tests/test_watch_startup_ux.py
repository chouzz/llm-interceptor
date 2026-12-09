from __future__ import annotations

import threading
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from click.testing import CliRunner

import lli.proxy
import lli.server
from lli.cli import main


def _setup_watch_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    port_in_use: bool = False,
    wait_for_server: bool = True,
    manual_mode: bool = False,
) -> dict[str, list[Any]]:
    """Isolate environment and mock watch runtime threads for CLI startup tests."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg_config"))
    for var in (
        "LLI_DB_PATH",
        "LLI_SESSION_MODE",
        "LLI_PROXY_PORT",
        "LLI_NO_PROXY",
        "LLI_INCLUDE_PATTERNS",
        "LLI_LOG_LEVEL",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setattr("lli.cli.get_cert_info", lambda: {"exists": True})

    proxy_started = threading.Event()
    server_started = threading.Event()
    port_checks: list[tuple[str, int]] = []
    server_calls: list[tuple[str, int]] = []
    proxy_configs: list[Any] = []

    def _fake_is_port_in_use(host: str, port: int) -> bool:
        port_checks.append((host, port))
        return port_in_use

    def _fake_create_watch_master(config: Any, watch_manager: Any) -> tuple[MagicMock, MagicMock]:
        proxy_configs.append(config)
        master = MagicMock()
        master.run = AsyncMock(return_value=None)
        proxy_started.set()
        return master, MagicMock()

    def _fake_run_server(provider: Any, host: str = "127.0.0.1", port: int = 48080) -> None:
        server_calls.append((host, port))
        server_started.set()

    def _wait_ready(watch_manager: Any, stop_event: threading.Event) -> None:
        assert proxy_started.wait(timeout=5.0)
        if wait_for_server:
            assert server_started.wait(timeout=5.0)

    monkeypatch.setattr(lli.proxy, "create_watch_master", _fake_create_watch_master)
    monkeypatch.setattr(lli.server, "run_server", _fake_run_server)
    monkeypatch.setattr("lli.cli._is_port_in_use", _fake_is_port_in_use)
    if manual_mode:
        monkeypatch.setattr("lli.cli._run_watch_loop", _wait_ready)
    else:
        monkeypatch.setattr("lli.cli._run_auto_watch_loop", _wait_ready)

    return {
        "port_checks": port_checks,
        "server_calls": server_calls,
        "proxy_configs": proxy_configs,
    }


class TestWatchStartupUX:
    """Tests for `lli watch` startup banner, `--no-ui`, `--debug`, and `--lan`."""

    def test_watch_help_documents_ui_and_no_ui_flag(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["watch", "--help"])
        assert result.exit_code == 0, result.output
        assert "--ui / --no-ui" in result.output

    def test_watch_no_ui_skips_ui_server_and_prints_hint(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        state = _setup_watch_env(tmp_path, monkeypatch, wait_for_server=False)

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["watch", "--no-ui", "--output-dir", str(tmp_path / "traces")],
        )

        assert result.exit_code == 0, result.output
        assert state["port_checks"] == []
        assert state["server_calls"] == []

        assert "1. Web UI (Browser" in result.output
        assert "Disabled (--no-ui)" in result.output
        assert "lli serve" in result.output
        assert "http://127.0.0.1:48080" not in result.output

        assert "2. LLM Proxy" in result.output
        assert "Listen: http://127.0.0.1:9090" in result.output
        assert "export HTTP_PROXY=http://127.0.0.1:9090" in result.output
        assert "export HTTPS_PROXY=http://127.0.0.1:9090" in result.output
        assert "export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem" in result.output

    def test_watch_default_separates_ui_and_proxy_and_hides_filter_patterns(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        state = _setup_watch_env(tmp_path, monkeypatch, wait_for_server=True)

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["watch", "--output-dir", str(tmp_path / "traces")],
        )

        assert result.exit_code == 0, result.output
        assert state["port_checks"] == [("127.0.0.1", 48080)]
        assert state["server_calls"] == [("127.0.0.1", 48080)]

        # Consolidated single panel with role-labeled sections
        assert "LLI Watch Mode" in result.output
        assert "Web UI Available" not in result.output
        assert "1. Web UI (Browser" in result.output
        assert "http://127.0.0.1:48080" in result.output
        assert "2. LLM Proxy" in result.output
        assert "Listen: http://127.0.0.1:9090" in result.output
        assert "fallback: conversation_prefix" in result.output
        assert (
            "Run in another terminal before starting "
            "Claude Code / Codex / Agy or other coding agent:" in result.output
        )
        assert "export HTTP_PROXY=http://127.0.0.1:9090" in result.output
        assert "export HTTPS_PROXY=http://127.0.0.1:9090" in result.output

        # Compact filter summary instead of verbose pattern list
        assert "URL Filters:" in result.output
        assert "pass --debug to list patterns" in result.output
        assert "URL Filter Rules:" not in result.output
        assert "api.anthropic.com" not in result.output

    def test_watch_debug_expands_url_filter_rules(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _setup_watch_env(tmp_path, monkeypatch, wait_for_server=True)

        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "watch",
                "--debug",
                "--include",
                "*custom[0-9].example.com*",
                "--exclude",
                "*health[1].example.com*",
                "--output-dir",
                str(tmp_path / "traces"),
            ],
        )

        assert result.exit_code == 0, result.output
        assert "URL Filter Rules:" in result.output
        assert "api.anthropic.com" in result.output
        assert "*custom[0-9].example.com*" in result.output
        assert "*health[1].example.com*" in result.output
        assert "export NO_PROXY=" in result.output
        assert "pass --debug to list patterns" not in result.output

    def test_watch_ui_port_in_use_shows_reusing_hint_without_duplicate_server(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        state = _setup_watch_env(
            tmp_path,
            monkeypatch,
            port_in_use=True,
            wait_for_server=False,
        )

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["watch", "--output-dir", str(tmp_path / "traces")],
        )

        assert result.exit_code == 0, result.output
        assert state["port_checks"] == [("127.0.0.1", 48080)]
        assert state["server_calls"] == []

        assert "Web UI Already Running" not in result.output
        assert "http://127.0.0.1:48080" in result.output
        assert "port already in use; reusing running UI" in result.output
        assert "--no-ui" in result.output

    def test_watch_lan_uses_detected_lan_ip_for_proxy_urls(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        state = _setup_watch_env(tmp_path, monkeypatch, wait_for_server=True)
        monkeypatch.setattr("lli.cli.detect_primary_ipv4", lambda: "192.168.1.42")

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["watch", "--lan", "--output-dir", str(tmp_path / "traces")],
        )

        assert result.exit_code == 0, result.output
        assert state["proxy_configs"][0].proxy.host == "0.0.0.0"
        assert "Listen: http://192.168.1.42:9090" in result.output
        assert "export HTTP_PROXY=http://192.168.1.42:9090" in result.output
        assert "export HTTPS_PROXY=http://192.168.1.42:9090" in result.output
        # Web UI remains bound to localhost unless --ui-host is specified
        assert "http://127.0.0.1:48080" in result.output

    def test_watch_manual_mode_and_bracketed_paths_render_safely(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _setup_watch_env(
            tmp_path,
            monkeypatch,
            wait_for_server=False,
            manual_mode=True,
        )
        bracket_dir = tmp_path / "my[traces]"

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["watch", "--manual", "--no-ui", "--output-dir", str(bracket_dir)],
        )

        assert result.exit_code == 0, result.output
        assert "Manual Interactive Capture" in result.output
        assert "Mode:   manual (Enter to start/stop session, Esc to cancel)" in result.output
        assert "my[traces]" in result.output

    def test_watch_defaults_to_home_lli_db_even_when_cwd_traces_exists(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _setup_watch_env(tmp_path, monkeypatch, wait_for_server=False)
        (tmp_path / "traces").mkdir()
        expected_db = tmp_path / "home" / ".lli" / "lli.db"

        runner = CliRunner()
        result = runner.invoke(main, ["watch", "--no-ui"])

        assert result.exit_code == 0, result.output
        assert str(expected_db) in result.output
        assert expected_db.exists()
        assert not (tmp_path / "traces" / "lli.db").exists()
