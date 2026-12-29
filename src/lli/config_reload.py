"""Watchdog-based hot-reloading for LLI configuration files."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from lli.config import LLIConfig, load_config
from lli.logger import get_logger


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
    if old.logging != new.logging:
        updated.append("logging")

    if (
        old.storage.save_raw_chunks != new.storage.save_raw_chunks
        or old.storage.capture_idle != new.storage.capture_idle
    ):
        updated.append("storage")
    if old.storage.db_path != new.storage.db_path:
        restart_required.append("storage.db_path")

    if (
        old.session.idle_timeout_seconds != new.session.idle_timeout_seconds
        or old.session.fallback != new.session.fallback
        or old.session.fallback_idle_seconds != new.session.fallback_idle_seconds
        or old.session.enable_builtin_rules != new.session.enable_builtin_rules
        or old.session.enable_wildcard_header != new.session.enable_wildcard_header
        or old.session.rules != new.session.rules
    ):
        updated.append("session")
    if old.session.mode != new.session.mode:
        restart_required.append("session.mode")

    if (
        old.proxy.ssl_insecure != new.proxy.ssl_insecure
        or old.proxy.no_proxy != new.proxy.no_proxy
        or old.proxy.upstream_ca_cert != new.proxy.upstream_ca_cert
    ):
        updated.append("proxy")
    if old.proxy.host != new.proxy.host:
        restart_required.append("proxy.host")
    if old.proxy.port != new.proxy.port:
        restart_required.append("proxy.port")

    return updated, restart_required


def _safe_resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _file_signature(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
        return (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


class _ConfigFileEventHandler(FileSystemEventHandler):
    """Watchdog event handler matching a single config file (including atomic saves)."""

    def __init__(self, target_path: Path, on_change: Callable[[], None]) -> None:
        super().__init__()
        self._target = _safe_resolve(target_path)
        self._on_change = on_change

    def _matches(self, raw_path: str | bytes) -> bool:
        path_str = (
            raw_path.decode("utf-8", errors="replace")
            if isinstance(raw_path, bytes)
            else raw_path
        )
        return _safe_resolve(Path(path_str)) == self._target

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

    Preserves the previous valid configuration whenever parsing or validation fails,
    and deduplicates repeated error notifications for the same broken file state.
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
        self._timer: threading.Timer | None = None
        self._observer: Observer | None = None  # type: ignore[valid-type]
        self._last_error_key: tuple[tuple[int, int] | None, str] | None = None
        self._stopped = False

    def start(self) -> bool:
        """Start watching the config file's parent directory. Returns False if unavailable."""
        parent = self.config_path.parent
        if not parent.is_dir():
            self._logger.debug("Config directory does not exist, skipping watcher: %s", parent)
            return False

        handler = _ConfigFileEventHandler(self.config_path, self._schedule_reload)
        observer = Observer()
        observer.schedule(handler, str(parent), recursive=False)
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

    def reload_now(self) -> bool:
        """
        Reload configuration immediately.

        Returns:
            True if valid changes were applied, False if unchanged or failed.
        """
        if not self.config_path.exists():
            return False

        sig = _file_signature(self.config_path)
        try:
            new_config = load_config(self.config_path)
            if self._apply_overrides is not None:
                new_config = self._apply_overrides(new_config)
        except Exception as exc:
            error_key = (sig, str(exc))
            with self._lock:
                if self._last_error_key == error_key:
                    return False
                self._last_error_key = error_key
            if self._on_error is not None:
                self._on_error(self.config_path, exc)
            else:
                self._logger.warning(
                    "Failed to reload %s: %s (keeping previous config)",
                    self.config_path,
                    exc,
                )
            return False

        with self._lock:
            self._last_error_key = None
            old_config = self._current_config
            updated, restart_required = diff_configs(old_config, new_config)
            if not updated and not restart_required:
                return False
            # Keep previous values for restart-only fields on the stored snapshot
            # so subsequent reloads keep reporting the same drift if still changed.
            self._current_config = new_config.model_copy(deep=True)
            if "proxy.host" in restart_required:
                self._current_config.proxy.host = old_config.proxy.host
            if "proxy.port" in restart_required:
                self._current_config.proxy.port = old_config.proxy.port
            if "storage.db_path" in restart_required:
                self._current_config.storage.db_path = old_config.storage.db_path
            if "session.mode" in restart_required:
                self._current_config.session.mode = old_config.session.mode

        self._on_reload(new_config, updated, restart_required)
        return True
