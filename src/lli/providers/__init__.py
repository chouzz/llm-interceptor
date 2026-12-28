"""Provider registry and per-provider stream/metadata implementations."""

from lli.providers.anthropic import AnthropicProvider
from lli.providers.base import (
    Provider,
    UsageMetrics,
    clean_model_name,
    extract_cache_tokens,
    normalize_usage_metrics,
    stringify_content,
)
from lli.providers.gemini import GeminiProvider
from lli.providers.openai_chat import OpenAIChatProvider
from lli.providers.openai_responses import OpenAIResponsesProvider
from lli.providers.registry import (
    detect_chunk_format,
    detect_provider,
    detect_provider_instance,
    extract_request_model,
    extract_request_tool_names,
    extract_response_model,
    extract_response_tool_calls,
    extract_response_tool_names,
    extract_response_usage_dict,
    extract_system_prompt_key,
    get_provider,
    merge_single_exchange,
    normalize_non_streaming_response,
)

__all__ = [
    "AnthropicProvider",
    "GeminiProvider",
    "OpenAIChatProvider",
    "OpenAIResponsesProvider",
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
    "stringify_content",
]
