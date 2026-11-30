# Hermes Agent Plugin (`llm-inspector`)

Native observability plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent) that records sanitized LLM API requests/responses via Hermes Observer Hooks into a plugin-owned SQLite database and renders a three-column inspection UI inside Hermes Desktop.

## Features

- **Zero-proxy capture**: Records every turn LLM request/response/error across Desktop, Telegram/Discord gateway, cron, and CLI sessions using Hermes Observer Hooks (`pre_api_request`, `post_api_request`, `api_request_error`, plus optional `pre_auxiliary_call` / `post_auxiliary_call`).
- **Non-blocking SQLite storage**: Hook callbacks perform zero I/O (in-memory pending buffer + bounded queue drained by a background writer thread with WAL mode and automatic pruning).
- **FastAPI backend**: Exposes `/api/plugins/llm-inspector/{health,sessions,requests,requests/{id},stats,data}`.
- **Native Desktop UI**: Three-column layout (Sessions → Requests → Chat / Raw JSON / Usage + TTFT) + 24h status bar token chip + live event invalidation (`plugin.llm-inspector.*`) with 5s polling fallback.

## Installation

### Remote install (Hermes CLI)

```bash
hermes plugins install chouzz/llm-interceptor#integrations/hermes/plugin
hermes plugins enable llm-inspector
```

Then open Hermes Desktop → **Capabilities → Plugins** and enable **LLM Inspector** (disabled by default via `defaultEnabled: false`).

### Local development (symlink)

```bash
./integrations/hermes/tools/install.sh link
hermes plugins enable llm-inspector
hermes plugins doctor ./integrations/hermes/plugin --ci
```

## Full-Prompt Study Mode (Un-truncated Payloads)

By default, Hermes truncates observer hook payloads at `50000` characters (`HERMES_PLUGIN_PAYLOAD_MAX_CHARS`). To inspect full system prompts and tool schemas inside Desktop without truncation, add to `~/.hermes/.env`:

```env
HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000
```

## Configuration

Configurable in Desktop (**Settings → Plugins → llm-inspector**) or `~/.hermes/config.yaml` under `plugins.entries.llm-inspector.settings`:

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
