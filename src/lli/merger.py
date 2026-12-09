"""
Stream merger utility for LLM Interceptor.

Aggregates streaming response chunks into complete request-response pairs.
"""

import copy
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from lli.logger import get_logger
from lli.models import ToolCall
from lli.storage import JSONLWriter, read_jsonl

_ANTHROPIC_EVENT_TYPES = (
    "message_start",
    "content_block_start",
    "content_block_delta",
    "content_block_stop",
    "message_delta",
    "message_stop",
    "ping",
)
_GEMINI_RESPONSE_KEYS = (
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


def _is_gemini_chunk_payload(content: Any) -> bool:
    """Return True if a response or SSE chunk payload looks like Gemini API JSON."""
    if not isinstance(content, dict):
        return False

    content_type = content.get("type", "")
    if content_type in _ANTHROPIC_EVENT_TYPES:
        return False
    if isinstance(content_type, str) and content_type.startswith("response."):
        return False
    if "choices" in content:
        return False

    if any(key in content for key in _GEMINI_RESPONSE_KEYS):
        return True

    inner = content.get("response")
    if isinstance(inner, dict) and any(key in inner for key in _GEMINI_RESPONSE_KEYS):
        return True

    return False


def _unwrap_gemini_inner(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the inner Gemini response dict, unwrapping Cloud Code Assist envelopes."""
    inner = payload.get("response")
    if isinstance(inner, dict) and any(key in inner for key in _GEMINI_RESPONSE_KEYS):
        return inner
    return payload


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


def _extract_gemini_text_from_payload(payload: dict[str, Any]) -> list[str]:
    """Extract non-thought text parts from a Gemini response or chunk payload."""
    inner = _unwrap_gemini_inner(payload)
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


def _extract_gemini_tool_calls_from_payload(payload: dict[str, Any]) -> list[ToolCall]:
    """Extract functionCall tool calls from a Gemini response or chunk payload."""
    inner = _unwrap_gemini_inner(payload)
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


class StreamMerger:
    """
    Merges streaming response chunks into complete records.

    Reads a JSONL file with interleaved request/response_chunk/response_meta
    records and produces a new file with separate request and response lines.
    """

    def __init__(
        self, input_path: str | Path, output_path: str | Path, session_id: str | None = None
    ):
        """
        Initialize the stream merger.

        Args:
            input_path: Path to input JSONL file with raw chunks
            output_path: Path to output JSONL file for merged records
            session_id: Optional session ID to filter records. If provided,
                       only records matching this session_id (or with None session_id)
                       will be processed.
        """
        self.input_path = Path(input_path)
        self.output_path = Path(output_path)
        self.session_id = session_id
        self._logger = get_logger()

    def merge(self) -> dict[str, int]:
        """
        Perform the merge operation.
        ...
        """
        self._logger.info("Reading records from %s", self.input_path)
        records = read_jsonl(self.input_path)

        # Group records by request_id
        requests: dict[str, dict[str, Any]] = {}
        chunks: dict[str, list[dict[str, Any]]] = defaultdict(list)
        metas: dict[str, dict[str, Any]] = {}
        non_streaming: dict[str, dict[str, Any]] = {}

        # Track order of requests
        request_order: list[str] = []

        for record in records:
            # Filter by session ID if requested
            if self.session_id:
                record_session_id = record.get("_session_id")
                # Allow records with matching session ID or None (for robustness)
                if record_session_id and record_session_id != self.session_id:
                    self._logger.debug(
                        "Skipping record with mismatching session ID: %s (expected %s)",
                        record_session_id,
                        self.session_id,
                    )
                    continue

            record_type = record.get("type", "")

            if record_type == "request":
                request_id = record["id"]
                requests[request_id] = record
                request_order.append(request_id)
            elif record_type == "response_chunk":
                request_id = record.get("request_id")
                if request_id:
                    chunks[request_id].append(record)
            elif record_type == "response_meta":
                request_id = record.get("request_id")
                if request_id:
                    metas[request_id] = record
            elif record_type == "response":
                # Non-streaming response
                request_id = record.get("request_id")
                if request_id:
                    non_streaming[request_id] = record

        self._logger.info(
            "Found %d requests, %d chunks, %d non-streaming responses",
            len(requests),
            sum(len(c) for c in chunks.values()),
            len(non_streaming),
        )

        # Process and write records
        stats = {
            "total_requests": len(requests),
            "streaming_requests": 0,
            "non_streaming_requests": 0,
            "incomplete_requests": 0,
            "total_chunks_processed": 0,
        }

        with JSONLWriter(self.output_path, append=False) as writer:
            for request_id in request_order:
                if request_id not in requests:
                    continue

                request = requests[request_id]

                # Check if this was a streaming or non-streaming request
                if request_id in chunks:
                    # Streaming request - write request then merged response
                    writer.write_record(request)

                    request_chunks = chunks[request_id]
                    meta = metas.get(request_id, {})
                    response = merge_single_exchange(request_id, request_chunks, meta)

                    writer.write_record(response)
                    stats["streaming_requests"] += 1
                    stats["total_chunks_processed"] += len(request_chunks)

                elif request_id in non_streaming:
                    # Non-streaming request - write request then response as-is
                    # (unless the body is a Gemini JSON-array streaming response)
                    writer.write_record(request)
                    resp_record = normalize_non_streaming_response(non_streaming[request_id])
                    writer.write_record(resp_record)
                    stats["non_streaming_requests"] += 1

                else:
                    # Request without response - only write request
                    writer.write_record(request)
                    self._logger.warning("Request %s... has no response", request_id[:8])
                    stats["incomplete_requests"] += 1

        self._logger.info(
            "Wrote %d request-response pairs to %s",
            stats["streaming_requests"] + stats["non_streaming_requests"],
            self.output_path,
        )

        return stats

    def _detect_api_format(self, chunks: list[dict[str, Any]]) -> str:
        """
        Detect which LLM API format produced the streaming chunks.

        Args:
            chunks: List of response chunk records

        Returns:
            "anthropic", "openai" (chat completions), "openai_responses", or "gemini"
        """
        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            # Anthropic format indicators
            content_type = content.get("type", "")
            if content_type in _ANTHROPIC_EVENT_TYPES:
                return "anthropic"

            # OpenAI Responses API format indicators
            # (all Responses API stream events use a "response.*" type prefix,
            # e.g. response.created, response.output_text.delta)
            if isinstance(content_type, str) and content_type.startswith("response."):
                return "openai_responses"

            # OpenAI chat completions format indicators
            if "choices" in content:
                return "openai"

            # Gemini format indicators (direct or Cloud Code Assist envelope)
            if _is_gemini_chunk_payload(content):
                return "gemini"

        # Default to anthropic
        return "anthropic"

    def _rebuild_anthropic_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Rebuild a complete Anthropic API response from streaming chunks.

        Args:
            request_id: The request ID
            chunks: List of response chunk records (sorted by chunk_index)
            meta: Response meta record

        Returns:
            Complete response record with rebuilt Anthropic response body
        """
        # Initialize response body structure
        body: dict[str, Any] = {
            "type": "message",
            "role": "assistant",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {},
        }

        # Track content blocks by index
        content_blocks: dict[int, dict[str, Any]] = {}
        content_block_deltas: dict[int, list[str]] = defaultdict(list)

        # Track status code and timestamp from first chunk
        status_code = meta.get("status_code", 200)
        timestamp = None
        headers: dict[str, str] = {}

        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            # Get timestamp from first chunk
            if timestamp is None:
                timestamp = chunk.get("timestamp")
                status_code = chunk.get("status_code", status_code)
                headers = chunk.get("headers", {})

            content_type = content.get("type", "")

            if content_type == "message_start":
                # Extract message metadata
                message = content.get("message", {})
                body["id"] = message.get("id", "")
                body["model"] = message.get("model", "")
                body["role"] = message.get("role", "assistant")
                body["usage"] = message.get("usage", {})

            elif content_type == "content_block_start":
                # Start a new content block
                index = content.get("index", 0)
                block = content.get("content_block", {})
                block_type = block.get("type", "text")

                if block_type == "text":
                    content_blocks[index] = {
                        "type": "text",
                        "text": block.get("text", ""),
                    }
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
                    # Generic block
                    content_blocks[index] = dict(block)

            elif content_type == "content_block_delta":
                # Accumulate delta content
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
                # Extract final message metadata
                delta = content.get("delta", {})
                if "stop_reason" in delta:
                    body["stop_reason"] = delta["stop_reason"]
                if "stop_sequence" in delta:
                    body["stop_sequence"] = delta["stop_sequence"]
                # Update usage with final values
                if "usage" in content:
                    body["usage"].update(content["usage"])

        # Merge deltas into content blocks
        for index, block in sorted(
            content_blocks.items(),
            key=lambda x: (0, int(x[0])) if str(x[0]).isdigit() else (1, str(x[0])),
        ):
            delta_parts = content_block_deltas.get(index, [])
            merged_delta = "".join(delta_parts)

            if block.get("type") == "text":
                block["text"] = block.get("text", "") + merged_delta
            elif block.get("type") == "tool_use":
                # Parse accumulated JSON for tool input
                if merged_delta:
                    try:
                        block["input"] = json.loads(merged_delta)
                    except json.JSONDecodeError:
                        block["input"] = merged_delta
            elif block.get("type") == "thinking":
                block["thinking"] = block.get("thinking", "") + merged_delta

        # Build content array in order
        body["content"] = [
            block
            for _, block in sorted(
                content_blocks.items(),
                key=lambda x: (0, int(x[0])) if str(x[0]).isdigit() else (1, str(x[0])),
            )
        ]

        # Build response record
        response: dict[str, Any] = {
            "type": "response",
            "request_id": request_id,
            "status_code": status_code,
            "body": body,
            "latency_ms": meta.get("total_latency_ms", 0),
        }

        if timestamp:
            response["timestamp"] = timestamp
        if headers:
            response["headers"] = headers

        return response

    def _rebuild_openai_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Rebuild a complete OpenAI API response from streaming chunks.

        Args:
            request_id: The request ID
            chunks: List of response chunk records (sorted by chunk_index)
            meta: Response meta record

        Returns:
            Complete response record with rebuilt OpenAI response body
        """
        # Initialize response body structure
        body: dict[str, Any] = {
            "object": "chat.completion",
            "choices": [],
            "usage": {},
        }

        # Track choices by index
        choices_content: dict[int, list[str]] = defaultdict(list)
        choices_tool_calls: dict[int, dict[int, dict[str, Any]]] = defaultdict(dict)
        choices_tool_args: dict[int, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
        choices_finish_reason: dict[int, str | None] = {}
        choices_role: dict[int, str] = {}

        # Track status code and timestamp
        status_code = meta.get("status_code", 200)
        timestamp = None
        headers: dict[str, str] = {}

        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            # Get metadata from first chunk
            if timestamp is None:
                timestamp = chunk.get("timestamp")
                status_code = chunk.get("status_code", status_code)
                headers = chunk.get("headers", {})

            # Extract top-level metadata
            if "id" not in body and "id" in content:
                body["id"] = content["id"]
            if "model" not in body and "model" in content:
                body["model"] = content["model"]
            if "created" not in body and "created" in content:
                body["created"] = content["created"]
            if "system_fingerprint" in content:
                body["system_fingerprint"] = content["system_fingerprint"]

            # Process choices
            for choice in content.get("choices", []):
                index = choice.get("index", 0)
                delta = choice.get("delta", {})

                # Accumulate role
                if "role" in delta:
                    choices_role[index] = delta["role"]

                # Accumulate content
                if "content" in delta and delta["content"]:
                    choices_content[index].append(delta["content"])

                # Accumulate tool calls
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

                # Track finish reason
                if "finish_reason" in choice and choice["finish_reason"]:
                    choices_finish_reason[index] = choice["finish_reason"]

            # Extract usage from final chunk
            if "usage" in content and content["usage"]:
                body["usage"] = content["usage"]

        # Build choices array
        all_indices = set(choices_content.keys()) | set(choices_tool_calls.keys())
        if not all_indices:
            all_indices = {0}

        for index in sorted(
            all_indices,
            key=lambda x: (0, int(x)) if str(x).isdigit() else (1, str(x)),
        ):
            message: dict[str, Any] = {
                "role": choices_role.get(index, "assistant"),
            }

            # Merge content
            content_parts = choices_content.get(index, [])
            if content_parts:
                message["content"] = "".join(content_parts)
            else:
                message["content"] = None

            # Merge tool calls
            tool_calls_data = choices_tool_calls.get(index, {})
            if tool_calls_data:
                tool_calls_list = []
                for tc_index, tc_data in sorted(
                    tool_calls_data.items(),
                    key=lambda x: (0, int(x[0])) if str(x[0]).isdigit() else (1, str(x[0])),
                ):
                    # Merge arguments
                    args_parts = choices_tool_args.get(index, {}).get(tc_index, [])
                    tc_data["function"]["arguments"] = "".join(args_parts)
                    tool_calls_list.append(tc_data)
                message["tool_calls"] = tool_calls_list

            choice_record: dict[str, Any] = {
                "index": index,
                "message": message,
                "finish_reason": choices_finish_reason.get(index),
            }

            body["choices"].append(choice_record)

        # Build response record
        response: dict[str, Any] = {
            "type": "response",
            "request_id": request_id,
            "status_code": status_code,
            "body": body,
            "latency_ms": meta.get("total_latency_ms", 0),
        }

        if timestamp:
            response["timestamp"] = timestamp
        if headers:
            response["headers"] = headers

        return response

    def _rebuild_openai_responses_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Rebuild a complete OpenAI Responses API response from streaming events.

        The Responses API emits typed SSE events such as:
        - response.created / response.in_progress / response.completed:
          carry the top-level ``response`` object (id, status, usage, ...)
        - response.output_item.added / response.output_item.done:
          carry an output item (message, function_call, reasoning, ...)
        - response.output_text.delta / response.function_call_arguments.delta:
          carry incremental fragments for output items

        Output items from ``response.output_item.done`` are authoritative and
        replace accumulated state; delta fragments are kept so truncated
        streams can still be reconstructed.

        Args:
            request_id: The request ID
            chunks: List of response chunk records (sorted by chunk_index)
            meta: Response meta record

        Returns:
            Complete response record with rebuilt Responses API body
        """
        # Initialize response body structure
        body: dict[str, Any] = {
            "object": "response",
            "output": [],
            "usage": {},
        }

        # Track output items by output_index
        items: dict[int, dict[str, Any]] = {}
        # Accumulated output_text fragments: (output_index, content_index) -> parts
        text_parts: dict[tuple[int, int], list[str]] = defaultdict(list)
        # Accumulated refusal fragments: (output_index, content_index) -> parts
        refusal_parts: dict[tuple[int, int], list[str]] = defaultdict(list)
        # Accumulated function call argument fragments: output_index -> parts
        tool_args_parts: dict[int, list[str]] = defaultdict(list)

        # Top-level fields worth preserving from lifecycle events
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

        # Track status code and timestamp
        status_code = meta.get("status_code", 200)
        timestamp = None
        headers: dict[str, str] = {}

        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            # Get metadata from first chunk
            if timestamp is None:
                timestamp = chunk.get("timestamp")
                status_code = chunk.get("status_code", status_code)
                headers = chunk.get("headers", {})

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
                # Terminal/lifecycle events carry authoritative top-level state
                response_obj = content.get("response", {})
                if isinstance(response_obj, dict):
                    for key in lifecycle_keys:
                        if key in response_obj:
                            body[key] = response_obj[key]
                    if response_obj.get("usage"):
                        body["usage"] = response_obj["usage"]

            elif event_type == "response.output_item.added":
                output_index = content.get("output_index", 0)
                item = content.get("item", {})
                if isinstance(item, dict):
                    items[output_index] = copy.deepcopy(item)

            elif event_type == "response.output_item.done":
                # Complete item replaces any accumulated state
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
                # The event payload is authoritative for this content index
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
                # Complete refusal replaces accumulated fragments
                refusal = content.get("refusal", "")
                if isinstance(refusal, str):
                    key = (content.get("output_index", 0), content.get("content_index", 0))
                    refusal_parts[key] = [refusal]

            elif event_type == "response.function_call_arguments.done":
                # Complete arguments replace accumulated fragments
                output_index = content.get("output_index", 0)
                arguments = content.get("arguments", "")
                if isinstance(arguments, str):
                    tool_args_parts[output_index] = [arguments]

        # Merge accumulated text fragments into message items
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

        # Merge accumulated refusal fragments into message items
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

        # Merge accumulated function call arguments into items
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

        # Build output array in order
        body["output"] = [items[index] for index in sorted(items.keys())]

        # Build response record
        response: dict[str, Any] = {
            "type": "response",
            "request_id": request_id,
            "status_code": status_code,
            "body": body,
            "latency_ms": meta.get("total_latency_ms", 0),
        }

        if timestamp:
            response["timestamp"] = timestamp
        if headers:
            response["headers"] = headers

        return response

    def _rebuild_gemini_body(self, payloads: list[dict[str, Any]]) -> dict[str, Any]:
        """Rebuild a complete Gemini GenerateContentResponse from chunk payloads.

        Supports both direct Gemini payloads (AI Studio / Vertex AI) and
        Cloud Code Assist envelope payloads (`{"response": {...}, ...}`).
        """
        wrapped = any(
            isinstance(p.get("response"), dict)
            and any(key in p["response"] for key in _GEMINI_RESPONSE_KEYS)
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

    def _rebuild_gemini_response(
        self,
        request_id: str,
        chunks: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """Rebuild a complete Gemini API response from streaming chunks."""
        status_code = meta.get("status_code", 200)
        timestamp = None
        headers: dict[str, str] = {}
        payloads: list[dict[str, Any]] = []

        for chunk in chunks:
            if timestamp is None:
                timestamp = chunk.get("timestamp")
                status_code = chunk.get("status_code", status_code)
                headers = chunk.get("headers", {})
            content = chunk.get("content")
            if isinstance(content, dict):
                payloads.append(content)

        body = self._rebuild_gemini_body(payloads)

        response: dict[str, Any] = {
            "type": "response",
            "request_id": request_id,
            "status_code": status_code,
            "body": body,
            "latency_ms": meta.get("total_latency_ms", 0),
        }

        if timestamp:
            response["timestamp"] = timestamp
        if headers:
            response["headers"] = headers

        return response

    def _extract_text_from_chunks(self, chunks: list[dict[str, Any]]) -> str:
        """Extract the complete response text from streaming chunks."""
        text_parts: list[str] = []

        for chunk in chunks:
            content = chunk.get("content", {})
            if isinstance(content, dict):
                content_type = content.get("type", "")

                # OpenAI Responses API stream events
                if isinstance(content_type, str) and content_type.startswith("response."):
                    if content_type in (
                        "response.output_text.delta",
                        "response.refusal.delta",
                    ):
                        delta_text = content.get("delta", "")
                        if isinstance(delta_text, str) and delta_text:
                            text_parts.append(delta_text)
                    continue

                # Gemini format (direct or Cloud Code Assist envelope)
                if _is_gemini_chunk_payload(content):
                    text_parts.extend(_extract_gemini_text_from_payload(content))
                    continue

                # Anthropic format
                if "delta" in content:
                    delta = content["delta"]
                    if isinstance(delta, dict) and "text" in delta:
                        text_parts.append(delta["text"])

                # OpenAI format
                if "choices" in content:
                    for choice in content.get("choices", []):
                        delta = choice.get("delta", {})
                        if "content" in delta and delta["content"] is not None:
                            text_parts.append(delta["content"])

                # Raw text in content
                if "text" in content:
                    text_parts.append(content["text"])

                # Message content
                if "content_block" in content:
                    block = content["content_block"]
                    if isinstance(block, dict) and "text" in block:
                        text_parts.append(block["text"])

            elif isinstance(content, str):
                text_parts.append(content)

        return "".join(text_parts)

    def _extract_tool_calls_from_chunks(self, chunks: list[dict[str, Any]]) -> list[ToolCall]:
        """Extract tool calls from streaming chunks.

        Tool calls in Anthropic streaming format come in three stages:
        1. content_block_start with type=tool_use: contains id, name, and empty input
        2. content_block_delta with input_json_delta: contains partial JSON fragments
        3. content_block_stop: marks the end of the tool call

        We need to aggregate all input_json_delta fragments by content block index.

        Tool calls in the OpenAI Responses API streaming format arrive as:
        1. response.output_item.added with item.type=function_call (call_id, name)
        2. response.function_call_arguments.delta: partial JSON fragments
        3. response.output_item.done / response.function_call_arguments.done:
           the complete item/arguments

        Tool calls in Gemini streaming format arrive as complete functionCall parts
        inside candidates[].content.parts[].
        """
        # Track tool calls by their content block index
        tool_call_data: dict[int, dict[str, Any]] = {}
        tool_input_parts: dict[int, list[str]] = defaultdict(list)
        gemini_tool_calls: list[ToolCall] = []

        for chunk in chunks:
            content = chunk.get("content", {})
            if not isinstance(content, dict):
                continue

            content_type = content.get("type", "")

            # OpenAI Responses API format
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
                    # Complete arguments replace accumulated fragments
                    output_index = content.get("output_index", 0)
                    arguments = content.get("arguments", "")
                    if arguments:
                        tool_input_parts[output_index] = [arguments]
                continue

            # Gemini format
            if _is_gemini_chunk_payload(content):
                gemini_tool_calls.extend(_extract_gemini_tool_calls_from_payload(content))
                continue

            index = content.get("index")

            # Start of a tool_use content block
            if content_type == "content_block_start":
                block = content.get("content_block", {})
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tool_call_data[index] = {
                        "id": block.get("id", ""),
                        "name": block.get("name", ""),
                    }

            # Delta containing input JSON fragments
            elif content_type == "content_block_delta":
                delta = content.get("delta", {})
                if isinstance(delta, dict) and delta.get("type") == "input_json_delta":
                    partial_json = delta.get("partial_json", "")
                    if partial_json and index is not None:
                        tool_input_parts[index].append(partial_json)

        # Build the final tool calls list
        tool_calls: list[ToolCall] = []
        for index, data in sorted(
            tool_call_data.items(),
            key=lambda x: (0, int(x[0])) if str(x[0]).isdigit() else (1, str(x[0])),
        ):
            # Concatenate all JSON fragments for this tool call
            full_json_str = "".join(tool_input_parts.get(index, []))

            # Try to parse the JSON input
            tool_input = None
            if full_json_str:
                try:
                    tool_input = json.loads(full_json_str)
                except json.JSONDecodeError:
                    # If parsing fails, keep the raw string
                    tool_input = full_json_str

            tool_calls.append(
                ToolCall(
                    id=data["id"],
                    name=data["name"],
                    input=tool_input,
                )
            )

        tool_calls.extend(gemini_tool_calls)
        return tool_calls

    def _extract_text_from_body(self, body: dict[str, Any] | list[Any]) -> str:
        """Extract text from a non-streaming response body."""
        # Gemini JSON-array streaming response
        if isinstance(body, list):
            if any(_is_gemini_chunk_payload(item) for item in body):
                return "".join(
                    text
                    for item in body
                    if isinstance(item, dict)
                    for text in _extract_gemini_text_from_payload(item)
                )
            return json.dumps(body)

        # Gemini format (direct or Cloud Code Assist envelope)
        if _is_gemini_chunk_payload(body):
            return "".join(_extract_gemini_text_from_payload(body))

        # Anthropic format
        if "content" in body:
            content = body["content"]
            if isinstance(content, list):
                texts = []
                for item in content:
                    if isinstance(item, dict) and "text" in item:
                        texts.append(item["text"])
                return "".join(texts)
            elif isinstance(content, str):
                return content

        # OpenAI chat completions format
        if "choices" in body:
            texts = []
            for choice in body.get("choices", []):
                message = choice.get("message", {})
                if "content" in message:
                    texts.append(message["content"])
            return "".join(texts)

        # OpenAI Responses API format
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
                        # Refusal parts carry the text in `refusal`
                        texts.append(part["refusal"])
            return "".join(texts)

        # Fallback: JSON dump
        return json.dumps(body)

    def _extract_tool_calls_from_body(self, body: dict[str, Any] | list[Any]) -> list[ToolCall]:
        """Extract tool calls from a non-streaming response body.

        In Anthropic's non-streaming format, tool calls appear as content blocks
        with type="tool_use" in the content array.
        """
        tool_calls: list[ToolCall] = []

        # Gemini JSON-array streaming response
        if isinstance(body, list):
            if any(_is_gemini_chunk_payload(item) for item in body):
                for item in body:
                    if isinstance(item, dict):
                        tool_calls.extend(_extract_gemini_tool_calls_from_payload(item))
            return tool_calls

        # Gemini format (direct or Cloud Code Assist envelope)
        if _is_gemini_chunk_payload(body):
            return _extract_gemini_tool_calls_from_payload(body)

        # Anthropic format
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

        # OpenAI chat completions format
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

        # OpenAI Responses API format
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
            # Handle ISO format with Z suffix
            ts = ts.rstrip("Z")
            try:
                return datetime.fromisoformat(ts)
            except ValueError:
                pass
        return datetime.utcnow()


def _get_stateless_merger() -> StreamMerger:
    """Create a lightweight StreamMerger instance for single-exchange helpers."""
    return StreamMerger("", "")


def merge_single_exchange(
    request_id: str,
    chunks: list[dict[str, Any]],
    meta: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    Merge streaming response chunks and meta for a single exchange.

    Reuses StreamMerger's format detection and per-provider reconstruction
    for both real-time auto-session capture and offline `lli merge`.
    """
    sorted_chunks = sorted(
        chunks,
        key=lambda x: int(x.get("chunk_index", 0)) if str(x.get("chunk_index", 0)).isdigit() else 0,
    )
    merger = _get_stateless_merger()
    api_format = merger._detect_api_format(sorted_chunks)
    if api_format == "anthropic":
        response = merger._rebuild_anthropic_response(request_id, sorted_chunks, meta)
    elif api_format == "openai_responses":
        response = merger._rebuild_openai_responses_response(request_id, sorted_chunks, meta)
    elif api_format == "gemini":
        response = merger._rebuild_gemini_response(request_id, sorted_chunks, meta)
    else:
        response = merger._rebuild_openai_response(request_id, sorted_chunks, meta)

    if headers and not response.get("headers"):
        response["headers"] = headers
    if meta.get("timestamp") and not response.get("timestamp"):
        response["timestamp"] = meta["timestamp"]
    return response


def normalize_non_streaming_response(resp_record: dict[str, Any]) -> dict[str, Any]:
    """
    Normalize a non-streaming response record.

    Reconstructs Gemini JSON-array streaming payloads into a unified
    response body while leaving standard responses untouched.
    """
    resp_body = resp_record.get("body")
    if (
        isinstance(resp_body, list)
        and resp_body
        and all(isinstance(item, dict) for item in resp_body)
        and any(_is_gemini_chunk_payload(item) for item in resp_body)
    ):
        merged_body = _get_stateless_merger()._rebuild_gemini_body(resp_body)
        return {**resp_record, "body": merged_body}
    return resp_record


def merge_streams(
    input_path: str | Path, output_path: str | Path, session_id: str | None = None
) -> dict[str, int]:
    """
    Convenience function to merge streaming chunks.

    Args:
        input_path: Path to input JSONL file
        output_path: Path to output JSONL file
        session_id: Optional session ID filter

    Returns:
        Statistics about the merge operation
    """
    merger = StreamMerger(input_path, output_path, session_id=session_id)
    return merger.merge()
