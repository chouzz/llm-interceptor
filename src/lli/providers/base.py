"""Shared provider protocol, response envelope helpers, and usage normalization."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, model_serializer


class UsageMetrics(BaseModel):
    """Normalized usage metrics exposed to the UI."""

    input_tokens: int
    output_tokens: int
    total_tokens: int
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler: Any) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if data.get("cache_read_tokens") is None:
            data.pop("cache_read_tokens", None)
        if data.get("cache_write_tokens") is None:
            data.pop("cache_write_tokens", None)
        return data


@runtime_checkable
class Provider(Protocol):
    """Interface implemented by each LLM API provider module."""

    name: str

    def matches_request(self, body: object, url: str | None = None) -> bool:
        """Return True if an outgoing request belongs to this provider."""
        ...

    def matches_chunk_content(self, content: dict[str, Any]) -> bool:
        """Return True if a parsed SSE chunk payload belongs to this provider."""
        ...

    def rebuild_stream_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """Rebuild a complete response record from sorted SSE chunks and meta."""
        ...

    def normalize_response(self, resp_record: dict[str, Any]) -> dict[str, Any]:
        """Normalize a non-streaming response record (no-op for most providers)."""
        ...

    def extract_request_model(self, body: dict[str, Any], url: str | None = None) -> str | None:
        """Extract the model name from an outgoing request."""
        ...

    def extract_system_prompt_key(self, body: dict[str, Any], url: str | None = None) -> str:
        """Return a stable SHA-1 key for the request's system prompt, or ''."""
        ...

    def extract_request_tool_names(self, body: dict[str, Any], url: str | None = None) -> list[str]:
        """Collect tool names referenced in an outgoing request."""
        ...

    def extract_response_tool_names(self, body: object) -> list[str]:
        """Collect tool names emitted in a response body."""
        ...

    def extract_response_tool_calls(self, body: object) -> list[dict[str, Any]]:
        """Collect lightweight tool call summaries emitted in a response body."""
        ...

    def extract_response_model(self, body: object) -> str | None:
        """Extract the model name from a response body."""
        ...

    def extract_response_usage(self, body: object) -> object:
        """Extract the raw usage dictionary from a response body."""
        ...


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


def hash_system_prompt(raw_text: str) -> str:
    """Hash non-empty system prompt text with SHA-1."""
    return hashlib.sha1(raw_text.encode("utf-8")).hexdigest() if raw_text else ""


TOOL_CALL_ARGS_PREVIEW_LIMIT = 300


def format_tool_args_preview(
    args: object,
    max_chars: int = TOOL_CALL_ARGS_PREVIEW_LIMIT,
) -> tuple[str, bool]:
    """Serialize tool call arguments to a compact preview string and truncation flag."""
    if args is None:
        return "", False
    if isinstance(args, str):
        raw = args.strip()
        if not raw:
            return "", False
        try:
            parsed = json.loads(raw)
        except ValueError:
            text = raw
        else:
            text = json.dumps(parsed, ensure_ascii=False)
    elif isinstance(args, dict | list):
        text = json.dumps(args, ensure_ascii=False)
    else:
        text = str(args)

    if len(text) > max_chars:
        return text[: max_chars - 1] + "…", True
    return text, False


def build_response_tool_call(
    name: str,
    *,
    call_id: object = None,
    args: object = None,
) -> dict[str, Any]:
    """Build a normalized lightweight response tool call summary dict."""
    args_preview, truncated = format_tool_args_preview(args)
    entry: dict[str, Any] = {"name": name.strip()}
    if isinstance(call_id, str) and call_id.strip():
        entry["id"] = call_id.strip()
    if args_preview:
        entry["args_preview"] = args_preview
    if truncated:
        entry["args_truncated"] = True
    return entry


def extract_first_chunk_envelope(
    chunks: list[dict[str, Any]],
    meta: dict[str, Any],
) -> tuple[Any, Any, dict[str, str]]:
    """Extract (status_code, timestamp, headers) from the first dict chunk or meta."""
    status_code = meta.get("status_code", 200)
    timestamp = None
    headers: dict[str, str] = {}
    for chunk in chunks:
        if not isinstance(chunk.get("content"), dict):
            continue
        timestamp = chunk.get("timestamp")
        status_code = chunk.get("status_code", status_code)
        headers = chunk.get("headers", {})
        break
    return status_code, timestamp, headers


def build_stream_response_record(
    request_id: str,
    body: dict[str, Any],
    meta: dict[str, Any],
    *,
    status_code: Any,
    timestamp: Any,
    headers: dict[str, str],
) -> dict[str, Any]:
    """Build the unified response record dict returned by stream rebuilders."""
    response: dict[str, Any] = {
        "type": "response",
        "request_id": request_id,
        "status_code": status_code,
        "body": body,
        "latency_ms": meta.get("total_latency_ms", 0),
    }
    if timestamp:
        response["timestamp"] = timestamp
    if headers:
        response["headers"] = headers
    return response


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

    details = raw_usage.get("prompt_tokens_details") or raw_usage.get("input_tokens_details")

    cache_read = _safe_number(raw_usage.get("cache_read_input_tokens"))
    if cache_read is None:
        cache_read = _safe_number(raw_usage.get("cachedContentTokenCount"))
    if cache_read is None:
        cache_read = _safe_number(raw_usage.get("cached_content_token_count"))
    if cache_read is None and isinstance(details, dict):
        cache_read = _safe_number(details.get("cached_tokens"))

    cache_write = _safe_number(raw_usage.get("cache_creation_input_tokens"))
    if cache_write is None and isinstance(details, dict):
        cache_write = _safe_number(details.get("created_cache_tokens"))
    return cache_read, cache_write
