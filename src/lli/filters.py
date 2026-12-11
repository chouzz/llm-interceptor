"""
URL filtering for LLM Interceptor.

Provides pattern-based filtering to capture only relevant LLM API traffic.
"""

import fnmatch
import re
from re import Pattern
from urllib.parse import urlparse

from lli.config import FilterConfig
from lli.logger import get_logger

_SENSITIVE_QUERY_RE = re.compile(r"([?&](?:key|api_key|apikey)=)[^&#]*", re.IGNORECASE)


def mask_sensitive_query_params(url: str, mask_pattern: str = "***MASKED***") -> str:
    """Mask sensitive API key query parameters in a URL without altering other parts."""
    return _SENSITIVE_QUERY_RE.sub(
        lambda match: f"{match.group(1)}{mask_pattern}",
        url,
    )


class URLFilter:
    """
    URL filter based on include/exclude patterns.

    Supports two types of patterns:
    - Regex patterns (default, used internally for built-in LLM providers)
    - Glob patterns (user-friendly, for --include CLI option)

    Include patterns are checked first, then exclude patterns.
    If no include patterns match, the URL is rejected.
    If any exclude pattern matches, the URL is rejected.
    """

    def __init__(self, config: FilterConfig):
        """
        Initialize the URL filter with the given configuration.

        Args:
            config: FilterConfig with include and exclude patterns
        """
        # Regex patterns (default built-in patterns)
        self.include_patterns: list[Pattern[str]] = [
            re.compile(p, re.IGNORECASE) for p in config.include_patterns
        ]
        self.exclude_patterns: list[Pattern[str]] = [
            re.compile(p, re.IGNORECASE) for p in config.exclude_patterns
        ]
        # Glob patterns (user-provided via --include)
        self.include_globs: list[str] = list(config.include_globs)
        self.exclude_globs: list[str] = list(config.exclude_globs)
        self._logger = get_logger()

    def should_capture(self, url: str, *, log_url: str | None = None) -> bool:
        """
        Determine if a URL should be captured.

        Args:
            url: The full URL to check
            log_url: Optional pre-masked URL to emit in debug logs

        Returns:
            True if the URL should be captured, False otherwise
        """
        url_lower = url.lower()
        hostname = (urlparse(url).hostname or "").lower()
        logged_url = log_url if log_url is not None else mask_sensitive_query_params(url)

        # Check exclude patterns first (highest priority)
        # Check regex exclude patterns
        for pattern in self.exclude_patterns:
            if pattern.search(url):
                self._logger.debug("URL excluded by regex pattern: %s", logged_url)
                return False

        # Check glob exclude patterns
        for glob_pattern in self.exclude_globs:
            if self._matches_glob(url_lower, hostname, glob_pattern):
                self._logger.debug("URL excluded by glob pattern: %s", logged_url)
                return False

        # Check include patterns
        # Check regex include patterns
        for pattern in self.include_patterns:
            if pattern.search(url):
                self._logger.debug("URL matched regex include pattern: %s", logged_url)
                return True

        # Check glob include patterns
        for glob_pattern in self.include_globs:
            if self._matches_glob(url_lower, hostname, glob_pattern):
                self._logger.debug("URL matched glob include pattern: %s", logged_url)
                return True

        # No match - don't capture
        return False

    @staticmethod
    def _matches_glob(url_lower: str, hostname: str, glob_pattern: str) -> bool:
        """Match a glob against hostname (host-only) or full URL (with scheme/path)."""
        pattern = glob_pattern.lower()
        if "://" in pattern or "/" in pattern:
            return fnmatch.fnmatch(url_lower, pattern)
        return bool(hostname) and fnmatch.fnmatch(hostname, pattern)

    def add_include_pattern(self, pattern: str) -> None:
        """Add an include regex pattern at runtime."""
        self.include_patterns.append(re.compile(pattern, re.IGNORECASE))

    def add_exclude_pattern(self, pattern: str) -> None:
        """Add an exclude regex pattern at runtime."""
        self.exclude_patterns.append(re.compile(pattern, re.IGNORECASE))

    def add_include_glob(self, pattern: str) -> None:
        """
        Add an include glob pattern at runtime.

        Glob patterns support:
        - * : matches any characters
        - ? : matches a single character
        - [seq] : matches any character in seq
        - [!seq] : matches any character not in seq

        Patterns without "://" or "/" match against the parsed hostname
        (e.g., "api.example.com", "*.example.com"); patterns with "://" or "/"
        match against the full URL (e.g., "https://api.example.com/v1/*").
        """
        self.include_globs.append(pattern)

    def add_exclude_glob(self, pattern: str) -> None:
        """
        Add an exclude glob pattern at runtime.

        Glob patterns support:
        - * : matches any characters
        - ? : matches a single character
        - [seq] : matches any character in seq
        - [!seq] : matches any character not in seq
        """
        self.exclude_globs.append(pattern)


# Common LLM API endpoints for reference
KNOWN_LLM_ENDPOINTS = {
    "anthropic": [
        r".*api\.anthropic\.com/v1/messages.*",
        r".*api\.anthropic\.com/v1/complete.*",
    ],
    "openai": [
        r".*api\.openai\.com/v1/chat/completions.*",
        r".*api\.openai\.com/v1/completions.*",
        r".*api\.openai\.com/v1/responses.*",
        r".*api\.openai\.com/v1/embeddings.*",
    ],
    "google": [
        r".*generativelanguage\.googleapis\.com/v1.*",
        r".*generativelanguage\.googleapis\.com/v1beta.*",
        r".*aiplatform\.googleapis\.com/v1.*/publishers/google/models/.*",
        r".*cloudcode-pa\.googleapis\.com/.*:(?:stream)?generateContent.*",
    ],
    "together": [
        r".*api\.together\.xyz/v1/.*",
    ],
    "groq": [
        r".*api\.groq\.com/openai/v1/.*",
    ],
    "mistral": [
        r".*api\.mistral\.ai/v1/.*",
    ],
    "cohere": [
        r".*api\.cohere\.ai/v1/.*",
    ],
    "deepseek": [
        r".*api\.deepseek\.com/v1/.*",
    ],
}


def get_provider_patterns(providers: list[str]) -> list[str]:
    """
    Get URL patterns for specific providers.

    Args:
        providers: List of provider names (e.g., ["anthropic", "openai"])

    Returns:
        List of regex patterns for the specified providers
    """
    patterns: list[str] = []
    for provider in providers:
        provider_lower = provider.lower()
        if provider_lower in KNOWN_LLM_ENDPOINTS:
            patterns.extend(KNOWN_LLM_ENDPOINTS[provider_lower])
    return patterns
