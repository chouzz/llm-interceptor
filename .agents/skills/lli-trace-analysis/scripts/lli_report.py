#!/usr/bin/env python3
"""Summarize LLM Interceptor (lli) capture sessions.

Usage:
  python3 lli_report.py TRACES_DIR_OR_DB     summarize every session (lli.db or legacy dirs)
  python3 lli_report.py SESSION_DIR           per-exchange detail for one legacy session
  python3 lli_report.py lli.db --session ID   per-exchange detail for one SQLite session
  python3 lli_report.py PATH --format json    machine-readable output

Works on SQLite traces (`lli.db`) and legacy plain JSON trace files
(standard library only, no lli import needed).
Supports Anthropic Messages, OpenAI Chat Completions, OpenAI Responses,
and Google Gemini (AI Studio, Vertex AI, Cloud Code Assist) capture formats.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

REQ_RE = re.compile(r"^(\d{3})_request_.+\.json$")
RESP_RE = re.compile(r"^(\d{3})_response_.+\.json$")
_GEMINI_OPENAI_COMPAT_RE = re.compile(r"/openai(?:/|\?|#|$)", re.IGNORECASE)
_GEMINI_URL_ACTION_RE = re.compile(
    r":(?:streamGenerateContent|generateContent|countTokens)(?:\?|#|$)", re.IGNORECASE
)
_GEMINI_MODEL_PATH_RE = re.compile(r"/models/([^/:?#]+)")
_GEMINI_REQUEST_KEYS = (
    "contents",
    "systemInstruction",
    "system_instruction",
    "tools",
    "generationConfig",
    "generation_config",
)
_GEMINI_RESPONSE_KEYS = (
    "candidates",
    "usageMetadata",
    "usage_metadata",
    "promptFeedback",
    "prompt_feedback",
    "modelVersion",
    "model_version",
)


def unwrap_gemini_request(body: dict[str, Any]) -> dict[str, Any]:
    inner = body.get("request")
    if isinstance(inner, dict) and any(k in inner for k in _GEMINI_REQUEST_KEYS):
        return inner
    return body


def unwrap_gemini_response(body: dict[str, Any]) -> dict[str, Any]:
    inner = body.get("response")
    if isinstance(inner, dict) and any(k in inner for k in _GEMINI_RESPONSE_KEYS):
        return inner
    return body


def clean_model_name(model: Any) -> str | None:
    if not isinstance(model, str):
        return None
    cleaned = model.strip()
    if not cleaned:
        return None
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/") :]
    return cleaned or None


def extract_response_model(resp_body: Any) -> str | None:
    if isinstance(resp_body, list):
        for item in reversed(resp_body):
            model = extract_response_model(item)
            if model:
                return model
        return None
    if not isinstance(resp_body, dict):
        return None
    inner = unwrap_gemini_response(resp_body)
    for key in ("modelVersion", "model_version", "model"):
        model = clean_model_name(inner.get(key))
        if model:
            return model
    return None


def extract_model(url: str, req_body: dict[str, Any], resp_body: Any) -> str | None:
    req_model = clean_model_name(req_body.get("model"))
    if req_model:
        return req_model
    match = _GEMINI_MODEL_PATH_RE.search(url)
    if match:
        return match.group(1)
    return extract_response_model(resp_body)


def load_json(path: Path) -> dict[str, Any] | None:
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"warning: skipping {path.name}: {exc}", file=sys.stderr)
        return None


def detect_format(url: str, body: dict[str, Any]) -> str:
    if isinstance(body, dict):
        if "/responses" in url:
            return "openai_responses"
        if "input" in body and "messages" not in body:
            return "openai_responses"
        if not _GEMINI_OPENAI_COMPAT_RE.search(url) and "messages" not in body:
            if _GEMINI_URL_ACTION_RE.search(url):
                return "gemini"
            inner_req = unwrap_gemini_request(body)
            inner_resp = unwrap_gemini_response(body)
            if (
                "candidates" in inner_resp
                or "usageMetadata" in inner_resp
                or "usage_metadata" in inner_resp
                or "contents" in inner_req
                or "systemInstruction" in inner_req
                or "system_instruction" in inner_req
            ):
                return "gemini"
            req_tools = inner_req.get("tools") or []
            if isinstance(req_tools, list) and any(
                isinstance(t, dict)
                and ("functionDeclarations" in t or "function_declarations" in t)
                for t in req_tools
            ):
                return "gemini"
        tools = body.get("tools") or []
        if tools and isinstance(tools[0], dict):
            if "function" in tools[0]:
                return "openai_chat"
            if "input_schema" in tools[0]:
                return "anthropic"
        if "system" in body:
            return "anthropic"
        for message in body.get("messages") or []:
            if isinstance(message, dict) and message.get("role") in (
                "system",
                "developer",
                "tool",
            ):
                return "openai_chat"
    if "/chat/completions" in url:
        return "openai_chat"
    return "anthropic"


def _extract_usage_dict(body: Any) -> dict[str, Any]:
    if isinstance(body, list):
        for item in reversed(body):
            found = _extract_usage_dict(item)
            if found:
                return found
        return {}
    if not isinstance(body, dict):
        return {}
    inner = unwrap_gemini_response(body)
    u = inner.get("usage") or inner.get("usageMetadata") or inner.get("usage_metadata") or {}
    return u if isinstance(u, dict) else {}


def normalize_usage(body: Any, fmt: str) -> dict[str, Any]:
    u = _extract_usage_dict(body)

    def pick(*keys: str) -> int | None:
        for key in keys:
            value = u.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        return None

    inp = pick("input_tokens", "prompt_tokens", "promptTokenCount", "prompt_token_count")
    out = pick("output_tokens", "completion_tokens")
    if out is None:
        cand_out = pick("candidatesTokenCount", "candidates_token_count")
        thoughts_out = pick("thoughtsTokenCount", "thoughts_token_count")
        if cand_out is not None or thoughts_out is not None:
            out = (cand_out or 0) + (thoughts_out or 0)
    total_tok = pick("total_tokens", "totalTokenCount", "total_token_count")
    cache_read = pick(
        "cache_read_input_tokens",
        "cachedContentTokenCount",
        "cached_content_token_count",
    )
    details = u.get("prompt_tokens_details") or u.get("input_tokens_details") or {}
    if cache_read is None and isinstance(details, dict):
        cached = details.get("cached_tokens")
        if isinstance(cached, int) and not isinstance(cached, bool):
            cache_read = cached
    cache_create = pick("cache_creation_input_tokens")
    cache_read = cache_read or 0
    cache_create = cache_create or 0
    inp = inp or 0
    out = out or 0
    if fmt == "anthropic":
        total = inp + out + cache_read + cache_create
        cache_subset = False
    else:
        total = total_tok if total_tok is not None else inp + out
        cache_subset = True
    return {
        "input": inp,
        "output": out,
        "cache_read": cache_read,
        "cache_create": cache_create,
        "total": total,
        "cache_is_subset_of_input": cache_subset,
    }


def extract_tool_calls(body: Any, fmt: str) -> list[str]:
    calls: list[str] = []
    if fmt == "gemini":
        items = body if isinstance(body, list) else [body]
        for item in items:
            if not isinstance(item, dict):
                continue
            inner = unwrap_gemini_response(item)
            for cand in inner.get("candidates") or []:
                if not isinstance(cand, dict):
                    continue
                content = cand.get("content")
                if not isinstance(content, dict):
                    continue
                for part in content.get("parts") or []:
                    if not isinstance(part, dict):
                        continue
                    fc = part.get("functionCall") or part.get("function_call")
                    if isinstance(fc, dict) and fc.get("name"):
                        calls.append(str(fc["name"]))
        return calls
    if not isinstance(body, dict):
        return calls
    if fmt == "anthropic":
        for block in body.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                calls.append(str(block.get("name")))
    elif fmt == "openai_chat":
        for choice in body.get("choices") or []:
            message = choice.get("message") if isinstance(choice, dict) else None
            for call in (message or {}).get("tool_calls") or []:
                if isinstance(call, dict):
                    name = (call.get("function") or {}).get("name")
                    if name:
                        calls.append(str(name))
    elif fmt == "openai_responses":
        for item in body.get("output") or []:
            if isinstance(item, dict) and item.get("type") == "function_call":
                calls.append(str(item.get("name")))
    return calls


def terminal_reason(body: Any, fmt: str) -> str | None:
    if fmt == "gemini":
        items = body if isinstance(body, list) else [body]
        for item in reversed(items):
            if not isinstance(item, dict):
                continue
            inner = unwrap_gemini_response(item)
            for cand in inner.get("candidates") or []:
                if isinstance(cand, dict):
                    reason = cand.get("finishReason") or cand.get("finish_reason")
                    if reason:
                        return str(reason)
        return None
    if not isinstance(body, dict):
        return None
    if fmt == "anthropic":
        return body.get("stop_reason")
    if fmt == "openai_chat":
        reasons = [c.get("finish_reason") for c in body.get("choices") or []]
        return next((r for r in reasons if r), None)
    if fmt == "openai_responses":
        return body.get("status")
    return None


def _summarize_session_pairs(
    session_name: str,
    pairs: list[tuple[str, dict[str, Any], dict[str, Any] | None]],
    run_meta: dict[str, Any] | None,
) -> dict[str, Any]:
    exchanges = []
    totals = {
        "input": 0,
        "output": 0,
        "cache_read": 0,
        "cache_create": 0,
        "total": 0,
        "latency_ms": 0.0,
    }
    models: list[str] = []
    formats: dict[str, int] = {}
    failed = 0
    orphan = 0

    for seq, req, resp in pairs:
        url = str(req.get("url") or "")
        body = req.get("body") if isinstance(req.get("body"), dict) else {}
        fmt = detect_format(url, body)
        resp_body = resp.get("body") if resp else None
        model = extract_model(url, body, resp_body)
        status = resp.get("status_code") if resp else None
        latency = resp.get("latency_ms") if resp else None
        if not resp:
            orphan += 1
        elif isinstance(status, int) and status >= 400:
            failed += 1
        usage = normalize_usage(resp_body, fmt) if resp else None
        tools = extract_tool_calls(resp_body, fmt) if resp else []
        reason = terminal_reason(resp_body, fmt) if resp else None
        resp_model = extract_response_model(resp_body) if resp else None
        model_note = ""
        if resp_model and model and resp_model != model:
            model_note = f"response reports {resp_model}"
        if usage:
            for key in totals:
                if key == "latency_ms":
                    continue
                totals[key] += usage[key]
        if isinstance(latency, (int, float)):
            totals["latency_ms"] += float(latency)
        if model and model not in models:
            models.append(str(model))
        formats[fmt] = formats.get(fmt, 0) + 1
        exchanges.append(
            {
                "seq": seq,
                "format": fmt,
                "model": model,
                "model_note": model_note or None,
                "status_code": status,
                "latency_ms": latency,
                "usage": usage,
                "tool_calls": tools,
                "stop_reason": reason,
                "has_response": resp is not None,
            }
        )

    return {
        "session": session_name,
        "kind": "run" if run_meta else "watch",
        "label": (run_meta or {}).get("label"),
        "command": (run_meta or {}).get("command"),
        "exit_code": (run_meta or {}).get("exit_code"),
        "duration_seconds": (run_meta or {}).get("duration_seconds"),
        "n_exchanges": len(exchanges),
        "n_failed": failed,
        "n_orphan": orphan,
        "models": models,
        "formats": formats,
        "totals": totals,
        "exchanges": exchanges,
    }


def parse_session(session_dir: Path) -> dict[str, Any]:
    requests: dict[str, dict[str, Any]] = {}
    responses: dict[str, dict[str, Any]] = {}
    for entry in sorted(session_dir.iterdir()):
        req_match = REQ_RE.match(entry.name)
        resp_match = RESP_RE.match(entry.name)
        if req_match:
            data = load_json(entry)
            if data is not None:
                requests[req_match.group(1)] = data
        elif resp_match:
            data = load_json(entry)
            if data is not None:
                responses[resp_match.group(1)] = data

    run_meta = None
    meta_path = session_dir / "run_meta.json"
    if meta_path.exists():
        loaded = load_json(meta_path)
        if isinstance(loaded, dict):
            run_meta = loaded

    pairs = [(seq, requests[seq], responses.get(seq)) for seq in sorted(requests)]
    return _summarize_session_pairs(session_dir.name, pairs, run_meta)


def parse_sqlite_db(db_path: Path, session_id: str | None = None) -> list[dict[str, Any]]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        query = (
            "SELECT * FROM sessions "
            "WHERE status != 'cancelled' "
            "AND (status IN ('completed', 'closed', 'active') OR request_count > 0)"
        )
        params: list[Any] = []
        if session_id is not None:
            query += " AND id = ?"
            params.append(session_id)
        query += " ORDER BY started_at ASC, id ASC"
        sess_rows = conn.execute(query, params).fetchall()

        results: list[dict[str, Any]] = []
        for srow in sess_rows:
            sid = str(srow["id"])
            ex_rows = conn.execute(
                """
                SELECT e.sequence_id, p.request_json, p.response_json
                FROM exchanges e
                LEFT JOIN exchange_payloads p ON p.exchange_id = e.id
                WHERE e.session_id = ?
                ORDER BY e.sequence_num ASC, e.created_at ASC
                """,
                (sid,),
            ).fetchall()

            pairs: list[tuple[str, dict[str, Any], dict[str, Any] | None]] = []
            for ex in ex_rows:
                req_raw = ex["request_json"]
                if not req_raw:
                    continue
                try:
                    req_obj = json.loads(req_raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(req_obj, dict):
                    continue
                resp_obj: dict[str, Any] | None = None
                resp_raw = ex["response_json"]
                if resp_raw:
                    try:
                        parsed_resp = json.loads(resp_raw)
                        if isinstance(parsed_resp, dict):
                            resp_obj = parsed_resp
                    except json.JSONDecodeError:
                        pass
                pairs.append((str(ex["sequence_id"]), req_obj, resp_obj))

            run_meta: dict[str, Any] | None = None
            if srow["source"] == "run" or srow["command_json"] is not None:
                try:
                    cmd = json.loads(srow["command_json"]) if srow["command_json"] else []
                except json.JSONDecodeError:
                    cmd = []
                run_meta = {
                    "label": srow["label"],
                    "command": cmd,
                    "exit_code": srow["exit_code"],
                    "duration_seconds": float(srow["duration_ms"] or 0) / 1000.0,
                }

            results.append(_summarize_session_pairs(sid, pairs, run_meta))
        return results
    finally:
        conn.close()


def find_session_dirs(root: Path) -> list[Path]:
    dirs = []
    for entry in sorted(root.iterdir()):
        if entry.is_dir() and any(REQ_RE.match(f.name) for f in entry.iterdir()):
            dirs.append(entry)
    return dirs


def fmt_num(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def render_markdown(sessions: list[dict[str, Any]], detailed: bool) -> str:
    lines: list[str] = []
    lines.append("# LLI trace report")
    lines.append("")
    lines.append("## Sessions")
    lines.append("")
    header = (
        "| Session | Kind | Label/Command | Exchanges | Failed | Orphan | Model(s) | "
        "Format(s) | In | Out | Cache R | Cache W | Total tok | Latency (ms) |"
    )
    lines.append(header)
    lines.append("|" + "---|" * 13)
    for s in sessions:
        ident = s["label"] or " ".join(map(str, s["command"] or [])) or "-"
        lines.append(
            "| {session} | {kind} | {ident} | {n} | {failed} | {orphan} | {models} | "
            "{formats} | {i} | {o} | {cr} | {cw} | {t} | {lat} |".format(
                session=s["session"],
                kind=s["kind"],
                ident=ident,
                n=s["n_exchanges"],
                failed=s["n_failed"],
                orphan=s["n_orphan"],
                models=", ".join(s["models"]) or "-",
                formats=", ".join(f"{k}x{v}" for k, v in s["formats"].items()),
                i=fmt_num(s["totals"]["input"]),
                o=fmt_num(s["totals"]["output"]),
                cr=fmt_num(s["totals"]["cache_read"]),
                cw=fmt_num(s["totals"]["cache_create"]),
                t=fmt_num(s["totals"]["total"]),
                lat=fmt_num(s["totals"]["latency_ms"]),
            )
        )
    lines.append("")
    lines.append(
        "Cache R = cache-read tokens, Cache W = cache-creation tokens. "
        "For Anthropic they are *added* into Total; for OpenAI and Gemini formats "
        "cache-read is a subset of In (already included)."
    )
    run_lines = [
        "- `{}`: exit_code={}, duration={}s".format(
            s["session"], s["exit_code"], fmt_num(s["duration_seconds"])
        )
        for s in sessions
        if s["kind"] == "run"
    ]
    if run_lines:
        lines.append("")
        lines.append("Run session details:")
        lines.extend(run_lines)
    if detailed:
        for s in sessions:
            lines.append("")
            lines.append("## Session {} — exchanges".format(s["session"]))
            lines.append("")
            lines.append(
                "| Seq | Format | Model | Status | Stop | Latency (ms) | "
                "In | Out | Cache R | Cache W | Tool calls | Note |"
            )
            lines.append("|" + "---|" * 12)
            for e in s["exchanges"]:
                usage = e["usage"] or {}
                note = e["model_note"] or ("orphan request" if not e["has_response"] else "")
                lines.append(
                    "| {seq} | {fmt} | {model} | {status} | {stop} | {lat} | {i} | {o} | "
                    "{cr} | {cw} | {tools} | {note} |".format(
                        seq=e["seq"],
                        fmt=e["format"],
                        model=e["model"] or "-",
                        status=e["status_code"] if e["status_code"] is not None else "n/a",
                        stop=e["stop_reason"] or "-",
                        lat=fmt_num(e["latency_ms"]),
                        i=fmt_num(usage.get("input")),
                        o=fmt_num(usage.get("output")),
                        cr=fmt_num(usage.get("cache_read")),
                        cw=fmt_num(usage.get("cache_create")),
                        tools=", ".join(e["tool_calls"]) or "-",
                        note=note,
                    )
                )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Summarize LLI (LLM Interceptor) trace sessions.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "path",
        help="SQLite DB file (lli.db), traces root directory, or a legacy session directory",
    )
    parser.add_argument("--session", default=None, help="Filter to a single session ID (SQLite)")
    parser.add_argument("--format", choices=["md", "json"], default="md")
    parser.add_argument(
        "--exchanges",
        action="store_true",
        help="include per-exchange tables when summarizing a traces root",
    )
    args = parser.parse_args()

    target = Path(args.path)
    if not target.exists():
        print(f"error: {target} does not exist", file=sys.stderr)
        return 1

    sessions: list[dict[str, Any]] = []
    detailed = args.exchanges or (args.session is not None)

    if target.is_file():
        if target.suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
            print(f"error: unsupported trace file: {target}", file=sys.stderr)
            return 1
        sessions = parse_sqlite_db(target, session_id=args.session)
    elif any(REQ_RE.match(f.name) for f in target.iterdir()):
        sessions = [parse_session(target)]
        detailed = True
    else:
        db_candidate = target / "lli.db"
        if db_candidate.is_file():
            sessions = parse_sqlite_db(db_candidate, session_id=args.session)
        if not sessions and args.session is None:
            session_dirs = find_session_dirs(target)
            sessions = [parse_session(d) for d in session_dirs]

    if not sessions:
        print(f"error: no LLI sessions found under {target}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(sessions, indent=2))
    else:
        sys.stdout.write(render_markdown(sessions, detailed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
