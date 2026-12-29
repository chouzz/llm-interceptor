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
    new.storage.save_raw_chunks = True
    new.storage.db_path = "/tmp/other.db"
    new.session.idle_timeout_seconds = 60
    new.session.mode = "manual"
    new.proxy.ssl_insecure = True
    new.proxy.port = 9999

    updated, restart_required = diff_configs(old, new)

    assert updated == ["filter", "masking", "logging", "storage", "session", "proxy"]
    assert restart_required == ["storage.db_path", "session.mode", "proxy.port"]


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
