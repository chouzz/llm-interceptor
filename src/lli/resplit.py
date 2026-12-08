"""
Offline session resplit utility for LLM Interceptor.

Re-processes a global raw JSONL capture file (`all_captured_*.jsonl`) using
SessionResolver and StreamMerger helpers to produce per-session directories.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lli.config import MaskingConfig, SessionConfig
from lli.logger import get_logger
from lli.merger import merge_single_exchange, normalize_non_streaming_response
from lli.session_resolver import SessionResolver, _elapsed_seconds, make_session_dir_name
from lli.storage import read_jsonl
from lli.watch import (
    SESSION_METADATA_FILE,
    _atomic_write_json,
    _format_record_filename,
    _parse_meta_datetime,
)


def resplit_jsonl(
    input_path: str | Path,
    output_dir: str | Path,
    session_config: SessionConfig | None = None,
    masking_config: MaskingConfig | None = None,
) -> dict[str, Any]:
    """
    Split a raw JSONL capture file into per-session directories.

    Returns summary statistics including session IDs and file counts.
    """
    logger = get_logger()
    in_path = Path(input_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = session_config or SessionConfig()
    records = read_jsonl(in_path)

    requests: dict[str, dict[str, Any]] = {}
    request_order: list[str] = []
    chunks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    metas: dict[str, dict[str, Any]] = {}
    non_streaming: dict[str, dict[str, Any]] = {}

    for rec in records:
        if "_meta_type" in rec:
            continue
        rec_type = rec.get("type", "")
        if rec_type == "request":
            req_id = rec.get("id")
            if isinstance(req_id, str) and req_id:
                requests[req_id] = rec
                request_order.append(req_id)
        elif rec_type == "response_chunk":
            req_id = rec.get("request_id")
            if isinstance(req_id, str) and req_id:
                chunks[req_id].append(rec)
        elif rec_type == "response_meta":
            req_id = rec.get("request_id")
            if isinstance(req_id, str) and req_id:
                metas[req_id] = rec
        elif rec_type == "response":
            req_id = rec.get("request_id")
            if isinstance(req_id, str) and req_id:
                non_streaming[req_id] = rec

    current_ts = datetime.now(timezone.utc)
    resolver = SessionResolver(cfg, masking_config=masking_config, clock=lambda: current_ts)

    active_by_key: dict[str, dict[str, Any]] = {}
    all_sessions: list[dict[str, Any]] = []
    used_session_ids: set[str] = set()

    stats: dict[str, Any] = {
        "total_requests": len(request_order),
        "sessions_created": 0,
        "ignored_requests": 0,
        "request_files": 0,
        "response_files": 0,
        "session_ids": [],
    }

    for req_id in request_order:
        req = requests[req_id]
        parsed_ts = _parse_meta_datetime(req.get("timestamp"))
        req_ts = parsed_ts if parsed_ts is not None else datetime.now(timezone.utc)
        current_ts = req_ts

        url = str(req.get("url") or "")
        headers = req.get("headers") if isinstance(req.get("headers"), dict) else {}
        body = req.get("body")

        resolved = resolver.resolve(url, headers, body, masking_config=masking_config)
        if resolved is None:
            stats["ignored_requests"] += 1
            continue

        sess = active_by_key.get(resolved.canonical_key)
        if (
            sess is not None
            and resolved.allow_rollover
            and _elapsed_seconds(req_ts, sess["last_activity_at"]) >= cfg.fallback_idle_seconds
        ):
            active_by_key.pop(resolved.canonical_key, None)
            sess = None

        if sess is None:
            base_id = make_session_dir_name(req_ts, resolved.agent, resolved.canonical_key)
            candidate = base_id
            suffix = 2
            while candidate in used_session_ids or (out_dir / candidate).exists():
                candidate = f"{base_id}_{suffix}"
                suffix += 1
            used_session_ids.add(candidate)

            session_dir = out_dir / candidate
            session_dir.mkdir(parents=True, exist_ok=True)
            sess = {
                "session_id": candidate,
                "canonical_key": resolved.canonical_key,
                "external_session_id": resolved.external_session_id,
                "agent": resolved.agent,
                "rule": resolved.rule,
                "match_source": resolved.match_source,
                "session_dir": session_dir,
                "started_at": req_ts,
                "last_activity_at": req_ts,
                "next_seq": 1,
            }
            active_by_key[resolved.canonical_key] = sess
            all_sessions.append(sess)
        else:
            sess["last_activity_at"] = req_ts

        seq = sess["next_seq"]
        sess["next_seq"] = seq + 1
        session_id = sess["session_id"]
        session_dir = sess["session_dir"]

        req_payload = {**req, "_session_id": session_id}
        req_filename = _format_record_filename(seq, "request", req.get("timestamp") or req_ts)
        _atomic_write_json(session_dir / req_filename, req_payload)
        stats["request_files"] += 1

        resp_payload: dict[str, Any] | None = None
        if req_id in chunks:
            req_chunks = chunks[req_id]
            meta = metas.get(req_id, {})
            first_headers = req_chunks[0].get("headers") if req_chunks else None
            resp_headers = first_headers if isinstance(first_headers, dict) else None
            resp_payload = merge_single_exchange(req_id, req_chunks, meta, headers=resp_headers)
        elif req_id in non_streaming:
            resp_payload = normalize_non_streaming_response(non_streaming[req_id])

        if resp_payload is not None:
            resolver.record_response(resp_payload.get("body"), resolved)
            resp_ts = _parse_meta_datetime(resp_payload.get("timestamp"))
            if resp_ts is not None and _elapsed_seconds(resp_ts, sess["last_activity_at"]) > 0:
                sess["last_activity_at"] = resp_ts
            resp_filename = _format_record_filename(
                seq, "response", resp_payload.get("timestamp") or req_ts
            )
            _atomic_write_json(session_dir / resp_filename, resp_payload)
            stats["response_files"] += 1

    for sess in all_sessions:
        ended_at = sess["last_activity_at"]
        meta_payload = {
            "session_id": sess["session_id"],
            "canonical_key": sess["canonical_key"],
            "external_session_id": sess["external_session_id"],
            "agent": sess["agent"],
            "rule": sess["rule"],
            "match_source": sess["match_source"],
            "capture_mode": "resplit",
            "status": "closed",
            "started_at": sess["started_at"].isoformat(),
            "last_activity_at": ended_at.isoformat(),
            "ended_at": ended_at.isoformat(),
        }
        _atomic_write_json(sess["session_dir"] / SESSION_METADATA_FILE, meta_payload)

    stats["sessions_created"] = len(all_sessions)
    stats["session_ids"] = [s["session_id"] for s in all_sessions]
    logger.info(
        "Resplit %d requests into %d session(s) under %s",
        stats["total_requests"],
        stats["sessions_created"],
        out_dir,
    )
    return stats
