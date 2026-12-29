"""Watchdog-based hot-reloading for LLI configuration files."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from lli.config import LLIConfig, load_config
from lli.filters import URLFilter
from lli.logger import get_logger

_RESTART_ONLY_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("proxy", "host", "proxy.host"),
    ("proxy", "port", "proxy.port"),
    ("storage", "db_path", "storage.db_path"),
    ("session", "mode", "session.mode"),
    ("logging", "log_file", "logging.log_file"),
    ("logging", "format", "logging.format"),
)


def diff_configs(old: LLIConfig, new: LLIConfig) -> tuple[list[str], list[str]]:
    """
    Compare two LLIConfig instances and classify changes.

    Returns:
        Tuple of ``(updated_sections, restart_required_fields)``.
    """
    updated: list[str] = []
    restart_required: list[str] = []

    if old.filter != new.filter:
        updated.append("filter")
    if old.masking != new.masking:
        updated.append("masking")
    if old.logging.level != new.logging.level:
        updated.append("logging")

    if (
        old.storage.save_raw_chunks != new.storage.save_raw_chunks
        or old.storage.capture_idle != new.storage.capture_idle
    ):
        updated.append("storage")

    if (
        old.session.idle_timeout_seconds != new.session.idle_timeout_seconds
        or old.session.fallback != new.session.fallback
        or old.session.fallback_idle_seconds != new.session.fallback_idle_seconds
        or old.session.enable_builtin_rules != new.session.enable_builtin_rules
        or old.session.enable_wildcard_header != new.session.enable_wildcard_header
        or old.session.rules != new.session.rules
    ):
        updated.append("session")

    if (
        old.proxy.ssl_insecure != new.proxy.ssl_insecure
        or old.proxy.no_proxy != new.proxy.no_proxy
        or old.proxy.upstream_ca_cert != new.proxy.upstream_ca_cert
    ):
        updated.append("proxy")

    for section, attr, label in _RESTART_ONLY_FIELDS:
        if getattr(getattr(old, section), attr) != getattr(getattr(new, section), attr):
            restart_required.append(label)

    return updated, restart_required


def _safe_resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _abs_path(path: Path) -> Path:
    return Path(os.path.abspath(str(path)))


def _file_signature(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
        return (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


class _ConfigFileEventHandler(FileSystemEventHandler):
    """Watchdog event handler matching a config file path and its resolved symlink target."""

    def __init__(self, target_path: Path, on_change: Callable[[], None]) -> None:
        super().__init__()
        self._raw_target = _abs_path(target_path)
        self._resolved_target = _safe_resolve(target_path)
        self._on_change = on_change

    def _matches(self, raw_path: str | bytes) -> bool:
        path_str = (
            raw_path.decode("utf-8", errors="replace")
            if isinstance(raw_path, bytes)
            else raw_path
        )
        candidate = Path(path_str)
        return (
            _abs_path(candidate) == self._raw_target
            or _safe_resolve(candidate) == self._resolved_target
        )

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory and self._matches(event.src_path):
            self._on_change()

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory and self._matches(event.src_path):
            self._on_change()

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory and (
            self._matches(event.dest_path) or self._matches(event.src_path)
        ):
            self._on_change()


class ConfigReloader:
    """
    Watches a configuration file with watchdog and triggers debounced hot reloads.

    Preserves the previous valid configuration whenever parsing, validation, or
    application fails, serializes reloads so older updates cannot overwrite newer
    ones, watches both symlink and target directories, and deduplicates repeated
    error notifications for the same broken file state.
    """

    def __init__(
        self,
        config_path: Path,
        initial_config: LLIConfig,
        on_reload: Callable[[LLIConfig, list[str], list[str]], None],
        *,
        apply_overrides: Callable[[LLIConfig], LLIConfig] | None = None,
        on_error: Callable[[Path, Exception], None] | None = None,
        debounce_seconds: float = 0.2,
    ) -> None:
        self.config_path = config_path.expanduser()
        self._current_config = initial_config.model_copy(deep=True)
        self._on_reload = on_reload
        self._apply_overrides = apply_overrides
        self._on_error = on_error
        self._debounce_seconds = max(0.0, debounce_seconds)
        self._logger = get_logger()

        self._lock = threading.Lock()
        self._reload_lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._observer: Observer | None = None  # type: ignore[valid-type]
        self._last_error_key: tuple[tuple[int, int] | None, str] | None = None
        self._stopped = False

    def _watch_directories(self) -> list[Path]:
        candidates = [self.config_path.parent, _safe_resolve(self.config_path).parent]
        seen: set[Path] = set()
        watch_dirs: list[Path] = []
        for candidate in candidates:
            if not candidate.is_dir():
                continue
            resolved = _safe_resolve(candidate)
            if resolved in seen:
                continue
            seen.add(resolved)
            watch_dirs.append(candidate)
        return watch_dirs

    def start(self) -> bool:
        """Start watching the config file directory (and symlink target directory)."""
        watch_dirs = self._watch_directories()
        if not watch_dirs:
            self._logger.debug(
                "Config directory does not exist, skipping watcher: %s",
                self.config_path.parent,
            )
            return False

        handler = _ConfigFileEventHandler(self.config_path, self._schedule_reload)
        observer = Observer()
        for watch_dir in watch_dirs:
            observer.schedule(handler, str(watch_dir), recursive=False)
        observer.daemon = True
        observer.start()
        with self._lock:
            self._observer = observer
            self._stopped = False
        self._logger.debug("Watching config file for changes: %s", self.config_path)
        return True

    def stop(self) -> None:
        """Stop the observer and cancel any pending debounced reload."""
        with self._lock:
            self._stopped = True
            timer = self._timer
            self._timer = None
            observer = self._observer
            self._observer = None

        if timer is not None:
            timer.cancel()
        if observer is not None:
            observer.stop()
            observer.join(timeout=2.0)

    def _schedule_reload(self) -> None:
        with self._lock:
            if self._stopped:
                return
            if self._timer is not None:
                self._timer.cancel()
            timer = threading.Timer(self._debounce_seconds, self.reload_now)
            timer.daemon = True
            self._timer = timer
            timer.start()

    def _report_error(self, sig: tuple[int, int] | None, exc: Exception) -> None:
        error_key = (sig, str(exc))
        with self._lock:
            if self._last_error_key == error_key:
                return
            self._last_error_key = error_key
        if self._on_error is not None:
            self._on_error(self.config_path, exc)
        else:
            self._logger.warning(
                "Failed to reload %s: %s (keeping previous config)",
                self.config_path,
                exc,
            )

    def reload_now(self) -> bool:
        """
        Reload configuration immediately (serialized across concurrent triggers).

        Returns:
            True if valid changes were applied, False if unchanged or failed.
        """
        with self._reload_lock:
            if not self.config_path.exists():
                return False

            sig = _file_signature(self.config_path)
            try:
                new_config = load_config(self.config_path)
                if self._apply_overrides is not None:
                    new_config = self._apply_overrides(new_config)
                # Validate regex compilation before mutating any running component.
                URLFilter(new_config.filter)
            except Exception as exc:
                self._report_error(sig, exc)
                return False

            with self._lock:
                old_config = self._current_config
                updated, restart_required = diff_configs(old_config, new_config)
                if not updated and not restart_required:
                    self._last_error_key = None
                    return False

            try:
                self._on_reload(new_config, updated, restart_required)
            except Exception as exc:
                self._report_error(sig, exc)
                return False

            # Only advance snapshot after _on_reload succeeds; keep previous values
            # for restart-only fields so subsequent reloads continue reporting drift.
            committed = new_config.model_copy(deep=True)
            for section, attr, label in _RESTART_ONLY_FIELDS:
                if label in restart_required:
                    setattr(
                        getattr(committed, section),
                        attr,
                        getattr(getattr(old_config, section), attr),
                    )
            with self._lock:
                self._last_error_key = None
                self._current_config = committed
            return True
