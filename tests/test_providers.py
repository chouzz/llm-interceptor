"""Tests for the unified lli.providers package and registry."""

from __future__ import annotations

from lli.providers import (
    Provider,
    detect_chunk_format,
    detect_provider,
    extract_request_model,
    extract_request_tool_names,
    extract_response_model,
    extract_response_tool_names,
    extract_response_usage_dict,
    extract_system_prompt_key,
    get_provider,
    merge_single_exchange,
    normalize_non_streaming_response,
    normalize_usage_metrics,
)
from lli.providers.registry import CHUNK_PROVIDERS, REQUEST_PROVIDERS


def test_all_registered_providers_satisfy_protocol() -> None:
    for provider in (*REQUEST_PROVIDERS, *CHUNK_PROVIDERS):
        assert isinstance(provider, Provider)

    assert get_provider("anthropic") is not None
    assert get_provider("openai") is not None
    assert get_provider("openai_responses") is not None
    assert get_provider("gemini") is not None
    assert get_provider("nonexistent") is None


def test_provider_detection_and_metadata_extraction() -> None:
    anthropic_req = {
        "model": "claude-sonnet-4-5",
        "system": "Be concise",
        "messages": [
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "name": "read_file", "input": {}}],
            }
        ],
    }
    assert detect_provider(anthropic_req, "https://api.anthropic.com/v1/messages") == "anthropic"
    assert extract_request_model(anthropic_req) == "claude-sonnet-4-5"
    assert extract_system_prompt_key(anthropic_req) != ""
    assert extract_request_tool_names(anthropic_req) == ["read_file"]

    gemini_req = {
        "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
        "systemInstruction": {"parts": [{"text": "sys"}]},
    }
    gemini_url = (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:generateContent"
    )
    assert detect_provider(gemini_req, gemini_url) == "gemini"
    assert extract_request_model(gemini_req, gemini_url) == "gemini-2.5-pro"
    assert extract_system_prompt_key(gemini_req, gemini_url) != ""

    gemini_resp = {
        "modelVersion": "models/gemini-2.5-pro",
        "candidates": [
            {"content": {"parts": [{"functionCall": {"name": "search", "args": {"q": "lli"}}}]}}
        ],
        "usageMetadata": {
            "promptTokenCount": 10,
            "candidatesTokenCount": 5,
            "totalTokenCount": 15,
        },
    }
    assert extract_response_model(gemini_resp) == "gemini-2.5-pro"
    assert extract_response_tool_names(gemini_resp) == ["search"]
    usage = normalize_usage_metrics(extract_response_usage_dict(gemini_resp))
    assert usage is not None
    assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == (10, 5, 15)


def test_provider_stream_merge_and_non_streaming_normalization() -> None:
    chunks = [
        {
            "chunk_index": 0,
            "content": {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "hi"}}]},
        },
        {
            "chunk_index": 1,
            "content": {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        },
    ]
    assert detect_chunk_format(chunks) == "openai"
    merged = merge_single_exchange("req_1", chunks, {"status_code": 200})
    assert merged["body"]["choices"][0]["message"]["content"] == "hi"

    raw_array_resp = {
        "type": "response",
        "request_id": "req_2",
        "status_code": 200,
        "body": [
            {"candidates": [{"index": 0, "content": {"role": "model", "parts": [{"text": "a"}]}}]},
            {"candidates": [{"index": 0, "content": {"role": "model", "parts": [{"text": "b"}]}}]},
        ],
    }
    normalized = normalize_non_streaming_response(raw_array_resp)
    assert normalized["body"]["candidates"][0]["content"]["parts"] == [{"text": "ab"}]


def test_extract_response_tool_calls_all_providers() -> None:
    from lli.providers import extract_response_tool_calls, extract_response_tool_names

    # OpenAI Chat (preserves order and duplicate names)
    openai_chat = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": '{"path": "a.py"}'},
                        },
                        {
                            "id": "call_2",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": '{"path": "b.py"}'},
                        },
                    ],
                }
            }
        ]
    }
    assert extract_response_tool_calls(openai_chat) == [
        {"name": "read_file", "id": "call_1", "args_preview": '{"path": "a.py"}'},
        {"name": "read_file", "id": "call_2", "args_preview": '{"path": "b.py"}'},
    ]
    assert extract_response_tool_names(openai_chat) == ["read_file", "read_file"]

    # Anthropic Messages
    anthropic = {
        "content": [
            {"type": "text", "text": "Let me check."},
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "run_command",
                "input": {"cmd": "pytest"},
            },
        ]
    }
    assert extract_response_tool_calls(anthropic) == [
        {"name": "run_command", "id": "toolu_1", "args_preview": '{"cmd": "pytest"}'},
    ]

    # OpenAI Responses
    responses = {
        "output": [
            {
                "type": "function_call",
                "call_id": "fc_1",
                "name": "search_code",
                "arguments": '{"query": "foo"}',
            }
        ]
    }
    assert extract_response_tool_calls(responses) == [
        {"name": "search_code", "id": "fc_1", "args_preview": '{"query": "foo"}'},
    ]

    # Gemini
    gemini = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"functionCall": {"name": "lookup", "args": {"key": "k1"}}},
                    ]
                }
            }
        ]
    }
    assert extract_response_tool_calls(gemini) == [
        {"name": "lookup", "args_preview": '{"key": "k1"}'},
    ]


def test_extract_response_tool_calls_truncates_long_args() -> None:
    from lli.providers import extract_response_tool_calls
    from lli.providers.base import TOOL_CALL_ARGS_PREVIEW_LIMIT

    body = {
        "content": [
            {
                "type": "tool_use",
                "id": "toolu_big",
                "name": "write_file",
                "input": {"content": "x" * 1000},
            }
        ]
    }
    calls = extract_response_tool_calls(body)
    assert len(calls) == 1
    assert calls[0]["name"] == "write_file"
    assert calls[0]["id"] == "toolu_big"
    assert calls[0]["args_truncated"] is True
    assert len(calls[0]["args_preview"]) == TOOL_CALL_ARGS_PREVIEW_LIMIT
    assert calls[0]["args_preview"].endswith("…")
