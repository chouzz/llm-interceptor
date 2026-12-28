from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from lli.config import SessionConfig
from lli.server import (
    StaticTracesProvider,
    _is_gemini_request,
    _is_openai_responses_request,
    _validate_session_id,
    create_app,
)
from lli.watch import AutoSessionManager, WatchManager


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
        sid = "session_20260101_120000"
        watch_manager.store.create_session(
            sid,
            source="watch",
            capture_mode="manual",
            status="completed",
            started_at="2026-01-01T12:00:00Z",
        )
        watch_manager.store.record_request(
            {
                "type": "request",
                "id": "req-1",
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://example.test/v1/chat/completions",
                "body": {},
            },
            session_id=sid,
        )
        watch_manager.store.record_response(
            {
                "type": "response",
                "request_id": "req-1",
                "timestamp": "2026-01-01T12:00:02Z",
                "status_code": 200,
                "latency_ms": 500,
                "body": {},
            },
            request_id="req-1",
            session_id=sid,
        )
        watch_manager.store.record_request(
            {
                "type": "request",
                "id": "req-2",
                "timestamp": "2026-01-01T12:00:05Z",
                "method": "POST",
                "url": "https://example.test/v1/chat/completions",
                "body": {},
            },
            session_id=sid,
        )
        watch_manager.store.record_response(
            {
                "type": "response",
                "request_id": "req-2",
                "timestamp": "2026-01-01T12:00:07Z",
                "status_code": 500,
                "latency_ms": 1000,
                "body": {"error": "boom"},
            },
            request_id="req-2",
            session_id=sid,
        )

        app = create_app(watch_manager)
        client = TestClient(app)

        res = client.get("/api/sessions")
        assert res.status_code == 200

        payload = res.json()
        assert len(payload) == 1
        assert payload[0]["id"] == sid
        assert payload[0]["request_count"] == 2
        assert payload[0]["failed_count"] == 1
        assert payload[0]["total_latency_ms"] == 1500
        assert payload[0]["duration_ms"] == 7000
        assert payload[0]["timestamp"].startswith("2026-01-01T12:00:00")
    finally:
        watch_manager.shutdown()


def test_api_sessions_keep_stable_timestamp_for_suffixed_session_ids(
    tmp_path: Path,
) -> None:
    legacy_dir = tmp_path / "legacy"
    session_dir = legacy_dir / "session_20260101_120000_2"
    session_dir.mkdir(parents=True, exist_ok=True)
    _write_json(session_dir / "annotations.json", {"session_note": "", "requests": {}})

    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        watch_manager.store.import_legacy_path(legacy_dir)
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
    legacy_dir = tmp_path / "legacy"
    session_dir = legacy_dir / "renamed-by-user"
    session_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        session_dir / "session_meta.json",
        {
            "session_id": "session_20260101_120000",
            "started_at": "2026-01-01T12:00:00",
            "ended_at": "2026-01-01T12:05:00",
        },
    )
    _write_json(session_dir / "annotations.json", {"session_note": "note", "requests": {}})

    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        watch_manager.store.import_legacy_path(legacy_dir)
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
        assert first_payload[0]["session_note"] == "note"
        assert second_payload[0]["timestamp"] == first_payload[0]["timestamp"]

        put_res = client.put(
            "/api/sessions/renamed-by-user/annotations",
            json={"session_note": "updated note", "requests": {"001": "req note"}},
        )
        assert put_res.status_code == 200
        refreshed = client.get("/api/sessions")
        assert refreshed.status_code == 200
        assert refreshed.json()[0]["session_note"] == "updated note"
    finally:
        watch_manager.shutdown()


def test_api_sessions_detect_renamed_legacy_session_without_metadata(tmp_path: Path) -> None:
    legacy_dir = tmp_path / "legacy"
    session_dir = legacy_dir / "custom-folder-name"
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

    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        watch_manager.store.import_legacy_path(legacy_dir)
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
        sid = "session_20260101_120000"
        watch_manager.store.create_session(
            sid,
            source="watch",
            capture_mode="manual",
            status="completed",
            started_at="2026-01-01T12:00:00Z",
        )
        watch_manager.store.record_request(
            {
                "type": "request",
                "id": "req-1",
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
            session_id=sid,
        )
        watch_manager.store.record_response(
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
            request_id="req-1",
            session_id=sid,
        )

        app = create_app(watch_manager)
        client = TestClient(app)

        res = client.get(f"/api/sessions/{sid}")
        assert res.status_code == 200

        payload = res.json()
        assert len(payload["exchanges"]) == 1

        exchange = payload["exchanges"][0]
        assert exchange["model"] == "gpt-5-mini"
        assert exchange["status_code"] == 200
        assert exchange["latency_ms"] == 750
        assert exchange["has_response"] is True
        assert exchange["system_prompt_key"]
        assert exchange["tool_names"] == ["get_weather"]
        assert exchange["usage"] == {
            "input_tokens": 20,
            "output_tokens": 10,
            "total_tokens": 30,
        }
    finally:
        watch_manager.shutdown()


def test_static_traces_provider_serves_sessions(tmp_path: Path) -> None:
    """The standalone provider (lli serve) lists sessions without a WatchManager."""
    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        sid = "session_20260101_120000_123456"
        provider.store.create_session(
            sid,
            source="run",
            capture_mode="run",
            status="completed",
            started_at="2026-01-01T12:00:00Z",
        )
        provider.store.record_request(
            {
                "type": "request",
                "id": "req-1",
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {"model": "claude-sonnet-4-5", "messages": []},
            },
            session_id=sid,
        )
        provider.store.record_response(
            {
                "type": "response",
                "request_id": "req-1",
                "timestamp": "2026-01-01T12:00:01Z",
                "status_code": 200,
                "latency_ms": 100,
                "body": {"content": [{"type": "text", "text": "hi"}]},
            },
            request_id="req-1",
            session_id=sid,
        )

        app = create_app(provider)
        client = TestClient(app)

        res = client.get("/api/sessions")
        assert res.status_code == 200
        payload = res.json()
        assert len(payload) == 1
        assert payload[0]["id"] == sid
        assert payload[0]["request_count"] == 1

        status = client.get("/api/status").json()
        assert status["has_sessions"] is True
        assert status["active"] is False

        detail = client.get(f"/api/sessions/{sid}/exchanges/001")
        assert detail.status_code == 200
        assert detail.json()["pair"]["request"]["body"]["model"] == "claude-sonnet-4-5"
    finally:
        provider.close()


def test_api_sessions_support_gemini_ai_studio_payloads(tmp_path: Path) -> None:
    """AI Studio Gemini exchanges expose URL model, system key, tools, and usage+thoughts."""
    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        sid = "session_20260101_120000_000001"
        provider.store.create_session(sid, status="completed", started_at="2026-01-01T12:00:00Z")
        provider.store.record_request(
            {
                "type": "request",
                "id": "req-gem-1",
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse&key=***MASKED***",
                "body": {
                    "systemInstruction": {
                        "parts": [{"text": "You are a helpful coding assistant."}]
                    },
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
            session_id=sid,
        )
        provider.store.record_response(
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
                                    {
                                        "functionCall": {
                                            "name": "read_file",
                                            "args": {"path": "foo.py"},
                                        }
                                    },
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
            request_id="req-gem-1",
            session_id=sid,
        )

        app = create_app(provider)
        client = TestClient(app)

        overview = client.get(f"/api/sessions/{sid}")
        assert overview.status_code == 200
        exchange = overview.json()["exchanges"][0]
        assert exchange["model"] == "gemini-2.5-pro"
        assert exchange["system_prompt_key"]
        assert exchange["tool_names"] == ["read_file", "grep"]
        assert exchange["usage"] == {
            "input_tokens": 100,
            "output_tokens": 100,
            "total_tokens": 200,
            "cache_read_tokens": 25,
        }
    finally:
        provider.close()


def test_api_sessions_support_vertex_cloudcode_and_openai_compat(tmp_path: Path) -> None:
    """Vertex AI, Cloud Code Assist envelopes, modelVersion fallback, and OpenAI compat."""
    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        sid = "session_20260101_120000_000002"
        provider.store.create_session(sid, status="completed", started_at="2026-01-01T12:00:00Z")

        # 001: Vertex AI URL model extraction
        provider.store.record_request(
            {
                "type": "request",
                "id": "req-vtx",
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://us-central1-aiplatform.googleapis.com/v1/projects/p/locations/us-central1/publishers/google/models/gemini-2.5-flash:generateContent",
                "body": {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]},
            },
            session_id=sid,
        )
        provider.store.record_response(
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
            request_id="req-vtx",
            session_id=sid,
        )

        # 002: Cloud Code Assist envelope with models/ prefix and nested request/response
        provider.store.record_request(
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
            session_id=sid,
        )
        provider.store.record_response(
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
            request_id="req-cca",
            session_id=sid,
        )

        # 003: Fallback to response modelVersion when request has no model and no /models/ URL
        provider.store.record_request(
            {
                "type": "request",
                "id": "req-fb",
                "timestamp": "2026-01-01T12:00:04Z",
                "method": "POST",
                "url": "https://cloudcode-pa.googleapis.com/v1internal:generateContent",
                "body": {"request": {"contents": [{"role": "user", "parts": [{"text": "ping"}]}]}},
            },
            session_id=sid,
        )
        provider.store.record_response(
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
            request_id="req-fb",
            session_id=sid,
        )

        # 004: OpenAI-compat endpoint on generativelanguage.googleapis.com
        provider.store.record_request(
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
            session_id=sid,
        )
        provider.store.record_response(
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
            request_id="req-oai-compat",
            session_id=sid,
        )

        app = create_app(provider)
        client = TestClient(app)
        res = client.get(f"/api/sessions/{sid}")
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
    finally:
        provider.close()


def test_validate_session_id_supports_auto_slug_uuid_and_blocks_traversal() -> None:
    _validate_session_id("session_20261208_120000")
    _validate_session_id("session_20261208_120000_000001")
    _validate_session_id("session_20261208_120000_claude-code_a1b2c3d4")
    _validate_session_id("126a9410-d031-4d97-bb40-d3cccef40ceb")
    _validate_session_id("renamed-by-user")

    for bad_id in ("", "   ", "../etc", "session_20261208_bad/id", "bad\\id", "bad\x00id"):
        with pytest.raises(HTTPException) as exc_info:
            _validate_session_id(bad_id)
        assert exc_info.value.status_code == 400


def test_api_sessions_exposes_auto_metadata_and_live_updates(tmp_path: Path) -> None:
    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        session_id = "session_20261208_120000_claude-code_a1b2c3d4"
        provider.store.upsert_auto_session(
            session_id,
            canonical_key="claude-code:126a9410-d031-4d97-bb40-d3cccef40ceb",
            external_session_id="126a9410-d031-4d97-bb40-d3cccef40ceb",
            agent="claude-code",
            rule="claude-code",
            match_source="header:X-Claude-Code-Session-Id",
            status="active",
            started_at="2026-12-08T12:00:00+00:00",
            last_activity_at="2026-12-08T12:00:00+00:00",
        )
        provider.store.record_request(
            {
                "type": "request",
                "id": "req-1",
                "timestamp": "2026-12-08T12:00:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {"model": "claude-sonnet-4-5", "messages": []},
            },
            session_id=session_id,
        )

        app = create_app(provider)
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

        # Add response + second request + update status -> immediately visible in API
        provider.store.record_response(
            {
                "type": "response",
                "request_id": "req-1",
                "timestamp": "2026-12-08T12:00:01Z",
                "status_code": 200,
                "latency_ms": 150,
                "body": {"content": [{"type": "text", "text": "done"}]},
            },
            request_id="req-1",
            session_id=session_id,
        )
        provider.store.record_request(
            {
                "type": "request",
                "id": "req-2",
                "timestamp": "2026-12-08T12:00:02Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {"model": "claude-sonnet-4-5", "messages": []},
            },
            session_id=session_id,
        )
        provider.store.update_session_lifecycle(
            session_id,
            status="closed",
            ended_at="2026-12-08T12:00:03+00:00",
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
    finally:
        provider.close()


def test_api_uuid_session_active_annotations_and_delete(tmp_path: Path) -> None:
    watch_manager = WatchManager(output_dir=tmp_path)
    watch_manager.initialize()
    try:
        # 1. Active recording session appears in /api/active with its captured pairs
        active_sess = watch_manager.start_recording()
        watch_manager.record_request(
            {
                "type": "request",
                "id": "active-req-1",
                "timestamp": "2026-12-08T12:00:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {"model": "claude-sonnet-4-5", "messages": []},
            },
            session_id=active_sess.session_id,
        )

        # 2. Raw UUID session in the same DB
        uuid_sid = "126a9410-d031-4d97-bb40-d3cccef40ceb"
        watch_manager.store.create_session(
            uuid_sid,
            status="completed",
            started_at="2026-12-08T12:01:00Z",
        )
        watch_manager.store.record_request(
            {
                "type": "request",
                "id": "uuid-req-1",
                "timestamp": "2026-12-08T12:01:00Z",
                "method": "POST",
                "url": "https://api.openai.com/v1/chat/completions",
                "body": {"model": "gpt-4o", "messages": []},
            },
            session_id=uuid_sid,
        )

        app = create_app(watch_manager)
        client = TestClient(app)

        active_res = client.get("/api/active")
        assert active_res.status_code == 200
        active_data = active_res.json()
        assert active_data["active"] is True
        assert active_data["session_id"] == active_sess.session_id
        assert len(active_data["pairs"]) == 1
        assert active_data["pairs"][0]["sequence_id"] == "001"

        # Annotations PUT & GET on UUID session
        put_res = client.put(
            f"/api/sessions/{uuid_sid}/annotations",
            json={"session_note": "uuid note", "requests": {"001": "check prompt"}},
        )
        assert put_res.status_code == 200
        get_ann = client.get(f"/api/sessions/{uuid_sid}/annotations")
        assert get_ann.status_code == 200
        assert get_ann.json() == {"session_note": "uuid note", "requests": {"001": "check prompt"}}

        # Delete UUID session
        del_res = client.delete(f"/api/sessions/{uuid_sid}")
        assert del_res.status_code == 200
        assert del_res.json() == {"ok": True}
        assert client.get(f"/api/sessions/{uuid_sid}").status_code == 404
    finally:
        watch_manager.shutdown()


def test_delete_active_auto_session_flushes_writes_and_restarts_at_001(tmp_path: Path) -> None:
    mgr = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
    mgr.initialize()
    try:
        app = create_app(mgr)
        client = TestClient(app)

        headers = {"X-Claude-Code-Session-Id": "delete-explicit-uuid"}
        url = "https://api.anthropic.com/v1/messages"

        sid1, seq1 = mgr.on_request(
            url,
            headers,
            {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "first"}]},
            {
                "type": "request",
                "id": "req-del-1",
                "timestamp": "2026-12-08T12:00:00Z",
                "method": "POST",
                "url": url,
                "body": {
                    "model": "claude-sonnet-4-5",
                    "messages": [{"role": "user", "content": "first"}],
                },
            },
        )
        assert sid1 is not None and seq1 == 1

        # Queue a slow background task ahead of on_response so delete must flush it first
        mgr._enqueue_task(time.sleep, 0.05)
        mgr.on_response(
            sid1,
            seq1,
            {
                "type": "response",
                "request_id": "req-del-1",
                "timestamp": "2026-12-08T12:00:01Z",
                "status_code": 200,
                "latency_ms": 50.0,
                "body": {"content": [{"type": "text", "text": "old reply"}]},
            },
        )

        del_res = client.delete(f"/api/sessions/{sid1}")
        assert del_res.status_code == 200
        assert del_res.json() == {"ok": True}

        mgr.flush()
        assert client.get("/api/sessions").json() == []
        assert mgr.store.get_session(sid1) is None
        assert mgr.active_session_ids == []

        # Next request for the same session ID must start fresh at 001 (not resurrect at 002)
        sid2, seq2 = mgr.on_request(
            url,
            headers,
            {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "second"}]},
            {
                "type": "request",
                "id": "req-del-2",
                "timestamp": "2026-12-08T12:00:02Z",
                "method": "POST",
                "url": url,
                "body": {
                    "model": "claude-sonnet-4-5",
                    "messages": [{"role": "user", "content": "second"}],
                },
            },
        )
        assert sid2 is not None and seq2 == 1
        mgr.on_response(
            sid2,
            seq2,
            {
                "type": "response",
                "request_id": "req-del-2",
                "timestamp": "2026-12-08T12:00:03Z",
                "status_code": 200,
                "latency_ms": 40.0,
                "body": {"content": [{"type": "text", "text": "fresh reply"}]},
            },
        )
        mgr.flush()

        sessions = client.get("/api/sessions").json()
        assert len(sessions) == 1
        assert sessions[0]["request_count"] == 1
        exchanges = client.get(f"/api/sessions/{sid2}").json()["exchanges"]
        assert [ex["sequence_id"] for ex in exchanges] == ["001"]
        detail = client.get(f"/api/sessions/{sid2}/exchanges/001").json()
        assert detail["pair"]["request"]["body"]["messages"][0]["content"] == "second"
    finally:
        mgr.shutdown()


def test_delete_auto_session_clears_response_chain_and_prefix_state(tmp_path: Path) -> None:
    cfg = SessionConfig(fallback="conversation_prefix", fallback_idle_seconds=180)
    mgr = AutoSessionManager(output_dir=tmp_path, session_config=cfg, reaper_interval=60.0)
    mgr.initialize()
    try:
        app = create_app(mgr)
        client = TestClient(app)

        url = "https://api.openai.com/v1/responses"
        headers = {"User-Agent": "codex/1.0"}
        turn1_body = {"input": [{"role": "user", "content": "start task"}]}
        sid1, seq1 = mgr.on_request(
            url,
            headers,
            turn1_body,
            {
                "type": "request",
                "id": "req-chain-1",
                "timestamp": "2026-12-08T12:00:00Z",
                "method": "POST",
                "url": url,
                "body": turn1_body,
            },
        )
        assert sid1 is not None and seq1 == 1
        mgr.on_response(
            sid1,
            seq1,
            {
                "type": "response",
                "request_id": "req-chain-1",
                "timestamp": "2026-12-08T12:00:01Z",
                "status_code": 200,
                "latency_ms": 20.0,
                "body": {"id": "resp_deleted_1", "object": "response", "output": []},
            },
        )
        mgr.flush()

        del_res = client.delete(f"/api/sessions/{sid1}")
        assert del_res.status_code == 200
        assert client.get("/api/sessions").json() == []

        # A follow-up referencing the deleted previous_response_id AND matching the old prefix
        # must start a brand new session at sequence 001 instead of resurrecting sid1.
        turn2_body = {
            "previous_response_id": "resp_deleted_1",
            "input": [
                {"role": "user", "content": "start task"},
                {"role": "assistant", "content": "old answer"},
                {"role": "user", "content": "next step"},
            ],
        }
        sid2, seq2 = mgr.on_request(
            url,
            headers,
            turn2_body,
            {
                "type": "request",
                "id": "req-chain-2",
                "timestamp": "2026-12-08T12:00:02Z",
                "method": "POST",
                "url": url,
                "body": turn2_body,
            },
        )
        assert sid2 is not None and sid2 != sid1 and seq2 == 1
        mgr.on_response(
            sid2,
            seq2,
            {
                "type": "response",
                "request_id": "req-chain-2",
                "timestamp": "2026-12-08T12:00:03Z",
                "status_code": 200,
                "latency_ms": 20.0,
                "body": {"id": "resp_fresh_1", "object": "response", "output": []},
            },
        )
        mgr.flush()

        sessions = client.get("/api/sessions").json()
        assert len(sessions) == 1
        assert sessions[0]["id"] == sid2
        assert mgr.store.get_session(sid1) is None
        exchanges = client.get(f"/api/sessions/{sid2}").json()["exchanges"]
        assert [ex["sequence_id"] for ex in exchanges] == ["001"]
    finally:
        mgr.shutdown()


def test_delete_while_write_queued_keeps_fresh_conversation_grouped(tmp_path: Path) -> None:
    cfg = SessionConfig(fallback="conversation_prefix", fallback_idle_seconds=180)
    mgr = AutoSessionManager(output_dir=tmp_path, session_config=cfg, reaper_interval=60.0)
    mgr.initialize()
    release_gate = threading.Event()
    gate_entered = threading.Event()
    try:
        app = create_app(mgr)
        client = TestClient(app)

        url = "https://api.openai.com/v1/responses"
        headers = {"User-Agent": "codex/1.0"}
        turn1 = {"input": [{"role": "user", "content": "shared prefix task"}]}
        sid1, seq1 = mgr.on_request(
            url,
            headers,
            turn1,
            {
                "type": "request",
                "id": "req-race-1",
                "timestamp": "2026-12-08T12:00:00Z",
                "method": "POST",
                "url": url,
                "body": turn1,
            },
        )
        assert sid1 is not None and seq1 == 1
        mgr.on_response(
            sid1,
            seq1,
            {
                "type": "response",
                "request_id": "req-race-1",
                "timestamp": "2026-12-08T12:00:01Z",
                "status_code": 200,
                "latency_ms": 10.0,
                "body": {"id": "resp_race_1", "object": "response", "output": []},
            },
        )
        mgr.flush()

        # Block writer queue before issuing delete so concurrent requests arrive mid-delete
        def _block_writer() -> None:
            gate_entered.set()
            release_gate.wait(timeout=5.0)

        mgr._enqueue_task(_block_writer)
        assert gate_entered.wait(timeout=2.0)

        del_result: dict[str, int] = {}

        def _do_delete() -> None:
            res = client.delete(f"/api/sessions/{sid1}")
            del_result["status_code"] = res.status_code

        del_thread = threading.Thread(target=_do_delete)
        del_thread.start()

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and sid1 in mgr.active_session_ids:
            time.sleep(0.01)

        # Turn 1 of fresh conversation arrives while delete waits on _write_queue
        turn2_a = {
            "input": [
                {"role": "user", "content": "shared prefix task"},
                {"role": "assistant", "content": "new answer"},
            ]
        }
        sid_fresh_1, seq_f1 = mgr.on_request(
            url,
            headers,
            turn2_a,
            {
                "type": "request",
                "id": "req-fresh-1",
                "timestamp": "2026-12-08T12:00:02Z",
                "method": "POST",
                "url": url,
                "body": turn2_a,
            },
        )
        assert sid_fresh_1 is not None and sid_fresh_1 != sid1 and seq_f1 == 1

        release_gate.set()
        del_thread.join(timeout=5.0)
        assert del_result["status_code"] == 200

        # Subsequent turn of fresh conversation MUST still match sid_fresh_1
        turn2_b = {
            "input": [
                {"role": "user", "content": "shared prefix task"},
                {"role": "assistant", "content": "new answer"},
                {"role": "user", "content": "follow up after delete finished"},
            ]
        }
        sid_fresh_2, seq_f2 = mgr.on_request(
            url,
            headers,
            turn2_b,
            {
                "type": "request",
                "id": "req-fresh-2",
                "timestamp": "2026-12-08T12:00:03Z",
                "method": "POST",
                "url": url,
                "body": turn2_b,
            },
        )
        assert sid_fresh_2 == sid_fresh_1 and seq_f2 == 2
        mgr.flush()

        sessions = client.get("/api/sessions").json()
        assert len(sessions) == 1
        assert sessions[0]["id"] == sid_fresh_1
        assert sessions[0]["request_count"] == 2
    finally:
        release_gate.set()
        mgr.shutdown()


def test_delete_timeout_returns_503_and_still_removes_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mgr = AutoSessionManager(output_dir=tmp_path, reaper_interval=60.0)
    mgr.initialize()
    release_gate = threading.Event()
    gate_entered = threading.Event()
    try:
        app = create_app(mgr)
        client = TestClient(app)

        headers = {"X-Claude-Code-Session-Id": "timeout-delete-uuid"}
        url = "https://api.anthropic.com/v1/messages"
        sid, seq = mgr.on_request(
            url,
            headers,
            {"messages": [{"role": "user", "content": "hello"}]},
            {
                "type": "request",
                "id": "req-timeout-1",
                "timestamp": "2026-12-08T12:00:00Z",
                "method": "POST",
                "url": url,
                "body": {"messages": [{"role": "user", "content": "hello"}]},
            },
        )
        assert sid is not None and seq == 1
        mgr.flush()

        orig_delete = mgr.delete_session
        monkeypatch.setattr(
            mgr,
            "delete_session",
            lambda session_id, timeout=0.05: orig_delete(session_id, timeout=0.05),
        )

        def _hold_queue() -> None:
            gate_entered.set()
            release_gate.wait(timeout=5.0)

        mgr._enqueue_task(_hold_queue)
        assert gate_entered.wait(timeout=2.0)

        res = client.delete(f"/api/sessions/{sid}")
        assert res.status_code == 503

        release_gate.set()
        mgr.flush()
        assert mgr.store.get_session(sid) is None
        assert client.get("/api/sessions").json() == []
    finally:
        release_gate.set()
        mgr.shutdown()


def test_exchange_detail_includes_normalized_metadata(tmp_path: Path) -> None:
    provider = StaticTracesProvider(tmp_path)
    try:
        sid = "session_20261210_113500_meta"
        provider.store.create_session(
            sid, source="watch", capture_mode="manual", status="completed"
        )
        provider.store.record_request(
            {
                "type": "request",
                "id": "req_meta_1",
                "timestamp": "2026-12-10T11:35:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {
                    "model": "claude-sonnet-4-5",
                    "system": "Be concise",
                    "messages": [{"role": "user", "content": "hi"}],
                },
            },
            session_id=sid,
        )
        provider.store.record_response(
            {
                "type": "response",
                "request_id": "req_meta_1",
                "timestamp": "2026-12-10T11:35:01Z",
                "status_code": 200,
                "latency_ms": 250.0,
                "body": {
                    "id": "msg_1",
                    "model": "claude-sonnet-4-5",
                    "content": [
                        {"type": "tool_use", "id": "tool_1", "name": "read_file", "input": {}}
                    ],
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 25,
                        "cache_read_input_tokens": 50,
                    },
                },
            },
            request_id="req_meta_1",
            session_id=sid,
        )

        client = TestClient(create_app(provider))
        overview = client.get(f"/api/sessions/{sid}")
        assert overview.status_code == 200
        summary = overview.json()["exchanges"][0]
        assert summary["provider"] == "anthropic"
        assert summary["model"] == "claude-sonnet-4-5"

        detail = client.get(f"/api/sessions/{sid}/exchanges/{summary['sequence_id']}")
        assert summary["usage"] == {
            "input_tokens": 100,
            "output_tokens": 25,
            "total_tokens": 175,
            "cache_read_tokens": 50,
        }

        detail = client.get(f"/api/sessions/{sid}/exchanges/{summary['sequence_id']}")
        assert detail.status_code == 200
        payload = detail.json()
        assert payload["provider"] == "anthropic"
        assert payload["model"] == "claude-sonnet-4-5"
        assert payload["system_prompt_key"] != ""
        assert payload["tool_names"] == ["read_file"]
        assert payload["usage"] == {
            "input_tokens": 100,
            "output_tokens": 25,
            "total_tokens": 175,
            "cache_read_tokens": 50,
        }
    finally:
        provider.close()


def test_api_sessions_extract_vllm_created_cache_tokens(tmp_path: Path) -> None:
    """OpenAI-compatible vLLM payloads expose prompt_tokens_details.created_cache_tokens."""
    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        sid = "session_20261228_035305_000001"
        provider.store.create_session(sid, status="completed", started_at="2026-12-28T03:53:05Z")
        provider.store.record_request(
            {
                "type": "request",
                "id": "req_vllm_1",
                "timestamp": "2026-12-28T03:53:05Z",
                "method": "POST",
                "url": "http://localhost:8000/v1/chat/completions",
                "body": {
                    "model": "Qwen-3.8-27B-200k",
                    "messages": [{"role": "user", "content": "hi"}],
                },
            },
            session_id=sid,
        )
        provider.store.record_response(
            {
                "type": "response",
                "request_id": "req_vllm_1",
                "timestamp": "2026-12-28T03:53:06Z",
                "status_code": 200,
                "latency_ms": 1000.0,
                "body": {
                    "object": "chat.completion",
                    "model": "Qwen-3.8-27B-200k",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "hello"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 17126,
                        "completion_tokens": 16480,
                        "total_tokens": 33606,
                        "prompt_tokens_details": {
                            "cached_tokens": 0,
                            "created_cache_tokens": 16640,
                        },
                        "completion_tokens_details": {
                            "reasoning_tokens": 7062,
                        },
                    },
                },
            },
            request_id="req_vllm_1",
            session_id=sid,
        )

        client = TestClient(create_app(provider))
        overview = client.get(f"/api/sessions/{sid}")
        assert overview.status_code == 200
        summary = overview.json()["exchanges"][0]
        assert summary["usage"] == {
            "input_tokens": 17126,
            "output_tokens": 16480,
            "total_tokens": 33606,
            "cache_read_tokens": 0,
            "cache_write_tokens": 16640,
        }

        detail = client.get(f"/api/sessions/{sid}/exchanges/{summary['sequence_id']}")
        assert detail.status_code == 200
        assert detail.json()["usage"] == summary["usage"]
    finally:
        provider.close()


def test_put_annotations_rejects_oversized_payloads(tmp_path: Path) -> None:
    from lli.server import (
        MAX_ANNOTATION_REQUEST_KEY_LENGTH,
        MAX_ANNOTATION_REQUESTS,
        MAX_REQUEST_NOTE_LENGTH,
        MAX_SESSION_NOTE_LENGTH,
    )

    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        sid = "session_20261208_120000_ann_limits"
        provider.store.create_session(session_id=sid)
        provider.store.record_request(
            {
                "type": "request",
                "id": "req_ann_1",
                "timestamp": "2026-12-08T12:00:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {"model": "claude-sonnet-4-5", "messages": []},
            },
            session_id=sid,
        )
        client = TestClient(create_app(provider))

        # Oversized session_note
        res = client.put(
            f"/api/sessions/{sid}/annotations",
            json={"session_note": "x" * (MAX_SESSION_NOTE_LENGTH + 1), "requests": {}},
        )
        assert res.status_code == 422

        # Oversized per-request note
        res = client.put(
            f"/api/sessions/{sid}/annotations",
            json={"session_note": "", "requests": {"001": "y" * (MAX_REQUEST_NOTE_LENGTH + 1)}},
        )
        assert res.status_code == 422

        # Oversized request key
        res = client.put(
            f"/api/sessions/{sid}/annotations",
            json={
                "session_note": "",
                "requests": {"k" * (MAX_ANNOTATION_REQUEST_KEY_LENGTH + 1): "ok"},
            },
        )
        assert res.status_code == 422

        # Too many request entries
        too_many = {f"{i:04d}": "ok" for i in range(MAX_ANNOTATION_REQUESTS + 1)}
        res = client.put(
            f"/api/sessions/{sid}/annotations",
            json={"session_note": "", "requests": too_many},
        )
        assert res.status_code == 422

        # Valid boundary payload still succeeds
        ok_res = client.put(
            f"/api/sessions/{sid}/annotations",
            json={
                "session_note": "s" * MAX_SESSION_NOTE_LENGTH,
                "requests": {"001": "r" * MAX_REQUEST_NOTE_LENGTH},
            },
        )
        assert ok_res.status_code == 200
    finally:
        provider.close()


def test_get_annotations_allows_existing_oversized_notes(tmp_path: Path) -> None:
    from lli.server import MAX_REQUEST_NOTE_LENGTH, MAX_SESSION_NOTE_LENGTH

    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        sid = "session_20261208_120001_legacy_notes"
        provider.store.create_session(session_id=sid)
        provider.store.record_request(
            {
                "type": "request",
                "id": "req_legacy_note_1",
                "timestamp": "2026-12-08T12:00:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {"model": "claude-sonnet-4-5", "messages": []},
            },
            session_id=sid,
        )
        oversized_session = "s" * (MAX_SESSION_NOTE_LENGTH + 500)
        oversized_request = "r" * (MAX_REQUEST_NOTE_LENGTH + 500)
        assert provider.store.save_annotations(
            sid,
            oversized_session,
            {"001": oversized_request},
        )

        client = TestClient(create_app(provider))
        get_res = client.get(f"/api/sessions/{sid}/annotations")
        assert get_res.status_code == 200
        assert get_res.json() == {
            "session_note": oversized_session,
            "requests": {"001": oversized_request},
        }
    finally:
        provider.close()


def test_exchange_detail_supports_gzip_compression(tmp_path: Path) -> None:
    provider = StaticTracesProvider(output_dir=tmp_path)
    try:
        sid = "session_20261214_120000_gzip_test"
        provider.store.create_session(session_id=sid)
        provider.store.record_request(
            {
                "type": "request",
                "id": "req_gzip_1",
                "timestamp": "2026-12-14T12:00:00Z",
                "method": "POST",
                "url": "https://api.openai.com/v1/chat/completions",
                "body": {
                    "model": "gpt-5",
                    "messages": [{"role": "user", "content": "hello " * 500}],
                },
            },
            session_id=sid,
        )

        client = TestClient(create_app(provider))
        res = client.get(
            f"/api/sessions/{sid}/exchanges/001",
            headers={"Accept-Encoding": "gzip"},
        )
        assert res.status_code == 200
        assert res.headers.get("content-encoding") == "gzip"
        assert res.json()["id"] == "req_gzip_1"
    finally:
        provider.close()
