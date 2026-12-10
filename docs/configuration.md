# Configuration

LLM Interceptor supports TOML/YAML configuration files, `LLI_*` environment variables, and per-invocation CLI flags. See [`lli.example.toml`](../lli.example.toml) for a commented template.

---

## 1. Config Discovery & Precedence

`load_config()` resolves settings in this priority order (later layers fill only what earlier layers didn't set; environment variables and CLI flags override config files):

1. **Explicit CLI flag**: `-c` / `--config <path>` (`.toml`, `.yaml`, or `.yml`)
2. **Current working directory**: `./lli.toml`, `./lli.yaml`, `./lli.yml` (first existing file wins)
3. **Unified LLI directory** (`~/.lli/`): `config.toml`, `config.yaml`, `config.yml`
4. **Legacy XDG user config directory** (`$XDG_CONFIG_HOME/lli/` or `~/.config/lli/`): `config.toml`, `config.yaml`, `config.yml`
5. **Environment variables (`LLI_*`)**: override loaded file values
6. **Built-in defaults**
7. **Command CLI flags**: override config for that run (note: in `lli watch`, `proxy.host` defaults to `127.0.0.1` unless `--lan` is passed, which sets `0.0.0.0`)

Inspect the resolved configuration at any time with:

```bash
lli config --show
lli -c ./custom.toml config --show
```

### Default Database Directory (`~/.lli/lli.db`)

When neither `--db` / `storage.db_path` / `LLI_DB_PATH` nor `-o` / `--output-dir` is specified, LLI uses **`~/.lli`** as the unified trace directory on **Linux, macOS, and Windows**, storing the SQLite database at **`~/.lli/lli.db`** regardless of your current working directory.

> **Upgrading from an earlier SQLite location?**
> Earlier builds stored `lli.db` in `./traces/lli.db` (if `./traces` existed in the current directory) or an OS-specific directory:
> - **Linux**: `$XDG_CACHE_HOME/llm-interceptor/lli.db` (default `~/.cache/llm-interceptor/lli.db`)
> - **macOS**: `~/Library/Logs/llm-interceptor/lli.db`
> - **Windows**: `%LOCALAPPDATA%\llm-interceptor\traces\lli.db`
>
> Note that `lli import` only imports legacy JSON session folders (not existing `.db` files). To keep using an existing SQLite database, either pass `--db <old_path>`, set `LLI_DB_PATH=<old_path>` / `storage.db_path = "<old_path>"` in `~/.lli/config.toml`, or move your stopped database file (along with any `-wal`/`-shm` sidecar files when no LLI process is running) to `~/.lli/lli.db`.

---

## 2. TOML / YAML Configuration Sections

### `[proxy]`

| Key | Type | Default | Description |
|---|---|---|---|
| `host` | `string` | `"127.0.0.1"` | Proxy listen host (`lli watch` uses `127.0.0.1` unless `--lan` is passed). |
| `port` | `integer` | `9090` | Proxy listen port. |
| `ssl_insecure` | `boolean` | `false` | Skip upstream SSL certificate verification (not recommended for production). |
| `upstream_ca_cert` | `string \| null` | `null` | Path to PEM file or CA bundle for trusting upstream/corporate proxy certificates. |
| `no_proxy` | `list[string] \| null` | `null` | Regex host patterns passed to mitmproxy `ignore_hosts` to bypass interception. |

### `[filter]`

| Key | Type | Default | Description |
|---|---|---|---|
| `include_patterns` | `list[string]` | Built-in provider regexes | Case-insensitive regex URL patterns to capture (listed below). |
| `exclude_patterns` | `list[string]` | `[]` | Case-insensitive regex URL patterns to exclude (takes precedence over includes). |
| `include_globs` | `list[string]` | `[]` | Glob patterns to capture (e.g. `"*api.example.com*"`). |
| `exclude_globs` | `list[string]` | `[]` | Glob patterns to exclude (takes precedence over includes). |

Default `include_patterns`:

```toml
include_patterns = [
    ".*api\\.anthropic\\.com.*",
    ".*api\\.openai\\.com.*",
    ".*generativelanguage\\.googleapis\\.com.*",
    ".*aiplatform\\.googleapis\\.com.*",
    ".*cloudcode-pa\\.googleapis\\.com/.*:(?:stream)?generateContent.*",
    ".*api\\.together\\.xyz.*",
    ".*api\\.groq\\.com.*",
    ".*api\\.mistral\\.ai.*",
    ".*api\\.cohere\\.ai.*",
    ".*api\\.deepseek\\.com.*",
]
```

### `[masking]`

| Key | Type | Default | Description |
|---|---|---|---|
| `mask_auth_headers` | `boolean` | `true` | Mask sensitive headers and URL query keys (`key`, `api_key`, `apikey`). |
| `sensitive_headers` | `list[string]` | `["authorization", "x-api-key", "api-key", "x-goog-api-key"]` | Case-insensitive header names to mask. |
| `sensitive_body_fields` | `list[string]` | `[]` | Dot-notation body fields to mask (e.g. `["credentials.api_key", "config.secret"]`). |
| `mask_pattern` | `string` | `"***MASKED***"` | Replacement string used when masking values. |

### `[storage]`

| Key | Type | Default | Description |
|---|---|---|---|
| `db_path` | `string \| null` | `null` (`~/.lli/lli.db`) | Explicit SQLite database file path (`<output-dir>/lli.db` when `-o` is set). |
| `save_raw_chunks` | `boolean` | `false` | Persist raw SSE chunk events into the `raw_chunks` SQLite table. |
| `capture_idle` | `boolean` | `false` | Persist unmatched/idle traffic (`session_id = NULL`) in manual mode or `fallback = "ignore"`. |
| `output_file` | `string` | `"lli_trace.jsonl"` | Legacy JSONL option kept for compatibility with existing `lli.toml` files. |
| `pretty_json` | `boolean` | `false` | Legacy JSONL option kept for compatibility. |
| `max_file_size_mb` | `integer` | `0` | Legacy JSONL rotation size option kept for compatibility. |

### `[session]`

| Key | Type | Default | Description |
|---|---|---|---|
| `mode` | `"auto" \| "manual"` | `"auto"` | Watch capture mode: automatic session-ID grouping or legacy Enter-to-start/stop. |
| `idle_timeout_seconds` | `integer >= 0` | `300` | Seconds of inactivity before active explicit auto sessions are marked `closed` (`0` disables). |
| `fallback` | `"conversation_prefix" \| "idle_window" \| "unassigned" \| "ignore"` | `"conversation_prefix"` | Grouping strategy when no rule, wildcard header, or `previous_response_id` matches. |
| `fallback_idle_seconds` | `integer >= 1` | `180` | Inactivity window before `conversation_prefix` / `idle_window` fallback sessions close and roll over. |
| `enable_builtin_rules` | `boolean` | `true` | Enable built-in agent rules: Claude Code (`X-Claude-Code-Session-Id` & `metadata.user_id`) and Antigravity (requests with `User-Agent: antigravity*`, checking `request.sessionId`, `request.labels.root_cascade_id`, then `request.labels.trajectory_id` in priority order). |
| `enable_wildcard_header` | `boolean` | `true` | Enable conservative detection of `*session*`, `*conversation*`, `*thread*` ID headers. |
| `rules` | `list[SessionRuleConfig]` | `[]` | Custom `[[session.rules]]` evaluated before built-in rules (first match wins). |

Each `[[session.rules]]` entry requires `name` and at least one of `header` or `body_path`:

```toml
[[session.rules]]
name = "my-agent"
url_glob = "*my-gateway.example.com*"
header = "X-My-Agent-Session-Id"

[[session.rules]]
name = "my-body-agent"
body_path = "metadata.session_id"
regex = "^([a-zA-Z0-9_-]+)$"
# Optional: url_regex = "...", header_match = { "user-agent" = "*my-agent*" }
```

### `[logging]`

| Key | Type | Default | Description |
|---|---|---|---|
| `level` | `string` | `"INFO"` | Log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `format` | `string` | `"%(asctime)s \| %(levelname)-8s \| %(message)s"` | Python logging format used when `log_file` is configured. |
| `log_file` | `string \| null` | `null` | Optional path to also write `DEBUG`-level file logs. |

---

## 3. Environment Variables (`LLI_*`)

All environment variables read by `src/lli/config.py`:

| Environment Variable | Config Path | Format / Notes |
|---|---|---|
| `LLI_PROXY_HOST` | `proxy.host` | Host string (overridden by `lli watch` unless `--lan` is used). |
| `LLI_PROXY_PORT` | `proxy.port` | Integer port number. |
| `LLI_UPSTREAM_CA_CERT` | `proxy.upstream_ca_cert` | Path to PEM file or CA bundle. |
| `LLI_NO_PROXY` | `proxy.no_proxy` | Comma-separated regex strings (e.g. `localhost,127.0.0.1`). |
| `LLI_INCLUDE_PATTERNS` | `filter.include_patterns` | Comma-separated regex patterns (replaces the default list when set). |
| `LLI_DB_PATH` | `storage.db_path` | Path to SQLite database file. |
| `LLI_SAVE_RAW_CHUNKS` | `storage.save_raw_chunks` | Boolean (`1`, `true`, `yes`, `on`). |
| `LLI_CAPTURE_IDLE` | `storage.capture_idle` | Boolean (`1`, `true`, `yes`, `on`). |
| `LLI_OUTPUT_FILE` | `storage.output_file` | Legacy JSONL output path. |
| `LLI_LOG_LEVEL` | `logging.level` | `DEBUG`, `INFO`, `WARNING`, or `ERROR`. |
| `LLI_SESSION_MODE` | `session.mode` | `auto` or `manual`. |

Legacy XDG user config discovery also honors `XDG_CONFIG_HOME` (default `~/.config`) when neither `./lli.*` nor `~/.lli/config.*` is present.
