from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from lli.cli import main
from lli.config import SessionConfig
from lli.resplit import resplit_jsonl


def _write_jsonl(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )


def test_resplit_jsonl_separates_claude_snapengine_and_responses_chains(tmp_path: Path) -> None:
    raw_log = tmp_path / "all_captured.jsonl"
    out_dir = tmp_path / "sessions"

    records: list[dict[str, object]] = [
        # Manual control frame should be ignored
        {"_meta_type": "session_start", "session_id": "manual_old"},
        # 1) Claude Code streaming request
        {
            "type": "request",
            "id": "req-claude-1",
            "timestamp": "2026-12-08T12:00:00+00:00",
            "method": "POST",
            "url": "https://api.anthropic.com/v1/messages",
            "headers": {"X-Claude-Code-Session-Id": "claude-uuid-1"},
            "body": {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "hi"}]},
        },
        # 2) SnapEngine conversation A turn 1
        {
            "type": "request",
            "id": "req-snap-a1",
            "timestamp": "2026-12-08T12:00:02+00:00",
            "method": "POST",
            "url": "https://snapengine.example.com/api/v2/chat/completions",
            "headers": {"User-Agent": "gw/JS 6.34.0", "X-snap-traceid": "t-a1"},
            "body": {"messages": [{"role": "user", "content": "task alpha"}]},
        },
        # 3) SnapEngine conversation B turn 1
        {
            "type": "request",
            "id": "req-snap-b1",
            "timestamp": "2026-12-08T12:00:03+00:00",
            "method": "POST",
            "url": "https://snapengine.example.com/api/v2/chat/completions",
            "headers": {"User-Agent": "gw/JS 6.34.0", "X-snap-traceid": "t-b1"},
            "body": {"messages": [{"role": "user", "content": "task beta"}]},
        },
        # Claude SSE chunks + meta
        {
            "type": "response_chunk",
            "request_id": "req-claude-1",
            "timestamp": "2026-12-08T12:00:04+00:00",
            "status_code": 200,
            "chunk_index": 0,
            "content": {
                "type": "message_start",
                "message": {"id": "msg_c1", "model": "claude-sonnet-4-5", "role": "assistant"},
            },
        },
        {
            "type": "response_chunk",
            "request_id": "req-claude-1",
            "timestamp": "2026-12-08T12:00:04+00:00",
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
            "request_id": "req-claude-1",
            "timestamp": "2026-12-08T12:00:04+00:00",
            "status_code": 200,
            "chunk_index": 2,
            "content": {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "hello"},
            },
        },
        {
            "type": "response_meta",
            "request_id": "req-claude-1",
            "total_latency_ms": 200.0,
            "status_code": 200,
            "total_chunks": 3,
        },
        # SnapEngine conversation A turn 2 (different X-snap-traceid!)
        {
            "type": "request",
            "id": "req-snap-a2",
            "timestamp": "2026-12-08T12:00:10+00:00",
            "method": "POST",
            "url": "https://snapengine.example.com/api/v2/chat/completions",
            "headers": {"User-Agent": "gw/JS 6.34.0", "X-snap-traceid": "t-a2"},
            "body": {
                "messages": [
                    {"role": "user", "content": "task alpha"},
                    {"role": "assistant", "content": "working on alpha"},
                    {"role": "user", "content": "step 2"},
                ]
            },
        },
        # OpenAI Responses turn 1 & response + turn 2 via previous_response_id
        {
            "type": "request",
            "id": "req-oai-r1",
            "timestamp": "2026-12-08T12:00:20+00:00",
            "method": "POST",
            "url": "https://api.openai.com/v1/responses",
            "headers": {"User-Agent": "codex/1.0"},
            "body": {"input": [{"role": "user", "content": "run check"}]},
        },
        {
            "type": "response",
            "request_id": "req-oai-r1",
            "timestamp": "2026-12-08T12:00:21+00:00",
            "status_code": 200,
            "latency_ms": 150.0,
            "body": {"id": "resp_chain_1", "object": "response", "output": []},
        },
        {
            "type": "request",
            "id": "req-oai-r2",
            "timestamp": "2026-12-08T12:00:25+00:00",
            "method": "POST",
            "url": "https://api.openai.com/v1/responses",
            "headers": {"User-Agent": "codex/1.0"},
            "body": {"previous_response_id": "resp_chain_1", "input": "next step"},
        },
    ]
    _write_jsonl(raw_log, records)

    stats = resplit_jsonl(
        raw_log,
        out_dir,
        session_config=SessionConfig(fallback="conversation_prefix"),
    )

    assert stats["total_requests"] == 6
    assert stats["sessions_created"] == 4
    assert stats["request_files"] == 6
    assert stats["response_files"] == 2
    assert stats["ignored_requests"] == 0

    by_rule: dict[str, Path] = {}
    for sid in stats["session_ids"]:
        sdir = out_dir / sid
        meta = json.loads((sdir / "session_meta.json").read_text(encoding="utf-8"))
        assert meta["status"] == "closed"
        assert meta["capture_mode"] == "resplit"
        by_rule.setdefault(f"{meta['agent']}:{len(list(sdir.glob('*_request_*.json')))}", sdir)

    assert "claude-code:1" in by_rule
    assert "gw:2" in by_rule
    assert "gw:1" in by_rule
    assert "codex:2" in by_rule

    claude_resp = json.loads(
        next(by_rule["claude-code:1"].glob("001_response_*.json")).read_text(encoding="utf-8")
    )
    assert claude_resp["body"]["content"][0]["text"] == "hello"


def test_resplit_cli_command(tmp_path: Path) -> None:
    raw_log = tmp_path / "raw.jsonl"
    out_dir = tmp_path / "out"
    _write_jsonl(
        raw_log,
        [
            {
                "type": "request",
                "id": "req-1",
                "timestamp": "2026-12-08T12:00:00+00:00",
                "method": "POST",
                "url": "https://api.anthropic.com/v1/messages",
                "headers": {"X-Custom-Agent": "sess-9"},
                "body": {"messages": [{"role": "user", "content": "hi"}]},
            }
        ],
    )

    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "resplit",
            "--input",
            str(raw_log),
            "--output-dir",
            str(out_dir),
            "--session-header",
            "my-agent:X-Custom-Agent",
        ],
    )
    assert result.exit_code == 0
    assert "Sessions Created" in result.output
    sdirs = [p for p in out_dir.iterdir() if p.is_dir()]
    assert len(sdirs) == 1
    meta = json.loads((sdirs[0] / "session_meta.json").read_text(encoding="utf-8"))
    assert meta["agent"] == "my-agent"
    assert meta["external_session_id"] == "sess-9"
