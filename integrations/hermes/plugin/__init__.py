"""Hermes Agent plugin entry point for llm-inspector."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from typing import Any, cast

from . import recorder as _rec

logger = logging.getLogger("llm-inspector")
_PLUGIN_MARKER = _rec.PLUGIN_ID
_recorder: _rec.Recorder | None = None


def get_recorder() -> _rec.Recorder | None:
    """Return the active in-process Recorder instance, if registered."""
    return _recorder


def _connect_factory() -> Callable[[], sqlite3.Connection]:
    from plugins.plugin_storage import plugin_db

    def connect() -> sqlite3.Connection:
        conn = cast(sqlite3.Connection, plugin_db(_rec.PLUGIN_ID))
        conn.execute("PRAGMA busy_timeout=3000")
        return conn

    return connect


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
    if _recorder is not None:
        try:
            _recorder.close(timeout=1.0)
        except Exception:
            pass

    cfg = _read_config(ctx)
    _recorder = _rec.Recorder(
        _connect_factory(),
        config=cfg,
        config_refresh=lambda: _read_config(ctx),
    )
    _recorder.start()

    ctx.register_hook("pre_api_request", _recorder.on_pre_api_request)
    ctx.register_hook("post_api_request", _recorder.on_post_api_request)
    ctx.register_hook("api_request_error", _recorder.on_api_request_error)
    ctx.register_hook("pre_auxiliary_call", _recorder.on_pre_auxiliary_call)
    ctx.register_hook("post_auxiliary_call", _recorder.on_post_auxiliary_call)

    logger.info(
        "llm-inspector recording (retention=%dd, max_rows=%d, aux=%s)",
        cfg["retention_days"],
        cfg["max_rows"],
        cfg["record_auxiliary"],
    )
