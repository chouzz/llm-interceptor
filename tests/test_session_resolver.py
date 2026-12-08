from __future__ import annotations

from datetime import datetime, timezone

import pytest

from lli.config import MaskingConfig, SessionConfig, SessionRuleConfig
from lli.session_resolver import SessionResolver, make_session_dir_name, sanitize_slug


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
