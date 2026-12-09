# CLI Reference

Complete reference for the `lli` command-line interface.

## Global Options

```bash
lli [OPTIONS] COMMAND [ARGS]...
```

| Option | Description |
|---|---|
| `--version` | Show the installed `llm-interceptor` version and exit. |
| `-c, --config PATH` | Path to a configuration file (`.toml`, `.yaml`, or `.yml`). Must exist. |
| `--help` | Show CLI help and exit. |

---

## `lli watch`

Start continuous proxy capture (defaults to automatic session grouping; pass `--manual` for legacy Enter-to-start/stop capture) and an embedded Web UI.

```bash
lli watch [OPTIONS]
```

| Option | Default | Description |
|---|---|---|
| `-p, --port INTEGER` | `9090` *(or `proxy.port`)* | Proxy server port. |
| `--lan` | `false` | Bind the proxy to `0.0.0.0` instead of `127.0.0.1` and print the detected primary LAN IPv4 address. |
| `-o, --output-dir, --log-dir PATH` | `./traces` or OS trace dir | Root output directory for traces. |
| `--db PATH` | `<output-dir>/lli.db` | Explicit SQLite database path. |
| `--save-raw-chunks` | `false` | Persist raw SSE chunk events into the `raw_chunks` SQLite table. |
| `--ui / --no-ui` | `--ui` (`true`) | Launch the embedded Web UI alongside the proxy (pass `--no-ui` to run headless or silence port-in-use messages). |
| `--ui-host TEXT` | `127.0.0.1` | Host interface for the Web UI (`0.0.0.0` exposes on the network). |
| `--ui-port INTEGER` | `48080` | Port for the Web UI. |
| `--auto` | `false` | Force automatic session-ID capture mode (default when neither `--auto` nor `--manual` is passed). Cannot be combined with `--manual`. |
| `--manual` | `false` | Use legacy interactive Enter-to-start/stop capture mode. Cannot be combined with `--auto`. |
| `--session-header TEXT` | `()` | Repeatable custom request header for session ID: `'X-My-Session-Id'` or `'agent:X-My-Session-Id'` (highest priority). |
| `--fallback [conversation_prefix\|idle_window\|unassigned\|ignore]` | `conversation_prefix` *(from config)* | Override fallback grouping strategy in auto mode. |
| `--idle-timeout INTEGER` | `300` *(from config)* | Idle timeout in seconds (`>= 0`) before closing an active auto session (`0` disables). |
| `-i, --include TEXT` | `()` | Repeatable URL glob pattern to capture in addition to built-in provider patterns (e.g. `'*api.example.com*'`). |
| `-x, --exclude TEXT` | `()` | Repeatable URL glob pattern to exclude from capture and bypass via mitmproxy `ignore_hosts` (best-effort). |
| `--upstream-ca-cert PATH` | `None` | Path to a PEM file or CA bundle for trusting upstream (e.g. corporate proxy) certificates. |
| `--debug` | `false` | Enable `DEBUG`-level verbose logging. |

### Glob Pattern Syntax (`--include`, `--exclude`, `url_glob`)

| Pattern | Matches |
|---|---|
| `*` | Any sequence of characters |
| `?` | Any single character |
| `[seq]` | Any character in `seq` |
| `[!seq]` | Any character not in `seq` |

**Examples:**

```bash
lli watch
lli watch --port 8888 --output-dir ./my_traces
lli watch --no-ui
lli watch --session-header X-Cursor-Session-Id
lli watch --session-header my-agent:X-My-Session-Id
lli watch --include "*my-custom-api.com*" --exclude "*telemetry.example.com*"
lli watch --upstream-ca-cert /path/to/corporate-ca.pem
lli watch --manual
```

---

## `lli run`

Execute a command behind a private ephemeral loopback proxy (`127.0.0.1:0`), inject proxy and CA environment variables automatically, wait for in-flight streams to drain, save the session to `lli.db`, and exit with the wrapped command's exit code.

```bash
lli run [OPTIONS] -- COMMAND...
```

| Option | Default | Description |
|---|---|---|
| `-l, --label TEXT` | `None` | Optional label saved on the `sessions` row for filtering/comparison. |
| `-o, --output-dir PATH` | `./traces` or OS trace dir | Traces root for `lli.db` (ignored if `--db` is given). |
| `--db PATH` | `<output-dir>/lli.db` | Explicit SQLite database path. |
| `--save-raw-chunks` | `false` | Persist raw SSE chunk events into the `raw_chunks` SQLite table. |
| `-i, --include TEXT` | `()` | Repeatable URL glob pattern to include. |
| `-x, --exclude TEXT` | `()` | Repeatable URL glob pattern to exclude and bypass via `ignore_hosts`. |
| `--drain-timeout FLOAT` | `15.0` | Seconds to wait for in-flight responses after the child command exits. |
| `--upstream-ca-cert PATH` | `None` | Path to a PEM file or CA bundle for trusting upstream certificates. |
| `--debug` | `false` | Enable `DEBUG`-level verbose logging. |

**Injected environment variables:** `HTTP_PROXY`, `HTTPS_PROXY`, `http_proxy`, `https_proxy`, `NO_PROXY`, `no_proxy` (`localhost,127.0.0.1,::1`), plus `NODE_EXTRA_CA_CERTS`, `SSL_CERT_FILE`, and `REQUESTS_CA_BUNDLE` when `~/.mitmproxy/mitmproxy-ca-cert.pem` exists.

**Examples:**

```bash
lli run -- claude -p "fix the failing test"
lli run --label codex -- codex exec "review src/"
lli run --include "*my-llm.example.com*" --output-dir ./experiments -- curl -s https://api.example.com/health
```

---

## `lli serve`

Start the Web UI as a standalone, long-running server reading `lli.db`. New sessions captured by `lli watch` or `lli run` appear automatically.

```bash
lli serve [OPTIONS]
```

| Option | Default | Description |
|---|---|---|
| `--host TEXT` | `127.0.0.1` | Host interface to bind (`0.0.0.0` exposes on the network). |
| `-p, --port INTEGER` | `48080` | Port for the Web UI. Exits with code `1` if already in use. |
| `-o, --output-dir PATH` | `./traces` or OS trace dir | Traces directory containing `lli.db`. |
| `--db PATH` | `<output-dir>/lli.db` | Explicit SQLite database path. |

**Examples:**

```bash
lli serve
lli serve --port 48080 --output-dir ./traces
```

---

## `lli stats`

Display summary statistics for a SQLite database (`.db`, `.sqlite`, `.sqlite3`), a traces directory (resolves `<dir>/lli.db`), or a legacy JSONL file.

```bash
lli stats [TARGET]
```

| Argument | Default | Description |
|---|---|---|
| `TARGET` *(optional)* | `<default_trace_dir>/lli.db` *(or `storage.db_path`)* | Path to a SQLite database, traces directory, or legacy `.jsonl` file. |

**Examples:**

```bash
lli stats
lli stats ./traces/lli.db
lli stats ./traces
lli stats my_trace.jsonl
```

---

## `lli import`

Import legacy JSON session folders (or a single session directory) into SQLite (`lli.db`).

```bash
lli import [OPTIONS] [SOURCE]
```

| Argument / Option | Default | Description |
|---|---|---|
| `SOURCE` *(optional)* | `--output-dir` or default trace dir | Traces root directory containing session folders, or a single session directory. |
| `--db PATH` | `<output-dir>/lli.db` | Target SQLite database path. |
| `-o, --output-dir PATH` | `./traces` or OS trace dir | Traces directory containing `lli.db`. |
| `--overwrite` | `false` | Overwrite sessions whose `id` already exists in SQLite. |

**Examples:**

```bash
lli import ./traces
lli import ./traces/session_20260825_071449_354825 --overwrite
```

---

## `lli export`

Export a session from SQLite back into classic JSON files (`session_meta.json`, optional `run_meta.json`, optional `annotations.json`, and `{seq_id}_request_*.json` / `{seq_id}_response_*.json`).

```bash
lli export SESSION_ID --output-dir PATH [OPTIONS]
```

| Argument / Option | Default | Description |
|---|---|---|
| `SESSION_ID` *(required)* | — | ID of the session to export from SQLite. |
| `-o, --output-dir PATH` *(required)* | — | Destination directory for exported JSON files. |
| `--db PATH` | `<traces-dir>/lli.db` | Source SQLite database path. |
| `--traces-dir PATH` | `./traces` or OS trace dir | Traces directory containing `lli.db`. |
| `--overwrite` | `false` | Replace previous LLI export files if the destination directory is not empty. |

**Example:**

```bash
lli export session_20260825_071449_354825 -o ./exported_session
```

---

## `lli resplit`

Re-split a legacy raw global capture JSONL file (`all_captured_*.jsonl`) into per-session directories using LLI's session resolver, `previous_response_id` chaining, and `conversation_prefix` tracking.

```bash
lli resplit --input PATH [OPTIONS]
```

| Option | Default | Description |
|---|---|---|
| `-i, --input PATH` *(required)* | — | Input raw global capture JSONL file (must exist). |
| `-o, --output-dir PATH` | `./resplit_output` | Output directory for resplit session folders. |
| `--session-header TEXT` | `()` | Repeatable custom request header rule (`'HEADER'` or `'AGENT:HEADER'`). |
| `--fallback [conversation_prefix\|idle_window\|unassigned\|ignore]` | *(from config)* | Override fallback grouping strategy. |
| `--idle-timeout INTEGER` | *(from config)* | Override fallback idle window in seconds (`>= 1`). |

**Example:**

```bash
lli resplit --input ./traces/all_captured_20261208.jsonl --output-dir ./traces
```

---

## `lli config`

Display certificate setup instructions, proxy setup instructions, or the resolved runtime configuration.

```bash
lli config [OPTIONS]
```

| Option | Description |
|---|---|
| `--cert-help` | Show mitmproxy CA path, existence check, and OS certificate installation steps. |
| `--proxy-help` | Show proxy environment variable and client configuration examples. |
| `--show` | Print resolved configuration (proxy, URL filters, storage, masking, and session detection). |

When called with no flags, `lli config` prints both `--cert-help` and `--proxy-help`.

---

## Legacy JSONL Utilities (`merge` & `split`)

For working directly with legacy raw JSONL traces outside SQLite:

### `lli merge`

Merge raw streaming JSONL chunks into complete request-response records in a merged JSONL file.

```bash
lli merge --input raw_trace.jsonl --output merged.jsonl
```

| Option | Description |
|---|---|
| `-i, --input PATH` *(required)* | Input JSONL file with raw streaming chunks (must exist). |
| `-o, --output PATH` *(required)* | Output JSONL file for merged records. |

### `lli split`

Split a merged JSONL file into individual `{index:03d}_{type}_{timestamp}.json` files.

```bash
lli split --input merged.jsonl --output-dir ./analysis
```

| Option | Default | Description |
|---|---|---|
| `-i, --input PATH` *(required)* | — | Input merged JSONL file (must exist). |
| `-o, --output-dir PATH` | `./split_output` | Output directory for split JSON files. |
