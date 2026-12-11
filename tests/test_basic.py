"""Basic tests for LLM Interceptor."""

import logging
from unittest.mock import MagicMock

import pytest
from mitmproxy.options import Options

from lli import __version__
from lli.config import FilterConfig, LLIConfig, MaskingConfig, ProxyConfig, load_config
from lli.filters import URLFilter, get_provider_patterns
from lli.models import RecordType, RequestRecord
from lli.proxy import WatchAddon


class TestVersion:
    """Test version information."""

    def test_version_exists(self) -> None:
        """Test that version is defined."""
        assert __version__ is not None
        assert isinstance(__version__, str)

    def test_version_format(self) -> None:
        """Test that version follows semver format."""
        parts = __version__.split(".")
        assert len(parts) == 3
        for part in parts:
            assert part.isdigit()


class TestConfig:
    """Test configuration module."""

    def test_default_config(self) -> None:
        """Test default configuration values."""
        config = LLIConfig()
        assert config.proxy.host == "127.0.0.1"
        assert config.proxy.port == 9090
        assert config.masking.mask_auth_headers is True

    def test_filter_config_defaults(self) -> None:
        """Test default filter patterns include major LLM providers."""
        config = FilterConfig()
        patterns = config.include_patterns
        assert any("anthropic" in p for p in patterns)
        assert any("openai" in p for p in patterns)
        assert any("googleapis" in p for p in patterns)

    def test_no_proxy_from_toml(self, tmp_path: pytest.TempPathFactory) -> None:
        """Test loading no_proxy from config file."""
        config_file = tmp_path / "lli.toml"
        config_file.write_text(
            '[proxy]\nhost = "127.0.0.1"\nport = 9090\nno_proxy = ["localhost", "127.0.0.1"]\n',
            encoding="utf-8",
        )
        config = load_config(config_file)
        assert config.proxy.no_proxy == ["localhost", "127.0.0.1"]

    def test_no_proxy_from_env(
        self,
        tmp_path: pytest.TempPathFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test LLI_NO_PROXY env override (comma-separated)."""
        config_file = tmp_path / "lli.toml"
        config_file.write_text(
            '[proxy]\nhost = "127.0.0.1"\nport = 9090\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("LLI_NO_PROXY", "localhost,.local")
        config = load_config(config_file)
        assert config.proxy.no_proxy == ["localhost", ".local"]

    def test_no_proxy_passed_to_mitmproxy_options(self) -> None:
        """Test that no_proxy is passed to mitmproxy ignore_hosts."""
        config = LLIConfig(proxy=ProxyConfig(no_proxy=["localhost", "127.0.0.1", ".internal"]))
        opts = Options()
        if config.proxy.no_proxy:
            opts.update(ignore_hosts=config.proxy.no_proxy)
        assert opts.ignore_hosts == ["localhost", "127.0.0.1", ".internal"]

    def test_upstream_ca_cert_from_toml(self, tmp_path: pytest.TempPathFactory) -> None:
        """Test loading upstream_ca_cert from config file."""
        config_file = tmp_path / "lli.toml"
        # Use path that works in TOML on all platforms (forward slashes)
        ca_path = (tmp_path / "corporate-ca.pem").as_posix()
        config_file.write_text(
            f'[proxy]\nhost = "127.0.0.1"\nport = 9090\nupstream_ca_cert = "{ca_path}"\n',
            encoding="utf-8",
        )
        config = load_config(config_file)
        assert config.proxy.upstream_ca_cert == ca_path

    def test_upstream_ca_cert_from_env(
        self, tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test LLI_UPSTREAM_CA_CERT env override."""
        config_file = tmp_path / "lli.toml"
        config_file.write_text('[proxy]\nhost = "127.0.0.1"\nport = 9090\n', encoding="utf-8")
        monkeypatch.setenv("LLI_UPSTREAM_CA_CERT", "/etc/ssl/corporate-ca.pem")
        config = load_config(config_file)
        assert config.proxy.upstream_ca_cert == "/etc/ssl/corporate-ca.pem"

    def test_upstream_ca_cert_passed_to_mitmproxy_options(
        self, tmp_path: pytest.TempPathFactory
    ) -> None:
        """Test that upstream_ca_cert is passed to mitmproxy ssl_verify_upstream_trusted_ca."""
        ca_file = tmp_path / "ca.pem"
        ca_file.write_text("-----BEGIN CERTIFICATE-----\ntest\n-----END CERTIFICATE-----")
        config = LLIConfig(proxy=ProxyConfig(upstream_ca_cert=str(ca_file)))
        opts = Options()
        if config.proxy.upstream_ca_cert:
            from pathlib import Path

            opts.update(
                ssl_verify_upstream_trusted_ca=str(Path(config.proxy.upstream_ca_cert).resolve())
            )
        assert opts.ssl_verify_upstream_trusted_ca == str(ca_file.resolve())

    def test_proxy_config_accepts_ssl_insecure_and_upstream_ca_cert_together(self) -> None:
        """Test that config layer allows ssl_insecure and upstream_ca_cert both set."""
        config = LLIConfig(proxy=ProxyConfig(ssl_insecure=True, upstream_ca_cert="/path/to/ca.pem"))
        assert config.proxy.ssl_insecure is True
        assert config.proxy.upstream_ca_cert == "/path/to/ca.pem"


class TestURLFilter:
    """Test URL filtering."""

    def test_anthropic_url_matches(self) -> None:
        """Test that Anthropic API URLs are matched."""
        config = FilterConfig()
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://api.anthropic.com/v1/messages")

    def test_openai_url_matches(self) -> None:
        """Test that OpenAI API URLs are matched."""
        config = FilterConfig()
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://api.openai.com/v1/chat/completions")

    def test_openai_responses_url_matches(self) -> None:
        """Test that OpenAI Responses API URLs are matched."""
        config = FilterConfig()
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://api.openai.com/v1/responses")

    def test_openai_responses_provider_pattern_registered(self) -> None:
        """Test that the Responses endpoint is a known OpenAI provider pattern."""
        patterns = get_provider_patterns(["openai"])
        assert any("responses" in p for p in patterns)

    def test_gemini_ai_studio_url_matches(self) -> None:
        """Test that Google AI Studio Gemini endpoints are matched."""
        url_filter = URLFilter(FilterConfig())
        assert url_filter.should_capture(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:generateContent"
        )
        assert url_filter.should_capture(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse"
        )

    def test_gemini_vertex_ai_url_matches(self) -> None:
        """Test that Vertex AI Gemini endpoints are matched."""
        url_filter = URLFilter(FilterConfig())
        assert url_filter.should_capture(
            "https://us-central1-aiplatform.googleapis.com/v1/projects/my-proj/locations/us-central1/publishers/google/models/gemini-2.5-flash:generateContent"
        )
        assert url_filter.should_capture(
            "https://aiplatform.googleapis.com/v1beta1/projects/p/locations/global/publishers/google/models/gemini-2.5-pro:streamGenerateContent?alt=sse"
        )

    def test_gemini_cloudcode_pa_url_matches_only_generation(self) -> None:
        """Test that Cloud Code Assist matches generateContent endpoints, not telemetry."""
        url_filter = URLFilter(FilterConfig())
        assert url_filter.should_capture(
            "https://cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse"
        )
        assert url_filter.should_capture(
            "https://cloudcode-pa.googleapis.com/v1internal:generateContent"
        )
        assert not url_filter.should_capture(
            "https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist"
        )
        assert not url_filter.should_capture(
            "https://cloudcode-pa.googleapis.com/v1internal:recordCodeAssistMetrics"
        )

    def test_google_provider_patterns_registered(self) -> None:
        """Test that Google provider patterns cover AI Studio, Vertex AI, and Code Assist."""
        patterns = get_provider_patterns(["google"])
        assert any("generativelanguage" in p for p in patterns)
        assert any("aiplatform" in p for p in patterns)
        assert any("cloudcode-pa" in p for p in patterns)

    def test_random_url_not_matched(self) -> None:
        """Test that random URLs are not matched."""
        config = FilterConfig()
        url_filter = URLFilter(config)
        assert not url_filter.should_capture("https://example.com/api")

    def test_exclude_pattern(self) -> None:
        """Test that exclude patterns work."""
        config = FilterConfig(
            include_patterns=[".*example\\.com.*"],
            exclude_patterns=[".*health.*"],
        )
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://example.com/api")
        assert not url_filter.should_capture("https://example.com/health")


class TestURLFilterGlob:
    """Test URL filtering with glob patterns."""

    def test_glob_include_pattern(self) -> None:
        """Test that glob include patterns work."""
        config = FilterConfig(
            include_patterns=[],  # Clear default regex patterns
            include_globs=["*api.example.com*"],
        )
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://api.example.com/v1/messages")
        assert url_filter.should_capture("https://api.example.com/health")
        assert not url_filter.should_capture("https://other.com/api")

    def test_glob_exclude_pattern(self) -> None:
        """Test that glob exclude patterns work."""
        config = FilterConfig(
            include_patterns=[],
            include_globs=["*example.com*"],
            exclude_globs=["*/health*"],
        )
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://example.com/api")
        assert not url_filter.should_capture("https://example.com/health")

    def test_glob_bare_hostname_and_spoof_rejection(self) -> None:
        """Test that host-only globs match parsed hostname and ignore query/path spoofing."""
        config = FilterConfig(
            include_patterns=[],
            include_globs=["open.bigmodel.cn", "*.custom.example.com"],
        )
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://open.bigmodel.cn/api/anthropic/v1/messages")
        assert url_filter.should_capture("https://api.custom.example.com/v1/chat")
        assert not url_filter.should_capture("https://evil.com/?redirect=open.bigmodel.cn")
        assert not url_filter.should_capture("https://evil.com/open.bigmodel.cn")
        assert not url_filter.should_capture("https://custom.example.com/v1/chat")

    def test_glob_full_url_with_path(self) -> None:
        """Test that globs containing scheme or path still match against the full URL."""
        config = FilterConfig(
            include_patterns=[],
            include_globs=["https://open.bigmodel.cn/api/anthropic/*"],
        )
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://open.bigmodel.cn/api/anthropic/v1/messages")
        assert not url_filter.should_capture("https://open.bigmodel.cn/api/openai/v1/chat")

    def test_glob_wildcard_subdomain(self) -> None:
        """Test that glob patterns match subdomains."""
        config = FilterConfig(
            include_patterns=[],
            include_globs=["*.my-custom-api.com*"],
        )
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://api.my-custom-api.com/v1/chat")
        assert url_filter.should_capture("https://test.my-custom-api.com/api")
        assert not url_filter.should_capture("https://my-custom-api.org/api")

    def test_glob_case_insensitive(self) -> None:
        """Test that glob matching is case insensitive."""
        config = FilterConfig(
            include_patterns=[],
            include_globs=["*api.example.com*"],
        )
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://API.EXAMPLE.COM/v1/messages")
        assert url_filter.should_capture("https://Api.Example.Com/v1/messages")

    def test_glob_add_at_runtime(self) -> None:
        """Test adding glob patterns at runtime."""
        config = FilterConfig(include_patterns=[])
        url_filter = URLFilter(config)

        # Initially no match
        assert not url_filter.should_capture("https://api.newsite.com/v1")

        # Add glob pattern at runtime
        url_filter.add_include_glob("*newsite.com*")
        assert url_filter.should_capture("https://api.newsite.com/v1")

    def test_glob_question_mark_wildcard(self) -> None:
        """Test that ? matches single character."""
        config = FilterConfig(
            include_patterns=[],
            include_globs=["*api?.example.com*"],
        )
        url_filter = URLFilter(config)
        assert url_filter.should_capture("https://api1.example.com/v1")
        assert url_filter.should_capture("https://apix.example.com/v1")
        assert not url_filter.should_capture("https://api.example.com/v1")
        assert not url_filter.should_capture("https://api12.example.com/v1")

    def test_glob_with_regex_patterns(self) -> None:
        """Test that glob and regex patterns work together."""
        config = FilterConfig(
            include_patterns=[".*anthropic\\.com.*"],  # Regex pattern
            include_globs=["*openai.com*"],  # Glob pattern
        )
        url_filter = URLFilter(config)
        # Regex pattern should match
        assert url_filter.should_capture("https://api.anthropic.com/v1/messages")
        # Glob pattern should match
        assert url_filter.should_capture("https://api.openai.com/v1/chat")
        # Neither should match
        assert not url_filter.should_capture("https://example.com/api")


class TestMasking:
    """Test sensitive data masking."""

    @pytest.fixture
    def addon(self) -> WatchAddon:
        return WatchAddon(LLIConfig(), MagicMock(), URLFilter(FilterConfig()))

    def test_bearer_dotted_key_fully_masked(self, addon: WatchAddon) -> None:
        """Test that keys containing dots (e.g. bigmodel id.secret) are fully masked."""
        key = "d0f4e5b6a7c8d9e0.EWWCfjloPL1XvBwz"
        masked = addon._mask_api_key(f"Bearer {key}")
        assert masked == "Bearer ***MASKED***"
        assert "EWWCfjloPL1XvBwz" not in masked

    def test_bearer_key_with_special_chars_masked(self, addon: WatchAddon) -> None:
        """Test that Bearer tokens with base64/colon chars are fully masked."""
        key = "Zm9vOmJhcg==:abcDEF123456789012345678901234567890"
        masked = addon._mask_api_key(f"Bearer {key}")
        assert masked == "Bearer ***MASKED***"
        assert key not in masked

    def test_bearer_lowercase_scheme_masked(self, addon: WatchAddon) -> None:
        """Test that a lowercase 'bearer' scheme is also masked."""
        masked = addon._mask_api_key("bearer d0f4e5b6.EWWCfjloPL1XvBwz")
        assert masked == "bearer ***MASKED***"

    def test_bearer_regular_key_masked(self, addon: WatchAddon) -> None:
        """Test that regular Bearer keys are still masked."""
        masked = addon._mask_api_key("Bearer sk-ant-api03-abcdef1234567890ABCDEF")
        assert masked == "Bearer ***MASKED***"

    def test_mask_headers_masks_authorization(self, addon: WatchAddon) -> None:
        """Test that sensitive headers are masked and others are untouched."""
        headers = {
            "Authorization": "Bearer d0f4e5b6.EWWCfjloPL1XvBwz",
            "X-Api-Key": "abcdef1234567890abcdef1234567890abcdef1234567890",
            "Content-Type": "application/json",
        }
        masked = addon._mask_headers(headers)
        assert masked["Authorization"] == "Bearer ***MASKED***"
        assert "EWWCfjloPL1XvBwz" not in masked["Authorization"]
        assert "abcdef1234567890" not in masked["X-Api-Key"]
        assert masked["Content-Type"] == "application/json"

    def test_x_goog_api_key_masked(self, addon: WatchAddon) -> None:
        """Test that Google API keys with hyphens/underscores are fully masked."""
        key = "AIzaSyD-1234_5678_AbCdEfGhIjKlMnOpQrStUv"
        masked = addon._mask_headers({"x-goog-api-key": key})
        assert masked["x-goog-api-key"] == "AIzaSyD-***"
        assert "AbCdEfGhIjKlMnOpQrStUv" not in masked["x-goog-api-key"]

    def test_mask_url_masks_query_keys_only(self, addon: WatchAddon) -> None:
        """Test that URL query API keys are masked without corrupting other params."""
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-2.5-pro:streamGenerateContent?alt=sse&key=AIzaSySecret123&monkey=123"
        )
        masked = addon._mask_url(url)
        assert "AIzaSySecret123" not in masked
        assert "alt=sse" in masked
        assert "key=***MASKED***" in masked
        assert "monkey=123" in masked

        first_param = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-2.5-pro:generateContent?key=AIzaSyFirst&api_key=second"
        )
        masked_first = addon._mask_url(first_param)
        assert masked_first.endswith("?key=***MASKED***&api_key=***MASKED***")

    def test_url_filter_debug_logs_mask_query_keys(self, caplog: pytest.LogCaptureFixture) -> None:
        """Test that URLFilter debug logs mask query API keys on match and exclude."""
        logger = logging.getLogger("llm_interceptor")
        prev_propagate = logger.propagate
        logger.propagate = True
        try:
            url_filter = URLFilter(
                FilterConfig(
                    include_patterns=[r".*generativelanguage\.googleapis\.com.*"],
                    exclude_patterns=[r".*exclude-me.*"],
                )
            )
            secret = "AIzaSySecretLeak987654"
            matched_url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.5-pro:streamGenerateContent?alt=sse&key={secret}"
            )
            excluded_url = f"https://generativelanguage.googleapis.com/exclude-me?key={secret}"

            with caplog.at_level(logging.DEBUG, logger="llm_interceptor"):
                assert url_filter.should_capture(matched_url) is True
                assert url_filter.should_capture(excluded_url) is False
                assert (
                    url_filter.should_capture(
                        matched_url,
                        log_url="https://generativelanguage.googleapis.com/custom?key=REDACTED",
                    )
                    is True
                )

            assert secret not in caplog.text
            assert "key=***MASKED***" in caplog.text
            assert "key=REDACTED" in caplog.text
        finally:
            logger.propagate = prev_propagate

    def test_watch_addon_debug_logs_never_leak_url_query_key(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Test that WatchAddon request/response/responseheaders mask query keys in debug logs."""
        logger = logging.getLogger("llm_interceptor")
        prev_propagate = logger.propagate
        logger.propagate = True
        try:
            config = LLIConfig(masking=MaskingConfig(mask_pattern="[MASKED]"))
            addon = WatchAddon(config, MagicMock(), URLFilter(config.filter))
            secret = "AIzaSyFlowSecret123456"

            flow = MagicMock()
            flow.request.pretty_url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.5-flash:streamGenerateContent?alt=sse&key={secret}"
            )
            flow.request.method = "POST"
            flow.request.headers = {"content-type": "application/json"}
            flow.request.content = b'{"contents":[]}'
            flow.response.status_code = 200
            flow.response.headers = {"content-type": "text/event-stream"}
            flow.response.content = b'data: {"candidates":[]}\r\n\r\n'

            with caplog.at_level(logging.DEBUG, logger="llm_interceptor"):
                addon.request(flow)
                addon.responseheaders(flow)
                addon.response(flow)

            assert secret not in caplog.text
            assert "key=[MASKED]" in caplog.text
        finally:
            logger.propagate = prev_propagate


class TestSSEParsing:
    """Test SSE response parsing edge cases."""

    @pytest.fixture
    def addon(self) -> WatchAddon:
        return WatchAddon(LLIConfig(), MagicMock(), URLFilter(FilterConfig()))

    def test_parse_sse_crlf_gemini_events(self, addon: WatchAddon) -> None:
        """Test parsing CRLF-delimited Gemini SSE chunks."""
        raw = (
            b'data: {"candidates":[{"content":{"parts":[{"text":"Hello"}]}}]}\r\n\r\n'
            b'data: {"candidates":[{"content":{"parts":[{"text":" world"}]},'
            b'"finishReason":"STOP"}]}\r\n\r\n'
        )
        events = addon._parse_sse_body(raw)
        assert len(events) == 2
        assert events[0]["candidates"][0]["content"]["parts"][0]["text"] == "Hello"
        assert events[1]["candidates"][0]["finishReason"] == "STOP"

    def test_parse_sse_multiline_data(self, addon: WatchAddon) -> None:
        """Test parsing multi-line data blocks in an SSE event."""
        raw = b'data: {"candidates":[\ndata: {"index":0}\ndata: ]}\n\n'
        events = addon._parse_sse_body(raw)
        assert events == [{"candidates": [{"index": 0}]}]

    def test_parse_sse_event_type_attaches_to_own_event(self, addon: WatchAddon) -> None:
        """Test that event: lines attach to the event they belong to, not the previous one."""
        raw = b'event: first\ndata: {"n": 1}\n\nevent: second\ndata: {"n": 2}\n\n'
        events = addon._parse_sse_body(raw)
        assert events[0]["_event_type"] == "first"
        assert events[1]["_event_type"] == "second"


class TestModels:
    """Test data models."""

    def test_request_record_creation(self) -> None:
        """Test creating a request record."""
        record = RequestRecord(
            method="POST",
            url="https://api.anthropic.com/v1/messages",
        )
        assert record.type == RecordType.REQUEST
        assert record.method == "POST"
        assert record.id is not None

    def test_request_record_with_body(self) -> None:
        """Test request record with body."""
        body = {"model": "claude-3-sonnet", "messages": []}
        record = RequestRecord(
            method="POST",
            url="https://api.anthropic.com/v1/messages",
            body=body,
        )
        assert record.body == body
