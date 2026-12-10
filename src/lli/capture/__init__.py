"""Capture controllers and ownership locks for manual and automatic watch modes."""

from lli.capture.auto import (
    AutoSessionManager,
    AutoSessionState,
    should_reap_idle_session,
    should_rollover_session,
)
from lli.capture.locks import (
    _IN_PROCESS_LOCK_GUARD,
    _IN_PROCESS_SESSION_LOCKS,
    SessionOwnershipLock,
    _is_lock_busy_oserror,
    _lock_root_dir,
    _SessionOwnershipLock,
)
from lli.capture.manual import SessionContext, WatchManager, WatchState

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
    "should_reap_idle_session",
    "should_rollover_session",
]
