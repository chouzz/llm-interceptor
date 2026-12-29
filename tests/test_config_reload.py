"""Tests for watchdog-based configuration hot-reloading."""

from __future__ import annotations

import threading
from pathlib import Path

from lli.capture.auto import AutoSessionManager
from lli.config import LLIConfig, MaskingConfig, SessionConfig, SessionRuleConfig, load_config
from lli.config_reload import ConfigReloader, diff_configs
from lli.filters import URLFilter
from lli.proxy import WatchAddon
from lli.session_resolver import SessionResolver


def test_diff_configs_classifies_reloadable_and_restart_required() -> None:
    old = LLIConfig()
    new = old.model_copy(deep=True)
    new.filter.include_globs.append("*example.com*")
    new.masking.mask_pattern = "[REDACTED]"
    new.logging.level = "DEBUG"
    new.logging.log_file = "/tmp/lli.log"
    new.logging.format = "%(message)s"
    new.storage.save_raw_chunks = True
    new.storage.db_path = "/tmp/other.db"
    new.session.idle_timeout_seconds = 60
    new.session.mode = "manual"
    new.proxy.ssl_insecure = True
    new.proxy.port = 9999

    updated, restart_required = diff_configs(old, new)

    assert updated == ["filter", "masking", "logging", "storage", "session", "proxy"]
    assert restart_required == [
        "proxy.port",
        "storage.db_path",
        "session.mode",
        "logging.log_file",
        "logging.format",
    ]


def test_config_reloader_applies_overrides_and_keeps_old_on_error(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        """
[filter]
include_globs = ["*initial.example.com*"]

[logging]
level = "INFO"
""".strip(),
        encoding="utf-8",
    )

    def apply_overrides(cfg: LLIConfig) -> LLIConfig:
        cfg.filter.include_globs.append("*cli.example.com*")
        return cfg

    initial = apply_overrides(load_config(cfg_path))
    reloads: list[tuple[LLIConfig, list[str], list[str]]] = []
    errors: list[Exception] = []

    reloader = ConfigReloader(
        cfg_path,
        initial,
        lambda cfg, upd, rst: reloads.append((cfg, upd, rst)),
        apply_overrides=apply_overrides,
        on_error=lambda _path, exc: errors.append(exc),
    )

    # Unchanged file triggers no reload
    assert reloader.reload_now() is False
    assert reloads == []

    # Valid update preserves CLI override
    cfg_path.write_text(
        """
[filter]
include_globs = ["*updated.example.com*"]

[logging]
level = "DEBUG"
""".strip(),
        encoding="utf-8",
    )
    assert reloader.reload_now() is True
    assert len(reloads) == 1
    new_cfg, updated, restart = reloads[0]
    assert updated == ["filter", "logging"]
    assert restart == []
    assert new_cfg.filter.include_globs == ["*updated.example.com*", "*cli.example.com*"]

    # Broken TOML is reported once and does not emit a reload
    cfg_path.write_text("[filter\ninvalid = ", encoding="utf-8")
    assert reloader.reload_now() is False
    assert reloader.reload_now() is False  # deduplicated
    assert len(errors) == 1
    assert len(reloads) == 1


def test_config_reloader_watchdog_detects_atomic_save(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text('[logging]\nlevel = "INFO"\n', encoding="utf-8")
    initial = load_config(cfg_path)

    event = threading.Event()
    received: list[list[str]] = []

    reloader = ConfigReloader(
        cfg_path,
        initial,
        lambda _cfg, upd, _rst: (received.append(upd), event.set()),
        debounce_seconds=0.05,
    )
    assert reloader.start() is True
    try:
        tmp_file = tmp_path / ".config.toml.tmp"
        tmp_file.write_text('[logging]\nlevel = "DEBUG"\n', encoding="utf-8")
        tmp_file.replace(cfg_path)

        assert event.wait(timeout=3.0), "watchdog did not detect atomic config replacement"
        assert received == [["logging"]]
    finally:
        reloader.stop()


def test_session_resolver_update_config_preserves_response_chains() -> None:
    resolver = SessionResolver(SessionConfig())
    first = resolver.resolve(
        "https://api.openai.com/v1/responses",
        {"user-agent": "my-agent"},
        {"input": "hello"},
    )
    assert first is not None
    resolver.record_response({"id": "resp_123"}, first)

    updated = SessionConfig(
        rules=[SessionRuleConfig(name="custom", header="X-Custom-Session")],
        fallback_idle_seconds=42,
    )
    resolver.update_config(updated)

    # Response chain from before reload is preserved
    chained = resolver.resolve(
        "https://api.openai.com/v1/responses",
        {"user-agent": "my-agent"},
        {"previous_response_id": "resp_123"},
    )
    assert chained is not None
    assert chained.canonical_key == first.canonical_key

    # New custom rule takes effect immediately
    matched = resolver.resolve(
        "https://api.openai.com/v1/responses",
        {"X-Custom-Session": "sess-99"},
        {"input": "hi"},
    )
    assert matched is not None
    assert matched.agent == "custom"
    assert matched.external_session_id == "sess-99"


def test_watch_addon_and_auto_manager_update_runtime_config(tmp_path: Path) -> None:
    cfg = LLIConfig()
    manager = AutoSessionManager(output_dir=tmp_path, session_config=cfg.session)
    addon = WatchAddon(cfg, manager, URLFilter(cfg.filter))

    assert addon.url_filter.should_capture("https://custom.llm.local/v1/chat") is False
    assert manager.save_raw_chunks is False
    assert manager.capture_idle is False

    new_cfg = cfg.model_copy(deep=True)
    new_cfg.filter.include_globs = ["*custom.llm.local*"]
    new_cfg.masking = MaskingConfig(mask_pattern="[HIDE]")
    addon.update_config(new_cfg)
    manager.update_runtime_config(
        session_config=SessionConfig(idle_timeout_seconds=120),
        masking_config=new_cfg.masking,
        save_raw_chunks=True,
        capture_idle=True,
    )

    assert addon.url_filter.should_capture("https://custom.llm.local/v1/chat") is True
    assert addon.masking_config.mask_pattern == "[HIDE]"
    assert manager.masking_config is not None
    assert manager.masking_config.mask_pattern == "[HIDE]"
    assert manager.save_raw_chunks is True
    assert manager.capture_idle is True
    assert manager.session_config.idle_timeout_seconds == 120


def test_failed_reload_does_not_hide_unapplied_settings(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("[session]\nidle_timeout_seconds = 300\n", encoding="utf-8")
    initial = load_config(cfg_path)

    reloads: list[list[str]] = []
    errors: list[Exception] = []

    reloader = ConfigReloader(
        cfg_path,
        initial,
        lambda _cfg, upd, _rst: reloads.append(upd),
        on_error=lambda _path, exc: errors.append(exc),
    )

    # Invalid regex + valid session timeout should fail without advancing snapshot
    cfg_path.write_text(
        """
[filter]
include_patterns = ["[unclosed"]

[session]
idle_timeout_seconds = 45
""".strip(),
        encoding="utf-8",
    )
    assert reloader.reload_now() is False
    assert len(errors) == 1
    assert reloads == []

    # Fix only the regex; both filter and session must still be reported
    cfg_path.write_text(
        """
[filter]
include_patterns = [".*example\\\\.com.*"]

[session]
idle_timeout_seconds = 45
""".strip(),
        encoding="utf-8",
    )
    assert reloader.reload_now() is True
    assert reloads == [["filter", "session"]]


def test_reloader_callback_failure_keeps_previous_snapshot(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text('[logging]\nlevel = "INFO"\n', encoding="utf-8")
    initial = load_config(cfg_path)

    should_fail = True
    reloads: list[list[str]] = []
    errors: list[Exception] = []

    def on_reload(_cfg: LLIConfig, upd: list[str], _rst: list[str]) -> None:
        if should_fail:
            raise RuntimeError("boom")
        reloads.append(upd)

    reloader = ConfigReloader(
        cfg_path,
        initial,
        on_reload,
        on_error=lambda _path, exc: errors.append(exc),
    )

    cfg_path.write_text('[logging]\nlevel = "DEBUG"\n', encoding="utf-8")
    assert reloader.reload_now() is False
    assert len(errors) == 1
    assert reloads == []

    should_fail = False
    assert reloader.reload_now() is True
    assert reloads == [["logging"]]


def test_reloader_serializes_concurrent_reloads(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text('[logging]\nlevel = "INFO"\n', encoding="utf-8")
    initial = load_config(cfg_path)

    active = 0
    max_active = 0
    guard = threading.Lock()
    entered_first = threading.Event()
    release_first = threading.Event()

    def on_reload(_cfg: LLIConfig, _upd: list[str], _rst: list[str]) -> None:
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
        entered_first.set()
        release_first.wait(timeout=2.0)
        with guard:
            active -= 1

    reloader = ConfigReloader(cfg_path, initial, on_reload)
    cfg_path.write_text('[logging]\nlevel = "DEBUG"\n', encoding="utf-8")

    t1 = threading.Thread(target=reloader.reload_now)
    t1.start()
    assert entered_first.wait(timeout=2.0)

    cfg_path.write_text('[logging]\nlevel = "WARNING"\n', encoding="utf-8")
    t2 = threading.Thread(target=reloader.reload_now)
    t2.start()
    release_first.set()
    t1.join(timeout=2.0)
    t2.join(timeout=2.0)

    assert max_active == 1


def test_config_reloader_watches_symlink_target_directory(tmp_path: Path) -> None:
    target_dir = tmp_path / "real"
    link_dir = tmp_path / "link"
    target_dir.mkdir()
    link_dir.mkdir()

    real_cfg = target_dir / "config.toml"
    real_cfg.write_text('[logging]\nlevel = "INFO"\n', encoding="utf-8")
    link_cfg = link_dir / "config.toml"
    link_cfg.symlink_to(real_cfg)

    event = threading.Event()
    received: list[list[str]] = []

    reloader = ConfigReloader(
        link_cfg,
        load_config(link_cfg),
        lambda _cfg, upd, _rst: (received.append(upd), event.set()),
        debounce_seconds=0.05,
    )
    assert reloader.start() is True
    try:
        tmp_file = target_dir / ".config.toml.tmp"
        tmp_file.write_text('[logging]\nlevel = "DEBUG"\n', encoding="utf-8")
        tmp_file.replace(real_cfg)

        assert event.wait(timeout=3.0), "watchdog did not detect symlink target edit"
        assert received == [["logging"]]
    finally:
        reloader.stop()


def test_watch_addon_honors_in_flight_ticket_after_filter_reload() -> None:
    from types import SimpleNamespace

    from lli.capture_sink import CaptureTicket

    recorded: list[str] = []

    class _FakeSink:
        def capture_request(self, *_args: object, **_kwargs: object) -> CaptureTicket:
            return CaptureTicket(request_id="req-1", session_id="sess-1")

        def capture_response(
            self, ticket: CaptureTicket, *_args: object, **_kwargs: object
        ) -> None:
            recorded.append(ticket.request_id)

        def capture_error(self, ticket: CaptureTicket) -> None:
            recorded.append(f"error:{ticket.request_id}")

    cfg = LLIConfig()
    cfg.filter.include_globs = ["*initial.example.com*"]
    addon = WatchAddon(cfg, _FakeSink(), URLFilter(cfg.filter))

    req = SimpleNamespace(
        pretty_url="https://initial.example.com/v1/chat",
        method="POST",
        headers={"content-type": "application/json"},
        content=b'{"messages":[]}',
    )
    resp = SimpleNamespace(
        status_code=200,
        headers={"content-type": "application/json"},
        content=b'{"ok":true}',
    )
    flow = SimpleNamespace(request=req, response=resp)

    addon.request(flow)  # type: ignore[arg-type]
    assert addon.in_flight_count() == 1

    # Reload filter so the in-flight URL no longer matches
    new_cfg = cfg.model_copy(deep=True)
    new_cfg.filter.include_patterns = []
    new_cfg.filter.include_globs = ["*other.example.com*"]
    addon.update_config(new_cfg)

    addon.response(flow)  # type: ignore[arg-type]
    assert addon.in_flight_count() == 0
    assert recorded == ["req-1"]
