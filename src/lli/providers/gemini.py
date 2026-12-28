"""Google Gemini API (AI Studio, Vertex AI, Cloud Code Assist) provider implementation."""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from typing import Any

from lli.models import ToolCall
from lli.providers.anthropic import ANTHROPIC_EVENT_TYPES
from lli.providers.base import (
    build_response_tool_call,
    build_stream_response_record,
    clean_model_name,
    extract_first_chunk_envelope,
    hash_system_prompt,
    stringify_content,
)

GEMINI_OPENAI_COMPAT_RE = re.compile(r"/openai(?:/|\?|#|$)", re.IGNORECASE)
GEMINI_URL_ACTION_RE = re.compile(
    r":(?:streamGenerateContent|generateContent|countTokens)(?:\?|#|$)",
    re.IGNORECASE,
)
GEMINI_MODEL_PATH_RE = re.compile(r"/models/([^/:?#]+)")

GEMINI_REQUEST_KEYS = (
    "contents",
    "systemInstruction",
    "system_instruction",
    "tools",
    "generationConfig",
    "generation_config",
)
GEMINI_RESPONSE_KEYS = (
    "candidates",
    "usageMetadata",
    "usage_metadata",
    "promptFeedback",
    "prompt_feedback",
)
_NON_TEXT_PART_KEYS = (
    "functionCall",
    "function_call",
    "functionResponse",
    "function_response",
    "inlineData",
    "inline_data",
    "fileData",
    "file_data",
    "executableCode",
    "executable_code",
    "codeExecutionResult",
    "code_execution_result",
)


def unwrap_gemini_request(body: dict[str, Any]) -> dict[str, Any]:
    """Return the inner Gemini request payload, unwrapping Cloud Code Assist envelopes."""
    inner = body.get("request")
    if isinstance(inner, dict) and any(key in inner for key in GEMINI_REQUEST_KEYS):
        return inner
    return body


def unwrap_gemini_response(body: dict[str, Any]) -> dict[str, Any]:
    """Return the inner Gemini response payload, unwrapping Cloud Code Assist envelopes."""
    inner = body.get("response")
    if isinstance(inner, dict) and any(key in inner for key in GEMINI_RESPONSE_KEYS):
        return inner
    return body


def is_gemini_request(body: object, url: str | None = None) -> bool:
    """Best-effort detection for Google Gemini API request payloads."""
    if not isinstance(body, dict):
        return False
    if isinstance(url, str) and url and GEMINI_OPENAI_COMPAT_RE.search(url):
        return False
    if "messages" in body:
        return False

    if isinstance(url, str) and url and GEMINI_URL_ACTION_RE.search(url):
        return True

    inner = unwrap_gemini_request(body)
    if "contents" in inner or "systemInstruction" in inner or "system_instruction" in inner:
        return True

    tools = inner.get("tools")
    if isinstance(tools, list) and any(
        isinstance(tool, dict)
        and ("functionDeclarations" in tool or "function_declarations" in tool)
        for tool in tools
    ):
        return True

    return False


def is_gemini_chunk_payload(content: Any) -> bool:
    """Return True if a response or SSE chunk payload looks like Gemini API JSON."""
    if not isinstance(content, dict):
        return False

    content_type = content.get("type", "")
    if content_type in ANTHROPIC_EVENT_TYPES:
        return False
    if isinstance(content_type, str) and content_type.startswith("response."):
        return False
    if "choices" in content:
        return False

    if any(key in content for key in GEMINI_RESPONSE_KEYS):
        return True

    inner = content.get("response")
    return isinstance(inner, dict) and any(key in inner for key in GEMINI_RESPONSE_KEYS)


def _merge_gemini_part(parts: list[dict[str, Any]], part: dict[str, Any]) -> None:
    """Merge a Gemini content part into an accumulated parts list."""
    has_text = isinstance(part.get("text"), str)
    has_non_text = any(key in part for key in _NON_TEXT_PART_KEYS)
    is_thought = bool(part.get("thought"))
    sig_key = (
        "thoughtSignature"
        if "thoughtSignature" in part
        else ("thought_signature" if "thought_signature" in part else None)
    )

    if has_text and not has_non_text and parts:
        prev = parts[-1]
        prev_has_text = isinstance(prev.get("text"), str)
        prev_has_non_text = any(key in prev for key in _NON_TEXT_PART_KEYS)
        prev_is_thought = bool(prev.get("thought"))
        prev_has_sig = "thoughtSignature" in prev or "thought_signature" in prev
        if (
            prev_has_text
            and not prev_has_non_text
            and prev_is_thought == is_thought
            and not (prev_has_sig and part["text"])
        ):
            prev["text"] += part["text"]
            if sig_key and part.get(sig_key):
                prev[sig_key] = part[sig_key]
            return

    parts.append(copy.deepcopy(part))


def extract_gemini_text_from_payload(payload: dict[str, Any]) -> list[str]:
    """Extract non-thought text parts from a Gemini response or chunk payload."""
    inner = unwrap_gemini_response(payload)
    texts: list[str] = []
    candidates = inner.get("candidates")
    if not isinstance(candidates, list):
        return texts
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        cand_content = cand.get("content")
        if not isinstance(cand_content, dict):
            continue
        for part in cand_content.get("parts") or []:
            if (
                isinstance(part, dict)
                and isinstance(part.get("text"), str)
                and not part.get("thought")
            ):
                texts.append(part["text"])
    return texts


def extract_gemini_tool_calls_from_payload(payload: dict[str, Any]) -> list[ToolCall]:
    """Extract functionCall tool calls from a Gemini response or chunk payload."""
    inner = unwrap_gemini_response(payload)
    calls: list[ToolCall] = []
    candidates = inner.get("candidates")
    if not isinstance(candidates, list):
        return calls
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        cand_content = cand.get("content")
        if not isinstance(cand_content, dict):
            continue
        for part in cand_content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            fc = part.get("functionCall") or part.get("function_call")
            if isinstance(fc, dict):
                calls.append(
                    ToolCall(
                        id=str(fc.get("id") or ""),
                        name=str(fc.get("name") or ""),
                        input=fc.get("args"),
                    )
                )
    return calls


def rebuild_gemini_body(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    """Rebuild a complete Gemini GenerateContentResponse from chunk payloads.

    Supports both direct Gemini payloads (AI Studio / Vertex AI) and
    Cloud Code Assist envelope payloads (`{"response": {...}, ...}`).
    """
    wrapped = any(
        isinstance(p.get("response"), dict)
        and any(key in p["response"] for key in GEMINI_RESPONSE_KEYS)
        for p in payloads
    )

    envelope_extras: dict[str, Any] = {}
    candidates_by_index: dict[int, dict[str, Any]] = {}
    parts_by_index: dict[int, list[dict[str, Any]]] = defaultdict(list)
    usage_metadata: dict[str, Any] = {}
    usage_key = "usageMetadata"
    top_level_meta: dict[str, Any] = {}

    top_level_keys = (
        "modelVersion",
        "model_version",
        "responseId",
        "response_id",
        "createTime",
        "create_time",
        "promptFeedback",
        "prompt_feedback",
        "error",
    )

    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        if payload.get("done") is True and len(payload) == 1:
            continue

        if wrapped:
            for key, val in payload.items():
                if key not in ("response", "_event_type") and val is not None:
                    envelope_extras[key] = copy.deepcopy(val)
            inner_raw = payload.get("response")
            if not isinstance(inner_raw, dict):
                continue
            inner = inner_raw
        else:
            inner = payload

        for key in top_level_keys:
            val = inner.get(key)
            if val is not None and val not in ("", {}, []):
                top_level_meta[key] = copy.deepcopy(val)

        for ukey in ("usageMetadata", "usage_metadata"):
            chunk_usage = inner.get(ukey)
            if isinstance(chunk_usage, dict) and chunk_usage:
                usage_key = ukey
                usage_metadata.update(copy.deepcopy(chunk_usage))

        candidates = inner.get("candidates")
        if not isinstance(candidates, list):
            continue

        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            raw_idx = cand.get("index", 0)
            idx = (
                raw_idx
                if isinstance(raw_idx, int) and not isinstance(raw_idx, bool)
                else (int(raw_idx) if isinstance(raw_idx, str) and raw_idx.isdigit() else 0)
            )
            entry = candidates_by_index.setdefault(
                idx,
                {"index": idx, "content": {"role": "model", "parts": []}},
            )

            cand_content = cand.get("content")
            if isinstance(cand_content, dict):
                role = cand_content.get("role")
                if isinstance(role, str) and role:
                    entry["content"]["role"] = role
                parts = cand_content.get("parts")
                if isinstance(parts, list):
                    for part in parts:
                        if isinstance(part, dict):
                            _merge_gemini_part(parts_by_index[idx], part)

            for key, val in cand.items():
                if key in ("index", "content") or val is None:
                    continue
                if isinstance(val, dict | list) and not val and key in entry:
                    continue
                entry[key] = copy.deepcopy(val)

    rebuilt_candidates: list[dict[str, Any]] = []
    for idx in sorted(candidates_by_index.keys()):
        cand_copy = copy.deepcopy(candidates_by_index[idx])
        cand_copy["content"]["parts"] = parts_by_index[idx]
        rebuilt_candidates.append(cand_copy)

    inner_body: dict[str, Any] = {"candidates": rebuilt_candidates}
    if usage_metadata:
        inner_body[usage_key] = usage_metadata
    for key, val in top_level_meta.items():
        inner_body[key] = val

    if wrapped:
        return {**envelope_extras, "response": inner_body}
    return inner_body


def _extract_gemini_system_text(inner: dict[str, Any]) -> str:
    """Extract readable system instruction text from an unwrapped Gemini request."""
    si = inner.get("systemInstruction")
    if si is None:
        si = inner.get("system_instruction")
    if isinstance(si, str):
        return si.strip()
    if isinstance(si, dict):
        parts = si.get("parts")
        if isinstance(parts, list):
            texts = [
                part["text"]
                for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ]
            if texts:
                return "\n".join(texts).strip()
            return stringify_content(parts).strip()
    return stringify_content(si).strip()


class GeminiProvider:
    """Provider handler for Google Gemini API payloads."""

    name = "gemini"

    def matches_request(self, body: object, url: str | None = None) -> bool:
        return is_gemini_request(body, url)

    def matches_chunk_content(self, content: dict[str, Any]) -> bool:
        return is_gemini_chunk_payload(content)

    def rebuild_stream_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """Rebuild a complete Gemini API response from streaming chunks."""
        status_code, timestamp, headers = extract_first_chunk_envelope(chunks, meta)
        payloads = [chunk["content"] for chunk in chunks if isinstance(chunk.get("content"), dict)]
        body = rebuild_gemini_body(payloads)
        return build_stream_response_record(
            request_id,
            body,
            meta,
            status_code=status_code,
            timestamp=timestamp,
            headers=headers,
        )

    def normalize_response(self, resp_record: dict[str, Any]) -> dict[str, Any]:
        """Reconstruct Gemini JSON-array streaming payloads into a unified dict."""
        resp_body = resp_record.get("body")
        if (
            isinstance(resp_body, list)
            and resp_body
            and all(isinstance(item, dict) for item in resp_body)
            and any(is_gemini_chunk_payload(item) for item in resp_body)
        ):
            merged_body = rebuild_gemini_body(resp_body)
            return {**resp_record, "body": merged_body}
        return resp_record

    def extract_request_model(self, body: dict[str, Any], url: str | None = None) -> str | None:
        model = clean_model_name(body.get("model"))
        if model:
            return model
        if isinstance(url, str) and url:
            match = GEMINI_MODEL_PATH_RE.search(url)
            if match:
                return match.group(1)
        return None

    def extract_system_prompt_key(self, body: dict[str, Any], url: str | None = None) -> str:
        del url
        raw_key = _extract_gemini_system_text(unwrap_gemini_request(body))
        return hash_system_prompt(raw_key)

    def extract_request_tool_names(self, body: dict[str, Any], url: str | None = None) -> list[str]:
        del url
        names: list[str] = []
        inner = unwrap_gemini_request(body)
        tools = inner.get("tools")
        if isinstance(tools, list):
            for tool in tools:
                if not isinstance(tool, dict):
                    continue
                decls = tool.get("functionDeclarations") or tool.get("function_declarations")
                if not isinstance(decls, list):
                    continue
                for decl in decls:
                    if not isinstance(decl, dict):
                        continue
                    name = decl.get("name")
                    if isinstance(name, str) and name.strip():
                        names.append(name)
        contents = inner.get("contents")
        if isinstance(contents, list):
            for item in contents:
                if not isinstance(item, dict):
                    continue
                parts = item.get("parts")
                if not isinstance(parts, list):
                    continue
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    fc = part.get("functionCall") or part.get("function_call")
                    if isinstance(fc, dict):
                        name = fc.get("name")
                        if isinstance(name, str) and name.strip():
                            names.append(name)
        return names

    def extract_response_tool_names(self, body: object) -> list[str]:
        return [tc["name"] for tc in self.extract_response_tool_calls(body)]

    def extract_response_tool_calls(self, body: object) -> list[dict[str, Any]]:
        if isinstance(body, list):
            calls: list[dict[str, Any]] = []
            for item in body:
                calls.extend(self.extract_response_tool_calls(item))
            return calls
        if not isinstance(body, dict):
            return []
        inner = unwrap_gemini_response(body)
        candidates = inner.get("candidates")
        if not isinstance(candidates, list):
            return []
        calls = []
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            cand_content = cand.get("content")
            if not isinstance(cand_content, dict):
                continue
            parts = cand_content.get("parts")
            if not isinstance(parts, list):
                continue
            for part in parts:
                if not isinstance(part, dict):
                    continue
                fc = part.get("functionCall") or part.get("function_call")
                if isinstance(fc, dict):
                    name = fc.get("name")
                    if isinstance(name, str) and name.strip():
                        calls.append(
                            build_response_tool_call(
                                name,
                                call_id=fc.get("id"),
                                args=fc.get("args"),
                            )
                        )
        return calls

    def extract_response_model(self, body: object) -> str | None:
        if isinstance(body, list):
            for item in reversed(body):
                model = self.extract_response_model(item)
                if model:
                    return model
            return None
        if not isinstance(body, dict):
            return None
        inner = unwrap_gemini_response(body)
        for key in ("modelVersion", "model_version"):
            model = clean_model_name(inner.get(key))
            if model:
                return model
        return None

    def extract_response_usage(self, body: object) -> object:
        if isinstance(body, list):
            for item in reversed(body):
                usage = self.extract_response_usage(item)
                if isinstance(usage, dict) and usage:
                    return usage
            return None
        if not isinstance(body, dict):
            return None
        inner = unwrap_gemini_response(body)
        for key in ("usageMetadata", "usage_metadata"):
            usage = inner.get(key)
            if isinstance(usage, dict):
                return usage
        return None
