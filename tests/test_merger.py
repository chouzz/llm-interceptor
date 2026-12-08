"""Tests for stream merger functionality."""

import json
from datetime import datetime
from pathlib import Path

from lli.merger import StreamMerger


class TestExtractTextFromChunks:
    """Test text extraction from streaming chunks."""

    def test_anthropic_delta_format(self, tmp_path: Path) -> None:
        """Test extracting text from Anthropic delta format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"delta": {"text": "Hello"}}},
            {"content": {"delta": {"text": " "}}},
            {"content": {"delta": {"text": "World"}}},
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Hello World"

    def test_anthropic_content_block_format(self, tmp_path: Path) -> None:
        """Test extracting text from Anthropic content_block format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"content_block": {"text": "Hello "}}},
            {"content": {"content_block": {"text": "from Anthropic"}}},
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Hello from Anthropic"

    def test_openai_choices_delta_format(self, tmp_path: Path) -> None:
        """Test extracting text from OpenAI choices.delta format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"choices": [{"delta": {"content": "Hello"}}]}},
            {"content": {"choices": [{"delta": {"content": " "}}]}},
            {"content": {"choices": [{"delta": {"content": "World"}}]}},
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Hello World"

    def test_openai_multiple_choices(self, tmp_path: Path) -> None:
        """Test extracting text from OpenAI with multiple choices."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "choices": [
                        {"delta": {"content": "Choice1"}},
                        {"delta": {"content": "Choice2"}},
                    ]
                }
            },
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Choice1Choice2"

    def test_raw_text_in_content(self, tmp_path: Path) -> None:
        """Test extracting raw text from content."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"text": "Raw text"}},
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Raw text"

    def test_string_content(self, tmp_path: Path) -> None:
        """Test extracting text when content is a string."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": "Plain string content"},
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Plain string content"

    def test_empty_chunks(self, tmp_path: Path) -> None:
        """Test handling empty chunks list."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        result = merger._extract_text_from_chunks([])
        assert result == ""

    def test_mixed_formats(self, tmp_path: Path) -> None:
        """Test handling mixed format chunks."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"delta": {"text": "Anthropic"}}},
            {"content": {"choices": [{"delta": {"content": "OpenAI"}}]}},
            {"content": {"text": "Raw"}},
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert "Anthropic" in result
        assert "OpenAI" in result
        assert "Raw" in result

    def test_openai_delta_content_none(self, tmp_path: Path) -> None:
        """Test handling delta.content=None in OpenAI streaming (reasoning models)."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"choices": [{"delta": {"content": None, "tool_calls": None}}]}},
            {"content": {"choices": [{"delta": {"content": "Hello"}}]}},
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Hello"

    def test_openai_responses_delta_format(self, tmp_path: Path) -> None:
        """Test extracting text from OpenAI Responses API output_text deltas."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"type": "response.created", "response": {"id": "resp_1"}}},
            {
                "content": {
                    "type": "response.output_text.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "Hello ",
                }
            },
            {
                "content": {
                    "type": "response.output_text.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "World!",
                }
            },
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Hello World!"

    def test_openai_responses_done_event_not_double_counted(self, tmp_path: Path) -> None:
        """Test that output_text.done events do not duplicate accumulated deltas."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.output_text.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "Hello ",
                }
            },
            {
                "content": {
                    "type": "response.output_text.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "World!",
                }
            },
            {
                "content": {
                    "type": "response.output_text.done",
                    "output_index": 0,
                    "content_index": 0,
                    "text": "Hello World!",
                }
            },
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "Hello World!"

    def test_openai_responses_refusal_delta(self, tmp_path: Path) -> None:
        """Test extracting text from response.refusal.delta events."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.refusal.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "I cannot comply.",
                }
            },
        ]

        result = merger._extract_text_from_chunks(chunks)
        assert result == "I cannot comply."

    def test_gemini_text_excludes_thoughts(self, tmp_path: Path) -> None:
        """Test extracting Gemini text from direct and wrapped chunks without thoughts."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"thought": True, "text": "Thinking..."},
                                    {"text": "Hello "},
                                ],
                            }
                        }
                    ]
                }
            },
            {
                "content": {
                    "response": {
                        "candidates": [
                            {
                                "content": {
                                    "role": "model",
                                    "parts": [{"text": "Gemini!"}],
                                }
                            }
                        ]
                    }
                }
            },
        ]

        assert merger._extract_text_from_chunks(chunks) == "Hello Gemini!"


class TestExtractToolCallsFromChunks:
    """Test tool call extraction from streaming chunks."""

    def test_anthropic_tool_use_streaming(self, tmp_path: Path) -> None:
        """Test extracting tool calls from Anthropic streaming format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            # Start of tool_use block
            {
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": "tool_123",
                        "name": "read_file",
                    },
                }
            },
            # Input JSON deltas
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": '{"path"'},
                }
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": ': "/test.txt"}'},
                }
            },
        ]

        result = merger._extract_tool_calls_from_chunks(chunks)

        assert len(result) == 1
        assert result[0].id == "tool_123"
        assert result[0].name == "read_file"
        assert result[0].input == {"path": "/test.txt"}

    def test_anthropic_multiple_tool_calls(self, tmp_path: Path) -> None:
        """Test extracting multiple tool calls from Anthropic streaming format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            # First tool
            {
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": "tool_1",
                        "name": "read_file",
                    },
                }
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": '{"path": "a.txt"}'},
                }
            },
            # Second tool
            {
                "content": {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {
                        "type": "tool_use",
                        "id": "tool_2",
                        "name": "write_file",
                    },
                }
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": '{"path": "b.txt", "content": "hello"}',
                    },
                }
            },
        ]

        result = merger._extract_tool_calls_from_chunks(chunks)

        assert len(result) == 2
        assert result[0].id == "tool_1"
        assert result[0].name == "read_file"
        assert result[0].input == {"path": "a.txt"}
        assert result[1].id == "tool_2"
        assert result[1].name == "write_file"
        assert result[1].input == {"path": "b.txt", "content": "hello"}

    def test_anthropic_invalid_json_input(self, tmp_path: Path) -> None:
        """Test handling invalid JSON in tool input."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": "tool_123",
                        "name": "test_tool",
                    },
                }
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": "invalid json"},
                }
            },
        ]

        result = merger._extract_tool_calls_from_chunks(chunks)

        assert len(result) == 1
        assert result[0].id == "tool_123"
        assert result[0].name == "test_tool"
        # Invalid JSON is stored as raw string
        assert result[0].input == "invalid json"

    def test_empty_tool_input(self, tmp_path: Path) -> None:
        """Test tool call with empty input."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": "tool_123",
                        "name": "no_args_tool",
                    },
                }
            },
        ]

        result = merger._extract_tool_calls_from_chunks(chunks)

        assert len(result) == 1
        assert result[0].id == "tool_123"
        assert result[0].name == "no_args_tool"
        assert result[0].input is None

    def test_no_tool_calls(self, tmp_path: Path) -> None:
        """Test chunks without tool calls."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"delta": {"text": "Hello"}}},
            {"content": {"delta": {"text": " World"}}},
        ]

        result = merger._extract_tool_calls_from_chunks(chunks)
        assert result == []

    def test_openai_responses_function_call_streaming(self, tmp_path: Path) -> None:
        """Test extracting tool calls from OpenAI Responses API streaming format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_1",
                        "name": "get_weather",
                        "arguments": "",
                    },
                }
            },
            {
                "content": {
                    "type": "response.function_call_arguments.delta",
                    "output_index": 0,
                    "delta": '{"city"',
                }
            },
            {
                "content": {
                    "type": "response.function_call_arguments.delta",
                    "output_index": 0,
                    "delta": ': "SF"}',
                }
            },
        ]

        result = merger._extract_tool_calls_from_chunks(chunks)

        assert len(result) == 1
        assert result[0].id == "call_1"
        assert result[0].name == "get_weather"
        assert result[0].input == {"city": "SF"}

    def test_openai_responses_item_done_provides_complete_arguments(self, tmp_path: Path) -> None:
        """Test that output_item.done carries the complete function call."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_1",
                        "name": "get_weather",
                        "arguments": "",
                    },
                }
            },
            {
                "content": {
                    "type": "response.output_item.done",
                    "output_index": 0,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_1",
                        "name": "get_weather",
                        "arguments": '{"city": "SF"}',
                    },
                }
            },
        ]

        result = merger._extract_tool_calls_from_chunks(chunks)

        assert len(result) == 1
        assert result[0].id == "call_1"
        assert result[0].input == {"city": "SF"}


class TestExtractTextFromBody:
    """Test text extraction from non-streaming response bodies."""

    def test_anthropic_content_list_format(self, tmp_path: Path) -> None:
        """Test extracting text from Anthropic content list format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "content": [
                {"type": "text", "text": "Hello "},
                {"type": "text", "text": "World"},
            ]
        }

        result = merger._extract_text_from_body(body)
        assert result == "Hello World"

    def test_anthropic_content_string_format(self, tmp_path: Path) -> None:
        """Test extracting text when content is a string."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {"content": "Direct string content"}

        result = merger._extract_text_from_body(body)
        assert result == "Direct string content"

    def test_openai_choices_message_format(self, tmp_path: Path) -> None:
        """Test extracting text from OpenAI choices format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "choices": [
                {"message": {"content": "Hello from OpenAI"}},
            ]
        }

        result = merger._extract_text_from_body(body)
        assert result == "Hello from OpenAI"

    def test_openai_multiple_choices(self, tmp_path: Path) -> None:
        """Test extracting text from OpenAI with multiple choices."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "choices": [
                {"message": {"content": "First choice"}},
                {"message": {"content": "Second choice"}},
            ]
        }

        result = merger._extract_text_from_body(body)
        assert result == "First choiceSecond choice"

    def test_openai_responses_output_format(self, tmp_path: Path) -> None:
        """Test extracting text from OpenAI Responses API output items."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "id": "resp_1",
            "object": "response",
            "output": [
                {"type": "reasoning", "id": "rs_1", "summary": []},
                {
                    "type": "message",
                    "id": "msg_1",
                    "role": "assistant",
                    "content": [
                        {"type": "output_text", "text": "Hello ", "annotations": []},
                        {"type": "output_text", "text": "World!", "annotations": []},
                    ],
                },
                {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "get_weather",
                    "arguments": "{}",
                },
            ],
        }

        result = merger._extract_text_from_body(body)
        assert result == "Hello World!"

    def test_openai_responses_refusal_part(self, tmp_path: Path) -> None:
        """Test extracting text from refusal parts in Responses API output."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "id": "resp_1",
            "object": "response",
            "output": [
                {
                    "type": "message",
                    "id": "msg_1",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "refusal",
                            "refusal": "I cannot help with that.",
                            "annotations": [],
                        }
                    ],
                },
            ],
        }

        result = merger._extract_text_from_body(body)
        assert result == "I cannot help with that."

    def test_fallback_to_json_dump(self, tmp_path: Path) -> None:
        """Test fallback to JSON dump for unknown formats."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {"unknown_field": "value"}

        result = merger._extract_text_from_body(body)
        assert "unknown_field" in result
        assert "value" in result

    def test_gemini_direct_and_wrapped_body(self, tmp_path: Path) -> None:
        """Test extracting text from Gemini non-streaming and wrapped bodies."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        direct_body = {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {"thought": True, "text": "Internal note"},
                            {"text": "Final answer"},
                        ],
                    }
                }
            ]
        }
        assert merger._extract_text_from_body(direct_body) == "Final answer"

        wrapped_body = {
            "response": direct_body,
            "traceId": "trace-1",
        }
        assert merger._extract_text_from_body(wrapped_body) == "Final answer"

        chunk_list_body = [
            {"candidates": [{"content": {"parts": [{"text": "Part 1 "}]}}]},
            {"candidates": [{"content": {"parts": [{"text": "Part 2"}]}}]},
        ]
        assert merger._extract_text_from_body(chunk_list_body) == "Part 1 Part 2"


class TestExtractToolCallsFromBody:
    """Test tool call extraction from non-streaming response bodies."""

    def test_anthropic_tool_use_format(self, tmp_path: Path) -> None:
        """Test extracting tool calls from Anthropic content format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "content": [
                {"type": "text", "text": "I'll read the file."},
                {
                    "type": "tool_use",
                    "id": "tool_abc",
                    "name": "read_file",
                    "input": {"path": "/test.txt"},
                },
            ]
        }

        result = merger._extract_tool_calls_from_body(body)

        assert len(result) == 1
        assert result[0].id == "tool_abc"
        assert result[0].name == "read_file"
        assert result[0].input == {"path": "/test.txt"}

    def test_anthropic_multiple_tool_calls(self, tmp_path: Path) -> None:
        """Test extracting multiple tool calls from Anthropic format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "content": [
                {
                    "type": "tool_use",
                    "id": "tool_1",
                    "name": "read_file",
                    "input": {"path": "a.txt"},
                },
                {
                    "type": "tool_use",
                    "id": "tool_2",
                    "name": "write_file",
                    "input": {"path": "b.txt", "content": "data"},
                },
            ]
        }

        result = merger._extract_tool_calls_from_body(body)

        assert len(result) == 2
        assert result[0].name == "read_file"
        assert result[1].name == "write_file"

    def test_openai_tool_calls_format(self, tmp_path: Path) -> None:
        """Test extracting tool calls from OpenAI format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_xyz",
                                "function": {
                                    "name": "get_weather",
                                    "arguments": '{"location": "Tokyo"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }

        result = merger._extract_tool_calls_from_body(body)

        assert len(result) == 1
        assert result[0].id == "call_xyz"
        assert result[0].name == "get_weather"
        assert result[0].input == '{"location": "Tokyo"}'

    def test_openai_multiple_tool_calls(self, tmp_path: Path) -> None:
        """Test extracting multiple tool calls from OpenAI format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "function": {"name": "func1", "arguments": "{}"},
                            },
                            {
                                "id": "call_2",
                                "function": {"name": "func2", "arguments": "{}"},
                            },
                        ],
                    }
                }
            ]
        }

        result = merger._extract_tool_calls_from_body(body)

        assert len(result) == 2
        assert result[0].name == "func1"
        assert result[1].name == "func2"

    def test_no_tool_calls(self, tmp_path: Path) -> None:
        """Test body without tool calls."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {"content": [{"type": "text", "text": "Just text"}]}

        result = merger._extract_tool_calls_from_body(body)
        assert result == []

    def test_openai_tool_calls_none(self, tmp_path: Path) -> None:
        """Test handling message.tool_calls=None in OpenAI format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "choices": [
                {"message": {"content": "Hello", "tool_calls": None}},
            ]
        }

        result = merger._extract_tool_calls_from_body(body)
        assert result == []

    def test_openai_responses_function_call_format(self, tmp_path: Path) -> None:
        """Test extracting tool calls from OpenAI Responses API output items."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        body = {
            "id": "resp_1",
            "object": "response",
            "output": [
                {
                    "type": "message",
                    "id": "msg_1",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Let me check."}],
                },
                {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "get_weather",
                    "arguments": '{"city": "SF"}',
                },
                {
                    "type": "function_call",
                    "id": "fc_2",
                    "call_id": "call_2",
                    "name": "get_time",
                    "arguments": '{"tz": "UTC"}',
                },
            ],
        }

        result = merger._extract_tool_calls_from_body(body)

        assert len(result) == 2
        assert result[0].id == "call_1"
        assert result[0].name == "get_weather"
        assert result[0].input == '{"city": "SF"}'
        assert result[1].id == "call_2"
        assert result[1].name == "get_time"


class TestDetectApiFormat:
    """Test API format detection from chunks."""

    def test_detect_anthropic_message_start(self, tmp_path: Path) -> None:
        """Test detecting Anthropic format from message_start."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"type": "message_start", "message": {"id": "msg_123"}}},
        ]

        result = merger._detect_api_format(chunks)
        assert result == "anthropic"

    def test_detect_anthropic_content_block_start(self, tmp_path: Path) -> None:
        """Test detecting Anthropic format from content_block_start."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"type": "content_block_start", "index": 0}},
        ]

        result = merger._detect_api_format(chunks)
        assert result == "anthropic"

    def test_detect_anthropic_ping(self, tmp_path: Path) -> None:
        """Test detecting Anthropic format from ping."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"type": "ping"}},
        ]

        result = merger._detect_api_format(chunks)
        assert result == "anthropic"

    def test_detect_openai_choices(self, tmp_path: Path) -> None:
        """Test detecting OpenAI format from choices."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"choices": [{"delta": {"content": "Hello"}}]}},
        ]

        result = merger._detect_api_format(chunks)
        assert result == "openai"

    def test_detect_openai_responses_created_event(self, tmp_path: Path) -> None:
        """Test detecting OpenAI Responses format from response.created."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.created",
                    "response": {"id": "resp_1", "status": "in_progress"},
                }
            },
        ]

        result = merger._detect_api_format(chunks)
        assert result == "openai_responses"

    def test_detect_openai_responses_output_text_delta(self, tmp_path: Path) -> None:
        """Test detecting OpenAI Responses format from output_text.delta."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.output_text.delta",
                    "output_index": 0,
                    "delta": "Hello",
                }
            },
        ]

        result = merger._detect_api_format(chunks)
        assert result == "openai_responses"

    def test_detect_default_anthropic(self, tmp_path: Path) -> None:
        """Test default to anthropic for unknown format."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {"content": {"unknown": "data"}},
        ]

        result = merger._detect_api_format(chunks)
        assert result == "anthropic"

    def test_detect_gemini_direct_format(self, tmp_path: Path) -> None:
        """Test detecting direct Gemini format from candidates/usageMetadata."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        assert (
            merger._detect_api_format(
                [{"content": {"candidates": [{"content": {"parts": [{"text": "hi"}]}}]}}]
            )
            == "gemini"
        )
        assert (
            merger._detect_api_format([{"content": {"usageMetadata": {"promptTokenCount": 5}}}])
            == "gemini"
        )

    def test_detect_gemini_cloudcode_pa_envelope(self, tmp_path: Path) -> None:
        """Test detecting Cloud Code Assist wrapped Gemini streaming chunks."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "response": {
                        "candidates": [{"content": {"parts": [{"text": "hi"}]}}],
                    },
                    "traceId": "trace-abc",
                }
            }
        ]
        assert merger._detect_api_format(chunks) == "gemini"


class TestRebuildAnthropicResponse:
    """Test rebuilding Anthropic API response from chunks."""

    def test_rebuild_basic_text_response(self, tmp_path: Path) -> None:
        """Test rebuilding a basic text response."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "timestamp": "2025-01-01T12:00:00Z",
                "content": {
                    "type": "message_start",
                    "message": {
                        "id": "msg_123",
                        "model": "claude-3-sonnet",
                        "role": "assistant",
                        "usage": {"input_tokens": 10, "output_tokens": 0},
                    },
                },
            },
            {
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "Hello "},
                },
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "World!"},
                },
            },
            {
                "content": {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 5},
                },
            },
        ]

        result = merger._rebuild_anthropic_response("req_123", chunks, {})

        assert result["type"] == "response"
        assert result["request_id"] == "req_123"
        assert result["status_code"] == 200
        assert result["body"]["id"] == "msg_123"
        assert result["body"]["model"] == "claude-3-sonnet"
        assert result["body"]["role"] == "assistant"
        assert result["body"]["stop_reason"] == "end_turn"
        assert len(result["body"]["content"]) == 1
        assert result["body"]["content"][0]["type"] == "text"
        assert result["body"]["content"][0]["text"] == "Hello World!"

    def test_rebuild_response_with_tool_use(self, tmp_path: Path) -> None:
        """Test rebuilding response with tool use."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "content": {
                    "type": "message_start",
                    "message": {
                        "id": "msg_456",
                        "model": "claude-3-sonnet",
                        "role": "assistant",
                        "usage": {},
                    },
                },
            },
            {
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "I'll help."},
                },
            },
            {
                "content": {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {
                        "type": "tool_use",
                        "id": "tool_abc",
                        "name": "read_file",
                    },
                },
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": '{"path": "/test.txt"}',
                    },
                },
            },
            {
                "content": {
                    "type": "message_delta",
                    "delta": {"stop_reason": "tool_use"},
                },
            },
        ]

        result = merger._rebuild_anthropic_response("req_456", chunks, {})

        assert len(result["body"]["content"]) == 2
        assert result["body"]["content"][0]["type"] == "text"
        assert result["body"]["content"][0]["text"] == "I'll help."
        assert result["body"]["content"][1]["type"] == "tool_use"
        assert result["body"]["content"][1]["id"] == "tool_abc"
        assert result["body"]["content"][1]["name"] == "read_file"
        assert result["body"]["content"][1]["input"] == {"path": "/test.txt"}
        assert result["body"]["stop_reason"] == "tool_use"

    def test_rebuild_with_thinking_block(self, tmp_path: Path) -> None:
        """Test rebuilding response with thinking block."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "content": {
                    "type": "message_start",
                    "message": {
                        "id": "msg_789",
                        "model": "claude-3-sonnet",
                        "role": "assistant",
                        "usage": {},
                    },
                },
            },
            {
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "thinking", "thinking": ""},
                },
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "thinking_delta", "thinking": "Let me think..."},
                },
            },
            {
                "content": {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {"type": "text", "text": ""},
                },
            },
            {
                "content": {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "text_delta", "text": "Here's my answer."},
                },
            },
        ]

        result = merger._rebuild_anthropic_response("req_789", chunks, {})

        assert len(result["body"]["content"]) == 2
        assert result["body"]["content"][0]["type"] == "thinking"
        assert result["body"]["content"][0]["thinking"] == "Let me think..."
        assert result["body"]["content"][1]["type"] == "text"
        assert result["body"]["content"][1]["text"] == "Here's my answer."


class TestRebuildOpenAIResponse:
    """Test rebuilding OpenAI API response from chunks."""

    def test_rebuild_basic_text_response(self, tmp_path: Path) -> None:
        """Test rebuilding a basic OpenAI text response."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "timestamp": "2025-01-01T12:00:00Z",
                "content": {
                    "id": "chatcmpl-123",
                    "model": "gpt-4",
                    "created": 1704110400,
                    "choices": [{"index": 0, "delta": {"role": "assistant"}}],
                },
            },
            {
                "content": {
                    "choices": [{"index": 0, "delta": {"content": "Hello "}}],
                },
            },
            {
                "content": {
                    "choices": [{"index": 0, "delta": {"content": "World!"}}],
                },
            },
            {
                "content": {
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "total_tokens": 15,
                    },
                },
            },
        ]

        result = merger._rebuild_openai_response("req_123", chunks, {})

        assert result["type"] == "response"
        assert result["request_id"] == "req_123"
        assert result["status_code"] == 200
        assert result["body"]["id"] == "chatcmpl-123"
        assert result["body"]["model"] == "gpt-4"
        assert result["body"]["created"] == 1704110400
        assert len(result["body"]["choices"]) == 1
        assert result["body"]["choices"][0]["message"]["role"] == "assistant"
        assert result["body"]["choices"][0]["message"]["content"] == "Hello World!"
        assert result["body"]["choices"][0]["finish_reason"] == "stop"
        assert result["body"]["usage"]["total_tokens"] == 15

    def test_rebuild_response_with_tool_calls(self, tmp_path: Path) -> None:
        """Test rebuilding OpenAI response with tool calls."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "content": {
                    "id": "chatcmpl-456",
                    "model": "gpt-4",
                    "choices": [{"index": 0, "delta": {"role": "assistant"}}],
                },
            },
            {
                "content": {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_abc",
                                        "type": "function",
                                        "function": {"name": "get_weather", "arguments": ""},
                                    }
                                ]
                            },
                        }
                    ],
                },
            },
            {
                "content": {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [{"index": 0, "function": {"arguments": '{"loc'}}]
                            },
                        }
                    ],
                },
            },
            {
                "content": {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": 'ation": "Tokyo"}'}}
                                ]
                            },
                        }
                    ],
                },
            },
            {
                "content": {
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                },
            },
        ]

        result = merger._rebuild_openai_response("req_456", chunks, {})

        assert len(result["body"]["choices"]) == 1
        message = result["body"]["choices"][0]["message"]
        assert "tool_calls" in message
        assert len(message["tool_calls"]) == 1
        assert message["tool_calls"][0]["id"] == "call_abc"
        assert message["tool_calls"][0]["function"]["name"] == "get_weather"
        assert message["tool_calls"][0]["function"]["arguments"] == '{"location": "Tokyo"}'
        assert result["body"]["choices"][0]["finish_reason"] == "tool_calls"

    def test_rebuild_with_multiple_choices(self, tmp_path: Path) -> None:
        """Test rebuilding OpenAI response with multiple choices."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "content": {
                    "id": "chatcmpl-789",
                    "model": "gpt-4",
                    "choices": [
                        {"index": 0, "delta": {"role": "assistant"}},
                        {"index": 1, "delta": {"role": "assistant"}},
                    ],
                },
            },
            {
                "content": {
                    "choices": [
                        {"index": 0, "delta": {"content": "First"}},
                        {"index": 1, "delta": {"content": "Second"}},
                    ],
                },
            },
            {
                "content": {
                    "choices": [
                        {"index": 0, "finish_reason": "stop"},
                        {"index": 1, "finish_reason": "stop"},
                    ],
                },
            },
        ]

        result = merger._rebuild_openai_response("req_789", chunks, {})

        assert len(result["body"]["choices"]) == 2
        assert result["body"]["choices"][0]["message"]["content"] == "First"
        assert result["body"]["choices"][1]["message"]["content"] == "Second"

    def test_rebuild_with_none_tool_calls_in_delta(self, tmp_path: Path) -> None:
        """Test handling delta.tool_calls=None (common in reasoning models)."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "timestamp": "2025-01-01T12:00:00Z",
                "content": {
                    "id": "chatcmpl-001",
                    "model": "deepseek-r1",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": None, "tool_calls": None},
                        }
                    ],
                },
            },
            {
                "content": {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "reasoning_content": "Let me think...",
                                "content": None,
                                "tool_calls": None,
                            },
                        }
                    ],
                },
            },
            {
                "content": {
                    "choices": [{"index": 0, "delta": {"content": "Hello!", "tool_calls": None}}],
                },
            },
            {
                "content": {
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            },
        ]

        result = merger._rebuild_openai_response("req_001", chunks, {})

        assert result["type"] == "response"
        assert result["body"]["choices"][0]["message"]["content"] == "Hello!"


class TestRebuildOpenAIResponsesResponse:
    """Test rebuilding OpenAI Responses API response from streaming events."""

    def test_rebuild_basic_text_response(self, tmp_path: Path) -> None:
        """Test rebuilding a basic Responses API text response."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "timestamp": "2025-01-01T12:00:00Z",
                "content": {
                    "type": "response.created",
                    "response": {
                        "id": "resp_123",
                        "object": "response",
                        "created_at": 1757432000,
                        "status": "in_progress",
                        "model": "gpt-5-mini",
                    },
                },
            },
            {
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "id": "msg_1",
                        "role": "assistant",
                        "status": "in_progress",
                        "content": [],
                    },
                }
            },
            {
                "content": {
                    "type": "response.content_part.added",
                    "item_id": "msg_1",
                    "output_index": 0,
                    "content_index": 0,
                    "part": {"type": "output_text", "text": "", "annotations": []},
                }
            },
            {
                "content": {
                    "type": "response.output_text.delta",
                    "item_id": "msg_1",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "Hello ",
                }
            },
            {
                "content": {
                    "type": "response.output_text.delta",
                    "item_id": "msg_1",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "World!",
                }
            },
            {
                "content": {
                    "type": "response.output_item.done",
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "id": "msg_1",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": "Hello World!", "annotations": []}
                        ],
                    },
                }
            },
            {
                "content": {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_123",
                        "object": "response",
                        "status": "completed",
                        "model": "gpt-5-mini",
                        "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    },
                }
            },
        ]

        result = merger._rebuild_openai_responses_response("req_123", chunks, {})

        assert result["type"] == "response"
        assert result["request_id"] == "req_123"
        assert result["status_code"] == 200
        assert result["body"]["object"] == "response"
        assert result["body"]["id"] == "resp_123"
        assert result["body"]["model"] == "gpt-5-mini"
        assert result["body"]["status"] == "completed"
        assert len(result["body"]["output"]) == 1
        message = result["body"]["output"][0]
        assert message["type"] == "message"
        assert message["role"] == "assistant"
        assert message["content"][0]["type"] == "output_text"
        assert message["content"][0]["text"] == "Hello World!"
        assert result["body"]["usage"]["total_tokens"] == 15
        assert result["timestamp"] == "2025-01-01T12:00:00Z"

    def test_rebuild_response_with_function_call(self, tmp_path: Path) -> None:
        """Test rebuilding a Responses API response containing a function call."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "content": {
                    "type": "response.created",
                    "response": {
                        "id": "resp_456",
                        "object": "response",
                        "status": "in_progress",
                        "model": "gpt-5-mini",
                    },
                },
            },
            {
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_abc",
                        "name": "get_weather",
                        "arguments": "",
                    },
                }
            },
            {
                "content": {
                    "type": "response.function_call_arguments.delta",
                    "item_id": "fc_1",
                    "output_index": 0,
                    "delta": '{"city"',
                }
            },
            {
                "content": {
                    "type": "response.function_call_arguments.delta",
                    "item_id": "fc_1",
                    "output_index": 0,
                    "delta": ': "Tokyo"}',
                }
            },
            {
                "content": {
                    "type": "response.output_item.done",
                    "output_index": 0,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_abc",
                        "name": "get_weather",
                        "arguments": '{"city": "Tokyo"}',
                        "status": "completed",
                    },
                }
            },
            {
                "content": {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_456",
                        "status": "completed",
                        "usage": {"input_tokens": 20, "output_tokens": 8, "total_tokens": 28},
                    },
                }
            },
        ]

        result = merger._rebuild_openai_responses_response("req_456", chunks, {})

        assert len(result["body"]["output"]) == 1
        function_call = result["body"]["output"][0]
        assert function_call["type"] == "function_call"
        assert function_call["call_id"] == "call_abc"
        assert function_call["name"] == "get_weather"
        assert function_call["arguments"] == '{"city": "Tokyo"}'
        assert result["body"]["usage"]["total_tokens"] == 28

    def test_rebuild_truncated_stream_from_deltas(self, tmp_path: Path) -> None:
        """Test reconstruction when the stream ends without item.done/completed events."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "content": {
                    "type": "response.created",
                    "response": {
                        "id": "resp_789",
                        "object": "response",
                        "status": "in_progress",
                        "model": "gpt-5-mini",
                    },
                },
            },
            {
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "id": "msg_1",
                        "role": "assistant",
                        "status": "in_progress",
                        "content": [],
                    },
                }
            },
            {
                "content": {
                    "type": "response.output_text.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "Partial ",
                }
            },
            {
                "content": {
                    "type": "response.output_text.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "answer",
                }
            },
        ]

        result = merger._rebuild_openai_responses_response("req_789", chunks, {})

        message = result["body"]["output"][0]
        assert message["type"] == "message"
        assert message["content"][0]["text"] == "Partial answer"
        # No terminal event observed, status stays as the last known value
        assert result["body"]["status"] == "in_progress"

    def test_rebuild_multiple_output_items_preserves_order(self, tmp_path: Path) -> None:
        """Test that reasoning, message, and function_call items keep output order."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "status_code": 200,
                "content": {
                    "type": "response.created",
                    "response": {"id": "resp_000", "object": "response", "status": "in_progress"},
                },
            },
            {
                "content": {
                    "type": "response.output_item.done",
                    "output_index": 0,
                    "item": {"type": "reasoning", "id": "rs_1", "summary": []},
                }
            },
            {
                "content": {
                    "type": "response.output_item.done",
                    "output_index": 1,
                    "item": {
                        "type": "message",
                        "id": "msg_1",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": "Hi there"}],
                    },
                }
            },
            {
                "content": {
                    "type": "response.output_item.done",
                    "output_index": 2,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_1",
                        "name": "noop",
                        "arguments": "{}",
                    },
                }
            },
        ]

        result = merger._rebuild_openai_responses_response("req_000", chunks, {})

        output = result["body"]["output"]
        assert len(output) == 3
        assert output[0]["type"] == "reasoning"
        assert output[1]["type"] == "message"
        assert output[1]["content"][0]["text"] == "Hi there"
        assert output[2]["type"] == "function_call"
        assert output[2]["call_id"] == "call_1"

    def test_rebuild_function_call_arguments_from_deltas_only(self, tmp_path: Path) -> None:
        """Test argument accumulation when arguments.done is missing (truncated)."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_1",
                        "name": "get_weather",
                        "arguments": "",
                    },
                }
            },
            {
                "content": {
                    "type": "response.function_call_arguments.delta",
                    "output_index": 0,
                    "delta": '{"city": ',
                }
            },
            {
                "content": {
                    "type": "response.function_call_arguments.delta",
                    "output_index": 0,
                    "delta": '"SF"}',
                }
            },
        ]

        result = merger._rebuild_openai_responses_response("req_trunc", chunks, {})

        function_call = result["body"]["output"][0]
        assert function_call["arguments"] == '{"city": "SF"}'

    def test_rebuild_refusal_from_deltas(self, tmp_path: Path) -> None:
        """Test rebuilding a refusal message from response.refusal.delta events."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "id": "msg_1",
                        "role": "assistant",
                        "status": "in_progress",
                        "content": [],
                    },
                }
            },
            {
                "content": {
                    "type": "response.content_part.added",
                    "output_index": 0,
                    "content_index": 0,
                    "part": {"type": "refusal", "refusal": "", "annotations": []},
                }
            },
            {
                "content": {
                    "type": "response.refusal.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "I cannot help ",
                }
            },
            {
                "content": {
                    "type": "response.refusal.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "with that request.",
                }
            },
        ]

        result = merger._rebuild_openai_responses_response("req_refusal", chunks, {})

        message = result["body"]["output"][0]
        assert message["type"] == "message"
        part = message["content"][0]
        assert part["type"] == "refusal"
        assert part["refusal"] == "I cannot help with that request."

    def test_rebuild_refusal_done_replaces_deltas(self, tmp_path: Path) -> None:
        """Test that response.refusal.done is authoritative over accumulated deltas."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        chunks = [
            {
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "id": "msg_1",
                        "role": "assistant",
                        "status": "in_progress",
                        "content": [{"type": "refusal", "refusal": "", "annotations": []}],
                    },
                }
            },
            {
                "content": {
                    "type": "response.refusal.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "Partial...",
                }
            },
            {
                "content": {
                    "type": "response.refusal.done",
                    "output_index": 0,
                    "content_index": 0,
                    "refusal": "Full refusal text.",
                }
            },
        ]

        result = merger._rebuild_openai_responses_response("req_refusal", chunks, {})

        part = result["body"]["output"][0]["content"][0]
        assert part["refusal"] == "Full refusal text."


class TestStreamMergerIntegration:
    """Integration tests for the full merge workflow with new output format."""

    def test_merge_anthropic_streaming_outputs_request_response_lines(self, tmp_path: Path) -> None:
        """Test that merge outputs separate request and response lines."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"

        request_id = "req_anthropic_123"
        timestamp = "2025-01-01T12:00:00Z"

        records = [
            {
                "type": "request",
                "id": request_id,
                "timestamp": timestamp,
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {"model": "claude-3-sonnet", "messages": []},
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 0,
                "content": {
                    "type": "message_start",
                    "message": {
                        "id": "msg_test",
                        "model": "claude-3-sonnet",
                        "role": "assistant",
                        "usage": {"input_tokens": 10},
                    },
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 1,
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 2,
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "Hello World!"},
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 3,
                "content": {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 5},
                },
            },
            {
                "type": "response_meta",
                "request_id": request_id,
                "status_code": 200,
                "total_latency_ms": 500,
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        merger = StreamMerger(input_file, output_file)
        stats = merger.merge()

        assert stats["streaming_requests"] == 1
        assert stats["total_chunks_processed"] == 4

        # Verify output has 2 lines: request and response
        with open(output_file, encoding="utf-8") as f:
            lines = f.readlines()

        assert len(lines) == 2

        # First line should be the original request
        request_line = json.loads(lines[0])
        assert request_line["type"] == "request"
        assert request_line["id"] == request_id

        # Second line should be the rebuilt response
        response_line = json.loads(lines[1])
        assert response_line["type"] == "response"
        assert response_line["request_id"] == request_id
        assert response_line["status_code"] == 200
        assert response_line["body"]["id"] == "msg_test"
        assert response_line["body"]["model"] == "claude-3-sonnet"
        assert response_line["body"]["content"][0]["text"] == "Hello World!"
        assert response_line["body"]["stop_reason"] == "end_turn"

    def test_merge_openai_streaming_outputs_request_response_lines(self, tmp_path: Path) -> None:
        """Test that merge outputs separate request and response lines for OpenAI."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"

        request_id = "req_openai_456"

        records = [
            {
                "type": "request",
                "id": request_id,
                "timestamp": "2025-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://api.openai.com/v1/chat/completions",
                "body": {"model": "gpt-4", "messages": [], "stream": True},
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 0,
                "content": {
                    "id": "chatcmpl-test",
                    "model": "gpt-4",
                    "choices": [{"index": 0, "delta": {"role": "assistant"}}],
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 1,
                "content": {
                    "choices": [{"index": 0, "delta": {"content": "Hello from GPT!"}}],
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 2,
                "content": {
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            },
            {
                "type": "response_meta",
                "request_id": request_id,
                "status_code": 200,
                "total_latency_ms": 300,
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        merger = StreamMerger(input_file, output_file)
        stats = merger.merge()

        assert stats["streaming_requests"] == 1

        with open(output_file, encoding="utf-8") as f:
            lines = f.readlines()

        assert len(lines) == 2

        request_line = json.loads(lines[0])
        assert request_line["type"] == "request"
        assert request_line["id"] == request_id

        response_line = json.loads(lines[1])
        assert response_line["type"] == "response"
        assert response_line["body"]["id"] == "chatcmpl-test"
        assert response_line["body"]["choices"][0]["message"]["content"] == "Hello from GPT!"
        assert response_line["body"]["choices"][0]["finish_reason"] == "stop"

    def test_merge_openai_responses_streaming_outputs_request_response_lines(
        self, tmp_path: Path
    ) -> None:
        """Test that merge outputs request/response lines for the Responses API."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"

        request_id = "req_responses_789"

        records = [
            {
                "type": "request",
                "id": request_id,
                "timestamp": "2025-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://api.openai.com/v1/responses",
                "body": {
                    "model": "gpt-5-mini",
                    "instructions": "You are helpful.",
                    "input": "Say hi",
                    "stream": True,
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 0,
                "content": {
                    "type": "response.created",
                    "response": {
                        "id": "resp_test",
                        "object": "response",
                        "status": "in_progress",
                        "model": "gpt-5-mini",
                    },
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 1,
                "content": {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "id": "msg_test",
                        "role": "assistant",
                        "status": "in_progress",
                        "content": [],
                    },
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 2,
                "content": {
                    "type": "response.output_text.delta",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": "Hello from Responses!",
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 3,
                "content": {
                    "type": "response.output_item.done",
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "id": "msg_test",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "Hello from Responses!",
                                "annotations": [],
                            }
                        ],
                    },
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 4,
                "content": {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_test",
                        "status": "completed",
                        "usage": {"input_tokens": 12, "output_tokens": 6, "total_tokens": 18},
                    },
                },
            },
            {
                "type": "response_meta",
                "request_id": request_id,
                "status_code": 200,
                "total_latency_ms": 420,
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        merger = StreamMerger(input_file, output_file)
        stats = merger.merge()

        assert stats["streaming_requests"] == 1
        assert stats["total_chunks_processed"] == 5

        with open(output_file, encoding="utf-8") as f:
            lines = f.readlines()

        assert len(lines) == 2

        request_line = json.loads(lines[0])
        assert request_line["type"] == "request"
        assert request_line["id"] == request_id

        response_line = json.loads(lines[1])
        assert response_line["type"] == "response"
        assert response_line["request_id"] == request_id
        assert response_line["status_code"] == 200
        assert response_line["latency_ms"] == 420
        assert response_line["body"]["object"] == "response"
        assert response_line["body"]["id"] == "resp_test"
        assert response_line["body"]["status"] == "completed"
        assert response_line["body"]["output"][0]["type"] == "message"
        assert response_line["body"]["output"][0]["content"][0]["text"] == "Hello from Responses!"
        assert response_line["body"]["usage"]["total_tokens"] == 18

    def test_merge_gemini_sse_streaming_outputs_request_response_lines(
        self, tmp_path: Path
    ) -> None:
        """Test merging Gemini SSE streaming chunks including thoughts and tool calls."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"
        request_id = "req_gemini_sse"

        records = [
            {
                "type": "request",
                "id": request_id,
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse",
                "body": {
                    "contents": [{"role": "user", "parts": [{"text": "Check README"}]}],
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 0,
                "content": {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {
                                "role": "model",
                                "parts": [{"thought": True, "text": "Need to "}],
                            },
                        }
                    ],
                    "modelVersion": "gemini-2.5-pro",
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 1,
                "content": {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"thought": True, "text": "read file."},
                                    {"thought": True, "text": "", "thoughtSignature": "sig-t1"},
                                    {"text": "Let me "},
                                ],
                            },
                        }
                    ],
                },
            },
            {
                "type": "response_chunk",
                "request_id": request_id,
                "status_code": 200,
                "chunk_index": 2,
                "content": {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"text": "check that."},
                                    {
                                        "functionCall": {
                                            "id": "call_1",
                                            "name": "read_file",
                                            "args": {"path": "README.md"},
                                        },
                                        "thoughtSignature": "sig-fc1",
                                    },
                                ],
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 50,
                        "candidatesTokenCount": 20,
                        "thoughtsTokenCount": 15,
                        "totalTokenCount": 85,
                    },
                    "modelVersion": "gemini-2.5-pro",
                },
            },
            {
                "type": "response_meta",
                "request_id": request_id,
                "status_code": 200,
                "total_latency_ms": 640,
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        merger = StreamMerger(input_file, output_file)
        stats = merger.merge()

        assert stats["streaming_requests"] == 1
        assert stats["total_chunks_processed"] == 3

        with open(output_file, encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]

        assert len(lines) == 2
        resp_body = lines[1]["body"]
        assert resp_body["modelVersion"] == "gemini-2.5-pro"
        assert resp_body["usageMetadata"]["totalTokenCount"] == 85
        assert resp_body["candidates"][0]["finishReason"] == "STOP"
        parts = resp_body["candidates"][0]["content"]["parts"]
        assert parts == [
            {"thought": True, "text": "Need to read file.", "thoughtSignature": "sig-t1"},
            {"text": "Let me check that."},
            {
                "functionCall": {
                    "id": "call_1",
                    "name": "read_file",
                    "args": {"path": "README.md"},
                },
                "thoughtSignature": "sig-fc1",
            },
        ]

    def test_merge_gemini_json_array_streaming(self, tmp_path: Path) -> None:
        """Test merging non-SSE Gemini JSON-array streaming response into a single dict."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"
        request_id = "req_gemini_array"

        records = [
            {
                "type": "request",
                "id": request_id,
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent",
                "body": {"contents": [{"role": "user", "parts": [{"text": "Hi"}]}]},
            },
            {
                "type": "response",
                "request_id": request_id,
                "status_code": 200,
                "latency_ms": 210,
                "body": [
                    {
                        "candidates": [
                            {
                                "index": 0,
                                "content": {
                                    "role": "model",
                                    "parts": [{"text": "Hello "}],
                                },
                            }
                        ]
                    },
                    {
                        "candidates": [
                            {
                                "index": 0,
                                "content": {"role": "model", "parts": [{"text": "there!"}]},
                                "finishReason": "STOP",
                            }
                        ],
                        "usageMetadata": {
                            "promptTokenCount": 4,
                            "candidatesTokenCount": 2,
                            "totalTokenCount": 6,
                        },
                        "modelVersion": "gemini-2.5-flash",
                    },
                ],
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        merger = StreamMerger(input_file, output_file)
        stats = merger.merge()
        assert stats["non_streaming_requests"] == 1

        with open(output_file, encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]

        body = lines[1]["body"]
        assert isinstance(body, dict)
        assert body["candidates"][0]["content"]["parts"] == [{"text": "Hello there!"}]
        assert body["candidates"][0]["finishReason"] == "STOP"
        assert body["usageMetadata"]["totalTokenCount"] == 6

    def test_merge_gemini_error_array_preserved_verbatim(self, tmp_path: Path) -> None:
        """Test that Gemini error arrays are not collapsed by the Gemini array merger."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"
        request_id = "req_gemini_err"
        err_body = [{"error": {"code": 400, "message": "Invalid argument"}}]

        records = [
            {
                "type": "request",
                "id": request_id,
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent",
                "body": {"contents": []},
            },
            {
                "type": "response",
                "request_id": request_id,
                "status_code": 400,
                "latency_ms": 50,
                "body": err_body,
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        StreamMerger(input_file, output_file).merge()
        with open(output_file, encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]
        assert lines[1]["body"] == err_body

    def test_merge_gemini_mixed_candidates_and_error_array_preserves_error(
        self, tmp_path: Path
    ) -> None:
        """Test that mixed Gemini candidate + error JSON arrays preserve the trailing error."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"
        request_id = "req_gemini_mixed_err"
        stream_error = {
            "code": 503,
            "message": "Service unavailable",
            "status": "UNAVAILABLE",
        }

        records = [
            {
                "type": "request",
                "id": request_id,
                "timestamp": "2026-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent",
                "body": {"contents": [{"role": "user", "parts": [{"text": "Hi"}]}]},
            },
            {
                "type": "response",
                "request_id": request_id,
                "status_code": 200,
                "latency_ms": 180,
                "body": [
                    {
                        "candidates": [
                            {
                                "index": 0,
                                "content": {
                                    "role": "model",
                                    "parts": [{"text": "Partial output"}],
                                },
                            }
                        ]
                    },
                    {"error": stream_error},
                ],
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        StreamMerger(input_file, output_file).merge()
        with open(output_file, encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]

        body = lines[1]["body"]
        assert body["candidates"][0]["content"]["parts"] == [{"text": "Partial output"}]
        assert body["error"] == stream_error

    def test_merge_non_streaming_preserves_original_response(self, tmp_path: Path) -> None:
        """Test that non-streaming responses are preserved as-is."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"

        request_id = "req_non_stream"
        original_response = {
            "type": "response",
            "request_id": request_id,
            "status_code": 200,
            "latency_ms": 250,
            "body": {
                "id": "msg_original",
                "content": [{"type": "text", "text": "Original response"}],
            },
        }

        records = [
            {
                "type": "request",
                "id": request_id,
                "timestamp": "2025-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "body": {"model": "claude-3-sonnet", "messages": []},
            },
            original_response,
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        merger = StreamMerger(input_file, output_file)
        stats = merger.merge()

        assert stats["non_streaming_requests"] == 1

        with open(output_file, encoding="utf-8") as f:
            lines = f.readlines()

        assert len(lines) == 2

        request_line = json.loads(lines[0])
        assert request_line["type"] == "request"

        response_line = json.loads(lines[1])
        assert response_line == original_response

    def test_merge_mixed_requests_maintains_order(self, tmp_path: Path) -> None:
        """Test that mixed streaming/non-streaming requests maintain order."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"

        records = [
            # First: streaming request
            {
                "type": "request",
                "id": "stream_req",
                "timestamp": "2025-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
            },
            {
                "type": "response_chunk",
                "request_id": "stream_req",
                "status_code": 200,
                "chunk_index": 0,
                "content": {
                    "type": "message_start",
                    "message": {"id": "msg_1", "model": "claude", "role": "assistant"},
                },
            },
            {
                "type": "response_chunk",
                "request_id": "stream_req",
                "status_code": 200,
                "chunk_index": 1,
                "content": {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            },
            {
                "type": "response_chunk",
                "request_id": "stream_req",
                "status_code": 200,
                "chunk_index": 2,
                "content": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "Streamed"},
                },
            },
            {
                "type": "response_meta",
                "request_id": "stream_req",
                "status_code": 200,
                "total_latency_ms": 100,
            },
            # Second: non-streaming request
            {
                "type": "request",
                "id": "non_stream_req",
                "timestamp": "2025-01-01T12:01:00Z",
                "method": "POST",
                "url": "https://api.openai.com/v1/chat/completions",
            },
            {
                "type": "response",
                "request_id": "non_stream_req",
                "status_code": 200,
                "latency_ms": 150,
                "body": {"choices": [{"message": {"content": "Non-streamed"}}]},
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        merger = StreamMerger(input_file, output_file)
        stats = merger.merge()

        assert stats["streaming_requests"] == 1
        assert stats["non_streaming_requests"] == 1
        assert stats["total_requests"] == 2

        with open(output_file, encoding="utf-8") as f:
            lines = f.readlines()

        # Should have 4 lines: req1, resp1, req2, resp2
        assert len(lines) == 4

        # Verify order
        line0 = json.loads(lines[0])
        assert line0["type"] == "request"
        assert line0["id"] == "stream_req"

        line1 = json.loads(lines[1])
        assert line1["type"] == "response"
        assert line1["request_id"] == "stream_req"
        assert line1["body"]["content"][0]["text"] == "Streamed"

        line2 = json.loads(lines[2])
        assert line2["type"] == "request"
        assert line2["id"] == "non_stream_req"

        line3 = json.loads(lines[3])
        assert line3["type"] == "response"
        assert line3["request_id"] == "non_stream_req"

    def test_merge_incomplete_request_outputs_only_request(self, tmp_path: Path) -> None:
        """Test that incomplete requests only output the request line."""
        input_file = tmp_path / "input.jsonl"
        output_file = tmp_path / "output.jsonl"

        records = [
            {
                "type": "request",
                "id": "orphan_request",
                "timestamp": "2025-01-01T12:00:00Z",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
            },
        ]

        with open(input_file, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        merger = StreamMerger(input_file, output_file)
        stats = merger.merge()

        assert stats["incomplete_requests"] == 1

        with open(output_file, encoding="utf-8") as f:
            lines = f.readlines()

        # Should only have the request line
        assert len(lines) == 1
        line = json.loads(lines[0])
        assert line["type"] == "request"
        assert line["id"] == "orphan_request"


class TestParseTimestamp:
    """Test timestamp parsing."""

    def test_parse_iso_format(self, tmp_path: Path) -> None:
        """Test parsing ISO format timestamp."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        result = merger._parse_timestamp("2025-01-15T10:30:00")
        assert result.year == 2025
        assert result.month == 1
        assert result.day == 15
        assert result.hour == 10
        assert result.minute == 30

    def test_parse_iso_format_with_z(self, tmp_path: Path) -> None:
        """Test parsing ISO format timestamp with Z suffix."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        result = merger._parse_timestamp("2025-01-15T10:30:00Z")
        assert result.year == 2025
        assert result.hour == 10

    def test_parse_datetime_object(self, tmp_path: Path) -> None:
        """Test passing datetime object directly."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        dt = datetime(2025, 6, 15, 14, 30)
        result = merger._parse_timestamp(dt)
        assert result == dt

    def test_parse_invalid_fallback(self, tmp_path: Path) -> None:
        """Test fallback for invalid timestamp."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")

        result = merger._parse_timestamp("invalid")
        # Should return current time (approximately)
        assert isinstance(result, datetime)


class TestRebuildGeminiResponse:
    """Test rebuilding Gemini API responses and extracting Gemini fields."""

    def test_rebuild_multiple_candidates_and_truncated_stream(self, tmp_path: Path) -> None:
        """Test multi-candidate sorting and truncated stream reconstruction."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")
        chunks = [
            {
                "status_code": 200,
                "timestamp": "2026-01-01T12:00:00Z",
                "content": {
                    "candidates": [
                        {"index": 1, "content": {"role": "model", "parts": [{"text": "Cand1-A"}]}},
                        {"index": 0, "content": {"role": "model", "parts": [{"text": "Cand0-A"}]}},
                    ]
                },
            },
            {
                "status_code": 200,
                "content": {
                    "candidates": [
                        {"index": 1, "content": {"role": "model", "parts": [{"text": "B"}]}},
                        {"index": 0, "content": {"role": "model", "parts": [{"text": "B"}]}},
                    ]
                },
            },
        ]
        result = merger._rebuild_gemini_response("req_multi", chunks, {"total_latency_ms": 120})
        candidates = result["body"]["candidates"]
        assert [c["index"] for c in candidates] == [0, 1]
        assert candidates[0]["content"]["parts"] == [{"text": "Cand0-AB"}]
        assert candidates[1]["content"]["parts"] == [{"text": "Cand1-AB"}]

    def test_rebuild_cloudcode_pa_envelope_preserves_wrapper(self, tmp_path: Path) -> None:
        """Test Cloud Code Assist envelope reconstruction keeps outer response wrapper."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")
        chunks = [
            {
                "status_code": 200,
                "timestamp": "2026-01-01T12:00:00Z",
                "content": {
                    "response": {
                        "candidates": [
                            {"index": 0, "content": {"role": "model", "parts": [{"text": "Hi "}]}}
                        ],
                        "modelVersion": "gemini-2.5-pro",
                    },
                    "traceId": "trace-xyz",
                },
            },
            {
                "status_code": 200,
                "content": {
                    "response": {
                        "candidates": [
                            {
                                "index": 0,
                                "content": {
                                    "role": "model",
                                    "parts": [
                                        {"text": "user"},
                                        {"functionCall": {"name": "bash", "args": {"cmd": "ls"}}},
                                    ],
                                },
                                "finishReason": "STOP",
                            }
                        ],
                        "usageMetadata": {
                            "promptTokenCount": 10,
                            "candidatesTokenCount": 5,
                            "totalTokenCount": 15,
                        },
                    },
                    "traceId": "trace-xyz",
                },
            },
        ]

        result = merger._rebuild_gemini_response("req_cca", chunks, {"total_latency_ms": 300})
        body = result["body"]
        assert body["traceId"] == "trace-xyz"
        assert body["response"]["modelVersion"] == "gemini-2.5-pro"
        assert body["response"]["candidates"][0]["content"]["parts"] == [
            {"text": "Hi user"},
            {"functionCall": {"name": "bash", "args": {"cmd": "ls"}}},
        ]
        assert body["response"]["usageMetadata"]["totalTokenCount"] == 15

    def test_extract_gemini_tool_calls_from_chunks_and_body(self, tmp_path: Path) -> None:
        """Test Gemini tool call extraction for chunks, bodies, and chunk lists."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")
        chunks = [
            {
                "content": {
                    "response": {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "functionCall": {
                                                "id": "fc_1",
                                                "name": "read",
                                                "args": {"file": "a.py"},
                                            }
                                        },
                                        {
                                            "functionCall": {
                                                "name": "write",
                                                "args": {"file": "b.py"},
                                            }
                                        },
                                    ]
                                }
                            }
                        ]
                    }
                }
            }
        ]
        calls = merger._extract_tool_calls_from_chunks(chunks)
        assert [(c.id, c.name, c.input) for c in calls] == [
            ("fc_1", "read", {"file": "a.py"}),
            ("", "write", {"file": "b.py"}),
        ]

        body_calls = merger._extract_tool_calls_from_body(chunks[0]["content"])
        assert [(c.id, c.name, c.input) for c in body_calls] == [
            ("fc_1", "read", {"file": "a.py"}),
            ("", "write", {"file": "b.py"}),
        ]

    def test_rebuild_gemini_stream_preserves_trailing_error(self, tmp_path: Path) -> None:
        """Test that SSE Gemini streams preserve trailing error payloads for direct & wrapped."""
        merger = StreamMerger(tmp_path / "in.jsonl", tmp_path / "out.jsonl")
        err = {"code": 500, "message": "Internal error"}

        direct_chunks = [
            {
                "status_code": 200,
                "timestamp": "2026-01-01T12:00:00Z",
                "content": {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {"role": "model", "parts": [{"text": "Start "}]},
                        }
                    ]
                },
            },
            {
                "status_code": 200,
                "content": {"error": err},
            },
        ]
        direct_resp = merger._rebuild_gemini_response("req_dir_err", direct_chunks, {})
        assert direct_resp["body"]["candidates"][0]["content"]["parts"] == [{"text": "Start "}]
        assert direct_resp["body"]["error"] == err

        wrapped_chunks = [
            {
                "status_code": 200,
                "timestamp": "2026-01-01T12:00:00Z",
                "content": {
                    "response": {
                        "candidates": [
                            {
                                "index": 0,
                                "content": {"role": "model", "parts": [{"text": "Wrapped "}]},
                            }
                        ]
                    },
                    "traceId": "t1",
                },
            },
            {
                "status_code": 200,
                "content": {"error": err},
            },
        ]
        wrapped_resp = merger._rebuild_gemini_response("req_wrap_err", wrapped_chunks, {})
        assert wrapped_resp["body"]["traceId"] == "t1"
        assert wrapped_resp["body"]["error"] == err
        assert wrapped_resp["body"]["response"]["candidates"][0]["content"]["parts"] == [
            {"text": "Wrapped "}
        ]
