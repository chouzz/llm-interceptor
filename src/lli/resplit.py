"""
Offline session resplit utility for LLM Interceptor.

Re-processes a global raw JSONL capture file (`all_captured_*.jsonl`) using
SessionResolver and StreamMerger helpers to produce per-session directories.
"""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from lli.config import MaskingConfig, SessionConfig
from lli.logger import get_logger
from lli.merger import merge_single_exchange, normalize_non_streaming_response
from lli.session_resolver import (
    ResolvedSession,
    SessionResolver,
    _elapsed_seconds,
    make_session_dir_name,
)
from lli.storage import read_jsonl
from lli.watch import _parse_meta_datetime

SESSION_METADATA_FILE = "session_meta.json"


def _format_record_filename(seq: int, record_type: str, timestamp: Any) -> str:
    """Format split exchange filename matching RecordSplitter convention."""
    ts_str: str | None = None
    if isinstance(timestamp, str):
        ts = timestamp.rstrip("Z").replace("+00:00", "")
        if ts.endswith("Z"):
            ts = ts[:-1]
        try:
            ts_str = datetime.fromisoformat(ts).strftime("%Y-%m-%d_%H-%M-%S")
        except ValueError:
            ts_str = None
    elif isinstance(timestamp, datetime):
        ts_str = timestamp.strftime("%Y-%m-%d_%H-%M-%S")

    if ts_str is None:
        ts_str = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S")
    return f"{seq:03d}_{record_type}_{ts_str}.json"


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Atomically write JSON to disk, retrying transient Windows file-lock errors."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
        for attempt in range(5):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.01)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _to_utc(dt: datetime) -> datetime:
    """Normalize naive or offset datetimes to UTC for safe ordering."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_utc_ts(raw: Any) -> datetime | None:
    """Parse a record timestamp into a UTC-aware datetime if valid."""
    parsed = _parse_meta_datetime(raw)
    return _to_utc(parsed) if parsed is not None else None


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
    req_indices: dict[str, int] = {}
    chunks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    chunk_last_idx: dict[str, int] = {}
    metas: dict[str, dict[str, Any]] = {}
    meta_idx: dict[str, int] = {}
    non_streaming: dict[str, dict[str, Any]] = {}
    non_streaming_idx: dict[str, int] = {}

    for idx, rec in enumerate(records):
        if "_meta_type" in rec:
            continue
        rec_type = rec.get("type", "")
        if rec_type == "request":
            req_id = rec.get("id")
            if isinstance(req_id, str) and req_id:
                requests[req_id] = rec
                req_indices.setdefault(req_id, idx)
        elif rec_type == "response_chunk":
            req_id = rec.get("request_id")
            if isinstance(req_id, str) and req_id:
                chunks[req_id].append(rec)
                chunk_last_idx[req_id] = idx
        elif rec_type == "response_meta":
            req_id = rec.get("request_id")
            if isinstance(req_id, str) and req_id:
                metas[req_id] = rec
                meta_idx[req_id] = idx
        elif rec_type == "response":
            req_id = rec.get("request_id")
            if isinstance(req_id, str) and req_id:
                non_streaming[req_id] = rec
                non_streaming_idx[req_id] = idx

    request_order = sorted(requests, key=lambda rid: req_indices[rid])
    last_known_ts = datetime.now(timezone.utc)
    responses: dict[str, dict[str, Any]] = {}
    events: list[tuple[datetime, int, int, str, str]] = []

    for req_id in request_order:
        req = requests[req_id]
        parsed_req_ts = _parse_utc_ts(req.get("timestamp"))
        if parsed_req_ts is not None:
            req_ts = parsed_req_ts
            last_known_ts = req_ts
        else:
            req_ts = last_known_ts
        req_idx = req_indices[req_id]
        events.append((req_ts, req_idx, 0, "request", req_id))

        if req_id in chunks:
            req_chunks = chunks[req_id]
            meta = metas.get(req_id, {})
            first_headers = req_chunks[0].get("headers") if req_chunks else None
            resp_headers = first_headers if isinstance(first_headers, dict) else None
            resp_payload = merge_single_exchange(
                req_id, req_chunks, meta, headers=resp_headers
            )
            candidates = [
                ts
                for ts in (
                    _parse_utc_ts(meta.get("timestamp")),
                    _parse_utc_ts(resp_payload.get("timestamp")),
                    *(_parse_utc_ts(c.get("timestamp")) for c in req_chunks),
                )
                if ts is not None
            ]
            resp_ts = max(candidates) if candidates else req_ts
            if resp_ts < req_ts:
                resp_ts = req_ts
            resp_idx = meta_idx.get(req_id, chunk_last_idx[req_id])
            responses[req_id] = resp_payload
            events.append((resp_ts, max(resp_idx, req_idx), 1, "response", req_id))
        elif req_id in non_streaming:
            raw_resp = non_streaming[req_id]
            resp_payload = normalize_non_streaming_response(raw_resp)
            resp_ts = (
                _parse_utc_ts(resp_payload.get("timestamp"))
                or _parse_utc_ts(raw_resp.get("timestamp"))
                or req_ts
            )
            if resp_ts < req_ts:
                resp_ts = req_ts
            resp_idx = non_streaming_idx[req_id]
            responses[req_id] = resp_payload
            events.append((resp_ts, max(resp_idx, req_idx), 1, "response", req_id))

    events.sort(key=lambda e: (e[0], e[1], e[2]))

    current_ts = events[0][0] if events else datetime.now(timezone.utc)
    resolver = SessionResolver(cfg, masking_config=masking_config, clock=lambda: current_ts)

    active_by_key: dict[str, dict[str, Any]] = {}
    all_sessions: list[dict[str, Any]] = []
    used_session_ids: set[str] = set()
    inflight_requests: dict[str, tuple[dict[str, Any], int, ResolvedSession]] = {}

    stats: dict[str, Any] = {
        "total_requests": len(request_order),
        "sessions_created": 0,
        "ignored_requests": 0,
        "request_files": 0,
        "response_files": 0,
        "session_ids": [],
    }

    for ev_ts, _idx, _kind_order, kind, req_id in events:
        if kind == "request":
            current_ts = ev_ts
            req = requests[req_id]
            url = str(req.get("url") or "")
            raw_headers = req.get("headers")
            headers: dict[str, str] = (
                {str(k): str(v) for k, v in raw_headers.items()}
                if isinstance(raw_headers, dict)
                else {}
            )
            body = req.get("body")

            resolved = resolver.resolve(url, headers, body, masking_config=masking_config)
            if resolved is None:
                stats["ignored_requests"] += 1
                continue

            sess = active_by_key.get(resolved.canonical_key)
            if (
                sess is not None
                and resolved.allow_rollover
                and sess["in_flight"] == 0
                and _elapsed_seconds(ev_ts, sess["last_activity_at"]) >= cfg.fallback_idle_seconds
            ):
                active_by_key.pop(resolved.canonical_key, None)
                sess = None

            if sess is None:
                base_id = make_session_dir_name(ev_ts, resolved.agent, resolved.canonical_key)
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
                    "started_at": ev_ts,
                    "last_activity_at": ev_ts,
                    "next_seq": 1,
                    "in_flight": 0,
                }
                active_by_key[resolved.canonical_key] = sess
                all_sessions.append(sess)
            elif _elapsed_seconds(ev_ts, sess["last_activity_at"]) > 0:
                sess["last_activity_at"] = ev_ts

            seq = sess["next_seq"]
            sess["next_seq"] = seq + 1
            session_id = sess["session_id"]
            session_dir = sess["session_dir"]

            req_payload = {**req, "_session_id": session_id}
            req_filename = _format_record_filename(seq, "request", req.get("timestamp") or ev_ts)
            _atomic_write_json(session_dir / req_filename, req_payload)
            stats["request_files"] += 1

            if req_id in responses:
                sess["in_flight"] += 1
                resolver.begin_request(resolved, at=ev_ts)
                inflight_requests[req_id] = (sess, seq, resolved)
            continue

        pending = inflight_requests.pop(req_id, None)
        if pending is None:
            continue
        sess, seq, resolved = pending
        current_ts = ev_ts
        sess["in_flight"] = max(0, sess["in_flight"] - 1)
        if _elapsed_seconds(ev_ts, sess["last_activity_at"]) > 0:
            sess["last_activity_at"] = ev_ts

        resp_payload = responses[req_id]
        resolver.record_response(resp_payload.get("body"), resolved, at=ev_ts)
        resp_filename = _format_record_filename(
            seq, "response", resp_payload.get("timestamp") or ev_ts
        )
        _atomic_write_json(sess["session_dir"] / resp_filename, resp_payload)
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
