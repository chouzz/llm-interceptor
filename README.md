# LLM Interceptor (LLI)

<p align="center">
  <strong>🔍 Proxy-layer microscope for LLM traffic analysis</strong>
</p>

<p align="center">
  A cross-platform CLI and Web UI that intercepts, groups, and analyzes traffic between AI coding agents (Claude Code, Codex CLI, Cursor, OpenCode, Gemini CLI) and their LLM APIs.
</p>

---

![LLI Web UI](lli-ui-screenshot.png)

## ✨ Features

- **Automatic Session Capture** — `lli watch` groups concurrent requests into logical sessions automatically by session ID headers, body rules, `previous_response_id`, or message prefix — no keypresses needed
- **Single-File SQLite Storage (`~/.lli/lli.db`)** — WAL-mode SQLite database stores sessions, exchange metadata, payloads, and opt-in raw SSE chunks safely across concurrent captures
- **Bundled Web UI (`http://127.0.0.1:48080`)** — Inspect chat turns, system prompts, tool calls, token usage, latency, and raw JSON side by side
- **Multi-Provider Support** — Works out of the box with Anthropic, OpenAI (Chat Completions & Responses API), Google Gemini (AI Studio, Vertex AI, Cloud Code Assist), Groq, Together, Mistral, Cohere, and DeepSeek
- **One-Shot Capture (`lli run`)** — Wraps any command with an ephemeral proxy and automatic CA trust injection for scripted runs and benchmarks
- **Agent Skill (`lli-trace-analysis`)** — Teaches coding agents to analyze `lli.db` traces with zero-dependency reporting scripts
- **Native Hermes Agent Plugin** — Zero-proxy observer plugin in [`integrations/hermes/`](integrations/hermes/README.md) for inspecting Hermes Agent inside Hermes Desktop
- **Automatic Secret Masking** — Masks API keys, auth headers, and sensitive query parameters before saving

## 📦 Installation

```bash
# Recommended: isolated CLI install via uv
uv tool install llm-interceptor

# Or install into an active virtualenv / Python environment
uv pip install llm-interceptor
pip install llm-interceptor
```

**Install the Agent Skill** (works with Claude Code, OpenCode, Codex, Cursor, and more):

```bash
npx skills add chouzz/llm-interceptor
```

<details>
<summary>Install from source (for contributors)</summary>

```bash
git clone https://github.com/chouzz/llm-interceptor.git
cd llm-interceptor
uv sync --dev
uv run lli-dev-setup   # installs local pre-commit hooks
```

Or with pip: `pip install -e .[dev] && lli-dev-setup`.

</details>

## 🚀 Quick Start (Automatic Capture by Default)

### 1. First-Time HTTPS Setup

For HTTPS interception with `lli watch`, trust the mitmproxy CA certificate (`~/.mitmproxy/mitmproxy-ca-cert.pem`) once. Starting an LLI proxy (`lli watch` or `lli run`) generates the certificate on first run; print OS-specific installation instructions and check certificate status with:

```bash
lli config --cert-help
```

See [HTTPS & Certificates](docs/https-and-certificates.md) for macOS, Linux, Windows, Node.js, and corporate upstream CA instructions.

### 2. Start `lli watch`

```bash
lli watch
```

`lli watch` exposes two local endpoints:

- **Web UI (`http://127.0.0.1:48080`)** — Open in your browser to browse and analyze sessions in real time (pass `--no-ui` to disable or `--ui-port` to change).
- **LLM Proxy (`http://127.0.0.1:9090`)** — Run in another terminal before starting Claude Code / Codex / Agy or other coding agent:

```bash
export HTTP_PROXY=http://127.0.0.1:9090
export HTTPS_PROXY=http://127.0.0.1:9090
export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem  # required for Node.js tools (Claude Code, Codex CLI)

claude
```

All matching requests are captured and split automatically into separate sessions (no `Enter` needed). Pass `--include "*api.example.com*"` for custom endpoints, or `--manual` for legacy Enter-to-start/stop capture.

### 3. One-Shot Capture (`lli run`) & Standalone Viewer (`lli serve`)

For scripted runs and CI, `lli run` launches a throwaway loopback proxy, injects proxy and CA environment variables into the child process (no system CA install required), and saves the run directly into `~/.lli/lli.db`:

```bash
lli run -- claude -p "fix the failing test"
lli run --label codex -- codex exec "review src/"

# Summarize captures from SQLite or export a single session to JSON files
lli stats
lli export <session_id> -o ./exported_session
```

To keep the Web UI running independently across `lli watch` and `lli run` captures:

```bash
lli serve   # http://127.0.0.1:48080
```

### 4. Upgrading from Legacy JSON Folders?

Previous versions wrote per-session `session_*` folders on disk (typically in `./traces`). Import them into SQLite (`~/.lli/lli.db`) anytime:

```bash
lli import ./traces
```

## 📚 Documentation

| Guide | What It Covers |
|-------|----------------|
| [HTTPS & Certificates](docs/https-and-certificates.md) | Trusting the mitmproxy CA (macOS/Linux/Windows), `NODE_EXTRA_CA_CERTS`, corporate upstream CAs, `--exclude` / `no_proxy` |
| [Capture Modes & Storage](docs/capture-modes-and-storage.md) | Auto session resolution priority, fallback strategies, manual `--manual` mode, `lli.db` schema, `import` / `export` / `resplit` |
| [CLI Reference](docs/cli-reference.md) | Every command and flag (`watch`, `run`, `serve`, `stats`, `import`, `export`, `resplit`, `config`, `merge`, `split`) |
| [Configuration](docs/configuration.md) | Config file discovery order, full `lli.toml` / YAML schema, and `LLI_*` environment variables |
| [Troubleshooting](docs/troubleshooting.md) | SSL errors, Node.js proxy/CA issues, corporate TLS handshakes, port conflicts (`48080` / `9090`), missing traces |

## 🔧 Supported LLM Providers

| Provider | Captured API Domain |
|----------|---------------------|
| Anthropic | `api.anthropic.com` |
| OpenAI (Chat Completions & Responses API) | `api.openai.com` |
| Google Gemini (AI Studio) | `generativelanguage.googleapis.com` |
| Google Gemini (Vertex AI) | `aiplatform.googleapis.com` |
| Google Gemini CLI (Cloud Code Assist) | `cloudcode-pa.googleapis.com` (`:(stream)?generateContent`) |
| Together | `api.together.xyz` |
| Groq | `api.groq.com` |
| Mistral | `api.mistral.ai` |
| Cohere | `api.cohere.ai` |
| DeepSeek | `api.deepseek.com` |

Add custom or self-hosted endpoints with `--include "*my-custom-api.com*"`.

## 🤖 Agent Skill (`lli-trace-analysis`)

This repo bundles [`.agents/skills/lli-trace-analysis/`](.agents/skills/lli-trace-analysis/SKILL.md) so AI coding agents can summarize token usage (including cache tokens), latency, tool calls, and errors across `~/.lli/lli.db` or legacy trace directories using the zero-dependency `lli_report.py` script, plus ready-made JSON path references across Anthropic, OpenAI Chat/Responses, and Gemini.

```bash
# Interactive install (choose agents and project/global scope)
npx skills add chouzz/llm-interceptor

# Non-interactive examples
npx skills add chouzz/llm-interceptor --skill lli-trace-analysis -a opencode -y
npx skills add chouzz/llm-interceptor --skill lli-trace-analysis -a claude-code -g -y
```

Once installed, ask your agent to *"summarize token usage in `~/.lli/lli.db`"* or *"run `lli run -- claude -p "..."` and analyze the capture"*.

## 🪶 Native Hermes Agent Plugin

Inspect [Hermes Agent](https://github.com/NousResearch/hermes-agent) system prompts, tool schemas, multi-turn calls, and token usage directly in **Hermes Desktop** without an HTTP proxy or MITM certificates:

```bash
hermes plugins install chouzz/llm-interceptor#integrations/hermes/plugin --enable
hermes gateway restart
```

For full un-truncated tool schemas (`Raw JSON` / `Tools` tabs), raise the hook payload cap in `~/.hermes/.env` (`HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000`) and restart Hermes. See [`integrations/hermes/README.md`](integrations/hermes/README.md) for settings and local development.

## 📜 License

[MIT License](LICENSE)

## 🤝 Contributing

Contributions are welcome! Run `uv run lli-dev-setup` (or `lli-dev-setup`) once after cloning to install the repository's pre-commit hooks.

## 📞 Support

- **Bug Reports & Feature Requests**: [GitHub Issues](https://github.com/chouzz/llm-interceptor/issues)
- **Web UI Development**: See [`ui/README.md`](ui/README.md)
