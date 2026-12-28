"""Provider registry and unified dispatch helpers."""

from __future__ import annotations

from typing import Any

from lli.providers.anthropic import AnthropicProvider
from lli.providers.base import (
    Provider,
    UsageMetrics,
    clean_model_name,
    extract_cache_tokens,
    normalize_usage_metrics,
)
from lli.providers.gemini import GeminiProvider, unwrap_gemini_response
from lli.providers.openai_chat import OpenAIChatProvider
from lli.providers.openai_responses import OpenAIResponsesProvider

_ANTHROPIC = AnthropicProvider()
_OPENAI_CHAT = OpenAIChatProvider()
_OPENAI_RESPONSES = OpenAIResponsesProvider()
_GEMINI = GeminiProvider()

# Ordered by specificity so overlapping request shapes resolve deterministically.
REQUEST_PROVIDERS: tuple[Provider, ...] = (
    _OPENAI_RESPONSES,
    _GEMINI,
    _OPENAI_CHAT,
    _ANTHROPIC,
)

# Ordered to match historical SSE chunk format detection precedence.
CHUNK_PROVIDERS: tuple[Provider, ...] = (
    _ANTHROPIC,
    _OPENAI_RESPONSES,
    _OPENAI_CHAT,
    _GEMINI,
)

_PROVIDERS_BY_NAME: dict[str, Provider] = {
    provider.name: provider for provider in REQUEST_PROVIDERS
}


def get_provider(name: str) -> Provider | None:
    """Return the provider instance for a canonical provider name."""
    return _PROVIDERS_BY_NAME.get(name)


def detect_provider_instance(body: object, url: str | None = None) -> Provider | None:
    """Return the matching Provider instance for an outgoing request, or None."""
    for provider in REQUEST_PROVIDERS:
        if provider.matches_request(body, url):
            return provider
    return None


def detect_provider(body: object, url: str | None = None) -> str:
    """Detect the API provider/format for an outgoing request."""
    provider = detect_provider_instance(body, url)
    return provider.name if provider is not None else "unknown"


def detect_chunk_format(chunks: list[dict[str, Any]]) -> str:
    """Detect which provider format produced a list of SSE response chunks."""
    for chunk in chunks:
        content = chunk.get("content", {})
        if not isinstance(content, dict):
            continue
        for provider in CHUNK_PROVIDERS:
            if provider.matches_chunk_content(content):
                return provider.name
    return _ANTHROPIC.name


def merge_single_exchange(
    request_id: str,
    chunks: list[dict[str, Any]],
    meta: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Merge streaming response chunks and meta for a single captured exchange."""
    sorted_chunks = sorted(
        chunks,
        key=lambda x: int(x.get("chunk_index", 0)) if str(x.get("chunk_index", 0)).isdigit() else 0,
    )
    api_format = detect_chunk_format(sorted_chunks)
    provider = _PROVIDERS_BY_NAME.get(api_format, _OPENAI_CHAT)
    response = provider.rebuild_stream_response(request_id, sorted_chunks, meta)

    if headers and not response.get("headers"):
        response["headers"] = headers
    if meta.get("timestamp") and not response.get("timestamp"):
        response["timestamp"] = meta["timestamp"]
    return response


def normalize_non_streaming_response(resp_record: dict[str, Any]) -> dict[str, Any]:
    """Normalize a non-streaming response record (e.g. Gemini JSON-array streams)."""
    return _GEMINI.normalize_response(resp_record)


def extract_request_model(body: dict[str, Any], url: str | None = None) -> str | None:
    """Extract the model name from the request body or provider URL."""
    model = clean_model_name(body.get("model"))
    if model:
        return model
    provider = detect_provider_instance(body, url)
    if provider is not None:
        return provider.extract_request_model(body, url)
    return _GEMINI.extract_request_model(body, url)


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
    inner = unwrap_gemini_response(body)
    for key in ("modelVersion", "model_version", "model"):
        model = clean_model_name(inner.get(key))
        if model:
            return model
    return None


def extract_system_prompt_key(body: object, url: str | None = None) -> str:
    """Extract a stable system prompt key without sending full raw payloads."""
    if not isinstance(body, dict):
        return ""
    provider = detect_provider_instance(body, url) or _ANTHROPIC
    return provider.extract_system_prompt_key(body, url)


def extract_request_tool_names(body: object, url: str | None = None) -> list[str]:
    """Collect tool-use names embedded in request content."""
    if not isinstance(body, dict):
        return []
    provider = detect_provider_instance(body, url) or _ANTHROPIC
    return provider.extract_request_tool_names(body, url)


def extract_response_tool_names(body: object) -> list[str]:
    """Collect tool-use names emitted by the model response."""
    return [tc["name"] for tc in extract_response_tool_calls(body)]


def extract_response_tool_calls(body: object) -> list[dict[str, Any]]:
    """Collect lightweight tool call summaries emitted by the model response."""
    if isinstance(body, list):
        return _GEMINI.extract_response_tool_calls(body)
    if not isinstance(body, dict):
        return []
    for provider in (_OPENAI_CHAT, _OPENAI_RESPONSES, _ANTHROPIC, _GEMINI):
        calls = provider.extract_response_tool_calls(body)
        if calls:
            return calls
    return []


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
    inner = unwrap_gemini_response(body)
    for key in ("usage", "usageMetadata", "usage_metadata"):
        usage = inner.get(key)
        if isinstance(usage, dict):
            return usage
    return None


__all__ = [
    "CHUNK_PROVIDERS",
    "REQUEST_PROVIDERS",
    "Provider",
    "UsageMetrics",
    "clean_model_name",
    "detect_chunk_format",
    "detect_provider",
    "detect_provider_instance",
    "extract_cache_tokens",
    "extract_request_model",
    "extract_request_tool_names",
    "extract_response_model",
    "extract_response_tool_calls",
    "extract_response_tool_names",
    "extract_response_usage_dict",
    "extract_system_prompt_key",
    "get_provider",
    "merge_single_exchange",
    "normalize_non_streaming_response",
    "normalize_usage_metrics",
]
