"""OpenAI Chat Completions API provider implementation."""

from __future__ import annotations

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


def is_openai_chat_format(body: object) -> bool:
    """Best-effort detection for OpenAI-style Chat Completions request payloads."""
    if not isinstance(body, dict):
        return False

    tools = body.get("tools")
    if isinstance(tools, list) and any(
        isinstance(tool, dict) and tool.get("type") == "function" for tool in tools
    ):
        return True

    messages = body.get("messages")
    if isinstance(messages, list):
        for message in messages:
            if not isinstance(message, dict):
                continue
            if message.get("role") in {"tool", "developer"} or "tool_calls" in message:
                return True
        if "system" not in body and any(
            isinstance(message, dict) and message.get("role") == "system" for message in messages
        ):
            return True

    return False


class OpenAIChatProvider:
    """Provider handler for OpenAI Chat Completions API payloads."""

    name = "openai"

    def matches_request(self, body: object, url: str | None = None) -> bool:
        if is_openai_chat_format(body):
            return True
        return isinstance(url, str) and "/chat/completions" in url

    def matches_chunk_content(self, content: dict[str, Any]) -> bool:
        return "choices" in content

    def rebuild_stream_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """Rebuild a complete OpenAI Chat Completions response from streaming chunks."""
        body: dict[str, Any] = {
            "object": "chat.completion",
            "choices": [],
            "usage": {},
        }
        choices_content: dict[int, list[str]] = defaultdict(list)
        choices_tool_calls: dict[int, dict[int, dict[str, Any]]] = defaultdict(dict)
        choices_tool_args: dict[int, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
        choices_finish_reason: dict[int, str | None] = {}
        choices_role: dict[int, str] = {}
        status_code, timestamp, headers = extract_first_chunk_envelope(chunks, meta)

        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            if "id" not in body and "id" in content:
                body["id"] = content["id"]
            if "model" not in body and "model" in content:
                body["model"] = content["model"]
            if "created" not in body and "created" in content:
                body["created"] = content["created"]
            if "system_fingerprint" in content:
                body["system_fingerprint"] = content["system_fingerprint"]

            for choice in content.get("choices", []):
                index = choice.get("index", 0)
                delta = choice.get("delta", {})

                if "role" in delta:
                    choices_role[index] = delta["role"]
                if "content" in delta and delta["content"]:
                    choices_content[index].append(delta["content"])
                if "tool_calls" in delta and delta["tool_calls"] is not None:
                    for tc in delta["tool_calls"]:
                        tc_index = tc.get("index", 0)
                        if "id" in tc:
                            choices_tool_calls[index][tc_index] = {
                                "id": tc["id"],
                                "type": tc.get("type", "function"),
                                "function": {
                                    "name": tc.get("function", {}).get("name", ""),
                                    "arguments": "",
                                },
                            }
                        if "function" in tc and "arguments" in tc["function"]:
                            choices_tool_args[index][tc_index].append(tc["function"]["arguments"])
                if "finish_reason" in choice and choice["finish_reason"]:
                    choices_finish_reason[index] = choice["finish_reason"]

            if "usage" in content and content["usage"]:
                body["usage"] = content["usage"]

        all_indices = set(choices_content.keys()) | set(choices_tool_calls.keys())
        if not all_indices:
            all_indices = {0}

        for index in sorted(
            all_indices,
            key=lambda x: (0, int(x)) if str(x).isdigit() else (1, str(x)),
        ):
            message: dict[str, Any] = {"role": choices_role.get(index, "assistant")}
            content_parts = choices_content.get(index, [])
            message["content"] = "".join(content_parts) if content_parts else None

            tool_calls_data = choices_tool_calls.get(index, {})
            if tool_calls_data:
                tool_calls_list = []
                for tc_index, tc_data in sorted(
                    tool_calls_data.items(),
                    key=lambda x: (0, int(x[0])) if str(x[0]).isdigit() else (1, str(x[0])),
                ):
                    args_parts = choices_tool_args.get(index, {}).get(tc_index, [])
                    tc_data["function"]["arguments"] = "".join(args_parts)
                    tool_calls_list.append(tc_data)
                message["tool_calls"] = tool_calls_list

            body["choices"].append(
                {
                    "index": index,
                    "message": message,
                    "finish_reason": choices_finish_reason.get(index),
                }
            )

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
        messages = body.get("messages")
        if not isinstance(messages, list):
            return ""
        parts: list[str] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            if message.get("role") not in {"system", "developer"}:
                continue
            rendered = stringify_content(message.get("content")).strip()
            if rendered:
                parts.append(rendered)
        return hash_system_prompt("\n".join(parts))

    def extract_request_tool_names(self, body: dict[str, Any], url: str | None = None) -> list[str]:
        del url
        names: list[str] = []
        messages = body.get("messages")
        if not isinstance(messages, list):
            return names
        for message in messages:
            if not isinstance(message, dict):
                continue
            tool_calls = message.get("tool_calls")
            if not isinstance(tool_calls, list):
                continue
            for tool_call in tool_calls:
                if not isinstance(tool_call, dict):
                    continue
                function = tool_call.get("function")
                if not isinstance(function, dict):
                    continue
                name = function.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name)
        return names

    def extract_response_tool_names(self, body: object) -> list[str]:
        return [tc["name"] for tc in self.extract_response_tool_calls(body)]

    def extract_response_tool_calls(self, body: object) -> list[dict[str, Any]]:
        if not isinstance(body, dict):
            return []
        choices = body.get("choices")
        if not isinstance(choices, list):
            return []
        calls: list[dict[str, Any]] = []
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message")
            if not isinstance(message, dict):
                continue
            tool_calls = message.get("tool_calls")
            if not isinstance(tool_calls, list):
                continue
            for tool_call in tool_calls:
                if not isinstance(tool_call, dict):
                    continue
                function = tool_call.get("function")
                if not isinstance(function, dict):
                    continue
                name = function.get("name")
                if isinstance(name, str) and name.strip():
                    calls.append(
                        build_response_tool_call(
                            name,
                            call_id=tool_call.get("id"),
                            args=function.get("arguments"),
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
