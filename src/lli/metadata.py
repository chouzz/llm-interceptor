"""Shared provider detection and metadata extraction for LLM Interceptor."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

SESSION_ID_TIMESTAMP_RE = re.compile(
    r"^session_(\d{8}_\d{6}|\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})"
    r"(?:_[a-zA-Z0-9][a-zA-Z0-9_-]{0,63})?$"
)
SPLIT_FILE_TIMESTAMP_RE = re.compile(
    r"^\d+_(?:request|response)_(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.json$"
)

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


class UsageMetrics(BaseModel):
    """Normalized usage metrics exposed to the UI."""

    input_tokens: int
    output_tokens: int
    total_tokens: int


def parse_iso_datetime(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a naive (UTC) datetime."""
    if not isinstance(value, str) or not value:
        return None

    normalized = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def parse_session_timestamp(session_id: str) -> datetime | None:
    """Parse timestamps from session directory names, including collision suffixes."""
    match = SESSION_ID_TIMESTAMP_RE.match(session_id)
    if not match:
        return None

    raw_ts = match.group(1)
    fmt = "%Y-%m-%d_%H-%M-%S" if "-" in raw_ts else "%Y%m%d_%H%M%S"
    try:
        return datetime.strptime(raw_ts, fmt)
    except ValueError:
        return None


def parse_split_filename_timestamp(filename: str) -> datetime | None:
    """Parse timestamps embedded in split request/response filenames."""
    match = SPLIT_FILE_TIMESTAMP_RE.match(filename)
    if not match:
        return None

    try:
        return datetime.strptime(match.group(1), "%Y-%m-%d_%H-%M-%S")
    except ValueError:
        return None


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


def is_openai_format(body: object) -> bool:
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


def is_openai_responses_request(body: object, url: str | None = None) -> bool:
    """Best-effort detection for OpenAI Responses API request payloads."""
    if not isinstance(body, dict):
        return False
    if "messages" in body:
        return False

    if isinstance(url, str) and url:
        return bool(RESPONSES_URL_RE.search(url))

    if "input" not in body or not isinstance(body.get("input"), list | str):
        return False

    return any(key in body for key in ("instructions", "previous_response_id", "max_output_tokens"))


def is_gemini_request(body: object, url: str | None = None) -> bool:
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


def detect_provider(body: object, url: str | None = None) -> str:
    """Detect the API provider/format for an outgoing request."""
    if is_openai_responses_request(body, url):
        return "openai_responses"
    if is_gemini_request(body, url):
        return "gemini"
    if is_openai_format(body):
        return "openai"
    if isinstance(url, str) and "/chat/completions" in url:
        return "openai"
    if isinstance(body, dict) and ("system" in body or "messages" in body):
        return "anthropic"
    if isinstance(url, str) and "anthropic" in url.lower():
        return "anthropic"
    return "unknown"


def clean_model_name(model: object) -> str | None:
    """Normalize a model string, stripping any leading 'models/' resource prefix."""
    if not isinstance(model, str):
        return None
    cleaned = model.strip()
    if not cleaned:
        return None
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/") :]
    return cleaned or None


def extract_request_model(body: dict[str, Any], url: str | None = None) -> str | None:
    """Extract the model name from the request body or Gemini REST URL."""
    model = clean_model_name(body.get("model"))
    if model:
        return model
    if isinstance(url, str) and url:
        match = GEMINI_MODEL_PATH_RE.search(url)
        if match:
            return match.group(1)
    return None


def extract_response_model(body: object) -> str | None:
    """Extract the model name from a response body (or legacy chunk array)."""
    if isinstance(body, list):
        for item in reversed(body):
            model = extract_response_model(item)
            if model:
                return model
        return None
    if not isinstance(body, dict):
        return None
    inner = _unwrap_gemini_response(body)
    for key in ("modelVersion", "model_version", "model"):
        model = clean_model_name(inner.get(key))
        if model:
            return model
    return None


def stringify_content(value: object) -> str:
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
            return stringify_content(parts).strip()
    return stringify_content(si).strip()


def extract_system_prompt_key(body: object, url: str | None = None) -> str:
    """Extract a stable system prompt key without sending full raw payloads."""
    if not isinstance(body, dict):
        return ""

    if is_openai_responses_request(body, url):
        raw_key = stringify_content(body.get("instructions")).strip()
        return hashlib.sha1(raw_key.encode("utf-8")).hexdigest() if raw_key else ""

    if is_gemini_request(body, url):
        raw_key = _extract_gemini_system_text(_unwrap_gemini_request(body))
        return hashlib.sha1(raw_key.encode("utf-8")).hexdigest() if raw_key else ""

    if is_openai_format(body):
        messages = body.get("messages")
        if not isinstance(messages, list):
            return ""
        parts: list[str] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            if message.get("role") not in {"system", "developer"}:
                continue
            rendered = stringify_content(message.get("content")).strip()
            if rendered:
                parts.append(rendered)
        raw_key = "\n".join(parts)
        return hashlib.sha1(raw_key.encode("utf-8")).hexdigest() if raw_key else ""

    system = body.get("system")
    raw_key = stringify_content(system).strip()
    return hashlib.sha1(raw_key.encode("utf-8")).hexdigest() if raw_key else ""


def extract_request_tool_names(body: object, url: str | None = None) -> list[str]:
    """Collect tool-use names embedded in request content."""
    if not isinstance(body, dict):
        return []

    names: list[str] = []
    if is_openai_responses_request(body, url):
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

    if is_gemini_request(body, url):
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

    if is_openai_format(body):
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


def extract_response_tool_names(body: object) -> list[str]:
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


def extract_response_usage_dict(body: object) -> object:
    """Extract usage or usageMetadata dict from a response body or chunk array."""
    if isinstance(body, list):
        for item in reversed(body):
            usage = extract_response_usage_dict(item)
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


def _safe_number(value: object) -> int | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return int(value)
    return None


def normalize_usage_metrics(raw_usage: object) -> UsageMetrics | None:
    """Normalize OpenAI/Anthropic/Gemini usage payloads to a common shape."""
    if not isinstance(raw_usage, dict):
        return None

    input_tokens = _safe_number(raw_usage.get("input_tokens"))
    if input_tokens is None:
        input_tokens = _safe_number(raw_usage.get("prompt_tokens"))
    if input_tokens is None:
        input_tokens = _safe_number(raw_usage.get("promptTokenCount"))
    if input_tokens is None:
        input_tokens = _safe_number(raw_usage.get("prompt_token_count"))

    output_tokens = _safe_number(raw_usage.get("output_tokens"))
    if output_tokens is None:
        output_tokens = _safe_number(raw_usage.get("completion_tokens"))
    if output_tokens is None:
        cand_tokens = _safe_number(raw_usage.get("candidatesTokenCount"))
        if cand_tokens is None:
            cand_tokens = _safe_number(raw_usage.get("candidates_token_count"))
        thought_tokens = _safe_number(raw_usage.get("thoughtsTokenCount"))
        if thought_tokens is None:
            thought_tokens = _safe_number(raw_usage.get("thoughts_token_count"))
        if cand_tokens is not None or thought_tokens is not None:
            output_tokens = (cand_tokens or 0) + (thought_tokens or 0)

    total_tokens = _safe_number(raw_usage.get("total_tokens"))
    if total_tokens is None:
        total_tokens = _safe_number(raw_usage.get("totalTokenCount"))
    if total_tokens is None:
        total_tokens = _safe_number(raw_usage.get("total_token_count"))

    if input_tokens is None and output_tokens is None and total_tokens is None:
        return None

    if input_tokens is None and total_tokens is not None and output_tokens is not None:
        input_tokens = max(total_tokens - output_tokens, 0)

    if output_tokens is None and total_tokens is not None and input_tokens is not None:
        output_tokens = max(total_tokens - input_tokens, 0)

    input_final = input_tokens if input_tokens is not None else total_tokens or 0
    output_final = output_tokens if output_tokens is not None else 0
    if total_tokens is not None:
        total_final = total_tokens
    else:
        # Anthropic omits total_tokens and excludes cache tokens from input_tokens.
        cache_read = _safe_number(raw_usage.get("cache_read_input_tokens")) or 0
        cache_write = _safe_number(raw_usage.get("cache_creation_input_tokens")) or 0
        total_final = input_final + output_final + cache_read + cache_write
    return UsageMetrics(
        input_tokens=input_final,
        output_tokens=output_final,
        total_tokens=total_final,
    )


def extract_cache_tokens(raw_usage: object) -> tuple[int | None, int | None]:
    """Extract normalized (cache_read_tokens, cache_write_tokens) from usage payload."""
    if not isinstance(raw_usage, dict):
        return None, None

    cache_read = _safe_number(raw_usage.get("cache_read_input_tokens"))
    if cache_read is None:
        cache_read = _safe_number(raw_usage.get("cachedContentTokenCount"))
    if cache_read is None:
        cache_read = _safe_number(raw_usage.get("cached_content_token_count"))
    if cache_read is None:
        details = raw_usage.get("prompt_tokens_details") or raw_usage.get("input_tokens_details")
        if isinstance(details, dict):
            cache_read = _safe_number(details.get("cached_tokens"))

    cache_write = _safe_number(raw_usage.get("cache_creation_input_tokens"))
    return cache_read, cache_write


def extract_client_session_id(headers: object) -> str | None:
    """Extract X-Claude-Code-Session-Id from request headers (case-insensitive)."""
    if not isinstance(headers, Mapping):
        return None
    for key, val in headers.items():
        if str(key).lower() == "x-claude-code-session-id" and isinstance(val, str):
            stripped = val.strip()
            if stripped:
                return stripped
    return None
