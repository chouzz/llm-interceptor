"""Hermes Agent plugin entry point for llm-interceptor."""

from __future__ import annotations

import logging
from typing import Any

from . import recorder as _rec
from . import storage as _storage

logger = logging.getLogger(_storage.PLUGIN_ID)
_recorder: _rec.Recorder | None = None


def get_recorder() -> _rec.Recorder | None:
    """Return the active in-process Recorder instance, if registered."""
    return _recorder


def _read_config(ctx: Any) -> dict[str, Any]:
    return {
        "retention_days": int(ctx.get_config("retention_days", default=7) or 7),
        "max_rows": int(ctx.get_config("max_rows", default=100000) or 100000),
        "record_auxiliary": bool(ctx.get_config("record_auxiliary", default=False)),
        "statusbar_chip": bool(ctx.get_config("statusbar_chip", default=True)),
    }


def register(ctx: Any) -> None:
    """Register observer hooks and start the background SQLite recorder."""
    global _recorder
    log_path = _storage.configure_plugin_logging()
    if _recorder is not None:
        try:
            _recorder.close(timeout=1.0)
        except Exception:
            logger.debug("failed to close previous recorder on re-register", exc_info=True)

    try:
        cfg = _read_config(ctx)
        _recorder = _rec.Recorder(
            _storage.connect_plugin_db,
            config=cfg,
            config_refresh=lambda: _read_config(ctx),
        )
        _recorder.start()

        ctx.register_hook("pre_api_request", _recorder.on_pre_api_request)
        ctx.register_hook("post_api_request", _recorder.on_post_api_request)
        ctx.register_hook("api_request_error", _recorder.on_api_request_error)
        ctx.register_hook("pre_auxiliary_call", _recorder.on_pre_auxiliary_call)
        ctx.register_hook("post_auxiliary_call", _recorder.on_post_auxiliary_call)

        paths = _storage.resolve_plugin_paths()
        logger.info(
            "%s registered hooks (retention=%dd, max_rows=%d, aux=%s, db=%s, log=%s)",
            _storage.PLUGIN_ID,
            cfg["retention_days"],
            cfg["max_rows"],
            cfg["record_auxiliary"],
            paths.get("db_path") or "custom",
            str(log_path or ""),
        )
    except Exception as exc:
        _storage.record_last_error(f"register: {exc}")
        logger.exception("%s failed during register()", _storage.PLUGIN_ID)
        raise
