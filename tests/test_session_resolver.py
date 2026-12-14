from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from lli.config import MaskingConfig, SessionConfig, SessionRuleConfig
from lli.session_resolver import SessionResolver, make_session_dir_name, sanitize_slug


class _FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


class TestSessionRuleConfigValidation:
    """Validate SessionRuleConfig constraints."""

    def test_requires_header_or_body_path(self) -> None:
        with pytest.raises(ValueError, match="header"):
            SessionRuleConfig(name="empty")

    def test_rejects_invalid_regex(self) -> None:
        with pytest.raises(ValueError, match="regex"):
            SessionRuleConfig(name="bad", header="X-Id", regex="[unclosed")

    def test_rejects_invalid_url_regex(self) -> None:
        with pytest.raises(ValueError, match="url_regex"):
            SessionRuleConfig(name="bad", header="X-Id", url_regex="[unclosed")


class TestSessionResolver:
    """Test 3-layer SessionResolver extraction."""

    def test_claude_code_header_case_insensitive(self) -> None:
        resolver = SessionResolver()
        resolved = resolver.resolve(
            "https://api.anthropic.com/v1/messages?beta=true",
            {"x-claude-code-session-id": "126a9410-d031-4d97-bb40-d3cccef40ceb"},
            {"model": "claude-sonnet-4-5", "messages": []},
        )
        assert resolved is not None
        assert resolved.is_explicit is True
        assert resolved.agent == "claude-code"
        assert resolved.rule == "claude-code"
        assert resolved.external_session_id == "126a9410-d031-4d97-bb40-d3cccef40ceb"
        assert resolved.match_source == "header:X-Claude-Code-Session-Id"

    def test_hermes_and_opencode_headers_builtin(self) -> None:
        resolver = SessionResolver()
        hermes = resolver.resolve(
            "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions",
            {"x-hermes-session-id": "hermes-conv-123"},
            {"model": "glm-5.4", "messages": []},
        )
        assert hermes is not None
        assert hermes.is_explicit is True
        assert hermes.agent == "hermes"
        assert hermes.rule == "hermes"
        assert hermes.external_session_id == "hermes-conv-123"
        assert hermes.match_source == "header:X-Hermes-Session-Id"

        opencode = resolver.resolve(
            "https://opencode.ai/zen/v1/chat/completions",
            {"X-OpenCode-Session": "oc-sess-456"},
            {"model": "gpt-5", "messages": []},
        )
        assert opencode is not None
        assert opencode.is_explicit is True
        assert opencode.agent == "opencode"
        assert opencode.rule == "opencode"
        assert opencode.external_session_id == "oc-sess-456"
        assert opencode.match_source == "header:x-opencode-session"

    def test_claude_code_body_metadata_user_id_variants(self) -> None:
        resolver = SessionResolver()
        legacy_body = {
            "metadata": {
                "user_id": "user_abc_account_def_session_9be5661a-eb84-4842-a3d3-afe811920187"
            }
        }
        resolved_legacy = resolver.resolve(
            "https://api.anthropic.com/v1/messages",
            {"User-Agent": "claude-cli/2.1.224"},
            legacy_body,
        )
        assert resolved_legacy is not None
        assert resolved_legacy.agent == "claude-code"
        assert resolved_legacy.external_session_id == "9be5661a-eb84-4842-a3d3-afe811920187"
        assert resolved_legacy.match_source == "body:metadata.user_id"

        json_str_body = {
            "metadata": {
                "user_id": '{"device_id":"dev-1","session_id":"sess-json-42"}',
            }
        }
        resolved_json = resolver.resolve(
            "https://api.anthropic.com/v1/messages",
            {},
            json_str_body,
        )
        assert resolved_json is not None
        assert resolved_json.agent == "claude-code"
        assert resolved_json.external_session_id == "sess-json-42"

    def test_custom_rule_overrides_builtin(self) -> None:
        cfg = SessionConfig(
            rules=[
                SessionRuleConfig(
                    name="custom-claude",
                    url_glob="*127.0.0.1:4000*",
                    header="X-Claude-Code-Session-Id",
                    header_match={"user-agent": "claude-cli/*"},
                )
            ]
        )
        resolver = SessionResolver(cfg)
        resolved = resolver.resolve(
            "http://127.0.0.1:4000/v1/messages?beta=true",
            {
                "User-Agent": "claude-cli/2.1.220 (external, cli)",
                "X-Claude-Code-Session-Id": "126a9410-d031-4d97-bb40-d3cccef40ceb",
            },
            {},
        )
        assert resolved is not None
        assert resolved.rule == "custom-claude"
        assert resolved.agent == "custom-claude"
        assert resolved.external_session_id == "126a9410-d031-4d97-bb40-d3cccef40ceb"

    def test_custom_body_path_and_regex(self) -> None:
        cfg = SessionConfig(
            rules=[
                SessionRuleConfig(
                    name="my-agent",
                    body_path="metadata.session_tag",
                    regex=r"conv:([a-z0-9-]+)",
                    url_regex=r"gateway\.internal/v\d+/chat",
                )
            ]
        )
        resolver = SessionResolver(cfg)
        resolved = resolver.resolve(
            "https://gateway.internal/v2/chat/completions",
            {},
            {"metadata": {"session_tag": "conv:alpha-99"}},
        )
        assert resolved is not None
        assert resolved.agent == "my-agent"
        assert resolved.external_session_id == "alpha-99"
        assert resolved.match_source == "body:metadata.session_tag"

    @pytest.mark.parametrize(
        ("header_name", "expected_agent"),
        [
            ("X-Cursor-Session-Id", "cursor"),
            ("session_id", "auto"),
            ("conversation_id", "auto"),
            ("X-Thread-Id", "auto"),
        ],
    )
    def test_wildcard_header_positive_cases(
        self, header_name: str, expected_agent: str
    ) -> None:
        resolver = SessionResolver()
        resolved = resolver.resolve(
            "https://api.openai.com/v1/chat/completions",
            {header_name: "ext-sess-123"},
            {},
        )
        assert resolved is not None
        assert resolved.is_explicit is True
        assert resolved.rule == "wildcard-header"
        assert resolved.agent == expected_agent
        assert resolved.external_session_id == "ext-sess-123"

    @pytest.mark.parametrize(
        "header_name",
        [
            "X-snap-traceid",
            "X-Trace-Id",
            "X-Request-Id",
            "X-Correlation-Id",
            "X-Span-Id",
        ],
    )
    def test_wildcard_header_rejects_per_request_trace_ids(self, header_name: str) -> None:
        resolver = SessionResolver()
        resolved = resolver.resolve(
            "https://snapengine.example.com/api/v2/chat/completions",
            {header_name: "766e5b42-61d2-4089-a680-92fa8da659c8", "User-Agent": "gw/JS 6.34.0"},
            {},
        )
        assert resolved is not None
        assert resolved.is_explicit is False
        assert resolved.rule == "fallback:idle_window"
        assert resolved.external_session_id is None
        assert resolved.agent == "gw"

    def test_wildcard_header_can_be_disabled(self) -> None:
        resolver = SessionResolver(SessionConfig(enable_wildcard_header=False))
        resolved = resolver.resolve(
            "https://api.openai.com/v1/chat/completions",
            {"X-Cursor-Session-Id": "cursor-1"},
            {},
        )
        assert resolved is not None
        assert resolved.is_explicit is False
        assert resolved.rule == "fallback:idle_window"

    def test_fallback_modes(self) -> None:
        unassigned = SessionResolver(SessionConfig(fallback="unassigned")).resolve(
            "https://api.openai.com/v1/chat/completions",
            {},
            {},
        )
        assert unassigned is not None
        assert unassigned.is_explicit is False
        assert unassigned.agent == "unassigned"
        assert unassigned.canonical_key == "fallback:unassigned"

        ignored = SessionResolver(SessionConfig(fallback="ignore")).resolve(
            "https://api.openai.com/v1/chat/completions",
            {},
            {},
        )
        assert ignored is None

    def test_make_session_dir_name_safe_and_collision_resistant(self) -> None:
        moment = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
        dir_a = make_session_dir_name(moment, "../Evil Agent/Name!!", "custom:proj-2026-001")
        dir_b = make_session_dir_name(moment, "../Evil Agent/Name!!", "custom:proj-2026-002")

        assert dir_a != dir_b
        assert "/" not in dir_a
        assert ".." not in dir_a
        assert dir_a.startswith("session_20261208_120000_evil-agent-name_")
        assert sanitize_slug("...") == "unknown"

    def test_unmatched_optional_capture_group_falls_through_safely(self) -> None:
        cfg = SessionConfig(
            rules=[
                SessionRuleConfig(
                    name="opt-group",
                    header="X-Custom-Tag",
                    regex=r"^(?:id:([a-z0-9-]+)|none)$",
                ),
            ],
            enable_builtin_rules=True,
        )
        resolver = SessionResolver(cfg)
        resolved = resolver.resolve(
            "https://api.anthropic.com/v1/messages",
            {
                "X-Custom-Tag": "none",
                "X-Claude-Code-Session-Id": "fallback-claude-uuid",
            },
            {},
        )
        assert resolved is not None
        assert resolved.rule == "claude-code"
        assert resolved.external_session_id == "fallback-claude-uuid"

    def test_sensitive_header_and_body_sources_are_hashed_and_masked(self) -> None:
        masking = MaskingConfig(
            mask_auth_headers=True,
            sensitive_headers=["authorization", "x-api-key"],
            sensitive_body_fields=["metadata.user_id"],
            mask_pattern="***MASKED***",
        )
        cfg = SessionConfig(
            rules=[SessionRuleConfig(name="auth-sess", header="Authorization")],
        )
        resolver = SessionResolver(cfg, masking_config=masking)

        secret_token = "Bearer super-secret-session-token-999"
        r_hdr_1 = resolver.resolve(
            "https://api.openai.com/v1/chat/completions",
            {"Authorization": secret_token},
            {},
        )
        r_hdr_2 = resolver.resolve(
            "https://api.openai.com/v1/chat/completions",
            {"Authorization": secret_token},
            {},
        )
        assert r_hdr_1 is not None and r_hdr_2 is not None
        assert r_hdr_1.canonical_key == r_hdr_2.canonical_key
        assert "super-secret-session-token-999" not in r_hdr_1.canonical_key
        assert r_hdr_1.external_session_id is not None
        assert "super-secret-session-token-999" not in r_hdr_1.external_session_id
        assert r_hdr_1.external_session_id.startswith("***MASKED***:")

        body_resolver = SessionResolver(SessionConfig(), masking_config=masking)
        secret_sess = "126a9410-d031-4d97-bb40-d3cccef40ceb"
        r_body = body_resolver.resolve(
            "https://api.anthropic.com/v1/messages",
            {},
            {"metadata": {"user_id": f"user_x_session_{secret_sess}"}},
        )
        assert r_body is not None
        assert secret_sess not in r_body.canonical_key
        assert r_body.external_session_id is not None
        assert secret_sess not in r_body.external_session_id
        assert r_body.external_session_id.startswith("***MASKED***:")


class TestConversationPrefixAndResponseChain:
    """Test Phase 2 conversation_prefix lineage matching and previous_response_id chaining."""

    def test_interleaved_snapengine_conversations_separated_by_prefix(self) -> None:
        clock = _FakeClock()
        cfg = SessionConfig(fallback="conversation_prefix", fallback_idle_seconds=180)
        resolver = SessionResolver(cfg, clock=clock)
        url = "https://snapengine.example.com/api/v2/chat/completions"

        # Turn 1 of conversation A and B with per-request changing X-snap-traceid
        a1 = resolver.resolve(
            url,
            {"User-Agent": "gw/JS 6.34.0", "X-snap-traceid": "trace-a1"},
            {
                "messages": [
                    {"role": "system", "content": "now=12:00:00"},
                    {"role": "user", "content": "fix login bug"},
                ]
            },
        )
        b1 = resolver.resolve(
            url,
            {"User-Agent": "gw/JS 6.34.0", "X-snap-traceid": "trace-b1"},
            {
                "messages": [
                    {"role": "system", "content": "now=12:00:01"},
                    {"role": "user", "content": "write pytest tests"},
                ]
            },
        )
        assert a1 is not None and b1 is not None
        assert a1.rule == "fallback:conversation_prefix"
        assert a1.canonical_key != b1.canonical_key

        # Turn 2 interleaved, with volatile system prompt timestamps changed
        a2 = resolver.resolve(
            url,
            {"User-Agent": "gw/JS 6.34.0", "X-snap-traceid": "trace-a2"},
            {
                "messages": [
                    {"role": "system", "content": "now=12:01:00"},
                    {"role": "user", "content": "fix login bug"},
                    {"role": "assistant", "content": "Checking auth.py"},
                    {"role": "user", "content": "add rate limit too"},
                ]
            },
        )
        b2 = resolver.resolve(
            url,
            {"User-Agent": "gw/JS 6.34.0", "X-snap-traceid": "trace-b2"},
            {
                "messages": [
                    {"role": "system", "content": "now=12:01:05"},
                    {"role": "user", "content": "write pytest tests"},
                    {"role": "assistant", "content": "Writing test_auth.py"},
                    {"role": "user", "content": "cover edge cases"},
                ]
            },
        )
        assert a2 is not None and b2 is not None
        assert a2.canonical_key == a1.canonical_key
        assert b2.canonical_key == b1.canonical_key

        # /new conversation reusing same opening message starts a fresh session (shorter history)
        a_new = resolver.resolve(
            url,
            {"User-Agent": "gw/JS 6.34.0", "X-snap-traceid": "trace-a-new"},
            {
                "messages": [
                    {"role": "system", "content": "now=12:01:30"},
                    {"role": "user", "content": "fix login bug"},
                ]
            },
        )
        assert a_new is not None
        assert a_new.canonical_key not in {a1.canonical_key, b1.canonical_key}

    def test_anthropic_cache_control_and_system_reminder_ignored_in_prefix(self) -> None:
        resolver = SessionResolver(SessionConfig(fallback="conversation_prefix"))
        url = "https://api.anthropic.com/v1/messages"

        t1 = resolver.resolve(
            url,
            {"User-Agent": "custom-client/1.0"},
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "<system-reminder>Date 1</system-reminder>"},
                            {
                                "type": "text",
                                "text": "Explain proxy.py",
                                "cache_control": {"type": "ephemeral"},
                            },
                        ],
                    }
                ]
            },
        )
        t2 = resolver.resolve(
            url,
            {"User-Agent": "custom-client/1.0"},
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "<system-reminder>Date 2</system-reminder>"},
                            {"type": "text", "text": "Explain proxy.py"},
                        ],
                    },
                    {"role": "assistant", "content": [{"type": "text", "text": "Here is how"}]},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": "What about errors?",
                                "cache_control": {"type": "ephemeral"},
                            }
                        ],
                    },
                ]
            },
        )
        assert t1 is not None and t2 is not None
        assert t1.canonical_key == t2.canonical_key

    def test_gemini_and_responses_prefix_and_idle_expiration_and_empty_fallback(self) -> None:
        clock = _FakeClock()
        resolver = SessionResolver(
            SessionConfig(fallback="conversation_prefix", fallback_idle_seconds=60),
            clock=clock,
        )

        # Gemini Cloud Code Assist envelope
        g1 = resolver.resolve(
            "https://cloudcode-pa.googleapis.com/v1internal:generateContent",
            {"User-Agent": "gemini-cli/1.0"},
            {"request": {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]}},
        )
        g2 = resolver.resolve(
            "https://cloudcode-pa.googleapis.com/v1internal:generateContent",
            {"User-Agent": "gemini-cli/1.0"},
            {
                "request": {
                    "contents": [
                        {"role": "user", "parts": [{"text": "hello"}]},
                        {"role": "model", "parts": [{"text": "hi"}]},
                        {"role": "user", "parts": [{"text": "next"}]},
                    ]
                }
            },
        )
        assert g1 is not None and g2 is not None
        assert g1.canonical_key == g2.canonical_key

        # Advance past idle window -> new prefix session
        clock.advance(70)
        g3 = resolver.resolve(
            "https://cloudcode-pa.googleapis.com/v1internal:generateContent",
            {"User-Agent": "gemini-cli/1.0"},
            {
                "request": {
                    "contents": [
                        {"role": "user", "parts": [{"text": "hello"}]},
                        {"role": "model", "parts": [{"text": "hi"}]},
                        {"role": "user", "parts": [{"text": "next"}]},
                        {"role": "model", "parts": [{"text": "ok"}]},
                        {"role": "user", "parts": [{"text": "after idle"}]},
                    ]
                }
            },
        )
        assert g3 is not None and g3.canonical_key != g1.canonical_key

        # Non-chat empty payload falls through to idle_window
        empty = resolver.resolve(
            "https://api.openai.com/v1/embeddings",
            {"User-Agent": "embed/1.0"},
            {},
        )
        assert empty is not None
        assert empty.rule == "fallback:idle_window"

    def test_previous_response_id_chaining(self) -> None:
        resolver = SessionResolver(SessionConfig(fallback="conversation_prefix"))
        url = "https://api.openai.com/v1/responses"

        r1 = resolver.resolve(
            url,
            {"User-Agent": "codex/1.0"},
            {"input": [{"role": "user", "content": "start task"}]},
        )
        assert r1 is not None
        resolver.record_response(
            {"id": "resp_abc123", "object": "response", "output": []},
            r1,
        )

        # Turn 2 sends only new input string + previous_response_id (not full history)
        r2 = resolver.resolve(
            url,
            {"User-Agent": "codex/1.0"},
            {"previous_response_id": "resp_abc123", "input": "continue"},
        )
        assert r2 is not None
        assert r2.canonical_key == r1.canonical_key
        assert r2.match_source == "body:previous_response_id"

    def test_embeddings_with_input_falls_back_to_idle_window(self) -> None:
        resolver = SessionResolver(SessionConfig(fallback="conversation_prefix"))
        emb = resolver.resolve(
            "https://api.openai.com/v1/embeddings",
            {"User-Agent": "openai-python/1.0"},
            {"model": "text-embedding-3-small", "input": "hello"},
        )
        assert emb is not None
        assert emb.rule == "fallback:idle_window"

        # List of raw strings on embeddings must also skip conversation_prefix
        emb_list = resolver.resolve(
            "https://api.openai.com/v1/embeddings",
            {"User-Agent": "openai-python/1.0"},
            {"model": "text-embedding-3-small", "input": ["hello", "world"]},
        )
        assert emb_list is not None
        assert emb_list.rule == "fallback:idle_window"
        assert emb_list.canonical_key == emb.canonical_key

    def test_long_inflight_reply_keeps_prefix_session_alive_and_refreshes_on_response(
        self,
    ) -> None:
        clock = _FakeClock()
        resolver = SessionResolver(
            SessionConfig(fallback="conversation_prefix", fallback_idle_seconds=180),
            clock=clock,
        )
        url = "https://snapengine.example.com/api/v2/chat/completions"
        headers = {"User-Agent": "gw/JS 6.34.0"}

        r1 = resolver.resolve(
            url,
            headers,
            {"messages": [{"role": "user", "content": "start long task"}]},
        )
        assert r1 is not None
        resolver.begin_request(r1)

        # Even after 200s (>180s), while reply is still in-flight, concurrent turn joins r1
        clock.advance(200)
        r_parallel = resolver.resolve(
            url,
            headers,
            {"messages": [{"role": "user", "content": "start long task"}]},
        )
        assert r_parallel is not None
        assert r_parallel.canonical_key == r1.canonical_key

        # Original long reply finishes at t=250s -> refreshes last_activity_at
        clock.advance(50)
        resolver.record_response({"id": "resp-1", "choices": []}, r1)

        # Follow-up arrives 100s after response completion (350s after initial start) -> stays r1
        clock.advance(100)
        r2 = resolver.resolve(
            url,
            headers,
            {
                "messages": [
                    {"role": "user", "content": "start long task"},
                    {"role": "assistant", "content": "done"},
                    {"role": "user", "content": "next step"},
                ]
            },
        )
        assert r2 is not None
        assert r2.canonical_key == r1.canonical_key

        # Once idle for >=180s with nothing in flight, next request creates a fresh session
        clock.advance(185)
        r3 = resolver.resolve(
            url,
            headers,
            {
                "messages": [
                    {"role": "user", "content": "start long task"},
                    {"role": "assistant", "content": "done"},
                    {"role": "user", "content": "next step"},
                    {"role": "assistant", "content": "ok"},
                    {"role": "user", "content": "after idle"},
                ]
            },
        )
        assert r3 is not None
        assert r3.canonical_key != r1.canonical_key


def test_builtin_antigravity_session_id_merges_main_and_subagent() -> None:
    resolver = SessionResolver(SessionConfig())
    agy_url = "https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse"
    agy_headers = {"User-Agent": "antigravity/cli/1.5.27 (aidev_client; os_type=linux)"}

    main_req = resolver.resolve(
        agy_url,
        agy_headers,
        {
            "request": {
                "sessionId": "-2086916340836874053",
                "systemInstruction": {"parts": [{"text": "main system"}]},
                "contents": [{"role": "user", "parts": [{"text": "hello"}]}],
                "labels": {
                    "root_cascade_id": "66fc693c-e1f9-48e2-9b48-c1acf1ef9a69",
                    "trajectory_id": "509580f8-e995-4ca8-bf68-813e1c683e8b",
                },
            }
        },
    )
    subagent_req = resolver.resolve(
        agy_url,
        agy_headers,
        {
            "request": {
                "sessionId": "-2086916340836874053",
                "systemInstruction": {"parts": [{"text": "subagent system"}]},
                "contents": [{"role": "user", "parts": [{"text": "research codebase"}]}],
                "labels": {
                    "root_cascade_id": "66fc693c-e1f9-48e2-9b48-c1acf1ef9a69",
                    "trajectory_id": "99999999-aaaa-bbbb-cccc-111111111111",
                },
            }
        },
    )
    other_run = resolver.resolve(
        agy_url,
        agy_headers,
        {
            "request": {
                "sessionId": "111222333444",
                "contents": [{"role": "user", "parts": [{"text": "hello"}]}],
            }
        },
    )

    assert main_req is not None and subagent_req is not None and other_run is not None
    assert main_req.is_explicit is True
    assert main_req.agent == "antigravity"
    assert main_req.external_session_id == "-2086916340836874053"
    assert subagent_req.canonical_key == main_req.canonical_key
    assert other_run.canonical_key != main_req.canonical_key


def test_builtin_antigravity_fallbacks_and_ua_scope() -> None:
    resolver = SessionResolver(SessionConfig())
    agy_url = "https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse"
    agy_headers = {"User-Agent": "antigravity/cli/1.5.27"}

    by_root = resolver.resolve(
        agy_url,
        agy_headers,
        {"request": {"labels": {"root_cascade_id": "root-uuid-1", "trajectory_id": "traj-1"}}},
    )
    assert by_root is not None
    assert by_root.is_explicit is True
    assert by_root.external_session_id == "root-uuid-1"

    by_traj = resolver.resolve(
        agy_url,
        agy_headers,
        {"request": {"labels": {"trajectory_id": "traj-2"}}},
    )
    assert by_traj is not None
    assert by_traj.is_explicit is True
    assert by_traj.external_session_id == "traj-2"

    non_agy = resolver.resolve(
        agy_url,
        {"User-Agent": "gemini-cli/1.0.0"},
        {"request": {"sessionId": "-2086916340836874053"}},
    )
    assert non_agy is not None
    assert non_agy.is_explicit is False
