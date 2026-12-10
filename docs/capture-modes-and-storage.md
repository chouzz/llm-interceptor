# Capture Modes & Storage

This guide covers how `lli watch` groups concurrent LLM requests into sessions, when to use legacy manual mode (`--manual`), how data is persisted in `lli.db`, and how to import, export, or re-split captures.

---

## 1. Auto Mode (Default in `lli watch`)

By default (`session.mode = "auto"`), `lli watch` handles concurrent requests from multiple tools or terminal tabs simultaneously and routes each request into its own logical session with ordered per-session sequence numbers (`001`, `002`, ...) assigned at request start.

### Session Resolution Priority

For every captured request, `SessionResolver` evaluates four layers in strict order before falling back:

| Priority | Mechanism | Details |
|---|---|---|
| **1** | **Custom & Built-in Rules** | Custom `[[session.rules]]` (and `--session-header` CLI flags, highest priority) are checked first, followed by built-in rules (`enable_builtin_rules = true`). First match wins. Built-in Claude Code rules check `X-Claude-Code-Session-Id` and extract session IDs from `metadata.user_id` (`session_<id>` or `"session_id": "<id>"`). Built-in Antigravity rules match `User-Agent: antigravity*` and check `request.sessionId`, `request.labels.root_cascade_id`, then `request.labels.trajectory_id` in order. |
| **2** | **Wildcard Header Detection** | When `enable_wildcard_header = true` (default), scans headers matching `^(?:x-)?(?:<prefix>-)?(?:session\|conversation\|thread)[-_]?id$` (e.g. `X-Cursor-Session-Id`, `session_id`, `conversation_id`, `X-Thread-Id`). Per-request trace/request IDs like `X-Request-Id` or `X-Trace-Id` are never matched. |
| **3** | **OpenAI Responses Chaining** | Tracks `id` on Responses API responses (`object == "response"`, `resp_*`, or `output` list) in an in-memory LRU cache (2,048 entries) and links follow-up requests carrying `previous_response_id` to the same session. |
| **4** | **Fallback Strategy** | Used when none of layers 1–3 match (`--fallback` or `session.fallback`). |

> **Masking safety:** If a rule or wildcard header extracts a session identifier from a header listed in `masking.sensitive_headers` (or a body path in `masking.sensitive_body_fields`), LLI hashes the raw value with SHA-256 before building `canonical_key` and masks the displayed `external_session_id`.

### Fallback Strategies (`session.fallback` / `--fallback`)

| Strategy | Behavior |
|---|---|
| `conversation_prefix` *(default)* | Hashes normalized non-system messages (`messages` for OpenAI/Anthropic, `input` for Responses, `contents` for Gemini) within `(host, user_agent_family)` buckets, ignoring volatile `<system-reminder>` tags and `cache_control` markers. Continues a session when the new request's messages extend an active conversation's prefix within `fallback_idle_seconds` (default `180`s). Non-chat requests without messages fall back to `idle_window`. |
| `idle_window` | Groups unmatched requests by `(host, user_agent_family)` and rolls over to a new session after `fallback_idle_seconds` (default `180`s) of inactivity with zero in-flight requests. |
| `unassigned` | Routes all unmatched requests into a single shared `fallback:unassigned` session. |
| `ignore` | Drops unmatched requests (unless `storage.capture_idle = true`, which stores them with `session_id = NULL`). |

### Auto Session Lifecycle & Reaping

- **Explicit sessions** (matched by custom/built-in rules or wildcard headers) stay `active` until inactive for `session.idle_timeout_seconds` (default `300`s; `0` disables reaping), at which point a background reaper marks them `closed`. If `lli watch` restarts, prior resumable explicit sessions in `lli.db` are reloaded so continuing the same external session ID appends cleanly (guarded across processes by file locks).
- **Fallback sessions** (`conversation_prefix` / `idle_window`) close and roll over after `session.fallback_idle_seconds` (default `180`s) with no in-flight requests.
- Pressing `Ctrl+C` marks remaining active sessions `closed` and flushes the background SQLite writer queue before exiting.

---

## 2. Legacy Manual Mode (`--manual`)

Use manual mode when you want strict start/stop boundaries controlled from the keyboard:

```bash
lli watch --manual
# or set [session] mode = "manual" in lli.toml / LLI_SESSION_MODE=manual
```

Manual watch mode uses a three-state machine:

| State | Behavior |
|---|---|
| `IDLE` | Proxy is listening, waiting for input. Press **`Enter`** to start a session (`session_YYYYMMDD_HHMMSS_<microseconds>`). Incoming traffic while `IDLE` is skipped unless `storage.capture_idle = true`. |
| `RECORDING` | Captures matching requests into the active session. Press **`Enter`** to stop and finalize, or **`Esc`** to cancel. |
| `PROCESSING` | On `Enter`, marks the session `completed` and recomputes session token/latency aggregates. On `Esc`, marks the session `cancelled` (hidden from the Web UI and visible session lists, while remaining stored in SQLite). |

---

## 3. One-Shot Capture (`lli run`)

`lli run` runs a single command behind an ephemeral loopback proxy (`127.0.0.1:0`), drains in-flight streaming responses up to `--drain-timeout` (default `15.0`s), and records the session (`source = "run"`, `capture_mode = "run"`) along with `label`, `command_json`, `exit_code`, `duration_ms`, `interrupted`, `proxy_port`, and `lli_version`.

---

## 4. SQLite Storage (`lli.db`)

All capture modes (`lli watch` auto/manual and `lli run`) write directly to a single SQLite database (`~/.lli/lli.db` by default, or `<output-dir>/lli.db` when `--output-dir` / `-o` is passed).

### Concurrency & Durability

- **WAL mode** (`PRAGMA journal_mode = WAL`) with `PRAGMA busy_timeout = 5000`, `PRAGMA foreign_keys = ON`, and `PRAGMA synchronous = NORMAL` on writes.
- Multiple `lli run` invocations, `lli watch`, and `lli serve` can read and write the same `lli.db` concurrently without file collisions.
- `auto_vacuum = INCREMENTAL` is configured when initializing a new database.

### Schema Overview (`SCHEMA_VERSION = 1`)

| Table | Purpose |
|---|---|
| `sessions` | One row per session: `id`, `source` (`watch`, `run`, `auto`, `import`), `capture_mode`, `status` (`active`, `closed`, `completed`, `recording`, `cancelled`), `canonical_key`, `external_session_id`, `agent`, `rule`, `match_source`, timestamps (`started_at`, `last_activity_at`, `ended_at`, `duration_ms`), aggregate counts (`request_count`, `failed_count`, `total_latency_ms`, `total_input_tokens`, `total_output_tokens`, `total_tokens`), `lli run` metadata (`label`, `command_json`, `exit_code`, `interrupted`, `proxy_port`, `lli_version`), and `note`. |
| `exchanges` | Lightweight per-request metadata for fast UI listing and stats: `id`, `session_id`, `sequence_num`, `sequence_id` (`001`, `002`, ...), `timestamp`, `response_timestamp`, `method`, `url`, `provider`, `model`, `response_model`, `status_code`, `latency_ms`, `is_streaming`, `has_response`, `chunk_count`, `error`, `system_prompt_key`, `tool_names_json`, normalized token columns (`input_tokens`, `output_tokens`, `total_tokens`, `cache_read_tokens`, `cache_write_tokens`), `client_session_id`, and `note`. |
| `exchange_payloads` | Split 1:1 from `exchanges` so list queries stay fast; stores full UTF-8 JSON `request_json` and `response_json` (`payload_encoding = 'json'`). |
| `raw_chunks` | Opt-in table storing individual SSE `response_chunk` JSON events (`exchange_id`, `chunk_index`, `timestamp`, `content_json`). Empty unless `--save-raw-chunks`, `storage.save_raw_chunks = true`, or `LLI_SAVE_RAW_CHUNKS=true` is enabled. |

### `capture_idle` Behavior

When `storage.capture_idle = true` (or `LLI_CAPTURE_IDLE=true`):

- In **manual mode**, requests arriving while in the `IDLE` state are persisted into `exchanges` / `exchange_payloads` with `session_id = NULL` (`sequence_num = 0`, `sequence_id = "000"`).
- In **auto mode** with `fallback = "ignore"`, unmatched requests are likewise persisted with `session_id = NULL`.
- When `capture_idle = false` (default), idle/ignored traffic is skipped.

---

## 5. Import, Export & Resplit

### Importing Legacy Session Directories (`lli import`)

Migrate legacy `session_*` JSON folders (from older versions of LLI or from `lli export` / `lli resplit`) into SQLite (`~/.lli/lli.db` by default):

```bash
lli import ./traces
lli import ./traces/session_20260825_071449_354825 --overwrite
```

- Recognizes `session_meta.json`, `run_meta.json`, `annotations.json`, `split_output/*.json`, and `{seq}_request_*.json` / `{seq}_response_*.json` files.
- Skips sessions whose `id` already exists in `lli.db` unless `--overwrite` is passed.

### Exporting a Session (`lli export`)

Export any SQLite session back to plain JSON files (`session_meta.json`, `run_meta.json` if from `lli run`, `annotations.json` if notes exist, and `{seq_id}_request_*.json` / `{seq_id}_response_*.json`):

```bash
lli export <session_id> -o ./exported_session
lli export <session_id> -o ./exported_session --overwrite
```

### Re-Splitting Legacy Global JSONL Files (`lli resplit`)

Re-process a legacy raw global capture (`all_captured_*.jsonl`) offline using the same `SessionResolver` rules, `previous_response_id` chaining, and `conversation_prefix` matching as automatic `lli watch`:

```bash
lli resplit --input ./traces/all_captured_20261208.jsonl --output-dir ./resplit_sessions
```

You can override resolution options with `--session-header`, `--fallback`, and `--idle-timeout`. Once split, load the generated session directories into `lli.db` for `lli serve` and `lli stats`:

```bash
lli import ./resplit_sessions
```
