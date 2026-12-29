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
import json
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from lli.config import MaskingConfig, SessionConfig, SessionRuleConfig
from lli.timeutil import elapsed_seconds

# Intentionally matches only explicit session/conversation/thread identifiers and
# excludes per-request trace/request/span/correlation IDs.
WILDCARD_SESSION_HEADER_RE = re.compile(
    r"^(?:x-)?(?:(?P<prefix>[a-z0-9-]+)-)?(?:session|conversation|thread)[-_]?id$",
    re.IGNORECASE,
)

BUILTIN_SESSION_RULES: tuple[SessionRuleConfig, ...] = (
    SessionRuleConfig(name="claude-code", header="X-Claude-Code-Session-Id"),
    SessionRuleConfig(name="hermes", header="X-Hermes-Session-Id"),
    SessionRuleConfig(name="opencode", header="x-opencode-session"),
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
    SessionRuleConfig(
        name="antigravity",
        header_match={"user-agent": "antigravity*"},
        body_path="request.sessionId",
    ),
    SessionRuleConfig(
        name="antigravity",
        header_match={"user-agent": "antigravity*"},
        body_path="request.labels.root_cascade_id",
    ),
    SessionRuleConfig(
        name="antigravity",
        header_match={"user-agent": "antigravity*"},
        body_path="request.labels.trajectory_id",
    ),
)

_NON_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_MULTI_DASH_RE = re.compile(r"-{2,}")
_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)


def _normalize_for_hash(value: Any) -> Any:
    """Normalize message content while stripping volatile reminders and cache markers."""
    if isinstance(value, str):
        return _SYSTEM_REMINDER_RE.sub("", value).strip()
    if isinstance(value, list):
        items: list[Any] = []
        for item in value:
            norm = _normalize_for_hash(item)
            if isinstance(norm, dict) and norm.get("type") == "text" and norm.get("text") == "":
                continue
            items.append(norm)
        return items
    if isinstance(value, dict):
        return {str(k): _normalize_for_hash(v) for k, v in value.items() if k != "cache_control"}
    return value


def _hash_item(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def extract_conversation_hashes(body: Any, url: str = "") -> list[str]:
    """Extract ordered normalized message hashes across OpenAI, Anthropic, Responses, and Gemini."""
    if not isinstance(body, dict):
        return []

    messages = body.get("messages")
    if isinstance(messages, list):
        hashes: list[str] = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "").lower()
            if role in ("system", "developer"):
                continue
            normalized: dict[str, Any] = {
                "role": role,
                "content": _normalize_for_hash(msg.get("content")),
            }
            for extra_key in ("tool_calls", "tool_call_id", "name"):
                if msg.get(extra_key) is not None:
                    normalized[extra_key] = _normalize_for_hash(msg[extra_key])
            hashes.append(_hash_item(normalized))
        return hashes

    url_lower = url.lower()
    if "input" in body and "/embeddings" not in url_lower:
        inp = body.get("input")
        is_responses_url = "/responses" in url_lower
        has_responses_keys = any(
            k in body for k in ("instructions", "previous_response_id", "max_output_tokens")
        )
        has_structured_items = isinstance(inp, list) and any(
            isinstance(item, dict) and ("role" in item or "type" in item) for item in inp
        )
        if is_responses_url or has_responses_keys or has_structured_items:
            if isinstance(inp, str):
                text = _normalize_for_hash(inp)
                return [_hash_item({"type": "input_text", "text": text})] if text else []
            if isinstance(inp, list):
                hashes = []
                for item in inp:
                    if isinstance(item, dict):
                        role = str(item.get("role") or "").lower()
                        if role in ("system", "developer"):
                            continue
                        hashes.append(_hash_item(_normalize_for_hash(item)))
                    elif isinstance(item, str):
                        text = _normalize_for_hash(item)
                        if text:
                            hashes.append(_hash_item(text))
                return hashes

    inner = (
        body["request"]
        if isinstance(body.get("request"), dict) and "contents" in body["request"]
        else body
    )
    contents = inner.get("contents")
    if isinstance(contents, list):
        hashes = []
        for item in contents:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "user").lower()
            hashes.append(
                _hash_item({"role": role, "parts": _normalize_for_hash(item.get("parts"))})
            )
        return hashes

    return []


class ResponseChainTracker:
    """Bounded LRU tracker linking OpenAI Responses API previous_response_id chains."""

    def __init__(self, max_entries: int = 2048) -> None:
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._by_response_id: OrderedDict[str, ResolvedSession] = OrderedDict()

    def record_response(self, response_body: Any, resolved: ResolvedSession) -> None:
        """Record a response ID -> ResolvedSession mapping for subsequent turn chaining."""
        if not isinstance(response_body, dict):
            return
        resp_id = response_body.get("id")
        if not isinstance(resp_id, str) or not resp_id.strip():
            return
        is_responses_payload = (
            response_body.get("object") == "response"
            or resp_id.startswith("resp_")
            or isinstance(response_body.get("output"), list)
        )
        if not is_responses_payload:
            return
        key = resp_id.strip()
        with self._lock:
            self._by_response_id[key] = resolved
            self._by_response_id.move_to_end(key)
            while len(self._by_response_id) > self._max_entries:
                self._by_response_id.popitem(last=False)

    def lookup(self, body: Any) -> ResolvedSession | None:
        """Look up a prior session from a request's previous_response_id."""
        if not isinstance(body, dict):
            return None
        prev_id = body.get("previous_response_id")
        if not isinstance(prev_id, str) or not prev_id.strip():
            return None
        key = prev_id.strip()
        with self._lock:
            resolved = self._by_response_id.get(key)
            if resolved is None:
                return None
            self._by_response_id.move_to_end(key)
            return ResolvedSession(
                canonical_key=resolved.canonical_key,
                external_session_id=resolved.external_session_id,
                agent=resolved.agent,
                rule=resolved.rule,
                match_source="body:previous_response_id",
                is_explicit=resolved.is_explicit,
                allow_rollover=resolved.allow_rollover,
            )

    def forget_canonical_key(self, canonical_key: str) -> None:
        """Remove all response-chain entries belonging to the given canonical key."""
        with self._lock:
            stale_ids = [
                resp_id
                for resp_id, resolved in self._by_response_id.items()
                if resolved.canonical_key == canonical_key
            ]
            for resp_id in stale_ids:
                self._by_response_id.pop(resp_id, None)


@dataclass
class _PrefixEntry:
    bucket_key: tuple[str, str]
    last_hashes: list[str]
    last_activity_at: datetime
    resolved: ResolvedSession
    in_flight: int = 0


class ConversationPrefixTracker:
    """Match multi-turn chat conversations by normalized message prefix within (host, UA)."""

    def __init__(
        self,
        idle_seconds: int = 180,
        *,
        max_entries: int = 2048,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._idle_seconds = max(1, idle_seconds)
        self._max_entries = max_entries
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _PrefixEntry] = OrderedDict()

    def resolve_or_create(
        self,
        host: str,
        ua_family: str,
        agent: str,
        body: Any,
        *,
        url: str = "",
    ) -> ResolvedSession | None:
        """Return matching conversation session or create a new one; None if no messages found."""
        hashes = extract_conversation_hashes(body, url=url)
        if not hashes:
            return None

        now = self._clock()
        bucket_key = (host, ua_family)

        with self._lock:
            expired_keys = [
                key
                for key, entry in self._entries.items()
                if entry.in_flight == 0
                and elapsed_seconds(now, entry.last_activity_at) >= self._idle_seconds
            ]
            for key in expired_keys:
                self._entries.pop(key, None)

            best_entry: _PrefixEntry | None = None
            best_score: tuple[int, datetime] | None = None
            for entry in self._entries.values():
                if entry.bucket_key != bucket_key:
                    continue
                prev_len = len(entry.last_hashes)
                if prev_len <= len(hashes) and hashes[:prev_len] == entry.last_hashes:
                    score = (prev_len, entry.last_activity_at)
                    if best_score is None or score > best_score:
                        best_score = score
                        best_entry = entry

            if best_entry is not None:
                best_entry.last_hashes = hashes
                if elapsed_seconds(now, best_entry.last_activity_at) > 0:
                    best_entry.last_activity_at = now
                self._entries.move_to_end(best_entry.resolved.canonical_key)
                return best_entry.resolved

            canonical_key = f"fallback:prefix:{host}:{ua_family}:{uuid4().hex[:12]}"
            resolved = ResolvedSession(
                canonical_key=canonical_key,
                external_session_id=None,
                agent=agent,
                rule="fallback:conversation_prefix",
                match_source=f"fallback:conversation_prefix:{host}",
                is_explicit=False,
                allow_rollover=True,
            )
            self._entries[canonical_key] = _PrefixEntry(
                bucket_key=bucket_key,
                last_hashes=hashes,
                last_activity_at=now,
                resolved=resolved,
            )
            while len(self._entries) > self._max_entries:
                evict_key = next(
                    (k for k, e in self._entries.items() if e.in_flight == 0),
                    None,
                )
                if evict_key is not None:
                    self._entries.pop(evict_key, None)
                else:
                    self._entries.popitem(last=False)
            return resolved

    def set_idle_seconds(self, idle_seconds: int) -> None:
        """Update the idle expiration threshold without discarding tracked prefixes."""
        with self._lock:
            self._idle_seconds = idle_seconds

    def begin_request(self, canonical_key: str, *, at: datetime | None = None) -> None:
        """Mark an active request in flight and refresh activity for its prefix entry."""
        ts = at or self._clock()
        with self._lock:
            entry = self._entries.get(canonical_key)
            if entry is None:
                return
            entry.in_flight += 1
            if elapsed_seconds(ts, entry.last_activity_at) > 0:
                entry.last_activity_at = ts
            self._entries.move_to_end(canonical_key)

    def end_request(
        self,
        canonical_key: str,
        *,
        at: datetime | None = None,
        refresh_activity: bool = True,
    ) -> None:
        """Finish an in-flight request and optionally refresh prefix entry activity."""
        ts = at or self._clock()
        with self._lock:
            entry = self._entries.get(canonical_key)
            if entry is None:
                return
            entry.in_flight = max(0, entry.in_flight - 1)
            if refresh_activity and elapsed_seconds(ts, entry.last_activity_at) > 0:
                entry.last_activity_at = ts
            self._entries.move_to_end(canonical_key)

    def forget_canonical_key(self, canonical_key: str) -> None:
        """Remove any prefix entry belonging to the given canonical key."""
        with self._lock:
            self._entries.pop(canonical_key, None)


@dataclass(frozen=True)
class ResolvedSession:
    """Result of resolving a request into a capture session."""

    canonical_key: str
    external_session_id: str | None
    agent: str
    rule: str
    match_source: str
    is_explicit: bool
    allow_rollover: bool = False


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


def _is_sensitive_source(match_source: str, masking: MaskingConfig | None) -> bool:
    """Return True if match_source reads a header or body field configured for masking."""
    if masking is None:
        return False
    if match_source.startswith("header:"):
        if not masking.mask_auth_headers:
            return False
        header_lower = match_source[len("header:") :].lower()
        return header_lower in {h.lower() for h in masking.sensitive_headers}
    if match_source.startswith("body:"):
        body_path = match_source[len("body:") :]
        return any(
            body_path == sensitive
            or body_path.startswith(f"{sensitive}.")
            or sensitive.startswith(f"{body_path}.")
            for sensitive in masking.sensitive_body_fields
        )
    return False


def _build_session_identity(
    key_prefix: str,
    ext_id: str,
    match_source: str,
    masking: MaskingConfig | None,
) -> tuple[str, str]:
    """Return (canonical_key, display_external_id), hashing/masking sensitive sources."""
    if _is_sensitive_source(match_source, masking):
        assert masking is not None
        digest = hashlib.sha256(ext_id.encode("utf-8")).hexdigest()[:16]
        return f"{key_prefix}:sha256:{digest}", f"{masking.mask_pattern}:{digest[:8]}"
    return f"{key_prefix}:{ext_id}", ext_id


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
        if self.regex.groups >= 1:
            raw_extracted = next((g for g in match.groups() if g is not None), None)
        else:
            raw_extracted = match.group(0)
        if raw_extracted is None:
            return None
        extracted = raw_extracted.strip()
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

    def __init__(
        self,
        config: SessionConfig | None = None,
        masking_config: MaskingConfig | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._config_lock = threading.Lock()
        self.config = config or SessionConfig()
        self.masking_config = masking_config
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._compiled_rules: tuple[_CompiledRule, ...] = self._compile_rules(self.config)
        self._response_chains = ResponseChainTracker()
        self._prefix_tracker = ConversationPrefixTracker(
            idle_seconds=self.config.fallback_idle_seconds,
            clock=self._clock,
        )

    @staticmethod
    def _compile_rules(config: SessionConfig) -> tuple[_CompiledRule, ...]:
        rules: list[SessionRuleConfig] = list(config.rules)
        if config.enable_builtin_rules:
            rules.extend(BUILTIN_SESSION_RULES)
        return tuple(_CompiledRule(rule) for rule in rules)

    def update_config(
        self,
        config: SessionConfig,
        *,
        masking_config: MaskingConfig | None = None,
    ) -> None:
        """Atomically update session rules and parameters while preserving tracking state."""
        compiled = self._compile_rules(config)
        with self._config_lock:
            self.config = config
            self._compiled_rules = compiled
            if masking_config is not None:
                self.masking_config = masking_config
        self._prefix_tracker.set_idle_seconds(config.fallback_idle_seconds)

    def begin_request(
        self, resolved: ResolvedSession | None, *, at: datetime | None = None
    ) -> None:
        """Mark a resolved session request as in-flight so prefix entries stay alive."""
        if resolved is not None:
            self._prefix_tracker.begin_request(resolved.canonical_key, at=at)

    def record_response(
        self,
        response_body: Any,
        resolved: ResolvedSession | None,
        *,
        at: datetime | None = None,
    ) -> None:
        """Record response metadata and refresh prefix tracker lifetime on completion."""
        if resolved is not None:
            self._response_chains.record_response(response_body, resolved)
            self._prefix_tracker.end_request(resolved.canonical_key, at=at)

    def abort_request(
        self, resolved: ResolvedSession | None, *, at: datetime | None = None
    ) -> None:
        """Release in-flight tracking when a request fails before response completion."""
        if resolved is not None:
            self._prefix_tracker.end_request(resolved.canonical_key, at=at, refresh_activity=False)

    def forget_canonical_key(self, canonical_key: str) -> None:
        """Forget response-chain and prefix tracking entries for a canonical session key."""
        self._response_chains.forget_canonical_key(canonical_key)
        self._prefix_tracker.forget_canonical_key(canonical_key)

    def resolve(
        self,
        url: str,
        headers: Mapping[str, str],
        body: Any,
        *,
        masking_config: MaskingConfig | None = None,
    ) -> ResolvedSession | None:
        """Resolve a request into a ResolvedSession, or None if configured to ignore."""
        url_lower = url.lower()
        norm_headers = {str(k).lower(): str(v) for k, v in headers.items()}
        with self._config_lock:
            current_config = self.config
            compiled_rules = self._compiled_rules
            default_masking = self.masking_config
        effective_masking = masking_config if masking_config is not None else default_masking

        # 1. Explicit rules (user rules first, then built-in rules)
        for compiled in compiled_rules:
            matched = compiled.match(url, url_lower, norm_headers, body)
            if matched is not None:
                ext_id, match_source = matched
                rule_name = compiled.config.name
                canonical_key, display_id = _build_session_identity(
                    rule_name, ext_id, match_source, effective_masking
                )
                return ResolvedSession(
                    canonical_key=canonical_key,
                    external_session_id=display_id,
                    agent=sanitize_slug(rule_name),
                    rule=rule_name,
                    match_source=match_source,
                    is_explicit=True,
                    allow_rollover=False,
                )

        # 2. Conservative wildcard session header detection
        if current_config.enable_wildcard_header:
            for h_name in sorted(norm_headers):
                match = WILDCARD_SESSION_HEADER_RE.match(h_name)
                if match is None:
                    continue
                val = norm_headers[h_name].strip()
                if not val:
                    continue
                prefix = match.group("prefix")
                agent_raw = prefix or _extract_ua_family(norm_headers) or "auto"
                match_source = f"header:{h_name}"
                canonical_key, display_id = _build_session_identity(
                    f"wildcard:{h_name}", val, match_source, effective_masking
                )
                return ResolvedSession(
                    canonical_key=canonical_key,
                    external_session_id=display_id,
                    agent=sanitize_slug(agent_raw),
                    rule="wildcard-header",
                    match_source=match_source,
                    is_explicit=True,
                    allow_rollover=False,
                )

        # 3. OpenAI Responses API previous_response_id chaining
        chained = self._response_chains.lookup(body)
        if chained is not None:
            return chained

        # 4. Fallback handling
        fallback = current_config.fallback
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
                allow_rollover=False,
            )

        host = _extract_host(url)
        ua_family = _extract_ua_family(norm_headers)
        agent_slug = sanitize_slug(ua_family or host)

        if fallback == "conversation_prefix":
            prefix_session = self._prefix_tracker.resolve_or_create(
                host, ua_family, agent_slug, body, url=url
            )
            if prefix_session is not None:
                return prefix_session

        return ResolvedSession(
            canonical_key=f"fallback:idle:{host}:{ua_family}",
            external_session_id=None,
            agent=agent_slug,
            rule="fallback:idle_window",
            match_source=f"fallback:idle_window:{host}",
            is_explicit=False,
            allow_rollover=True,
        )
