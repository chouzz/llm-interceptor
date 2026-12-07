# LLM Interceptor (`llm-interceptor`)

Native LLM observability plugin for **Hermes Agent** and **Hermes Desktop**. It captures every LLM API request, response, streaming/token metric, tool call, thinking block, and retry/error attempt using Hermes Observer Hooks into a plugin-owned SQLite database, and renders a resizable three-column inspector inside Hermes Desktop.

## Features

- **Zero-proxy capture via Observer Hooks**: Records `pre_api_request`, `post_api_request`, `api_request_error`, and optional `pre_auxiliary_call` / `post_auxiliary_call` events across Desktop, CLI, cron, and gateway sessions (`defaultEnabled: false`).
- **Retry-preserving SQLite WAL storage**: Keys attempts by `(api_request_id, retry_count)` so failed/retried attempts remain inspectable alongside the final response, using a non-blocking in-memory queue flushed by a background writer thread.
- **Three-column Desktop inspector**:
  - **Sessions pane** (resizable & collapsible): Searches by session title or ID, displays platform/model/token/error summaries, and includes an inline **Diag** view for `plugin.log`, DB size, hook counters, and active payload cap.
  - **Requests pane** (resizable & collapsible): Shows per-session sequence numbers (`#1`, `#2`, ...), duration, status, token counts, auxiliary task badges, and the model's **last invoked tool name** with an instant hover/focus argument preview popover; supports automatic infinite scroll and remembers the selected request per session.
  - **Detail pane**: Inspects **Chat** (right-aligned `user` and emerald `tool` output bubbles with lossless pretty-printed JSON, left-aligned `assistant` bubbles with collapsible `Thinking`, `Tool Call`, and `Tool Result` cards, hover-only copy icons, and quick `↑ Top` / `↓ Bottom` scroll controls), **System**, **Tools**, **Usage**, and **Raw JSON** tabs.
- **24h Statusbar chip**: Summarizes 24h requests and input/output token counts in the Hermes Desktop status bar.

## Installation

### From the Hermes Plugin Catalog (once listed)

```bash
hermes plugins install llm-interceptor --enable
```

### Direct GitHub install

```bash
hermes plugins install chouzz/llm-interceptor#integrations/hermes/plugin --enable
hermes gateway restart
```

## Full Tool Schemas & Raw JSON Mode (Optional)

Out of the box, the plugin captures untruncated `System` prompts, `Chat` messages, and `assistant_message` responses via Hermes observer passthroughs (`system_prompt`, `request_messages`, `assistant_message`).

If you also want untruncated `Tools` schemas and full `Raw JSON` request/response payloads beyond Hermes's default `50000` character payload cap, set `HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000` in `~/.hermes/.env` (Windows: `%USERPROFILE%\.hermes\.env`) and restart Hermes.

## Configuration

Configurable in Hermes Desktop (**Settings -> Plugins -> llm-interceptor**) or `~/.hermes/config.yaml` under `plugins.entries.llm-interceptor.settings`:

| Key | Type | Default | Description |
|---|---|---|---|
| `retention_days` | `int` | `7` | Delete recorded rows older than N days during background pruning |
| `max_rows` | `int` | `100000` | Retain at most this many most recent request rows in SQLite |
| `record_auxiliary` | `bool` | `false` | Record auxiliary LLM calls (`title_generation`, `compression`, etc.) |
| `statusbar_chip` | `bool` | `true` | Show the 24h token usage summary chip in the Desktop status bar |

## Privacy & Security Disclosure

Before enabling `llm-interceptor`, please review what data it handles:

- **Local SQLite storage**: Stores captured LLM prompts, system instructions, tool calls/outputs, responses, token usage, and error payloads inside the plugin's own profile-scoped SQLite database (`data.db`) and writes diagnostic logs to `plugin.log` inside the Hermes plugin data directory (`plugins.plugin_storage.plugin_data_dir("llm-interceptor")`).
- **Sensitive key redaction**: Automatically redacts sensitive header/key fields (`api_key`, `authorization`, `proxy_authorization`, `cookie`, `set_cookie`, `*_api_key`) when serializing observer passthrough structures.
- **Read-only session title lookup**: When listing sessions in the local dashboard API, optionally reads session titles from Hermes's session store (`persistence_assembly.open_persistence_reader`) using read-only primary-key lookups (`get_title`).
- **Local dashboard endpoints**: Serves read/clear endpoints (`/health`, `/diagnostics`, `/sessions`, `/requests`, `/requests/{id}`, `/stats`, `/data`) strictly through the Hermes plugin host (`plugins.isolation: host`).
- **No external network calls or telemetry**: Makes zero outbound HTTP requests, runs no self-updater, and stores no external credentials.
- **Data deletion**: You can clear captured data per session via the **Clear** button in the Requests pane or wipe all plugin records via `DELETE /api/plugins/llm-interceptor/data`.
