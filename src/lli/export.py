"""Export SQLite sessions back into classic JSON session directories."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lli.metadata import parse_iso_datetime

if TYPE_CHECKING:
    from lli.db import TraceStore

EXPORT_META_FILES = frozenset({"session_meta.json", "run_meta.json", "annotations.json"})


def parse_split_file(file_path: Path) -> tuple[str, str] | None:
    """Parse ``{seq}_{request|response}_*.json`` filenames into ``(seq, record_type)``."""
    if file_path.name in EXPORT_META_FILES:
        return None
    if file_path.suffix != ".json":
        return None
    parts = file_path.stem.split("_", 2)
    if len(parts) < 3 or not parts[2]:
        return None
    seq_id, record_type = parts[0], parts[1]
    if not seq_id.isdigit():
        return None
    if record_type not in {"request", "response"}:
        return None
    return seq_id, record_type


def _format_filename_ts(timestamp: Any) -> str:
    dt = parse_iso_datetime(timestamp)
    if dt is None:
        return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return dt.strftime("%Y-%m-%d_%H-%M-%S")


def _clean_export_dir(out_dir: Path) -> None:
    """Remove only prior LLI export artifacts before overwriting an export directory."""
    for entry in list(out_dir.iterdir()):
        if entry.is_file() and (
            entry.name in EXPORT_META_FILES or parse_split_file(entry) is not None
        ):
            entry.unlink()

    split_dir = out_dir / "split_output"
    if split_dir.is_dir():
        for entry in list(split_dir.iterdir()):
            if entry.is_file() and parse_split_file(entry) is not None:
                entry.unlink()
        if not any(split_dir.iterdir()):
            split_dir.rmdir()


def export_session_to_dir(
    store: TraceStore,
    session_id: str,
    dest_dir: str | Path,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Export a SQLite session back into classic JSON directory format."""
    session = store.get_session(session_id, include_cancelled=True)
    if session is None:
        raise KeyError(f"Session not found: {session_id}")

    out_dir = Path(dest_dir)
    if out_dir.exists() and not out_dir.is_dir():
        raise FileExistsError(f"Export destination exists and is not a directory: {out_dir}")
    if out_dir.exists() and any(out_dir.iterdir()):
        if not overwrite:
            raise FileExistsError(
                f"Export destination is not empty: {out_dir}. "
                "Pass --overwrite to replace previous export files."
            )
        _clean_export_dir(out_dir)

    rows = store.get_session_export_rows(session_id)
    out_dir.mkdir(parents=True, exist_ok=True)

    session_meta: dict[str, Any] = {
        "session_id": session["id"],
        "started_at": session["started_at"],
        "ended_at": session["ended_at"],
        "status": session.get("status"),
    }
    if session.get("capture_mode") is not None:
        session_meta["capture_mode"] = session.get("capture_mode")
    if session.get("capture_mode") == "auto" or any(
        session.get(k) is not None
        for k in ("canonical_key", "external_session_id", "agent", "rule", "match_source")
    ):
        session_meta.update(
            {
                "canonical_key": session.get("canonical_key"),
                "external_session_id": session.get("external_session_id"),
                "agent": session.get("agent"),
                "rule": session.get("rule"),
                "match_source": session.get("match_source"),
                "capture_mode": session.get("capture_mode") or "auto",
                "status": session.get("status"),
                "last_activity_at": session.get("last_activity_at"),
            }
        )
    (out_dir / "session_meta.json").write_text(
        json.dumps(session_meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if session.get("source") == "run" or session.get("command_json") is not None:
        cmd_raw = session.get("command_json")
        try:
            cmd = json.loads(cmd_raw) if isinstance(cmd_raw, str) else None
        except json.JSONDecodeError:
            cmd = None
        run_meta = {
            "lli_version": session.get("lli_version"),
            "command": cmd if isinstance(cmd, list) else [],
            "label": session.get("label"),
            "started_at": session.get("started_at"),
            "ended_at": session.get("ended_at"),
            "duration_seconds": float(session.get("duration_ms") or 0) / 1000.0,
            "exit_code": session.get("exit_code"),
            "interrupted": bool(session.get("interrupted")),
            "session_id": session["id"],
            "requests_captured": int(session.get("request_count") or 0),
            "proxy_port": session.get("proxy_port"),
        }
        (out_dir / "run_meta.json").write_text(
            json.dumps(run_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    req_notes = {str(r["sequence_id"]): str(r["note"]) for r in rows if r["note"]}
    session_note = str(session.get("note") or "")
    if session_note or req_notes:
        (out_dir / "annotations.json").write_text(
            json.dumps(
                {"session_note": session_note, "requests": req_notes},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    request_files = 0
    response_files = 0
    for row in rows:
        seq_id = str(row["sequence_id"])
        req = row["request"]
        if isinstance(req, dict):
            req_ts = _format_filename_ts(req.get("timestamp") or row["timestamp"])
            req_path = out_dir / f"{seq_id}_request_{req_ts}.json"
            req_path.write_text(json.dumps(req, ensure_ascii=False, indent=2), encoding="utf-8")
            request_files += 1

        resp = row["response"]
        if isinstance(resp, dict):
            resp_ts = _format_filename_ts(
                resp.get("timestamp") or row["response_timestamp"] or row["timestamp"]
            )
            resp_path = out_dir / f"{seq_id}_response_{resp_ts}.json"
            resp_path.write_text(json.dumps(resp, ensure_ascii=False, indent=2), encoding="utf-8")
            response_files += 1

    return {
        "session_id": session["id"],
        "request_files": request_files,
        "response_files": response_files,
        "output_dir": str(out_dir),
    }
