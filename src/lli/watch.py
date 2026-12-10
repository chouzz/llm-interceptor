"""Compatibility facade re-exporting capture controllers from ``lli.capture``."""

from lli.capture import (
    _IN_PROCESS_LOCK_GUARD,
    _IN_PROCESS_SESSION_LOCKS,
    AutoSessionManager,
    AutoSessionState,
    SessionContext,
    SessionOwnershipLock,
    WatchManager,
    WatchState,
    _is_lock_busy_oserror,
    _lock_root_dir,
    _SessionOwnershipLock,
)

__all__ = [
    "AutoSessionManager",
    "AutoSessionState",
    "SessionContext",
    "SessionOwnershipLock",
    "WatchManager",
    "WatchState",
    "_IN_PROCESS_LOCK_GUARD",
    "_IN_PROCESS_SESSION_LOCKS",
    "_SessionOwnershipLock",
    "_is_lock_busy_oserror",
    "_lock_root_dir",
]
