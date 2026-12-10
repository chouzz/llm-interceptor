from __future__ import annotations

from lli.watch import WatchManager, WatchState


def test_cancel_recording_transitions_to_idle(tmp_path) -> None:
    mgr = WatchManager(output_dir=tmp_path, port=1234)
    mgr.initialize()
    try:
        session = mgr.start_recording()
        assert mgr.state == WatchState.RECORDING
        assert session.request_count == 0

        # Write at least one record during the session
        mgr.record_request({"type": "request", "id": "req_1"})
        assert session.request_count == 1

        cancelled = mgr.cancel_recording()
        assert cancelled.session_id == session.session_id
        assert cancelled.request_count == 1
        assert mgr.state == WatchState.IDLE
        assert mgr.current_session is None
        assert mgr.next_session_id == 2

        # Cancelled session is hidden from normal UI queries
        assert mgr.store.list_sessions() == []
        assert mgr.store.get_session(session.session_id) is None

        # But preserved in SQLite for audit with status='cancelled'
        stored = mgr.store.get_session(session.session_id, include_cancelled=True)
        assert stored is not None
        assert stored["status"] == "cancelled"
        exchanges = mgr.store.get_session_exchanges(session.session_id)
        assert len(exchanges) == 1
        assert exchanges[0]["id"] == "req_1"
    finally:
        mgr.shutdown()
