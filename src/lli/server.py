"""
FastAPI server for the LLM Interceptor UI.

Serves the React frontend and provides API endpoints for session data.
"""

import hashlib
import json
import logging
import mimetypes
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any, Protocol

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from lli.watch import SessionContext

# Get logger
logger = logging.getLogger("llm_interceptor.server")
SESSION_METADATA_FILE = "session_meta.json"
SESSION_ANNOTATIONS_FILE = "annotations.json"


class TracesSource(Protocol):
    """Anything that exposes a traces directory (and maybe an active session).

    WatchManager satisfies this structurally. `lli serve` uses
    StaticTracesProvider instead, since it runs without a capture process.
    """

    @property
    def output_dir(self) -> Path: ...

    @property
    def current_session(self) -> SessionContext | None: ...


@dataclass
class StaticTracesProvider:
    """Traces source for standalone serving (`lli serve`).

    Points at a traces directory; there is never an active recording
    session, so the UI simply shows whatever sessions exist on disk.
    """

    output_dir: Path
    current_session: SessionContext | None = None


def _ensure_static_mime_types():
    """Force correct MIME types for static assets (especially on Windows)."""
    mimetypes.add_type("application/javascript", ".js")
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    mimetypes.add_type("image/svg+xml", ".svg")


class SessionSummary(BaseModel):
    """Summary information for a session."""

    id: str
    timestamp: datetime
    request_count: int
    total_latency_ms: float
    total_tokens: int
    duration_ms: int = 0
    failed_count: int = 0
    agent: str | None = None
    external_session_id: str | None = None
    status: str | None = None
    capture_mode: str | None = None


class UsageMetrics(BaseModel):
    """Normalized usage metrics exposed to the UI."""

    input_tokens: int
    output_tokens: int
    total_tokens: int


class ExchangeSummary(BaseModel):
    """Lightweight exchange metadata for the requests list."""

    id: str
    sequence_id: str
    timestamp: str
    request_method: str = "POST"
    request_url: str = ""
    status_code: int = 0
    latency_ms: float = 0.0
    model: str = "unknown-model"
    system_prompt_key: str = ""
    usage: UsageMetrics | None = None
    has_response: bool = False
    tool_names: list[str] = []


class SessionOverview(BaseModel):
    """Fast session payload used for the requests list."""

    id: str
    exchanges: list[ExchangeSummary]


class RequestResponsePair(BaseModel):
    """Full request/response payload for a single exchange."""

    request: dict[str, Any] | None
    response: dict[str, Any] | None


class ExchangeDetail(BaseModel):
    """Detailed request/response payload for a single exchange."""

    id: str
    sequence_id: str
    pair: RequestResponsePair


class AnnotationData(BaseModel):
    """Annotation data for a session."""

    session_note: str = ""
    requests: dict[str, str] = {}  # key: sequenceId (e.g., "001"), value: note


class WatchStatus(BaseModel):
    """High-level watch-mode status for the UI."""

    output_dir: str
    has_sessions: bool
    active: bool
    session_id: str | None = None
    mode: str = "manual"
    active_sessions: list[str] = Field(default_factory=list)


class ServerState:
    """Shared state for the API server."""

    def __init__(self, traces: TracesSource):
        self.traces = traces
        self._session_cache: dict[str, SessionCacheEntry] = {}


@dataclass
class SessionPairCache:
    """Cached file paths and exchange summary for a single pair."""

    request_path: Path | None = None
    response_path: Path | None = None
    summary: ExchangeSummary | None = None


@dataclass
class SessionCacheEntry:
    """Cached data derived from a session directory."""

    cache_key: tuple[int, int, int]
    summary: SessionSummary
    overview: SessionOverview
    pairs: dict[str, SessionPairCache]


SESSION_ID_TIMESTAMP_RE = re.compile(
    r"^session_(\d{8}_\d{6})(?:_[a-zA-Z0-9][a-zA-Z0-9_-]{0,63})?$"
)
SPLIT_FILE_TIMESTAMP_RE = re.compile(
    r"^\d+_(?:request|response)_(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.json$"
)


def _parse_iso_datetime(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a naive (UTC) datetime."""
    if not isinstance(value, str) or not value:
        return None

    normalized = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        return dt.replace(tzinfo=None)
    except ValueError:
        return None


def _parse_session_timestamp(session_id: str) -> datetime | None:
    """Parse timestamps from session directory names, including collision suffixes."""
    match = SESSION_ID_TIMESTAMP_RE.match(session_id)
    if not match:
        return None

    try:
        return datetime.strptime(match.group(1), "%Y%m%d_%H%M%S")
    except ValueError:
        return None


def _parse_split_filename_timestamp(filename: str) -> datetime | None:
    """Parse timestamps embedded in split request/response filenames."""
    match = SPLIT_FILE_TIMESTAMP_RE.match(filename)
    if not match:
        return None

    try:
        return datetime.strptime(match.group(1), "%Y-%m-%d_%H-%M-%S")
    except ValueError:
        return None


def _read_session_metadata(session_dir: Path) -> dict[str, Any]:
    """Read persisted session_meta.json, returning an empty dict if absent or invalid."""
    metadata_path = session_dir / SESSION_METADATA_FILE
    if not metadata_path.exists():
        return {}

    try:
        with open(metadata_path, encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read session metadata %s: %s", metadata_path, exc)
        return {}

    return payload if isinstance(payload, dict) else {}


def _compute_session_cache_key(session_dir: Path) -> tuple[int, int, int]:
    """Build a cache invalidation key covering dir mtime, JSON file count, and meta mtime."""
    dir_stat = session_dir.stat()
    json_count = 0
    with os.scandir(session_dir) as entries:
        for entry in entries:
            if entry.name.endswith(".json") and entry.is_file():
                json_count += 1
    meta_path = session_dir / SESSION_METADATA_FILE
    try:
        meta_mtime_ns = meta_path.stat().st_mtime_ns
    except OSError:
        meta_mtime_ns = 0
    return (dir_stat.st_mtime_ns, json_count, meta_mtime_ns)


def _is_openai_format(body: object) -> bool:
    """Best-effort detection for OpenAI-style request payloads."""
    if not isinstance(body, dict):
        return False

    tools = body.get("tools")
    if isinstance(tools, list) and any(
        isinstance(tool, dict) and tool.get("type") == "function" for tool in tools
    ):
        return True

    messages = body.get("messages")
    if isinstance(messages, list):
        for message in messages:
            if not isinstance(message, dict):
                continue
            if message.get("role") in {"tool", "developer"} or "tool_calls" in message:
                return True
        if "system" not in body and any(
            isinstance(message, dict) and message.get("role") == "system" for message in messages
        ):
            return True

    return False


RESPONSES_URL_RE = re.compile(r"/responses(?:/|\?|#|$)")
GEMINI_OPENAI_COMPAT_RE = re.compile(r"/openai(?:/|\?|#|$)", re.IGNORECASE)
GEMINI_URL_ACTION_RE = re.compile(
    r":(?:streamGenerateContent|generateContent|countTokens)(?:\?|#|$)", re.IGNORECASE
)
GEMINI_MODEL_PATH_RE = re.compile(r"/models/([^/:?#]+)")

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


def _unwrap_gemini_request(body: dict[str, Any]) -> dict[str, Any]:
    """Return the inner Gemini request payload, unwrapping Cloud Code Assist envelopes."""
    inner = body.get("request")
    if isinstance(inner, dict) and any(key in inner for key in _GEMINI_REQUEST_KEYS):
        return inner
    return body


def _unwrap_gemini_response(body: dict[str, Any]) -> dict[str, Any]:
    """Return the inner Gemini response payload, unwrapping Cloud Code Assist envelopes."""
    inner = body.get("response")
    if isinstance(inner, dict) and any(key in inner for key in _GEMINI_RESPONSE_KEYS):
        return inner
    return body


def _is_gemini_request(body: object, url: str | None = None) -> bool:
    """Best-effort detection for Google Gemini API request payloads."""
    if not isinstance(body, dict):
        return False
    if isinstance(url, str) and url and GEMINI_OPENAI_COMPAT_RE.search(url):
        return False
    if "messages" in body:
        return False

    if isinstance(url, str) and url and GEMINI_URL_ACTION_RE.search(url):
        return True

    inner = _unwrap_gemini_request(body)
    if "contents" in inner or "systemInstruction" in inner or "system_instruction" in inner:
        return True

    tools = inner.get("tools")
    if isinstance(tools, list) and any(
        isinstance(tool, dict)
        and ("functionDeclarations" in tool or "function_declarations" in tool)
        for tool in tools
    ):
        return True

    return False


def _clean_model_name(model: object) -> str | None:
    """Normalize a model string, stripping any leading 'models/' resource prefix."""
    if not isinstance(model, str):
        return None
    cleaned = model.strip()
    if not cleaned:
        return None
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/") :]
    return cleaned or None


def _extract_request_model(body: dict[str, Any], url: str | None = None) -> str | None:
    """Extract the model name from the request body or Gemini REST URL."""
    model = _clean_model_name(body.get("model"))
    if model:
        return model
    if isinstance(url, str) and url:
        match = GEMINI_MODEL_PATH_RE.search(url)
        if match:
            return match.group(1)
    return None


def _extract_response_model(body: object) -> str | None:
    """Extract the model name from a response body (or legacy chunk array)."""
    if isinstance(body, list):
        for item in reversed(body):
            model = _extract_response_model(item)
            if model:
                return model
        return None
    if not isinstance(body, dict):
        return None
    inner = _unwrap_gemini_response(body)
    for key in ("modelVersion", "model_version", "model"):
        model = _clean_model_name(inner.get(key))
        if model:
            return model
    return None


def _extract_gemini_system_text(inner: dict[str, Any]) -> str:
    """Extract readable system instruction text from an unwrapped Gemini request."""
    si = inner.get("systemInstruction")
    if si is None:
        si = inner.get("system_instruction")
    if isinstance(si, str):
        return si.strip()
    if isinstance(si, dict):
        parts = si.get("parts")
        if isinstance(parts, list):
            texts = [
                part["text"]
                for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ]
            if texts:
                return "\n".join(texts).strip()
            return _stringify_content(parts).strip()
    return _stringify_content(si).strip()


def _is_openai_responses_request(body: object, url: str | None = None) -> bool:
    """Best-effort detection for OpenAI Responses API request payloads.

    Responses API requests carry the prompt in ``input`` (a string or a list
    of items) instead of ``messages``.

    When the request URL is available it takes priority: embeddings requests
    also carry a top-level ``input`` without ``messages`` and must not be
    treated as Responses chat payloads. Without a URL, fall back to
    body-only heuristics that require Responses-specific fields beyond a
    bare ``input``.
    """
    if not isinstance(body, dict):
        return False
    if "messages" in body:
        return False

    if isinstance(url, str) and url:
        return bool(RESPONSES_URL_RE.search(url))

    if "input" not in body or not isinstance(body.get("input"), list | str):
        return False

    # Body-only fallback: embeddings bodies have none of these fields
    return any(key in body for key in ("instructions", "previous_response_id", "max_output_tokens"))


def _stringify_content(value: object) -> str:
    """Convert provider-specific content blocks to a readable string."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return ""
    return str(value)


def _extract_system_prompt_key(body: object, url: str | None = None) -> str:
    """Extract a stable system prompt key without sending full raw payloads."""
    if not isinstance(body, dict):
        return ""

    if _is_openai_responses_request(body, url):
        raw_key = _stringify_content(body.get("instructions")).strip()
        return hashlib.sha1(raw_key.encode("utf-8")).hexdigest() if raw_key else ""

    if _is_gemini_request(body, url):
        raw_key = _extract_gemini_system_text(_unwrap_gemini_request(body))
        return hashlib.sha1(raw_key.encode("utf-8")).hexdigest() if raw_key else ""

    if _is_openai_format(body):
        messages = body.get("messages")
        if not isinstance(messages, list):
            return ""
        parts: list[str] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            if message.get("role") not in {"system", "developer"}:
                continue
            rendered = _stringify_content(message.get("content")).strip()
            if rendered:
                parts.append(rendered)
        raw_key = "\n".join(parts)
        return hashlib.sha1(raw_key.encode("utf-8")).hexdigest() if raw_key else ""

    system = body.get("system")
    raw_key = _stringify_content(system).strip()
    return hashlib.sha1(raw_key.encode("utf-8")).hexdigest() if raw_key else ""


def _extract_request_tool_names(body: object, url: str | None = None) -> list[str]:
    """Collect tool-use names embedded in request/response content."""
    if not isinstance(body, dict):
        return []

    names: list[str] = []
    if _is_openai_responses_request(body, url):
        tools = body.get("tools")
        if isinstance(tools, list):
            for tool in tools:
                if not isinstance(tool, dict):
                    continue
                name = tool.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name)
        items = body.get("input")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("type") == "function_call":
                    name = item.get("name")
                    if isinstance(name, str) and name.strip():
                        names.append(name)
        return names

    if _is_gemini_request(body, url):
        inner = _unwrap_gemini_request(body)
        tools = inner.get("tools")
        if isinstance(tools, list):
            for tool in tools:
                if not isinstance(tool, dict):
                    continue
                decls = tool.get("functionDeclarations") or tool.get("function_declarations")
                if not isinstance(decls, list):
                    continue
                for decl in decls:
                    if not isinstance(decl, dict):
                        continue
                    name = decl.get("name")
                    if isinstance(name, str) and name.strip():
                        names.append(name)
        contents = inner.get("contents")
        if isinstance(contents, list):
            for item in contents:
                if not isinstance(item, dict):
                    continue
                parts = item.get("parts")
                if not isinstance(parts, list):
                    continue
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    fc = part.get("functionCall") or part.get("function_call")
                    if isinstance(fc, dict):
                        name = fc.get("name")
                        if isinstance(name, str) and name.strip():
                            names.append(name)
        return names

    if _is_openai_format(body):
        messages = body.get("messages")
        if not isinstance(messages, list):
            return names
        for message in messages:
            if not isinstance(message, dict):
                continue
            tool_calls = message.get("tool_calls")
            if not isinstance(tool_calls, list):
                continue
            for tool_call in tool_calls:
                if not isinstance(tool_call, dict):
                    continue
                function = tool_call.get("function")
                if not isinstance(function, dict):
                    continue
                name = function.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name)
        return names

    messages = body.get("messages")
    if not isinstance(messages, list):
        return names
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = block.get("name")
            if isinstance(name, str) and name.strip():
                names.append(name)
    return names


def _extract_gemini_response_tool_names(body: object) -> list[str]:
    """Collect functionCall tool names from a Gemini response dict or chunk list."""
    if isinstance(body, list):
        names: list[str] = []
        for item in body:
            names.extend(_extract_gemini_response_tool_names(item))
        return names
    if not isinstance(body, dict):
        return []
    inner = _unwrap_gemini_response(body)
    candidates = inner.get("candidates")
    if not isinstance(candidates, list):
        return []
    names = []
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        cand_content = cand.get("content")
        if not isinstance(cand_content, dict):
            continue
        parts = cand_content.get("parts")
        if not isinstance(parts, list):
            continue
        for part in parts:
            if not isinstance(part, dict):
                continue
            fc = part.get("functionCall") or part.get("function_call")
            if isinstance(fc, dict):
                name = fc.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name)
    return names


def _extract_response_tool_names(body: object) -> list[str]:
    """Collect tool-use names emitted by the model response."""
    if isinstance(body, list):
        return _extract_gemini_response_tool_names(body)
    if not isinstance(body, dict):
        return []

    names: list[str] = []
    choices = body.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message")
            if not isinstance(message, dict):
                continue
            tool_calls = message.get("tool_calls")
            if not isinstance(tool_calls, list):
                continue
            for tool_call in tool_calls:
                if not isinstance(tool_call, dict):
                    continue
                function = tool_call.get("function")
                if not isinstance(function, dict):
                    continue
                name = function.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name)
        if names:
            return names

    output = body.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "function_call":
                continue
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                names.append(name)
        if names:
            return names

    content = body.get("content")
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = block.get("name")
            if isinstance(name, str) and name.strip():
                names.append(name)
        if names:
            return names

    return _extract_gemini_response_tool_names(body)


def _extract_response_usage_dict(body: object) -> object:
    """Extract usage or usageMetadata dict from a response body or chunk array."""
    if isinstance(body, list):
        for item in reversed(body):
            usage = _extract_response_usage_dict(item)
            if isinstance(usage, dict) and usage:
                return usage
        return None
    if not isinstance(body, dict):
        return None
    inner = _unwrap_gemini_response(body)
    for key in ("usage", "usageMetadata", "usage_metadata"):
        usage = inner.get(key)
        if isinstance(usage, dict):
            return usage
    return None


def _normalize_usage_metrics(raw_usage: object) -> UsageMetrics | None:
    """Normalize OpenAI/Anthropic/Gemini usage payloads to a common shape."""
    if not isinstance(raw_usage, dict):
        return None

    def safe_number(value: object) -> int | None:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return int(value)
        return None

    input_tokens = safe_number(raw_usage.get("input_tokens"))
    if input_tokens is None:
        input_tokens = safe_number(raw_usage.get("prompt_tokens"))
    if input_tokens is None:
        input_tokens = safe_number(raw_usage.get("promptTokenCount"))
    if input_tokens is None:
        input_tokens = safe_number(raw_usage.get("prompt_token_count"))

    output_tokens = safe_number(raw_usage.get("output_tokens"))
    if output_tokens is None:
        output_tokens = safe_number(raw_usage.get("completion_tokens"))
    if output_tokens is None:
        cand_tokens = safe_number(raw_usage.get("candidatesTokenCount"))
        if cand_tokens is None:
            cand_tokens = safe_number(raw_usage.get("candidates_token_count"))
        thought_tokens = safe_number(raw_usage.get("thoughtsTokenCount"))
        if thought_tokens is None:
            thought_tokens = safe_number(raw_usage.get("thoughts_token_count"))
        if cand_tokens is not None or thought_tokens is not None:
            output_tokens = (cand_tokens or 0) + (thought_tokens or 0)

    total_tokens = safe_number(raw_usage.get("total_tokens"))
    if total_tokens is None:
        total_tokens = safe_number(raw_usage.get("totalTokenCount"))
    if total_tokens is None:
        total_tokens = safe_number(raw_usage.get("total_token_count"))

    if input_tokens is None and output_tokens is None and total_tokens is None:
        return None

    if input_tokens is None and total_tokens is not None and output_tokens is not None:
        input_tokens = max(total_tokens - output_tokens, 0)

    if output_tokens is None and total_tokens is not None and input_tokens is not None:
        output_tokens = max(total_tokens - input_tokens, 0)

    input_final = input_tokens if input_tokens is not None else total_tokens or 0
    output_final = output_tokens if output_tokens is not None else 0
    total_final = total_tokens if total_tokens is not None else input_final + output_final
    return UsageMetrics(
        input_tokens=input_final,
        output_tokens=output_final,
        total_tokens=total_final,
    )


def _empty_exchange_summary(sequence_id: str) -> ExchangeSummary:
    """Create a default exchange summary before payload enrichment."""
    fallback_id = f"seq-{sequence_id}"
    return ExchangeSummary(
        id=fallback_id,
        sequence_id=sequence_id,
        timestamp="",
        request_method="POST",
        request_url="",
        status_code=0,
        latency_ms=0.0,
        model="unknown-model",
        system_prompt_key="",
        usage=None,
        has_response=False,
        tool_names=[],
    )


def _parse_session_file(file_path: Path) -> tuple[str, str] | None:
    """Parse the sequence id and record kind from a split record filename."""
    if file_path.name in {SESSION_ANNOTATIONS_FILE, SESSION_METADATA_FILE}:
        return None
    parts = file_path.stem.split("_")
    if len(parts) < 2:
        return None
    sequence_id, record_type = parts[0], parts[1]
    if record_type not in {"request", "response"}:
        return None
    return sequence_id, record_type


def _build_session_cache_entry(session_dir: Path) -> SessionCacheEntry:
    """Build a cache entry containing the sidebar summary and request-list overview."""
    request_count = 0
    total_latency_ms = 0.0
    total_tokens = 0
    failed_count = 0
    session_meta = _read_session_metadata(session_dir)
    earliest_timestamp: datetime | None = _parse_iso_datetime(session_meta.get("started_at"))
    latest_timestamp: datetime | None = None
    oldest_file_timestamp: datetime | None = None
    oldest_record_file_mtime: datetime | None = None
    pair_cache: dict[str, SessionPairCache] = {}

    started_at = perf_counter()

    def _numeric_key(file_path: Path) -> tuple[int, str]:
        """Extract a numeric key from a filename for natural sorting."""
        name = file_path.name
        match = re.match(r"^(\d+)", name)
        if match:
            return int(match.group(1)), name
        return 999999, name

    for file_path in sorted(session_dir.glob("*.json"), key=_numeric_key):
        request_usage = None
        parsed = _parse_session_file(file_path)
        if parsed is None:
            continue

        sequence_id, record_type = parsed
        pair_entry = pair_cache.setdefault(sequence_id, SessionPairCache())
        summary = pair_entry.summary or _empty_exchange_summary(sequence_id)

        file_stat = file_path.stat()
        file_mtime = datetime.fromtimestamp(file_stat.st_mtime)
        if oldest_record_file_mtime is None or file_mtime < oldest_record_file_mtime:
            oldest_record_file_mtime = file_mtime

        filename_timestamp = _parse_split_filename_timestamp(file_path.name)
        if filename_timestamp is not None:
            if earliest_timestamp is None or filename_timestamp < earliest_timestamp:
                earliest_timestamp = filename_timestamp
            if oldest_file_timestamp is None or filename_timestamp < oldest_file_timestamp:
                oldest_file_timestamp = filename_timestamp
            if latest_timestamp is None or filename_timestamp > latest_timestamp:
                latest_timestamp = filename_timestamp

        try:
            with open(file_path, encoding="utf-8") as f:
                payload = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to read session file %s: %s", file_path, exc)
            continue

        if not isinstance(payload, dict):
            continue

        record_timestamp = _parse_iso_datetime(payload.get("timestamp"))
        if record_timestamp is not None:
            if earliest_timestamp is None or record_timestamp < earliest_timestamp:
                earliest_timestamp = record_timestamp
            if latest_timestamp is None or record_timestamp > latest_timestamp:
                latest_timestamp = record_timestamp
            if not summary.timestamp:
                summary.timestamp = payload.get("timestamp", "")

        if record_type == "request":
            request_count += 1
            pair_entry.request_path = file_path

            request_id = payload.get("request_id")
            if isinstance(request_id, str) and request_id:
                summary.id = request_id

            summary.request_method = (
                payload.get("method")
                if isinstance(payload.get("method"), str) and payload.get("method")
                else summary.request_method
            )
            raw_url = payload.get("url")
            request_url = raw_url if isinstance(raw_url, str) and raw_url else None
            if request_url:
                summary.request_url = request_url

            body = payload.get("body")
            if isinstance(body, dict):
                model = _extract_request_model(body, request_url)
                if model:
                    summary.model = model

                system_prompt_key = _extract_system_prompt_key(body, request_url)
                if system_prompt_key:
                    summary.system_prompt_key = system_prompt_key

                for name in _extract_request_tool_names(body, request_url):
                    if name not in summary.tool_names:
                        summary.tool_names.append(name)

            request_usage = _normalize_usage_metrics(payload.get("usage"))
            if request_usage is not None:
                total_tokens += request_usage.total_tokens
                summary.usage = request_usage

        else:
            pair_entry.response_path = file_path
            summary.has_response = True

            status_code = payload.get("status_code")
            if isinstance(status_code, int | float):
                summary.status_code = int(status_code)
                if int(status_code) >= 400:
                    failed_count += 1
            elif status_code is None:
                failed_count += 1

            latency_ms = payload.get("latency_ms")
            if isinstance(latency_ms, int | float):
                summary.latency_ms = float(latency_ms)
                total_latency_ms += float(latency_ms)

            body = payload.get("body")
            if isinstance(body, dict | list):
                if summary.model == "unknown-model":
                    resp_model = _extract_response_model(body)
                    if resp_model:
                        summary.model = resp_model

                usage = _normalize_usage_metrics(_extract_response_usage_dict(body))
                if usage is not None:
                    # Response usage supersedes request usage to avoid double-counting
                    total_tokens -= request_usage.total_tokens if request_usage is not None else 0
                    total_tokens += usage.total_tokens
                    summary.usage = usage

                for name in _extract_response_tool_names(body):
                    if name not in summary.tool_names:
                        summary.tool_names.append(name)

        if not summary.timestamp:
            summary.timestamp = payload.get("timestamp", "")

        pair_entry.summary = summary

    parsed_timestamp = _parse_session_timestamp(session_dir.name)
    if earliest_timestamp is None:
        if oldest_file_timestamp is not None:
            earliest_timestamp = oldest_file_timestamp
            latest_timestamp = latest_timestamp or oldest_file_timestamp
        elif parsed_timestamp is not None:
            earliest_timestamp = parsed_timestamp
            latest_timestamp = latest_timestamp or parsed_timestamp
        elif oldest_record_file_mtime is not None:
            earliest_timestamp = oldest_record_file_mtime
            latest_timestamp = latest_timestamp or oldest_record_file_mtime
        else:
            fallback_timestamp = datetime.fromtimestamp(session_dir.stat().st_mtime)
            earliest_timestamp = fallback_timestamp
            latest_timestamp = latest_timestamp or fallback_timestamp

    duration_ms = 0
    if latest_timestamp is not None and earliest_timestamp is not None:
        duration_ms = max(
            int((latest_timestamp - earliest_timestamp).total_seconds() * 1000),
            0,
        )

    agent = session_meta.get("agent")
    external_session_id = session_meta.get("external_session_id")
    session_status = session_meta.get("status")
    capture_mode = session_meta.get("capture_mode")

    summary = SessionSummary(
        id=session_dir.name,
        timestamp=earliest_timestamp,
        request_count=request_count,
        total_latency_ms=total_latency_ms,
        total_tokens=total_tokens,
        duration_ms=duration_ms,
        failed_count=failed_count,
        agent=agent if isinstance(agent, str) else None,
        external_session_id=(
            external_session_id if isinstance(external_session_id, str) else None
        ),
        status=session_status if isinstance(session_status, str) else None,
        capture_mode=capture_mode if isinstance(capture_mode, str) else None,
    )
    overview = SessionOverview(
        id=session_dir.name,
        exchanges=[
            pair_entry.summary or _empty_exchange_summary(sequence_id)
            for sequence_id, pair_entry in sorted(
                pair_cache.items(),
                key=lambda x: (0, int(x[0])) if x[0].isdigit() else (1, x[0]),
            )
        ],
    )
    try:
        cache_key = _compute_session_cache_key(session_dir)
    except OSError:
        cache_key = (0, 0, 0)

    logger.debug(
        "Built session cache for %s in %.1fms (%d exchanges)",
        session_dir.name,
        (perf_counter() - started_at) * 1000,
        len(overview.exchanges),
    )
    return SessionCacheEntry(
        cache_key=cache_key,
        summary=summary,
        overview=overview,
        pairs=pair_cache,
    )


def _get_or_build_session_cache(state: ServerState, session_dir: Path) -> SessionCacheEntry:
    """Return a warm cache entry for a session directory."""
    try:
        cache_key = _compute_session_cache_key(session_dir)
    except OSError as exc:
        raise HTTPException(status_code=404, detail="Session not found") from exc

    cached = state._session_cache.get(session_dir.name)
    if cached is not None and cached.cache_key == cache_key:
        return cached

    entry = _build_session_cache_entry(session_dir)
    state._session_cache[session_dir.name] = entry
    return entry


def _read_pair_details(pair_cache: SessionPairCache) -> RequestResponsePair:
    """Read the full request/response JSON for a single exchange."""
    request_data: dict[str, Any] | None = None
    response_data: dict[str, Any] | None = None

    if pair_cache.request_path is not None:
        with open(pair_cache.request_path, encoding="utf-8") as f:
            payload = json.load(f)
            if isinstance(payload, dict):
                request_data = payload

    if pair_cache.response_path is not None:
        with open(pair_cache.response_path, encoding="utf-8") as f:
            payload = json.load(f)
            if isinstance(payload, dict):
                response_data = payload

    return RequestResponsePair(request=request_data, response=response_data)


def _is_session_dir(path: Path) -> bool:
    """Best-effort detection for captured session directories."""
    if not path.is_dir():
        return False

    if (path / SESSION_METADATA_FILE).exists() or (path / SESSION_ANNOTATIONS_FILE).exists():
        return True

    if _parse_session_timestamp(path.name) is not None:
        return True

    return any(path.glob("*.json"))


def _validate_session_id(session_id: str) -> None:
    """Validate session_id to prevent path traversal attacks.

    Session IDs must match the expected format: session_YYYYMMDD_HHMMSS
    """
    if not _parse_session_timestamp(session_id):
        raise HTTPException(status_code=400, detail="Invalid session ID format")


def create_app(traces: TracesSource) -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(title="LLM Interceptor API")
    state = ServerState(traces)

    # Enable CORS for development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # For dev only, restrict in prod if needed
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # API Endpoints

    @app.get("/api/status", response_model=WatchStatus)
    def get_status():
        """Get watch-mode status metadata for the UI."""
        traces_dir = state.traces.output_dir
        has_sessions = False
        if traces_dir.exists():
            has_sessions = any(p.is_dir() for p in traces_dir.glob("session_*"))

        current_session = state.traces.current_session
        raw_mode = getattr(state.traces, "watch_mode", "manual")
        mode = raw_mode if isinstance(raw_mode, str) else "manual"
        raw_active = getattr(state.traces, "active_session_ids", None)
        if isinstance(raw_active, list):
            active_sessions = [str(s) for s in raw_active]
        elif current_session is not None:
            active_sessions = [current_session.session_id]
        else:
            active_sessions = []

        return WatchStatus(
            output_dir=str(traces_dir),
            has_sessions=has_sessions,
            active=current_session is not None,
            session_id=current_session.session_id if current_session else None,
            mode=mode,
            active_sessions=active_sessions,
        )

    @app.get("/api/sessions", response_model=list[SessionSummary])
    def list_sessions():
        """List all captured sessions with cache-key invalidation."""
        traces_dir = state.traces.output_dir

        if not traces_dir.exists():
            return []

        session_dirs = [p for p in traces_dir.iterdir() if _is_session_dir(p)]
        sessions: list[SessionSummary] = []
        new_cache: dict[str, SessionCacheEntry] = {}

        for path in session_dirs:
            try:
                cache_key = _compute_session_cache_key(path)
            except OSError:
                continue

            cached = state._session_cache.get(path.name)
            if cached is not None and cached.cache_key == cache_key:
                new_cache[path.name] = cached
                sessions.append(cached.summary)
            else:
                entry = _build_session_cache_entry(path)
                new_cache[path.name] = entry
                sessions.append(entry.summary)

        state._session_cache = new_cache
        sessions.sort(key=lambda session: (session.timestamp, session.id))
        return sessions

    @app.get("/api/sessions/{session_id}", response_model=SessionOverview)
    def get_session(session_id: str):
        """Get a fast overview for a specific session."""
        _validate_session_id(session_id)
        session_dir = state.traces.output_dir / session_id

        if not session_dir.exists():
            raise HTTPException(status_code=404, detail="Session not found")

        started_at = perf_counter()
        entry = _get_or_build_session_cache(state, session_dir)
        logger.debug(
            "Served session overview %s in %.1fms (%d exchanges)",
            session_id,
            (perf_counter() - started_at) * 1000,
            len(entry.overview.exchanges),
        )
        return entry.overview

    @app.get("/api/sessions/{session_id}/exchanges/{sequence_id}", response_model=ExchangeDetail)
    def get_exchange_detail(session_id: str, sequence_id: str):
        """Get the full request/response payload for a single exchange."""
        _validate_session_id(session_id)
        session_dir = state.traces.output_dir / session_id

        if not session_dir.exists():
            raise HTTPException(status_code=404, detail="Session not found")

        entry = _get_or_build_session_cache(state, session_dir)
        pair_cache = entry.pairs.get(sequence_id)
        if pair_cache is None:
            raise HTTPException(status_code=404, detail="Exchange not found")

        try:
            pair = _read_pair_details(pair_cache)
        except (OSError, json.JSONDecodeError) as exc:
            logger.error("Error reading exchange %s/%s: %s", session_id, sequence_id, exc)
            raise HTTPException(status_code=500, detail="Failed to read exchange") from exc

        exchange_id = (
            pair_cache.summary.id if pair_cache.summary is not None else f"seq-{sequence_id}"
        )
        return ExchangeDetail(id=exchange_id, sequence_id=sequence_id, pair=pair)

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str):
        """Delete a captured session and all local files under it."""
        _validate_session_id(session_id)
        session_dir = state.traces.output_dir / session_id

        if not session_dir.exists() or not session_dir.is_dir():
            raise HTTPException(status_code=404, detail="Session not found")

        try:
            shutil.rmtree(session_dir)
        except Exception as e:
            logger.error(f"Error deleting session {session_id}: {e}")
            raise HTTPException(status_code=500, detail="Failed to delete session") from e

        return {"ok": True}

    @app.get("/api/active")
    async def get_active_session():
        """Get data for the currently active recording session."""
        current_session = state.traces.current_session

        if not current_session:
            return {"active": False, "session_id": None, "pairs": []}

        # If recording, we need to extract and merge from the global log on-the-fly
        # This is a bit complex, for now we'll return basic info
        # A full implementation would reuse StreamMerger logic here

        return {
            "active": True,
            "session_id": current_session.session_id,
            "pairs": [],  # TODO: Implement real-time merging
        }

    @app.get("/api/sessions/{session_id}/annotations", response_model=AnnotationData)
    def get_annotations(session_id: str):
        """Get annotations for a specific session."""
        _validate_session_id(session_id)
        session_dir = state.traces.output_dir / session_id

        if not session_dir.exists():
            raise HTTPException(status_code=404, detail="Session not found")

        annotations_file = session_dir / "annotations.json"

        if not annotations_file.exists():
            return AnnotationData()

        try:
            with open(annotations_file, encoding="utf-8") as f:
                data = json.load(f)
                return AnnotationData(**data)
        except Exception as e:
            logger.error(f"Error reading annotations for {session_id}: {e}")
            return AnnotationData()

    @app.put("/api/sessions/{session_id}/annotations", response_model=AnnotationData)
    def update_annotations(session_id: str, annotations: AnnotationData):
        """Update annotations for a specific session."""
        _validate_session_id(session_id)
        session_dir = state.traces.output_dir / session_id

        if not session_dir.exists():
            raise HTTPException(status_code=404, detail="Session not found")

        annotations_file = session_dir / "annotations.json"

        try:
            with open(annotations_file, "w", encoding="utf-8") as f:
                json.dump(annotations.model_dump(), f, ensure_ascii=False, indent=2)
            return annotations
        except Exception as e:
            logger.error(f"Error saving annotations for {session_id}: {e}")
            raise HTTPException(status_code=500, detail="Failed to save annotations") from e

    # Ensure consistent MIME type mappings before serving static assets
    _ensure_static_mime_types()

    # Serve static files (React UI)
    # The static directory should be adjacent to this file in the package
    static_dir = Path(__file__).parent / "static"

    if static_dir.exists():
        # Mount assets specifically for explicit access (higher priority)
        if (static_dir / "assets").exists():
            app.mount("/assets", StaticFiles(directory=str(static_dir / "assets")), name="assets")

        # Mount root for index.html and all assets
        # html=True allows serving index.html for the root path and subpaths (SPA support)
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")
    else:
        # Fallback for development/missing build
        @app.get("/")
        async def index():
            return {"message": "UI not built. Run 'npm run build' in ui/ directory."}

    return app


def run_server(traces: TracesSource, host: str = "127.0.0.1", port: int = 48080):
    """Run the API server."""
    import uvicorn

    app = create_app(traces)

    # Run uvicorn programmatically
    # In a real CLI tool, we might want to suppress some uvicorn logs
    config = uvicorn.Config(app, host=host, port=port, log_level="error")
    server = uvicorn.Server(config)

    # Run in the current thread (should be called from a dedicated thread)
    server.run()
