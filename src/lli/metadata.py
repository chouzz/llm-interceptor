"""Session/file timestamp helpers and provider metadata facade for LLM Interceptor."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timezone

from lli.providers import (
    UsageMetrics,
    clean_model_name,
    detect_provider,
    extract_cache_tokens,
    extract_request_model,
    extract_request_tool_names,
    extract_response_model,
    extract_response_tool_names,
    extract_response_usage_dict,
    extract_system_prompt_key,
    normalize_usage_metrics,
    stringify_content,
)
from lli.providers.gemini import is_gemini_request
from lli.providers.openai_chat import is_openai_chat_format as is_openai_format
from lli.providers.openai_responses import is_openai_responses_request
from lli.timeutil import parse_iso_datetime_aware

SESSION_ID_TIMESTAMP_RE = re.compile(
    r"^session_(\d{8}_\d{6}|\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})"
    r"(?:_[a-zA-Z0-9][a-zA-Z0-9_-]{0,63})?$"
)
SPLIT_FILE_TIMESTAMP_RE = re.compile(
    r"^\d+_(?:request|response)_(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.json$"
)


def parse_iso_datetime(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a naive (UTC) datetime."""
    dt = parse_iso_datetime_aware(value)
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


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


__all__ = [
    "SESSION_ID_TIMESTAMP_RE",
    "SPLIT_FILE_TIMESTAMP_RE",
    "UsageMetrics",
    "clean_model_name",
    "detect_provider",
    "extract_cache_tokens",
    "extract_client_session_id",
    "extract_request_model",
    "extract_request_tool_names",
    "extract_response_model",
    "extract_response_tool_names",
    "extract_response_usage_dict",
    "extract_system_prompt_key",
    "is_gemini_request",
    "is_openai_format",
    "is_openai_responses_request",
    "normalize_usage_metrics",
    "parse_iso_datetime",
    "parse_session_timestamp",
    "parse_split_filename_timestamp",
    "stringify_content",
]
