"""
Session resolution engine for automatic session-ID-based capture.

Extracts an external session identifier from incoming HTTP request headers,
URL, and body using a three-layer priority pipeline:
1. User-configured custom rules + built-in agent rules (e.g. Claude Code)
2. Conservative wildcard session header detection
3. Fallback grouping (idle_window / unassigned / ignore)
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from lli.config import SessionConfig, SessionRuleConfig

# Intentionally matches only explicit session/conversation/thread identifiers and
# excludes per-request trace/request/span/correlation IDs.
WILDCARD_SESSION_HEADER_RE = re.compile(
    r"^(?:x-)?(?:(?P<prefix>[a-z0-9-]+)-)?(?:session|conversation|thread)[-_]?id$",
    re.IGNORECASE,
)

BUILTIN_SESSION_RULES: tuple[SessionRuleConfig, ...] = (
    SessionRuleConfig(name="claude-code", header="X-Claude-Code-Session-Id"),
    SessionRuleConfig(
        name="claude-code",
        body_path="metadata.user_id",
        regex=r"session_([0-9a-fA-F-]+)",
    ),
    SessionRuleConfig(
        name="claude-code",
        body_path="metadata.user_id",
        regex=r'"session_id"\s*:\s*"([^"]+)"',
    ),
)

_NON_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_MULTI_DASH_RE = re.compile(r"-{2,}")


@dataclass(frozen=True)
class ResolvedSession:
    """Result of resolving a request into a capture session."""

    canonical_key: str
    external_session_id: str | None
    agent: str
    rule: str
    match_source: str
    is_explicit: bool


def sanitize_slug(raw: str, max_len: int = 20) -> str:
    """Normalize an agent or rule name into a filesystem-safe lowercase slug."""
    cleaned = _NON_SLUG_RE.sub("-", raw.lower())
    cleaned = _MULTI_DASH_RE.sub("-", cleaned).strip("-")
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("-")
    return cleaned or "unknown"


def make_session_dir_name(started_at: datetime, agent: str, canonical_key: str) -> str:
    """Build a collision-resistant, path-safe session directory name."""
    slug = sanitize_slug(agent, max_len=20)
    digest = hashlib.sha1(canonical_key.encode("utf-8")).hexdigest()[:8]
    return f"session_{started_at.strftime('%Y%m%d_%H%M%S')}_{slug}_{digest}"


def _extract_host(url: str) -> str:
    if not url:
        return "unknown"
    parsed = urlparse(url)
    if parsed.hostname:
        return parsed.hostname.lower()
    if "://" not in url:
        parsed = urlparse(f"http://{url}")
        if parsed.hostname:
            return parsed.hostname.lower()
    return "unknown"


def _extract_ua_family(norm_headers: Mapping[str, str]) -> str:
    ua = norm_headers.get("user-agent", "").strip()
    if not ua:
        return ""
    return re.split(r"[\s/]+", ua, maxsplit=1)[0].strip()


def _extract_body_path(body: Any, parts: tuple[str, ...]) -> str | None:
    if not isinstance(body, dict) or not parts:
        return None
    curr: Any = body
    for part in parts:
        if isinstance(curr, dict) and part in curr:
            curr = curr[part]
        else:
            return None
    if curr is None or isinstance(curr, bool):
        return None
    if isinstance(curr, str | int):
        val = str(curr).strip()
        return val or None
    return None


class _CompiledRule:
    """Pre-compiled wrapper around a SessionRuleConfig."""

    def __init__(self, config: SessionRuleConfig) -> None:
        self.config = config
        self.header_lower = config.header.lower() if config.header else None
        self.body_parts = tuple(config.body_path.split(".")) if config.body_path else ()
        self.regex = re.compile(config.regex) if config.regex is not None else None
        self.url_glob_lower = config.url_glob.lower() if config.url_glob else None
        self.url_regex = (
            re.compile(config.url_regex, re.IGNORECASE) if config.url_regex is not None else None
        )
        self.header_match = {k.lower(): v.lower() for k, v in config.header_match.items()}

    def _apply_regex(self, raw_value: str) -> str | None:
        val = raw_value.strip()
        if not val:
            return None
        if self.regex is None:
            return val
        match = self.regex.search(val)
        if match is None:
            return None
        extracted = match.group(1) if self.regex.groups >= 1 else match.group(0)
        extracted = extracted.strip()
        return extracted or None

    def match(
        self,
        url: str,
        url_lower: str,
        norm_headers: Mapping[str, str],
        body: Any,
    ) -> tuple[str, str] | None:
        """Return (extracted_id, match_source) if this rule matches, else None."""
        if self.url_glob_lower is not None and not fnmatch.fnmatch(url_lower, self.url_glob_lower):
            return None
        if self.url_regex is not None and self.url_regex.search(url) is None:
            return None
        for hk, hpat in self.header_match.items():
            hval = norm_headers.get(hk)
            if hval is None or not fnmatch.fnmatch(hval.lower(), hpat):
                return None

        if self.header_lower is not None:
            raw = norm_headers.get(self.header_lower)
            if raw:
                extracted = self._apply_regex(raw)
                if extracted:
                    return extracted, f"header:{self.config.header}"

        if self.body_parts:
            raw = _extract_body_path(body, self.body_parts)
            if raw:
                extracted = self._apply_regex(raw)
                if extracted:
                    return extracted, f"body:{self.config.body_path}"

        return None


class SessionResolver:
    """Resolve HTTP requests into logical session identifiers."""

    def __init__(self, config: SessionConfig | None = None) -> None:
        self.config = config or SessionConfig()
        rules: list[SessionRuleConfig] = list(self.config.rules)
        if self.config.enable_builtin_rules:
            rules.extend(BUILTIN_SESSION_RULES)
        self._compiled_rules = [_CompiledRule(rule) for rule in rules]

    def resolve(
        self,
        url: str,
        headers: Mapping[str, str],
        body: Any,
    ) -> ResolvedSession | None:
        """Resolve a request into a ResolvedSession, or None if configured to ignore."""
        url_lower = url.lower()
        norm_headers = {str(k).lower(): str(v) for k, v in headers.items()}

        # 1. Explicit rules (user rules first, then built-in rules)
        for compiled in self._compiled_rules:
            matched = compiled.match(url, url_lower, norm_headers, body)
            if matched is not None:
                ext_id, match_source = matched
                rule_name = compiled.config.name
                return ResolvedSession(
                    canonical_key=f"{rule_name}:{ext_id}",
                    external_session_id=ext_id,
                    agent=sanitize_slug(rule_name),
                    rule=rule_name,
                    match_source=match_source,
                    is_explicit=True,
                )

        # 2. Conservative wildcard session header detection
        if self.config.enable_wildcard_header:
            for h_name in sorted(norm_headers):
                match = WILDCARD_SESSION_HEADER_RE.match(h_name)
                if match is None:
                    continue
                val = norm_headers[h_name].strip()
                if not val:
                    continue
                prefix = match.group("prefix")
                agent_raw = prefix or _extract_ua_family(norm_headers) or "auto"
                return ResolvedSession(
                    canonical_key=f"wildcard:{h_name}:{val}",
                    external_session_id=val,
                    agent=sanitize_slug(agent_raw),
                    rule="wildcard-header",
                    match_source=f"header:{h_name}",
                    is_explicit=True,
                )

        # 3. Fallback handling
        fallback = self.config.fallback
        if fallback == "ignore":
            return None
        if fallback == "unassigned":
            return ResolvedSession(
                canonical_key="fallback:unassigned",
                external_session_id=None,
                agent="unassigned",
                rule="fallback:unassigned",
                match_source="fallback:unassigned",
                is_explicit=False,
            )

        host = _extract_host(url)
        ua_family = _extract_ua_family(norm_headers)
        agent_raw = ua_family or host
        return ResolvedSession(
            canonical_key=f"fallback:idle:{host}:{ua_family}",
            external_session_id=None,
            agent=sanitize_slug(agent_raw),
            rule="fallback:idle_window",
            match_source=f"fallback:idle_window:{host}",
            is_explicit=False,
        )
