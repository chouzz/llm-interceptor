# Hermes Agent Plugin (`llm-interceptor`)

Native observability plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent) that records sanitized LLM API requests/responses via Hermes Observer Hooks into a plugin-owned SQLite database and renders a three-column inspection UI inside Hermes Desktop.

## Features

- **Zero-proxy capture**: Records every turn LLM request/response/error attempt across Desktop, Telegram/Discord gateway, cron, and CLI sessions using Hermes Observer Hooks (`pre_api_request`, `post_api_request`, `api_request_error`, plus optional `pre_auxiliary_call` / `post_auxiliary_call`).
- **Retry-preserving storage**: Keys attempts by `(api_request_id, retry_count)` so failed retries are preserved alongside the eventual successful attempt.
- **Non-blocking SQLite storage**: Hook callbacks perform zero I/O (in-memory pending buffer + bounded deque drained by a background writer thread with WAL mode, instant `atexit`/close flush, retry re-queueing, and automatic pruning).
- **FastAPI backend**: Exposes `/api/plugins/llm-interceptor/{health,diagnostics,sessions,requests,requests/{id},stats,data}` plus rotating `plugin.log` diagnostics (`pid`, `db_path`, `log_path`, `hook_counts`, `last_error`).
- **Native Desktop UI**: Three-column horizontal layout with collapsible panes (Sessions → Requests → Chat / System / Tools / Usage / Raw JSON) + in-UI Diagnostics panel + 24h status bar token chip + live event invalidation (`plugin.llm-interceptor.*`).

## Installation

### Remote install (Hermes CLI)

```bash
hermes plugins install chouzz/llm-interceptor#integrations/hermes/plugin --enable
```

If already installed previously, upgrade in place or reinstall cleanly via:

```bash
hermes plugins install chouzz/llm-interceptor#integrations/hermes/plugin --enable
hermes gateway restart
```

Then open Hermes Desktop → **Plugins** (or Sidebar → **LLM Interceptor**) to verify **LLM Interceptor** is enabled (`defaultEnabled: false`). Use the **Diag** button in the Sessions header to inspect resolved Windows/Linux SQLite/log paths, hook fire counts, and recent `plugin.log` lines.

### Local development (symlink)

```bash
./integrations/hermes/tools/install.sh link
hermes plugins enable llm-interceptor
hermes plugins doctor ./integrations/hermes/plugin --ci
```

## Full Tool Schema & Raw JSON Mode (Optional)

Out of the box (with Hermes's default settings), the plugin captures untruncated `System` prompts, `Chat` messages, and `assistant_message` responses via Hermes's direct observer passthroughs (`system_prompt`, `request_messages`, `assistant_message`).

However, Hermes truncates the outer `request` dict (including the full `tools` JSON schemas array) at `50000` characters (`HERMES_PLUGIN_PAYLOAD_MAX_CHARS`). If you also want complete **Tool Definitions (`Tools` tab)** and untruncated `Raw JSON` without Hermes's 50k cap, add to `~/.hermes/.env` (Windows: `%USERPROFILE%\.hermes\.env`) and restart Hermes:

```env
HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000
```

## Configuration

Configurable in Desktop (**Settings → Plugins → llm-interceptor**) or `~/.hermes/config.yaml` under `plugins.entries.llm-interceptor.settings`:

| Key | Default | Description |
|---|---|---|
| `retention_days` | `7` | Delete rows older than N days during background pruning |
| `max_rows` | `100000` | Maximum number of recent rows retained in SQLite |
| `record_auxiliary` | `false` | Record auxiliary LLM calls (`title_generation`, `compression`, etc.; restart backend after toggling) |
| `statusbar_chip` | `true` | Show 24h token usage summary chip in the Desktop status bar |

## Development & Testing

```bash
# Python unit tests
uv run --with pytest,fastapi,httpx pytest -q integrations/hermes/tests/

# Desktop bundle
cd integrations/hermes/desktop-src
npm install
npm run typecheck
npm run build
```
