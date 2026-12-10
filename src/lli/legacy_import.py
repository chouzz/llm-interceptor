"""Import legacy JSON session directories into SQLite via TraceStore."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lli.export import parse_split_file
from lli.logger import get_logger
from lli.metadata import (
    parse_iso_datetime,
    parse_session_timestamp,
    parse_split_filename_timestamp,
)

if TYPE_CHECKING:
    from lli.db import TraceStore


def _read_json_file(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _nat_key(path: Path) -> tuple[int, str]:
    name = path.name
    digits = ""
    for ch in name:
        if ch.isdigit():
            digits += ch
        else:
            break
    return (int(digits), name) if digits else (999999, name)


def _import_single_session_dir(
    store: TraceStore,
    session_dir: Path,
    *,
    overwrite: bool,
) -> dict[str, Any]:
    session_id = session_dir.name
    session_meta_raw = _read_json_file(session_dir / "session_meta.json")
    session_meta = session_meta_raw if isinstance(session_meta_raw, dict) else {}

    run_meta_raw = _read_json_file(session_dir / "run_meta.json")
    run_meta = run_meta_raw if isinstance(run_meta_raw, dict) else {}

    ann_raw = _read_json_file(session_dir / "annotations.json")
    annotations = ann_raw if isinstance(ann_raw, dict) else {}

    split_subdir = session_dir / "split_output"
    if split_subdir.is_dir() and any(split_subdir.glob("*.json")):
        target_dir = split_subdir
    else:
        target_dir = session_dir

    pairs: dict[str, dict[str, Any]] = {}
    earliest_ts: datetime | None = parse_iso_datetime(
        session_meta.get("started_at")
    ) or parse_iso_datetime(run_meta.get("started_at"))
    oldest_file_ts: datetime | None = None
    oldest_mtime: datetime | None = None

    for file_path in sorted(target_dir.glob("*.json"), key=_nat_key):
        parsed = parse_split_file(file_path)
        if parsed is None:
            continue
        seq_id, record_type = parsed
        entry = pairs.setdefault(seq_id, {"request": None, "response": None})

        try:
            mtime = datetime.fromtimestamp(file_path.stat().st_mtime)
            if oldest_mtime is None or mtime < oldest_mtime:
                oldest_mtime = mtime
        except OSError:
            pass

        fn_ts = parse_split_filename_timestamp(file_path.name)
        if fn_ts is not None:
            if earliest_ts is None or fn_ts < earliest_ts:
                earliest_ts = fn_ts
            if oldest_file_ts is None or fn_ts < oldest_file_ts:
                oldest_file_ts = fn_ts

        payload = _read_json_file(file_path)
        if not isinstance(payload, dict):
            continue

        rec_ts = parse_iso_datetime(payload.get("timestamp"))
        if rec_ts is not None and (earliest_ts is None or rec_ts < earliest_ts):
            earliest_ts = rec_ts

        entry[record_type] = payload

    if earliest_ts is None:
        earliest_ts = (
            oldest_file_ts
            or parse_session_timestamp(session_id)
            or oldest_mtime
            or datetime.fromtimestamp(session_dir.stat().st_mtime)
        )

    started_at_iso = (
        session_meta.get("started_at") or run_meta.get("started_at") or earliest_ts.isoformat()
    )
    ended_at_iso = session_meta.get("ended_at") or run_meta.get("ended_at")
    last_activity_iso = session_meta.get("last_activity_at") or ended_at_iso or started_at_iso

    if run_meta:
        source = "run"
        capture_mode = "run"
        status = str(session_meta.get("status") or "completed")
    elif session_meta.get("capture_mode") == "auto":
        source = "auto"
        capture_mode = "auto"
        status = str(session_meta.get("status") or "closed")
    else:
        source = "import"
        capture_mode = (
            str(session_meta["capture_mode"])
            if isinstance(session_meta.get("capture_mode"), str)
            else "manual"
        )
        status = str(session_meta.get("status") or "completed")

    session_note = str(annotations.get("session_note") or "")
    req_notes_raw = annotations.get("requests")
    req_notes: dict[str, str] = (
        {str(k): str(v) for k, v in req_notes_raw.items() if v}
        if isinstance(req_notes_raw, dict)
        else {}
    )

    sorted_pairs = sorted(
        pairs.items(),
        key=lambda item: (0, int(item[0])) if item[0].isdigit() else (1, item[0]),
    )
    bundle_pairs: list[tuple[str, int, dict[str, Any] | None, dict[str, Any] | None, str]] = []
    fallback_seq = 1
    for seq_id, pair in sorted_pairs:
        req = pair["request"]
        resp = pair["response"]
        if req is None and resp is None:
            continue
        seq_num = int(seq_id) if seq_id.isdigit() else fallback_seq
        fallback_seq = max(fallback_seq, seq_num) + 1
        bundle_pairs.append((seq_id, seq_num, req, resp, req_notes.get(seq_id, "")))

    raw_run_duration = run_meta.get("duration_seconds")
    override_duration_ms: int | None = None
    if (
        isinstance(raw_run_duration, int | float)
        and not isinstance(raw_run_duration, bool)
        and raw_run_duration >= 0
    ):
        override_duration_ms = max(int(round(float(raw_run_duration) * 1000)), 0)

    session_row = {
        "id": session_id,
        "source": source,
        "capture_mode": capture_mode,
        "status": status,
        "canonical_key": session_meta.get("canonical_key"),
        "external_session_id": session_meta.get("external_session_id"),
        "agent": session_meta.get("agent"),
        "rule": session_meta.get("rule"),
        "match_source": session_meta.get("match_source"),
        "started_at": str(started_at_iso),
        "last_activity_at": str(last_activity_iso) if last_activity_iso else None,
        "ended_at": str(ended_at_iso) if ended_at_iso else None,
        "label": run_meta.get("label"),
        "command": run_meta.get("command"),
        "exit_code": run_meta.get("exit_code"),
        "interrupted": bool(run_meta.get("interrupted")),
        "proxy_port": run_meta.get("proxy_port"),
        "lli_version": run_meta.get("lli_version"),
        "note": session_note,
    }

    result = store.import_session_bundle(
        session_row,
        bundle_pairs,
        overwrite=overwrite,
        override_duration_ms=override_duration_ms,
    )
    if result["skipped"]:
        return result
    return {
        "skipped": False,
        "exchanges": result["exchanges"],
        "annotations": (1 if session_note else 0) + len(req_notes),
    }


def import_legacy_path(
    store: TraceStore,
    source_path: str | Path,
    *,
    overwrite: bool = False,
) -> dict[str, int]:
    """Import legacy session directories (or a traces root) into SQLite."""
    from lli.db import is_legacy_session_dir

    root = Path(source_path)
    if not root.exists():
        raise FileNotFoundError(f"Import source does not exist: {root}")

    if is_legacy_session_dir(root):
        session_dirs = [root]
    else:
        session_dirs = [
            p for p in sorted(root.iterdir()) if p.is_dir() and is_legacy_session_dir(p)
        ]

    stats = {
        "sessions_imported": 0,
        "sessions_skipped": 0,
        "exchanges_imported": 0,
        "annotations_imported": 0,
        "errors": 0,
    }
    logger = get_logger()

    for session_dir in session_dirs:
        try:
            outcome = _import_single_session_dir(store, session_dir, overwrite=overwrite)
            if outcome["skipped"]:
                stats["sessions_skipped"] += 1
            else:
                stats["sessions_imported"] += 1
                stats["exchanges_imported"] += outcome["exchanges"]
                stats["annotations_imported"] += outcome["annotations"]
        except Exception as exc:
            logger.error("Failed to import session %s: %s", session_dir, exc)
            stats["errors"] += 1

    return stats
