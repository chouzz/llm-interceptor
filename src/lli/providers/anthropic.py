"""Anthropic Messages API provider implementation."""

from __future__ import annotations

import json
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

ANTHROPIC_EVENT_TYPES = (
    "message_start",
    "content_block_start",
    "content_block_delta",
    "content_block_stop",
    "message_delta",
    "message_stop",
    "ping",
)


class AnthropicProvider:
    """Provider handler for Anthropic Messages API payloads."""

    name = "anthropic"

    def matches_request(self, body: object, url: str | None = None) -> bool:
        if isinstance(body, dict) and ("system" in body or "messages" in body):
            return True
        return isinstance(url, str) and "anthropic" in url.lower()

    def matches_chunk_content(self, content: dict[str, Any]) -> bool:
        return content.get("type", "") in ANTHROPIC_EVENT_TYPES

    def rebuild_stream_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """Rebuild a complete Anthropic API response from streaming chunks."""
        body: dict[str, Any] = {
            "type": "message",
            "role": "assistant",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {},
        }
        content_blocks: dict[int, dict[str, Any]] = {}
        content_block_deltas: dict[int, list[str]] = defaultdict(list)
        status_code, timestamp, headers = extract_first_chunk_envelope(chunks, meta)

        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            content_type = content.get("type", "")
            if content_type == "message_start":
                message = content.get("message", {})
                body["id"] = message.get("id", "")
                body["model"] = message.get("model", "")
                body["role"] = message.get("role", "assistant")
                body["usage"] = message.get("usage", {})
            elif content_type == "content_block_start":
                index = content.get("index", 0)
                block = content.get("content_block", {})
                block_type = block.get("type", "text")
                if block_type == "text":
                    content_blocks[index] = {"type": "text", "text": block.get("text", "")}
                elif block_type == "tool_use":
                    content_blocks[index] = {
                        "type": "tool_use",
                        "id": block.get("id", ""),
                        "name": block.get("name", ""),
                        "input": {},
                    }
                elif block_type == "thinking":
                    content_blocks[index] = {
                        "type": "thinking",
                        "thinking": block.get("thinking", ""),
                    }
                else:
                    content_blocks[index] = dict(block)
            elif content_type == "content_block_delta":
                index = content.get("index", 0)
                delta = content.get("delta", {})
                delta_type = delta.get("type", "")
                if delta_type == "text_delta":
                    text = delta.get("text", "")
                    if text:
                        content_block_deltas[index].append(text)
                elif delta_type == "input_json_delta":
                    partial_json = delta.get("partial_json", "")
                    if partial_json:
                        content_block_deltas[index].append(partial_json)
                elif delta_type == "thinking_delta":
                    thinking = delta.get("thinking", "")
                    if thinking:
                        content_block_deltas[index].append(thinking)
            elif content_type == "message_delta":
                delta = content.get("delta", {})
                if "stop_reason" in delta:
                    body["stop_reason"] = delta["stop_reason"]
                if "stop_sequence" in delta:
                    body["stop_sequence"] = delta["stop_sequence"]
                if "usage" in content:
                    body["usage"].update(content["usage"])

        ordered_blocks = sorted(
            content_blocks.items(),
            key=lambda x: (0, int(x[0])) if str(x[0]).isdigit() else (1, str(x[0])),
        )
        for index, block in ordered_blocks:
            merged_delta = "".join(content_block_deltas.get(index, []))
            if block.get("type") == "text":
                block["text"] = block.get("text", "") + merged_delta
            elif block.get("type") == "tool_use" and merged_delta:
                try:
                    block["input"] = json.loads(merged_delta)
                except json.JSONDecodeError:
                    block["input"] = merged_delta
            elif block.get("type") == "thinking":
                block["thinking"] = block.get("thinking", "") + merged_delta

        body["content"] = [block for _, block in ordered_blocks]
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
        return hash_system_prompt(stringify_content(body.get("system")).strip())

    def extract_request_tool_names(self, body: dict[str, Any], url: str | None = None) -> list[str]:
        del url
        names: list[str] = []
        messages = body.get("messages")
        if not isinstance(messages, list):
            return names
        for message in messages:
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                name = block.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name)
        return names

    def extract_response_tool_names(self, body: object) -> list[str]:
        return [tc["name"] for tc in self.extract_response_tool_calls(body)]

    def extract_response_tool_calls(self, body: object) -> list[dict[str, Any]]:
        if not isinstance(body, dict):
            return []
        content = body.get("content")
        if not isinstance(content, list):
            return []
        calls: list[dict[str, Any]] = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = block.get("name")
            if isinstance(name, str) and name.strip():
                calls.append(
                    build_response_tool_call(
                        name,
                        call_id=block.get("id"),
                        args=block.get("input"),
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
