"""In-process and cross-process file ownership locks for auto capture sessions."""

from __future__ import annotations

import errno
import hashlib
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

_IN_PROCESS_LOCK_GUARD = threading.Lock()
_IN_PROCESS_SESSION_LOCKS: set[tuple[str, str]] = set()


def _lock_root_dir() -> Path:
    """Return a user-scoped directory under temp for session lock files."""
    getuid = getattr(os, "getuid", None)
    if callable(getuid):
        return Path(tempfile.gettempdir()) / f"lli-session-locks-{getuid()}"
    return Path(tempfile.gettempdir()) / "lli-session-locks"


def _resolve_lock_root_dir() -> Path:
    """Resolve lock root dir, honoring monkeypatches on ``lli.watch._lock_root_dir``."""
    watch_mod = sys.modules.get("lli.watch")
    fn = getattr(watch_mod, "_lock_root_dir", None) if watch_mod is not None else None
    if callable(fn):
        return Path(fn())
    return _lock_root_dir()


def _is_lock_busy_oserror(exc: OSError) -> bool:
    """Return True only when an OS lock syscall failed due to active contention."""
    if isinstance(exc, BlockingIOError):
        return True
    busy_errnos = {errno.EAGAIN, errno.EACCES}
    for attr in ("EWOULDBLOCK", "EDEADLK"):
        val = getattr(errno, attr, None)
        if isinstance(val, int):
            busy_errnos.add(val)
    return exc.errno in busy_errnos


class SessionOwnershipLock:
    """In-process and cross-process exclusive ownership lock for an auto session."""

    def __init__(self, file_obj: Any, lock_key: tuple[str, str]) -> None:
        self._file: Any = file_obj
        self._lock_key: tuple[str, str] | None = lock_key

    @classmethod
    def try_acquire(cls, db_path: Path, session_id: str) -> SessionOwnershipLock | None:
        """Attempt to acquire exclusive non-blocking ownership of (db_path, session_id)."""
        db_resolved = str(db_path.resolve())
        lock_key = (db_resolved, session_id)
        with _IN_PROCESS_LOCK_GUARD:
            if lock_key in _IN_PROCESS_SESSION_LOCKS:
                return None
            _IN_PROCESS_SESSION_LOCKS.add(lock_key)

        db_digest = hashlib.sha256(db_resolved.encode("utf-8")).hexdigest()[:16]
        sid_digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:24]
        lock_path = _resolve_lock_root_dir() / db_digest / f"{sid_digest}.lock"
        fh: Any = None
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(lock_path, "a+b")
        except Exception:
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
            with _IN_PROCESS_LOCK_GUARD:
                _IN_PROCESS_SESSION_LOCKS.discard(lock_key)
            raise

        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0, os.SEEK_END)
                if fh.tell() == 0:
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return cls(fh, lock_key)
        except OSError as exc:
            try:
                fh.close()
            except OSError:
                pass
            with _IN_PROCESS_LOCK_GUARD:
                _IN_PROCESS_SESSION_LOCKS.discard(lock_key)
            if _is_lock_busy_oserror(exc):
                return None
            raise

    def release(self) -> None:
        """Release both OS and in-process ownership locks."""
        fh = self._file
        lock_key = self._lock_key
        self._file = None
        self._lock_key = None
        if fh is not None:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    try:
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                else:
                    import fcntl

                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass
            finally:
                try:
                    fh.close()
                except OSError:
                    pass
        if lock_key is not None:
            with _IN_PROCESS_LOCK_GUARD:
                _IN_PROCESS_SESSION_LOCKS.discard(lock_key)


_SessionOwnershipLock = SessionOwnershipLock
