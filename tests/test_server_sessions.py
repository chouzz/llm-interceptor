from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from lli.server import (
    StaticTracesProvider,
    _is_gemini_request,
    _is_openai_responses_request,
    create_app,
)
from lli.watch import WatchManager


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_is_openai_responses_request_url_gating() -> None:
    """URL takes priority: embeddings bodies also carry a bare `input` field."""
    responses_body = {
        "model": "gpt-5-mini",
        "input": "Hello",
        "instructions": "You are helpful.",
    }
    embeddings_body = {"model": "text-embedding-3-small", "input": "The food was delicious"}

    assert _is_openai_responses_request(responses_body, "https://api.openai.com/v1/responses")
    assert _is_openai_responses_request(
        {"input": [{"type": "message", "role": "user", "content": "hi"}]},
        "https://api.openai.com/v1/responses",
    )
    # Embeddings URLs are never classified as Responses chat requests
    assert not _is_openai_responses_request(embeddings_body, "https://api.openai.com/v1/embeddings")
    assert not _is_openai_responses_request(
        embeddings_body, "https://api.openai.com/v1/chat/completions"
    )


def test_is_openai_responses_request_body_fallback_requires_signals() -> None:
    """Without a URL, a bare `input` payload (embeddings-like) is not enough."""
    assert _is_openai_responses_request(
        {"model": "gpt-5-mini", "input": "Hello", "instructions": "You are helpful."}
    )
    assert _is_openai_responses_request({"input": "Hello", "max_output_tokens": 1024})
    assert _is_openai_responses_request({"input": "Hello", "previous_response_id": "resp_1"})
    # Embeddings-like body has no Responses-specific fields
    assert not _is_openai_responses_request(
        {"model": "text-embedding-3-small", "input": "The food was delicious"}
    )
    # Chat completions style bodies are never Responses requests
    assert not _is_openai_responses_request(
        {"model": "gpt-4", "messages": [{"role": "user", "content": "hi"}]}
    )


def test_is_gemini_request_url_and_body_detection() -> None:
    """Detect Gemini AI Studio, Vertex AI, and Cloud Code Assist without false positives."""
    ai_studio_url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse"
    vertex_url = "https://us-central1-aiplatform.googleapis.com/v1/projects/p/locations/us-central1/publishers/google/models/gemini-2.5-flash:generateContent"
    cca_url = "https://cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse"

    gemini_body = {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]}
    cca_body = {"model": "gemini-2.5-pro", "project": "p", "request": gemini_body}

    assert _is_gemini_request(gemini_body, ai_studio_url)
    assert _is_gemini_request(gemini_body, vertex_url)
    assert _is_gemini_request(cca_body, cca_url)
    assert _is_gemini_request(gemini_body)
    assert _is_gemini_request(cca_body)
    assert _is_gemini_request({"systemInstruction": {"parts": [{"text": "sys"}]}})

    # OpenAI compatibility endpoint on generativelanguage.googleapis.com must NOT match
    assert not _is_gemini_request(
        {"model": "gemini-2.5-flash", "messages": [{"role": "user", "content": "hi"}]},
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    )
    assert not _is_gemini_request(
        {"model": "claude-sonnet-4-5", "system": "sys", "messages": []},
        "https://api.anthropic.com/v1/messages",
    )
    assert not _is_gemini_request(
        {"model": "gpt-5-mini", "input": "hi"},
        "https://api.openai.com/v1/responses",
    )


def test_api_sessions_include_duration_and_total_latency(tmp_path: Path) -> None:
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        session_dir = tmp_path / "session_20260101_120000"
        session_dir.mkdir(parents=True, exist_ok=True)

        _write_json(
            session_dir / "001_request_test.json",
            {
                "type": "request",
                "request_id": "req-1",
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://example.test/v1/chat/completions",
                "body": {},
            },
        )
        _write_json(
            session_dir / "001_response_test.json",
            {
                "type": "response",
                "request_id": "req-1",
                "timestamp": "2026-01-01T12:00:02Z",
                "status_code": 200,
                "latency_ms": 500,
                "body": {},
            },
        )
        _write_json(
            session_dir / "002_request_test.json",
            {
                "type": "request",
                "request_id": "req-2",
                "timestamp": "2026-01-01T12:00:05Z",
                "method": "POST",
                "url": "https://example.test/v1/chat/completions",
                "body": {},
            },
        )
        _write_json(
            session_dir / "002_response_test.json",
            {
                "type": "response",
                "request_id": "req-2",
                "timestamp": "2026-01-01T12:00:07Z",
                "status_code": 500,
                "latency_ms": 1000,
                "body": {"error": "boom"},
            },
        )
        _write_json(
            session_dir / "annotations.json",
            {
                "session_note": "ignored by request count",
                "requests": {},
            },
        )

        app = create_app(watch_manager)
        client = TestClient(app)

        res = client.get("/api/sessions")
        assert res.status_code == 200

        payload = res.json()
        assert len(payload) == 1
        assert payload[0]["id"] == "session_20260101_120000"
        assert payload[0]["request_count"] == 2
        assert payload[0]["total_latency_ms"] == 1500
        assert payload[0]["duration_ms"] == 7000
        assert payload[0]["timestamp"].startswith("2026-01-01T12:00:00")
    finally:
        watch_manager.shutdown()


def test_api_sessions_keep_stable_timestamp_for_suffixed_session_ids(
    tmp_path: Path,
) -> None:
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        session_dir = tmp_path / "session_20260101_120000_2"
        session_dir.mkdir(parents=True, exist_ok=True)
        (session_dir / "annotations.json").write_text(
            json.dumps({"session_note": "", "requests": {}}),
            encoding="utf-8",
        )

        app = create_app(watch_manager)
        client = TestClient(app)

        first_res = client.get("/api/sessions")
        second_res = client.get("/api/sessions")

        assert first_res.status_code == 200
        assert second_res.status_code == 200

        first_payload = first_res.json()
        second_payload = second_res.json()

        assert len(first_payload) == 1
        assert first_payload[0]["id"] == "session_20260101_120000_2"
        assert first_payload[0]["timestamp"].startswith("2026-01-01T12:00:00")
        assert second_payload[0]["timestamp"] == first_payload[0]["timestamp"]
    finally:
        watch_manager.shutdown()


def test_api_sessions_keep_stable_timestamp_when_directory_is_renamed(
    tmp_path: Path,
) -> None:
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        session_dir = tmp_path / "renamed-by-user"
        session_dir.mkdir(parents=True, exist_ok=True)
        (session_dir / "session_meta.json").write_text(
            json.dumps(
                {
                    "session_id": "session_20260101_120000",
                    "started_at": "2026-01-01T12:00:00",
                    "ended_at": "2026-01-01T12:05:00",
                }
            ),
            encoding="utf-8",
        )
        (session_dir / "annotations.json").write_text(
            json.dumps({"session_note": "note", "requests": {}}),
            encoding="utf-8",
        )

        app = create_app(watch_manager)
        client = TestClient(app)

        first_res = client.get("/api/sessions")
        second_res = client.get("/api/sessions")

        assert first_res.status_code == 200
        assert second_res.status_code == 200

        first_payload = first_res.json()
        second_payload = second_res.json()

        assert len(first_payload) == 1
        assert first_payload[0]["id"] == "renamed-by-user"
        assert first_payload[0]["timestamp"].startswith("2026-01-01T12:00:00")
        assert second_payload[0]["timestamp"] == first_payload[0]["timestamp"]
    finally:
        watch_manager.shutdown()


def test_api_sessions_detect_renamed_legacy_session_without_metadata(tmp_path: Path) -> None:
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        session_dir = tmp_path / "custom-folder-name"
        session_dir.mkdir(parents=True, exist_ok=True)
        _write_json(
            session_dir / "001_request_2026-01-01_12-00-00.json",
            {
                "type": "request",
                "request_id": "req-1",
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://example.test/v1/chat/completions",
                "body": {},
            },
        )
        _write_json(
            session_dir / "001_response_2026-01-01_12-00-01.json",
            {
                "type": "response",
                "request_id": "req-1",
                "timestamp": "2026-01-01T12:00:01Z",
                "status_code": 200,
                "latency_ms": 321,
                "body": {},
            },
        )

        app = create_app(watch_manager)
        client = TestClient(app)

        res = client.get("/api/sessions")
        assert res.status_code == 200

        payload = res.json()
        assert len(payload) == 1
        assert payload[0]["id"] == "custom-folder-name"
        assert payload[0]["timestamp"].startswith("2026-01-01T12:00:00")
        assert payload[0]["request_count"] == 1
        assert payload[0]["total_latency_ms"] == 321
    finally:
        watch_manager.shutdown()


def test_api_sessions_support_openai_responses_payloads(tmp_path: Path) -> None:
    """Responses API exchanges expose model, prompt key, tools, and usage in the overview."""
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        session_dir = tmp_path / "session_20260101_120000"
        session_dir.mkdir(parents=True, exist_ok=True)

        _write_json(
            session_dir / "001_request_test.json",
            {
                "type": "request",
                "request_id": "req-1",
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://api.openai.com/v1/responses",
                "body": {
                    "model": "gpt-5-mini",
                    "instructions": "You are a helpful assistant.",
                    "input": "What is the weather in SF?",
                    "tools": [
                        {
                            "type": "function",
                            "name": "get_weather",
                            "parameters": {
                                "type": "object",
                                "properties": {"city": {"type": "string"}},
                            },
                        }
                    ],
                    "stream": True,
                },
            },
        )
        _write_json(
            session_dir / "001_response_test.json",
            {
                "type": "response",
                "request_id": "req-1",
                "timestamp": "2026-01-01T12:00:02Z",
                "status_code": 200,
                "latency_ms": 750,
                "body": {
                    "id": "resp_1",
                    "object": "response",
                    "status": "completed",
                    "model": "gpt-5-mini",
                    "output": [
                        {
                            "type": "message",
                            "id": "msg_1",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {"type": "output_text", "text": "Let me check.", "annotations": []}
                            ],
                        },
                        {
                            "type": "function_call",
                            "id": "fc_1",
                            "call_id": "call_1",
                            "name": "get_weather",
                            "arguments": '{"city": "SF"}',
                            "status": "completed",
                        },
                    ],
                    "usage": {
                        "input_tokens": 20,
                        "output_tokens": 10,
                        "total_tokens": 30,
                    },
                },
            },
        )

        app = create_app(watch_manager)
        client = TestClient(app)

        res = client.get("/api/sessions/session_20260101_120000")
        assert res.status_code == 200

        payload = res.json()
        assert len(payload["exchanges"]) == 1

        exchange = payload["exchanges"][0]
        assert exchange["model"] == "gpt-5-mini"
        assert exchange["status_code"] == 200
        assert exchange["latency_ms"] == 750
        assert exchange["has_response"] is True
        # System prompt key is hashed from the instructions field
        assert exchange["system_prompt_key"]
        # Tool names are collected from both request tools and response function calls
        assert exchange["tool_names"] == ["get_weather"]
        # Usage is normalized from the Responses API usage payload
        assert exchange["usage"] == {
            "input_tokens": 20,
            "output_tokens": 10,
            "total_tokens": 30,
        }
    finally:
        watch_manager.shutdown()


def test_static_traces_provider_serves_sessions(tmp_path: Path) -> None:
    """The standalone provider (lli serve) lists sessions without a WatchManager."""
    session_dir = tmp_path / "session_20260101_120000_123456"
    session_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        session_dir / "001_request_test.json",
        {
            "type": "request",
            "request_id": "req-1",
            "timestamp": "2026-01-01T12:00:00Z",
            "method": "POST",
            "url": "https://api.anthropic.com/v1/messages",
            "body": {"model": "claude-sonnet-4-5", "messages": []},
        },
    )
    _write_json(
        session_dir / "001_response_test.json",
        {
            "type": "response",
            "request_id": "req-1",
            "timestamp": "2026-01-01T12:00:01Z",
            "status_code": 200,
            "latency_ms": 100,
            "body": {"content": [{"type": "text", "text": "hi"}]},
        },
    )
    # run_meta.json must be ignored by the session file parser
    _write_json(
        session_dir / "run_meta.json",
        {"command": ["claude", "-p", "hello"], "exit_code": 0},
    )

    provider = StaticTracesProvider(output_dir=tmp_path)
    app = create_app(provider)
    client = TestClient(app)

    res = client.get("/api/sessions")
    assert res.status_code == 200
    payload = res.json()
    assert len(payload) == 1
    assert payload[0]["id"] == "session_20260101_120000_123456"
    assert payload[0]["request_count"] == 1

    # Status: sessions exist, but no active recording (no capture process)
    status = client.get("/api/status").json()
    assert status["has_sessions"] is True
    assert status["active"] is False

    # Exchange details still resolve
    detail = client.get("/api/sessions/session_20260101_120000_123456/exchanges/001")
    assert detail.status_code == 200
    assert detail.json()["pair"]["request"]["body"]["model"] == "claude-sonnet-4-5"


def test_api_sessions_support_gemini_ai_studio_payloads(tmp_path: Path) -> None:
    """AI Studio Gemini exchanges expose URL model, system key, tools, and usage+thoughts."""
    session_dir = tmp_path / "session_20260101_120000_000001"
    session_dir.mkdir(parents=True, exist_ok=True)

    _write_json(
        session_dir / "001_request_test.json",
        {
            "type": "request",
            "id": "req-gem-1",
            "timestamp": "2026-01-01T12:00:00Z",
            "method": "POST",
            "url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse&key=***MASKED***",
            "body": {
                "systemInstruction": {"parts": [{"text": "You are a helpful coding assistant."}]},
                "contents": [{"role": "user", "parts": [{"text": "Read foo.py"}]}],
                "tools": [
                    {
                        "functionDeclarations": [
                            {
                                "name": "read_file",
                                "description": "Read a file",
                                "parameters": {"type": "object"},
                            }
                        ]
                    }
                ],
            },
        },
    )
    _write_json(
        session_dir / "001_response_test.json",
        {
            "type": "response",
            "request_id": "req-gem-1",
            "timestamp": "2026-01-01T12:00:02Z",
            "status_code": 200,
            "latency_ms": 800,
            "body": {
                "candidates": [
                    {
                        "index": 0,
                        "content": {
                            "role": "model",
                            "parts": [
                                {"thought": True, "text": "Checking foo.py"},
                                {"functionCall": {"name": "read_file", "args": {"path": "foo.py"}}},
                                {"functionCall": {"name": "grep", "args": {"q": "main"}}},
                            ],
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 100,
                    "candidatesTokenCount": 40,
                    "thoughtsTokenCount": 60,
                    "cachedContentTokenCount": 25,
                    "totalTokenCount": 200,
                },
                "modelVersion": "gemini-2.5-pro",
            },
        },
    )

    app = create_app(StaticTracesProvider(output_dir=tmp_path))
    client = TestClient(app)

    overview = client.get("/api/sessions/session_20260101_120000_000001")
    assert overview.status_code == 200
    exchange = overview.json()["exchanges"][0]
    assert exchange["model"] == "gemini-2.5-pro"
    assert exchange["system_prompt_key"]
    assert exchange["tool_names"] == ["read_file", "grep"]
    assert exchange["usage"] == {
        "input_tokens": 100,
        "output_tokens": 100,
        "total_tokens": 200,
    }


def test_api_sessions_support_vertex_cloudcode_and_openai_compat(tmp_path: Path) -> None:
    """Vertex AI, Cloud Code Assist envelopes, modelVersion fallback, and OpenAI compat."""
    session_dir = tmp_path / "session_20260101_120000_000002"
    session_dir.mkdir(parents=True, exist_ok=True)

    # 001: Vertex AI URL model extraction
    _write_json(
        session_dir / "001_request_test.json",
        {
            "type": "request",
            "id": "req-vtx",
            "timestamp": "2026-01-01T12:00:00Z",
            "method": "POST",
            "url": "https://us-central1-aiplatform.googleapis.com/v1/projects/p/locations/us-central1/publishers/google/models/gemini-2.5-flash:generateContent",
            "body": {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]},
        },
    )
    _write_json(
        session_dir / "001_response_test.json",
        {
            "type": "response",
            "request_id": "req-vtx",
            "timestamp": "2026-01-01T12:00:01Z",
            "status_code": 200,
            "latency_ms": 200,
            "body": {
                "candidates": [{"content": {"parts": [{"text": "hello"}]}}],
                "usageMetadata": {
                    "promptTokenCount": 5,
                    "candidatesTokenCount": 2,
                    "totalTokenCount": 7,
                },
            },
        },
    )

    # 002: Cloud Code Assist envelope with models/ prefix and nested request/response
    _write_json(
        session_dir / "002_request_test.json",
        {
            "type": "request",
            "id": "req-cca",
            "timestamp": "2026-01-01T12:00:02Z",
            "method": "POST",
            "url": "https://cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse",
            "body": {
                "model": "models/gemini-2.5-pro",
                "project": "my-project",
                "request": {
                    "systemInstruction": {"parts": [{"text": "Code Assist prompt"}]},
                    "contents": [{"role": "user", "parts": [{"text": "run"}]}],
                    "tools": [{"functionDeclarations": [{"name": "shell"}]}],
                },
            },
        },
    )
    _write_json(
        session_dir / "002_response_test.json",
        {
            "type": "response",
            "request_id": "req-cca",
            "timestamp": "2026-01-01T12:00:03Z",
            "status_code": 200,
            "latency_ms": 300,
            "body": {
                "response": {
                    "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                    "usageMetadata": {
                        "promptTokenCount": 10,
                        "candidatesTokenCount": 4,
                        "totalTokenCount": 14,
                    },
                },
                "traceId": "trace-123",
            },
        },
    )

    # 003: Fallback to response modelVersion when request has no model and no /models/ URL
    _write_json(
        session_dir / "003_request_test.json",
        {
            "type": "request",
            "id": "req-fb",
            "timestamp": "2026-01-01T12:00:04Z",
            "method": "POST",
            "url": "https://cloudcode-pa.googleapis.com/v1internal:generateContent",
            "body": {"request": {"contents": [{"role": "user", "parts": [{"text": "ping"}]}]}},
        },
    )
    _write_json(
        session_dir / "003_response_test.json",
        {
            "type": "response",
            "request_id": "req-fb",
            "timestamp": "2026-01-01T12:00:05Z",
            "status_code": 200,
            "latency_ms": 100,
            "body": {
                "response": {
                    "modelVersion": "gemini-2.5-flash-001",
                    "candidates": [{"content": {"parts": [{"text": "pong"}]}}],
                }
            },
        },
    )

    # 004: OpenAI-compat endpoint on generativelanguage.googleapis.com
    _write_json(
        session_dir / "004_request_test.json",
        {
            "type": "request",
            "id": "req-oai-compat",
            "timestamp": "2026-01-01T12:00:06Z",
            "method": "POST",
            "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            "body": {
                "model": "gemini-2.5-flash",
                "messages": [
                    {"role": "system", "content": "Be brief"},
                    {"role": "user", "content": "Hi"},
                ],
            },
        },
    )
    _write_json(
        session_dir / "004_response_test.json",
        {
            "type": "response",
            "request_id": "req-oai-compat",
            "timestamp": "2026-01-01T12:00:07Z",
            "status_code": 200,
            "latency_ms": 120,
            "body": {
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "Hi!"}}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10},
            },
        },
    )

    app = create_app(StaticTracesProvider(output_dir=tmp_path))
    client = TestClient(app)
    res = client.get("/api/sessions/session_20260101_120000_000002")
    assert res.status_code == 200
    exchanges = res.json()["exchanges"]

    assert exchanges[0]["model"] == "gemini-2.5-flash"
    assert exchanges[0]["usage"]["total_tokens"] == 7

    assert exchanges[1]["model"] == "gemini-2.5-pro"
    assert exchanges[1]["system_prompt_key"]
    assert exchanges[1]["tool_names"] == ["shell"]
    assert exchanges[1]["usage"] == {"input_tokens": 10, "output_tokens": 4, "total_tokens": 14}

    assert exchanges[2]["model"] == "gemini-2.5-flash-001"

    assert exchanges[3]["model"] == "gemini-2.5-flash"
    assert exchanges[3]["system_prompt_key"]
    assert exchanges[3]["usage"] == {"input_tokens": 8, "output_tokens": 2, "total_tokens": 10}


def test_validate_session_id_supports_auto_slug_and_blocks_traversal() -> None:
    import pytest
    from fastapi import HTTPException

    from lli.server import _validate_session_id

    _validate_session_id("session_20261208_120000")
    _validate_session_id("session_20261208_120000_000001")
    _validate_session_id("session_20261208_120000_claude-code_a1b2c3d4")

    for bad_id in ("../etc", "session_20261208_120000_bad/id", "bad_id", "session_20261208"):
        with pytest.raises(HTTPException) as exc_info:
            _validate_session_id(bad_id)
        assert exc_info.value.status_code == 400


def test_api_sessions_exposes_auto_metadata_and_invalidates_cache(tmp_path: Path) -> None:
    session_id = "session_20261208_120000_claude-code_a1b2c3d4"
    session_dir = tmp_path / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    _write_json(
        session_dir / "session_meta.json",
        {
            "session_id": session_id,
            "external_session_id": "126a9410-d031-4d97-bb40-d3cccef40ceb",
            "agent": "claude-code",
            "capture_mode": "auto",
            "status": "active",
            "started_at": "2026-12-08T12:00:00+00:00",
        },
    )
    _write_json(
        session_dir / "001_request_2026-12-08_12-00-00.json",
        {
            "type": "request",
            "id": "req-1",
            "timestamp": "2026-12-08T12:00:00Z",
            "method": "POST",
            "url": "https://api.anthropic.com/v1/messages",
            "body": {"model": "claude-sonnet-4-5", "messages": []},
        },
    )

    app = create_app(StaticTracesProvider(output_dir=tmp_path))
    client = TestClient(app)

    res1 = client.get("/api/sessions")
    assert res1.status_code == 200
    sessions = res1.json()
    assert len(sessions) == 1
    assert sessions[0]["id"] == session_id
    assert sessions[0]["agent"] == "claude-code"
    assert sessions[0]["external_session_id"] == "126a9410-d031-4d97-bb40-d3cccef40ceb"
    assert sessions[0]["status"] == "active"
    assert sessions[0]["capture_mode"] == "auto"
    assert sessions[0]["request_count"] == 1

    # Add response + second request + update meta status -> cache must invalidate
    _write_json(
        session_dir / "001_response_2026-12-08_12-00-01.json",
        {
            "type": "response",
            "request_id": "req-1",
            "timestamp": "2026-12-08T12:00:01Z",
            "status_code": 200,
            "latency_ms": 150,
            "body": {"content": [{"type": "text", "text": "done"}]},
        },
    )
    _write_json(
        session_dir / "002_request_2026-12-08_12-00-02.json",
        {
            "type": "request",
            "id": "req-2",
            "timestamp": "2026-12-08T12:00:02Z",
            "method": "POST",
            "url": "https://api.anthropic.com/v1/messages",
            "body": {"model": "claude-sonnet-4-5", "messages": []},
        },
    )
    _write_json(
        session_dir / "session_meta.json",
        {
            "session_id": session_id,
            "external_session_id": "126a9410-d031-4d97-bb40-d3cccef40ceb",
            "agent": "claude-code",
            "capture_mode": "auto",
            "status": "closed",
            "started_at": "2026-12-08T12:00:00+00:00",
        },
    )

    res2 = client.get("/api/sessions")
    assert res2.status_code == 200
    updated = res2.json()[0]
    assert updated["request_count"] == 2
    assert updated["status"] == "closed"

    detail_res = client.get(f"/api/sessions/{session_id}")
    assert detail_res.status_code == 200
    assert len(detail_res.json()["exchanges"]) == 2
    assert detail_res.json()["exchanges"][0]["has_response"] is True
