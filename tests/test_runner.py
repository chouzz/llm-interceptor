"""Tests for the run wrapper (lli run)."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from lli.config import LLIConfig
from lli.db import DEFAULT_DB_FILENAME, TraceStore
from lli.runner import (
    RunResult,
    build_child_env,
    run_wrapped_command,
    wait_for_drain,
    write_run_metadata,
)
from lli.watch import WatchManager

SESSION_ID_RE = re.compile(r"^session_\d{8}_\d{6}_\d{6}$")


class TestBuildChildEnv:
    """Test child environment construction."""

    def test_proxy_vars_set(self) -> None:
        env = build_child_env(12345, cert_path=Path("/nonexistent"), base_env={})
        assert env["HTTP_PROXY"] == "http://127.0.0.1:12345"
        assert env["HTTPS_PROXY"] == "http://127.0.0.1:12345"
        assert env["http_proxy"] == "http://127.0.0.1:12345"
        assert env["https_proxy"] == "http://127.0.0.1:12345"
        assert "localhost" in env["NO_PROXY"]

    def test_cert_vars_set_when_cert_exists(self, tmp_path: Path) -> None:
        cert = tmp_path / "ca.pem"
        cert.write_text("FAKE CERT", encoding="utf-8")
        env = build_child_env(1, cert_path=cert, base_env={})
        assert env["NODE_EXTRA_CA_CERTS"] == str(cert)
        assert env["SSL_CERT_FILE"] == str(cert)
        assert env["REQUESTS_CA_BUNDLE"] == str(cert)

    def test_cert_vars_absent_when_cert_missing(self, tmp_path: Path) -> None:
        env = build_child_env(1, cert_path=tmp_path / "missing.pem", base_env={})
        assert "NODE_EXTRA_CA_CERTS" not in env
        assert "SSL_CERT_FILE" not in env

    def test_existing_proxy_env_overridden(self) -> None:
        env = build_child_env(
            9999,
            cert_path=Path("/nonexistent"),
            base_env={"HTTPS_PROXY": "http://evil:1"},
        )
        assert env["HTTPS_PROXY"] == "http://127.0.0.1:9999"


class TestWaitForDrain:
    """Test in-flight drain waiting."""

    @pytest.mark.asyncio
    async def test_returns_immediately_when_idle(self) -> None:
        assert await wait_for_drain(lambda: 0, timeout=1.0) is True

    @pytest.mark.asyncio
    async def test_drains_when_count_drops(self) -> None:
        counts = iter([2, 1, 0])
        assert await wait_for_drain(lambda: next(counts), timeout=2.0, poll_interval=0.01) is True

    @pytest.mark.asyncio
    async def test_times_out_when_never_drains(self) -> None:
        assert await wait_for_drain(lambda: 1, timeout=0.05, poll_interval=0.01) is False

    @pytest.mark.asyncio
    async def test_zero_timeout_checks_once(self) -> None:
        assert await wait_for_drain(lambda: 1, timeout=0) is False
        assert await wait_for_drain(lambda: 0, timeout=0) is True


class TestSessionIdFormat:
    """Test collision-proof session/DB naming in WatchManager."""

    def test_session_id_contains_microseconds(self, tmp_path: Path) -> None:
        mgr = WatchManager(output_dir=tmp_path, port=0)
        mgr.initialize()
        try:
            session = mgr.start_recording()
            assert SESSION_ID_RE.match(session.session_id), session.session_id
        finally:
            mgr.shutdown()

    def test_default_db_path_uses_output_dir(self, tmp_path: Path) -> None:
        mgr = WatchManager(output_dir=tmp_path, port=0)
        assert mgr.db_path == tmp_path / DEFAULT_DB_FILENAME


class TestRunWrappedCommand:
    """Integration smoke tests (real proxy + SQLite, no network traffic)."""

    def _run(self, tmp_path: Path, argv: list[str], label: str | None = None) -> RunResult:
        return asyncio.run(
            run_wrapped_command(
                argv,
                config=LLIConfig(),
                label=label,
                output_root=tmp_path,
                drain_timeout=2.0,
            )
        )

    def test_successful_run_produces_session_and_metadata(self, tmp_path: Path) -> None:
        result = self._run(tmp_path, [sys.executable, "-c", "pass"], label="smoke")

        assert result.exit_code == 0
        assert result.interrupted is False
        assert result.proxy_port > 0
        assert result.requests_captured == 0

        assert result.db_path == tmp_path / DEFAULT_DB_FILENAME
        assert result.db_path.is_file()
        assert SESSION_ID_RE.match(result.session_id)

        store = TraceStore(result.db_path)
        try:
            row = store.get_session(result.session_id)
            assert row is not None
            assert row["source"] == "run"
            assert row["capture_mode"] == "run"
            assert row["status"] == "completed"
            assert row["label"] == "smoke"
            assert json.loads(row["command_json"]) == [sys.executable, "-c", "pass"]
            assert row["exit_code"] == 0
            assert row["request_count"] == 0
            assert row["proxy_port"] == result.proxy_port
            assert row["duration_ms"] >= 0
        finally:
            store.close()

    def test_exit_code_propagated(self, tmp_path: Path) -> None:
        result = self._run(tmp_path, [sys.executable, "-c", "import sys; sys.exit(3)"])
        assert result.exit_code == 3

    def test_missing_command_exits_127(self, tmp_path: Path) -> None:
        result = self._run(tmp_path, ["lli-definitely-not-a-command-xyz"])
        assert result.exit_code == 127
        store = TraceStore(result.db_path)
        try:
            row = store.get_session(result.session_id)
            assert row is not None
            assert row["exit_code"] == 127
        finally:
            store.close()

    def test_runs_are_isolated(self, tmp_path: Path) -> None:
        first = self._run(tmp_path, [sys.executable, "-c", "pass"])
        second = self._run(tmp_path, [sys.executable, "-c", "pass"])
        assert first.session_id != second.session_id
        assert first.db_path == second.db_path

        store = TraceStore(first.db_path)
        try:
            assert store.get_session(first.session_id) is not None
            assert store.get_session(second.session_id) is not None
        finally:
            store.close()

    def test_concurrent_runs_do_not_collide(self, tmp_path: Path) -> None:
        """Two runs starting in the same second share lli.db cleanly without lock errors."""

        async def _two_runs() -> tuple[RunResult, RunResult]:
            return await asyncio.gather(
                run_wrapped_command(
                    [sys.executable, "-c", "pass"],
                    config=LLIConfig(),
                    output_root=tmp_path,
                    drain_timeout=2.0,
                ),
                run_wrapped_command(
                    [sys.executable, "-c", "pass"],
                    config=LLIConfig(),
                    output_root=tmp_path,
                    drain_timeout=2.0,
                ),
            )

        first, second = asyncio.run(_two_runs())

        assert first.session_id != second.session_id
        assert first.db_path == second.db_path == tmp_path / DEFAULT_DB_FILENAME

        store = TraceStore(first.db_path)
        try:
            for res in (first, second):
                row = store.get_session(res.session_id)
                assert row is not None
                assert row["exit_code"] == 0
                assert row["source"] == "run"
        finally:
            store.close()


class TestWriteRunMetadata:
    """Test SQLite run metadata persistence."""

    def test_writes_run_metadata_row(self, tmp_path: Path) -> None:
        db_path = tmp_path / DEFAULT_DB_FILENAME
        store = TraceStore(db_path)
        try:
            sid = "session_20260101_120000_123456"
            store.create_session(sid, source="run", capture_mode="run", status="completed")
            result = RunResult(
                command=["claude", "-p", "hi"],
                label="demo",
                session_id=sid,
                db_path=db_path,
                exit_code=0,
                started_at=datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
                ended_at=datetime(2026, 1, 1, 12, 0, 5, tzinfo=timezone.utc),
                requests_captured=7,
                proxy_port=45678,
                drained=True,
            )
            write_run_metadata(store, result)

            row = store.get_session(sid)
            assert row is not None
            assert json.loads(row["command_json"]) == ["claude", "-p", "hi"]
            assert row["label"] == "demo"
            assert row["proxy_port"] == 45678
            assert row["duration_ms"] == 5000
        finally:
            store.close()
