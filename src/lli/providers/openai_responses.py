"""OpenAI Responses API provider implementation."""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from typing import Any

from lli.providers.base import (
    build_response_tool_call,
    build_stream_response_record,
    clean_model_name,
    extract_first_chunk_envelope,
    hash_system_prompt,
    stringify_content,
)

RESPONSES_URL_RE = re.compile(r"/responses(?:/|\?|#|$)")


def is_openai_responses_request(body: object, url: str | None = None) -> bool:
    """Best-effort detection for OpenAI Responses API request payloads."""
    if not isinstance(body, dict):
        return False
    if "messages" in body:
        return False

    if isinstance(url, str) and url:
        return bool(RESPONSES_URL_RE.search(url))

    if "input" not in body or not isinstance(body.get("input"), list | str):
        return False

    return any(key in body for key in ("instructions", "previous_response_id", "max_output_tokens"))


class OpenAIResponsesProvider:
    """Provider handler for OpenAI Responses API payloads."""

    name = "openai_responses"

    def matches_request(self, body: object, url: str | None = None) -> bool:
        return is_openai_responses_request(body, url)

    def matches_chunk_content(self, content: dict[str, Any]) -> bool:
        content_type = content.get("type", "")
        return isinstance(content_type, str) and content_type.startswith("response.")

    def rebuild_stream_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """Rebuild a complete OpenAI Responses API response from streaming events."""
        body: dict[str, Any] = {
            "object": "response",
            "output": [],
            "usage": {},
        }
        items: dict[int, dict[str, Any]] = {}
        text_parts: dict[tuple[int, int], list[str]] = defaultdict(list)
        refusal_parts: dict[tuple[int, int], list[str]] = defaultdict(list)
        tool_args_parts: dict[int, list[str]] = defaultdict(list)

        lifecycle_keys = (
            "id",
            "object",
            "created_at",
            "status",
            "model",
            "error",
            "incomplete_details",
            "instructions",
            "previous_response_id",
        )
        status_code, timestamp, headers = extract_first_chunk_envelope(chunks, meta)

        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            event_type = content.get("type", "")

            if event_type == "response.created":
                response_obj = content.get("response", {})
                if isinstance(response_obj, dict):
                    for key in lifecycle_keys:
                        if key in response_obj and key not in body:
                            body[key] = response_obj[key]

            elif event_type in (
                "response.in_progress",
                "response.queued",
                "response.completed",
                "response.failed",
                "response.incomplete",
            ):
                response_obj = content.get("response", {})
                if isinstance(response_obj, dict):
                    for key in lifecycle_keys:
                        if key in response_obj:
                            body[key] = response_obj[key]
                    if response_obj.get("usage"):
                        body["usage"] = response_obj["usage"]

            elif event_type in ("response.output_item.added", "response.output_item.done"):
                output_index = content.get("output_index", 0)
                item = content.get("item", {})
                if isinstance(item, dict):
                    items[output_index] = copy.deepcopy(item)

            elif event_type == "response.content_part.added":
                output_index = content.get("output_index", 0)
                content_index = content.get("content_index", 0)
                part = content.get("part", {})
                if not isinstance(part, dict):
                    continue
                item = items.setdefault(
                    output_index,
                    {
                        "type": "message",
                        "role": "assistant",
                        "status": "in_progress",
                        "content": [],
                    },
                )
                content_list = item.setdefault("content", [])
                while len(content_list) <= content_index:
                    content_list.append({"type": "output_text", "text": "", "annotations": []})
                content_list[content_index] = copy.deepcopy(part)

            elif event_type == "response.output_text.delta":
                output_index = content.get("output_index", 0)
                content_index = content.get("content_index", 0)
                delta = content.get("delta", "")
                if isinstance(delta, str) and delta:
                    text_parts[(output_index, content_index)].append(delta)

            elif event_type == "response.function_call_arguments.delta":
                output_index = content.get("output_index", 0)
                delta = content.get("delta", "")
                if isinstance(delta, str) and delta:
                    tool_args_parts[output_index].append(delta)

            elif event_type == "response.refusal.delta":
                output_index = content.get("output_index", 0)
                content_index = content.get("content_index", 0)
                delta = content.get("delta", "")
                if isinstance(delta, str) and delta:
                    refusal_parts[(output_index, content_index)].append(delta)

            elif event_type == "response.refusal.done":
                refusal = content.get("refusal", "")
                if isinstance(refusal, str):
                    key = (content.get("output_index", 0), content.get("content_index", 0))
                    refusal_parts[key] = [refusal]

            elif event_type == "response.function_call_arguments.done":
                output_index = content.get("output_index", 0)
                arguments = content.get("arguments", "")
                if isinstance(arguments, str):
                    tool_args_parts[output_index] = [arguments]

        for (output_index, content_index), parts in text_parts.items():
            item = items.setdefault(
                output_index,
                {"type": "message", "role": "assistant", "status": "in_progress", "content": []},
            )
            content_list = item.setdefault("content", [])
            while len(content_list) <= content_index:
                content_list.append({"type": "output_text", "text": "", "annotations": []})
            part = content_list[content_index]
            if isinstance(part, dict) and not part.get("text"):
                part["text"] = "".join(parts)

        for (output_index, content_index), parts in refusal_parts.items():
            item = items.setdefault(
                output_index,
                {"type": "message", "role": "assistant", "status": "in_progress", "content": []},
            )
            content_list = item.setdefault("content", [])
            while len(content_list) <= content_index:
                content_list.append({"type": "refusal", "refusal": "", "annotations": []})
            part = content_list[content_index]
            if isinstance(part, dict) and not part.get("refusal"):
                part["refusal"] = "".join(parts)

        for output_index, parts in tool_args_parts.items():
            item = items.setdefault(
                output_index,
                {
                    "type": "function_call",
                    "id": "",
                    "call_id": "",
                    "name": "",
                    "arguments": "",
                    "status": "in_progress",
                },
            )
            if not item.get("arguments"):
                item["arguments"] = "".join(parts)

        body["output"] = [items[index] for index in sorted(items.keys())]
        return build_stream_response_record(
            request_id,
            body,
            meta,
            status_code=status_code,
            timestamp=timestamp,
            headers=headers,
        )

    def normalize_response(self, resp_record: dict[str, Any]) -> dict[str, Any]:
        return resp_record

    def extract_request_model(self, body: dict[str, Any], url: str | None = None) -> str | None:
        del url
        return clean_model_name(body.get("model"))

    def extract_system_prompt_key(self, body: dict[str, Any], url: str | None = None) -> str:
        del url
        return hash_system_prompt(stringify_content(body.get("instructions")).strip())

    def extract_request_tool_names(self, body: dict[str, Any], url: str | None = None) -> list[str]:
        del url
        names: list[str] = []
        tools = body.get("tools")
        if isinstance(tools, list):
            for tool in tools:
                if not isinstance(tool, dict):
                    continue
                name = tool.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name)
        items = body.get("input")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("type") == "function_call":
                    name = item.get("name")
                    if isinstance(name, str) and name.strip():
                        names.append(name)
        return names

    def extract_response_tool_names(self, body: object) -> list[str]:
        return [tc["name"] for tc in self.extract_response_tool_calls(body)]

    def extract_response_tool_calls(self, body: object) -> list[dict[str, Any]]:
        if not isinstance(body, dict):
            return []
        output = body.get("output")
        if not isinstance(output, list):
            return []
        calls: list[dict[str, Any]] = []
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "function_call":
                continue
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                calls.append(
                    build_response_tool_call(
                        name,
                        call_id=item.get("call_id") or item.get("id"),
                        args=item.get("arguments"),
                    )
                )
        return calls

    def extract_response_model(self, body: object) -> str | None:
        if not isinstance(body, dict):
            return None
        return clean_model_name(body.get("model"))

    def extract_response_usage(self, body: object) -> object:
        if not isinstance(body, dict):
            return None
        usage = body.get("usage")
        return usage if isinstance(usage, dict) else None
