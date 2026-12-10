"""Pure unit tests for auto-session rollover and idle-reap decisions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from lli.capture import (
    AutoSessionState,
    should_reap_idle_session,
    should_rollover_session,
)
from lli.config import SessionConfig
from lli.session_resolver import ResolvedSession


def _make_state(
    *,
    is_explicit: bool = False,
    allow_rollover: bool = True,
    status: str = "active",
    in_flight: int = 0,
    idle_seconds: int = 0,
) -> tuple[AutoSessionState, datetime]:
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
    last_activity = now - timedelta(seconds=idle_seconds)
    state = AutoSessionState(
        session_id="session_test",
        canonical_key="key_test",
        external_session_id="ext_1" if is_explicit else None,
        agent="claude",
        rule="builtin",
        match_source="header",
        is_explicit=is_explicit,
        allow_rollover=allow_rollover,
        started_at=last_activity,
        last_activity_at=last_activity,
        status=status,  # type: ignore[arg-type]
        in_flight=in_flight,
    )
    return state, now


def _make_resolved(*, allow_rollover: bool = False) -> ResolvedSession:
    return ResolvedSession(
        canonical_key="key_test",
        external_session_id=None,
        agent="claude",
        rule="builtin",
        match_source="fallback",
        is_explicit=False,
        allow_rollover=allow_rollover,
    )


def test_should_rollover_session_respects_flag_in_flight_and_timeout() -> None:
    state_no_roll, now = _make_state(allow_rollover=False, idle_seconds=500)
    assert not should_rollover_session(
        state_no_roll, _make_resolved(allow_rollover=False), now, 180
    )
    assert should_rollover_session(state_no_roll, _make_resolved(allow_rollover=True), now, 180)

    state_busy, now = _make_state(allow_rollover=True, in_flight=1, idle_seconds=500)
    assert not should_rollover_session(state_busy, _make_resolved(), now, 180)

    state_fresh, now = _make_state(allow_rollover=True, idle_seconds=179)
    assert not should_rollover_session(state_fresh, _make_resolved(), now, 180)

    state_expired, now = _make_state(allow_rollover=True, idle_seconds=180)
    assert should_rollover_session(state_expired, _make_resolved(), now, 180)


def test_should_reap_idle_session_distinguishes_explicit_and_fallback() -> None:
    cfg = SessionConfig(idle_timeout_seconds=300, fallback_idle_seconds=180)

    closed_state, now = _make_state(status="closed", idle_seconds=999)
    assert not should_reap_idle_session(closed_state, now, cfg)

    in_flight_state, now = _make_state(in_flight=2, idle_seconds=999)
    assert not should_reap_idle_session(in_flight_state, now, cfg)

    explicit_below, now = _make_state(is_explicit=True, idle_seconds=250)
    assert not should_reap_idle_session(explicit_below, now, cfg)

    explicit_above, now = _make_state(is_explicit=True, idle_seconds=300)
    assert should_reap_idle_session(explicit_above, now, cfg)

    explicit_disabled = SessionConfig(idle_timeout_seconds=0, fallback_idle_seconds=180)
    assert not should_reap_idle_session(explicit_above, now, explicit_disabled)

    fallback_expired, now = _make_state(is_explicit=False, idle_seconds=180)
    assert should_reap_idle_session(fallback_expired, now, cfg)
