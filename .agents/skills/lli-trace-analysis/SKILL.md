---
name: lli-trace-analysis
description: Analyze LLM traffic captures and agent traces produced by LLM Interceptor (lli). Use this skill whenever the user mentions lli, LLI traces, traces/ directories with session_* subdirectories, all_captured_*.jsonl, run_meta.json, captured LLM API traffic, or wants token usage / latency / tool-call statistics for AI agent runs, wants to compare how different coding agents (Claude Code, Codex, OpenCode, Cursor, Gemini CLI) behaved on the same task, wants to extract prompts/responses/tool calls from captured sessions, or wants to record an agent run with `lli run` to inspect what the agent actually sent to its LLM. Covers Anthropic Messages, OpenAI Chat Completions, OpenAI Responses, and Google Gemini (AI Studio, Vertex AI, Cloud Code Assist) capture formats, plus lli installation and capture setup when lli is not yet installed.
license: MIT
compatibility: opencode
---

# LLI Trace Analysis

Analyze (and optionally capture) LLM API traffic recorded by [LLM Interceptor](https://github.com/chouzz/llm-interceptor) (lli) — a proxy that sits between AI coding agents (Claude Code, Codex, OpenCode, ...) and their LLM APIs and stores every request/response pair in SQLite (`~/.lli/lli.db` by default, with optional export to plain JSON files).

## When to use this skill

- A `~/.lli/` directory or `traces/` directory contains `lli.db` (SQLite), OR legacy `session_*` folders / `NNN_request_*.json` / `NNN_response_*.json` pairs / `all_captured_*.jsonl` / `run_meta.json` / `session_meta.json`
- The user asks about token usage, latency, tool calls, models, prompts, or errors in captured agent traffic
- The user wants to compare agents (e.g. "how many tokens did claude vs codex burn on this task?")
- The user wants to record a new experiment: `lli run -- claude -p "..."` and then analyze it

## Prerequisites (load lazily — do not require upfront)

1. **Analyzing existing traces → zero dependencies.** Both SQLite (`lli.db`) and legacy JSON traces are supported by the bundled `scripts/lli_report.py` (Python 3.9+, standard library only — it never imports the `lli` package). This works even when lli is not installed, e.g. when a colleague sent you `lli.db` or a traces directory.
2. **Capturing new traffic → lli must be installed.** Check with `command -v lli`. If missing:
   ```bash
   uv tool install llm-interceptor   # or: pip install llm-interceptor
   ```
   - `lli run` (recommended for experiments) works out of the box: the mitmproxy CA at `~/.mitmproxy/mitmproxy-ca-cert.pem` is generated automatically on first proxy start, and CA trust is injected into the captured child process — **no system-wide certificate installation needed**.
   - Only `lli watch` (interactive continuous HTTPS capture) needs the CA installed system-wide; prefer `lli run` unless the user explicitly wants watch mode.

## Artifact layout

```
~/.lli/
└── lli.db                                    # SQLite database (WAL mode):
                                              #   sessions, exchanges, exchange_payloads,
                                              #   and optional raw_chunks (--save-raw-chunks)
```

- Legacy JSON directories can be imported into `~/.lli/lli.db` with `lli import ./traces`, and any SQLite session can be exported to classic JSON files (`session_meta.json`, `run_meta.json`, `001_request_*.json`, `001_response_*.json`) with `lli export <session_id> -o ./out`.
- `sessions.source == 'run'` (or `run_meta.json` in legacy directories) ⇒ this session came from `lli run` (`label`, `command_json`, `exit_code`). `label` is the natural key when comparing experiments.
- Request/response correlation: in SQLite, `exchanges` stores lightweight metadata (`id`, `session_id`, `sequence_id`, `model`, `provider`, `status_code`, `latency_ms`, `input_tokens`, `output_tokens`, `total_tokens`, `has_response`) and `exchange_payloads` holds `request_json` / `response_json` keyed by `exchange_id`. An exchange with `has_response = 0` is an **orphan request**.
- Default database path is `~/.lli/lli.db` across Linux/macOS/Windows; if the user gives a custom path or local `./traces/` directory, trust it.

## Core workflow

### Step 1 — Get the overview with the bundled script

```bash
python3 <skill-dir>/scripts/lli_report.py ~/.lli/                  # reads ~/.lli/lli.db (or pass ./traces)
python3 <skill-dir>/scripts/lli_report.py ~/.lli/lli.db --exchanges  # include per-exchange tables
python3 <skill-dir>/scripts/lli_report.py ~/.lli/lli.db --session ID # per-exchange detail for one session
python3 <skill-dir>/scripts/lli_report.py ~/.lli/ --format json      # machine-readable
```

It normalizes across all four API formats (Anthropic Messages, OpenAI Chat Completions, OpenAI Responses, and Google Gemini) and reports: model (from the request or Gemini URL/response), input/output/cache tokens, latency, tool-call names, stop reason, and failed/orphan requests. Prefer this over hand-written jq for anything aggregate — it encodes the canonical usage normalization from lli's own UI backend.

### Step 2 — Identify the API format before digging by hand

Same concepts, different JSON shapes per provider. Quick decision tree (request URL is the strongest signal):

- URL contains `/responses` **or** body has top-level `input` + `instructions`/`max_output_tokens` → **OpenAI Responses API**
- URL matches `:generateContent` / `:streamGenerateContent` (not `/openai/`) **or** body has `contents` / `systemInstruction` (or `request.contents` envelope) → **Google Gemini API**
- Body has `messages` AND a top-level `system` field → **Anthropic Messages**
- Body has `messages` with `role: "system"`/`"developer"` inside the array, or `tools[].function` wrappers → **OpenAI Chat Completions**
- Response body has `choices` → OpenAI Chat; `output` array + `status` → Responses; `content` array + `stop_reason` → Anthropic; `candidates` / `usageMetadata` (or `response.candidates` envelope) → Gemini

### Step 3 — Extract precise fields

Read `references/provider-formats.md` for the full per-format JSON path tables (tokens, tool calls, system prompts, stop reasons, streaming internals) with ready-made jq snippets. **Do not load whole request JSON payloads into context** — a single capture can carry the agent's entire system prompt (tens of KB). Use `sqlite3` / `json_extract` or export a session first:

```bash
sqlite3 ~/.lli/lli.db "SELECT id, label, request_count, total_tokens FROM sessions ORDER BY started_at DESC;"
sqlite3 ~/.lli/lli.db "SELECT e.sequence_id, json_extract(p.request_json, '$.body.model') FROM exchanges e JOIN exchange_payloads p ON p.exchange_id = e.id WHERE e.session_id = 'SESSION_ID';"
lli export SESSION_ID -o /tmp/exported && jq -c '{model: .body.model, tools: [.body.tools[]?.name]}' /tmp/exported/001_request_*.json
```

### Step 4 (optional) — Capture new experiments

```bash
lli run --label my-experiment -- claude -p "fix the failing test"
lli run --label codex-a -- codex exec "review src/"
```

- `lli` exits with the child's exit code → composes with scripts/CI
- After the run, the session lands in `~/.lli/lli.db`; analyze it with Step 1
- Batch-compare agents on the same tasks by giving each run a distinct `--label`
- To persist per-chunk SSE events into the `raw_chunks` table, pass `--save-raw-chunks` (off by default)

## Pitfalls (bit regularly — read once)

1. **Tool-call arguments type differs**: Anthropic `tool_use.input` and Gemini `functionCall.args` are already-parsed objects; OpenAI formats' `function.arguments` is a **JSON string** needing a second `json.loads`.
2. **Model location differs**: Standard Gemini REST requests omit `body.model` and encode the model in the request URL (`/models/{model}:generateContent`), whereas `cloudcode-pa.googleapis.com` envelopes put `model` at the top level and responses report `modelVersion`. Also, response model can differ from request model (e.g. provider upgrade mid-request).
3. **Streaming responses are reconstructions**: rebuilt bodies drop headers and `_session_id`; a truncated stream yields partial text. For per-chunk truth use `response_chunk` records in the raw JSONL — prefer `content.type` (Anthropic/Responses) or `candidates`/`usageMetadata` (Gemini) over `_event_type`.
4. **Masked ≠ safe**: `Authorization` / `x-api-key` / `x-goog-api-key` headers and `?key=` query params are masked, though header masking can retain key fragments after punctuation. Never republish them.
5. **Usage fields differ per format** (`input_tokens` vs `prompt_tokens` vs `promptTokenCount`, plus Gemini `thoughtsTokenCount` alongside `candidatesTokenCount`); never sum raw fields across formats — that's what `lli_report.py` normalizes.
6. **Non-LLI JSON**: the tool only captures known LLM API endpoints (Anthropic/OpenAI/Google/etc. + `--include` patterns). Other traffic is absent by design.

## Web UI alternative

If a human wants to browse sessions visually, `lli serve` (default http://127.0.0.1:48080) shows all sessions with search/filter. The UI reads the same files — mention it when the user seems to want interactive exploration rather than scripted analysis.
