"""Stream merger facade delegating provider logic to ``lli.providers``."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from typing import Any

from lli.models import ToolCall
from lli.providers import (
    AnthropicProvider,
    GeminiProvider,
    OpenAIChatProvider,
    OpenAIResponsesProvider,
    detect_chunk_format,
    merge_single_exchange,
    normalize_non_streaming_response,
)
from lli.providers.gemini import (
    extract_gemini_text_from_payload,
    extract_gemini_tool_calls_from_payload,
    is_gemini_chunk_payload,
    rebuild_gemini_body,
)

_ANTHROPIC = AnthropicProvider()
_OPENAI_CHAT = OpenAIChatProvider()
_OPENAI_RESPONSES = OpenAIResponsesProvider()
_GEMINI = GeminiProvider()


class StreamMerger:
    """Compatibility facade over ``lli.providers`` for single-exchange rebuilding."""

    def _detect_api_format(self, chunks: list[dict[str, Any]]) -> str:
        return detect_chunk_format(chunks)

    def _rebuild_anthropic_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        return _ANTHROPIC.rebuild_stream_response(request_id, chunks, meta)

    def _rebuild_openai_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        return _OPENAI_CHAT.rebuild_stream_response(request_id, chunks, meta)

    def _rebuild_openai_responses_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        return _OPENAI_RESPONSES.rebuild_stream_response(request_id, chunks, meta)

    def _rebuild_gemini_body(self, payloads: list[dict[str, Any]]) -> dict[str, Any]:
        return rebuild_gemini_body(payloads)

    def _rebuild_gemini_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        return _GEMINI.rebuild_stream_response(request_id, chunks, meta)

    def _extract_text_from_chunks(self, chunks: list[dict[str, Any]]) -> str:
        """Extract the complete response text from streaming chunks."""
        text_parts: list[str] = []

        for chunk in chunks:
            content = chunk.get("content", {})
            if isinstance(content, dict):
                content_type = content.get("type", "")

                if isinstance(content_type, str) and content_type.startswith("response."):
                    if content_type in (
                        "response.output_text.delta",
                        "response.refusal.delta",
                    ):
                        delta_text = content.get("delta", "")
                        if isinstance(delta_text, str) and delta_text:
                            text_parts.append(delta_text)
                    continue

                if is_gemini_chunk_payload(content):
                    text_parts.extend(extract_gemini_text_from_payload(content))
                    continue

                if "delta" in content:
                    delta = content["delta"]
                    if isinstance(delta, dict) and "text" in delta:
                        text_parts.append(delta["text"])

                if "choices" in content:
                    for choice in content.get("choices", []):
                        delta = choice.get("delta", {})
                        if "content" in delta and delta["content"] is not None:
                            text_parts.append(delta["content"])

                if "text" in content:
                    text_parts.append(content["text"])

                if "content_block" in content:
                    block = content["content_block"]
                    if isinstance(block, dict) and "text" in block:
                        text_parts.append(block["text"])

            elif isinstance(content, str):
                text_parts.append(content)

        return "".join(text_parts)

    def _extract_tool_calls_from_chunks(self, chunks: list[dict[str, Any]]) -> list[ToolCall]:
        """Extract tool calls from streaming chunks."""
        tool_call_data: dict[int, dict[str, Any]] = {}
        tool_input_parts: dict[int, list[str]] = defaultdict(list)
        gemini_tool_calls: list[ToolCall] = []

        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            content_type = content.get("type", "")

            if isinstance(content_type, str) and content_type.startswith("response."):
                if content_type in ("response.output_item.added", "response.output_item.done"):
                    item = content.get("item", {})
                    if isinstance(item, dict) and item.get("type") == "function_call":
                        output_index = content.get("output_index", 0)
                        tool_call_data[output_index] = {
                            "id": item.get("call_id") or item.get("id", ""),
                            "name": item.get("name", ""),
                        }
                        if content_type == "response.output_item.done":
                            arguments = item.get("arguments", "")
                            if arguments:
                                tool_input_parts[output_index] = [arguments]
                elif content_type == "response.function_call_arguments.delta":
                    output_index = content.get("output_index", 0)
                    partial_json = content.get("delta", "")
                    if partial_json:
                        tool_input_parts[output_index].append(partial_json)
                elif content_type == "response.function_call_arguments.done":
                    output_index = content.get("output_index", 0)
                    arguments = content.get("arguments", "")
                    if arguments:
                        tool_input_parts[output_index] = [arguments]
                continue

            if is_gemini_chunk_payload(content):
                gemini_tool_calls.extend(extract_gemini_tool_calls_from_payload(content))
                continue

            index = content.get("index")
            if content_type == "content_block_start":
                block = content.get("content_block", {})
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tool_call_data[index] = {
                        "id": block.get("id", ""),
                        "name": block.get("name", ""),
                    }
            elif content_type == "content_block_delta":
                delta = content.get("delta", {})
                if isinstance(delta, dict) and delta.get("type") == "input_json_delta":
                    partial_json = delta.get("partial_json", "")
                    if partial_json and index is not None:
                        tool_input_parts[index].append(partial_json)

        tool_calls: list[ToolCall] = []
        for index, data in sorted(
            tool_call_data.items(),
            key=lambda x: (0, int(x[0])) if str(x[0]).isdigit() else (1, str(x[0])),
        ):
            full_json_str = "".join(tool_input_parts.get(index, []))
            tool_input = None
            if full_json_str:
                try:
                    tool_input = json.loads(full_json_str)
                except json.JSONDecodeError:
                    tool_input = full_json_str

            tool_calls.append(ToolCall(id=data["id"], name=data["name"], input=tool_input))

        tool_calls.extend(gemini_tool_calls)
        return tool_calls

    def _extract_text_from_body(self, body: dict[str, Any] | list[Any]) -> str:
        """Extract text from a non-streaming response body."""
        if isinstance(body, list):
            if any(is_gemini_chunk_payload(item) for item in body):
                return "".join(
                    text
                    for item in body
                    if isinstance(item, dict)
                    for text in extract_gemini_text_from_payload(item)
                )
            return json.dumps(body)

        if is_gemini_chunk_payload(body):
            return "".join(extract_gemini_text_from_payload(body))

        if "content" in body:
            content = body["content"]
            if isinstance(content, list):
                return "".join(
                    item["text"] for item in content if isinstance(item, dict) and "text" in item
                )
            if isinstance(content, str):
                return content

        if "choices" in body:
            texts = []
            for choice in body.get("choices", []):
                message = choice.get("message", {})
                if "content" in message:
                    texts.append(message["content"])
            return "".join(texts)

        if isinstance(body.get("output"), list):
            texts = []
            for item in body["output"]:
                if not isinstance(item, dict) or item.get("type") != "message":
                    continue
                for part in item.get("content", []) or []:
                    if not isinstance(part, dict):
                        continue
                    if isinstance(part.get("text"), str):
                        texts.append(part["text"])
                    elif isinstance(part.get("refusal"), str):
                        texts.append(part["refusal"])
            return "".join(texts)

        return json.dumps(body)

    def _extract_tool_calls_from_body(self, body: dict[str, Any] | list[Any]) -> list[ToolCall]:
        """Extract tool calls from a non-streaming response body."""
        tool_calls: list[ToolCall] = []

        if isinstance(body, list):
            if any(is_gemini_chunk_payload(item) for item in body):
                for item in body:
                    if isinstance(item, dict):
                        tool_calls.extend(extract_gemini_tool_calls_from_payload(item))
            return tool_calls

        if is_gemini_chunk_payload(body):
            return extract_gemini_tool_calls_from_payload(body)

        if "content" in body:
            content = body["content"]
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "tool_use":
                        tool_calls.append(
                            ToolCall(
                                id=item.get("id", ""),
                                name=item.get("name", ""),
                                input=item.get("input"),
                            )
                        )

        if "choices" in body:
            for choice in body.get("choices", []):
                message = choice.get("message", {})
                if "tool_calls" in message and message["tool_calls"] is not None:
                    for tc in message["tool_calls"]:
                        tool_calls.append(
                            ToolCall(
                                id=tc.get("id", ""),
                                name=tc.get("function", {}).get("name", ""),
                                input=tc.get("function", {}).get("arguments"),
                            )
                        )

        if isinstance(body.get("output"), list):
            for item in body["output"]:
                if isinstance(item, dict) and item.get("type") == "function_call":
                    tool_calls.append(
                        ToolCall(
                            id=item.get("call_id") or item.get("id", ""),
                            name=item.get("name", ""),
                            input=item.get("arguments"),
                        )
                    )

        return tool_calls

    def _parse_timestamp(self, ts: Any) -> datetime:
        """Parse a timestamp from various formats."""
        if isinstance(ts, datetime):
            return ts
        if isinstance(ts, str):
            ts = ts.rstrip("Z")
            try:
                return datetime.fromisoformat(ts)
            except ValueError:
                pass
        return datetime.utcnow()


__all__ = [
    "StreamMerger",
    "merge_single_exchange",
    "normalize_non_streaming_response",
]
