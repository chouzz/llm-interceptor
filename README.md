# LLM Interceptor (LLI)

<p align="center">
  <strong>🔍 Proxy-layer microscope for LLM traffic analysis</strong>
</p>

<p align="center">
  <a href="https://pypi.org/project/llm-interceptor/"><img src="https://img.shields.io/pypi/v/llm-interceptor?color=blue" alt="PyPI version"></a>
  <a href="https://pypi.org/project/llm-interceptor/"><img src="https://img.shields.io/pypi/pyversions/llm-interceptor" alt="Python versions"></a>
  <a href="https://github.com/chouzz/llm-interceptor/actions/workflows/ci.yml"><img src="https://github.com/chouzz/llm-interceptor/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/llm-interceptor/"><img src="https://img.shields.io/pypi/dm/llm-interceptor" alt="PyPI downloads"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/chouzz/llm-interceptor" alt="License"></a>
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
- **Multi-Provider Support** — Works out of the box with Anthropic, OpenAI (Chat Completions & Responses API), and Google Gemini (Antigravity)
- **One-Shot Capture (`lli run`)** — Wraps any command with an ephemeral proxy and automatic CA trust injection for scripted runs and benchmarks
- **Agent Skill (`lli-trace-analysis`)** — Teaches coding agents to analyze `lli.db` traces with zero-dependency reporting scripts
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

## 🚀 Quick Start

Start the proxy and Web UI (`http://127.0.0.1:48080`):

```bash
lli watch
```

In another terminal, point your coding agent at the proxy (`http://127.0.0.1:9090`):

```bash
export HTTP_PROXY=http://127.0.0.1:9090
export HTTPS_PROXY=http://127.0.0.1:9090
export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem  # required for Node.js tools (Claude Code, Codex CLI)

claude
```

> First time intercepting HTTPS? Trust `~/.mitmproxy/mitmproxy-ca-cert.pem` once (`lli config --cert-help`). See [HTTPS & Certificates](docs/https-and-certificates.md), [CLI Reference](docs/cli-reference.md) (`lli run`, `lli serve`, `lli stats`, `lli import`), and [Capture Modes & Storage](docs/capture-modes-and-storage.md) for more.

## 📚 Documentation

| Guide | What It Covers |
|-------|----------------|
| [HTTPS & Certificates](docs/https-and-certificates.md) | Trusting the mitmproxy CA (macOS/Linux/Windows), `NODE_EXTRA_CA_CERTS`, corporate upstream CAs, `--exclude` / `no_proxy` |
| [Capture Modes & Storage](docs/capture-modes-and-storage.md) | Auto session resolution priority, fallback strategies, manual `--manual` mode, `lli.db` schema, `import` / `export` |
| [CLI Reference](docs/cli-reference.md) | Every command and flag (`watch`, `run`, `serve`, `stats`, `import`, `export`, `config`) |
| [Configuration](docs/configuration.md) | Config file discovery order, full `lli.toml` / YAML schema, and `LLI_*` environment variables |
| [Hermes Agent Integration](docs/hermes-agent.md) | Capturing Hermes Agent Gateway, WebUI, and CLI traffic with `lli` and `X-Hermes-Session-Id` |
| [Troubleshooting](docs/troubleshooting.md) | SSL errors, Node.js proxy/CA issues, corporate TLS handshakes, port conflicts (`48080` / `9090`), missing traces |

## 🔧 Supported LLM Providers

| Provider | Captured API Domain |
|----------|---------------------|
| Anthropic | `api.anthropic.com` |
| OpenAI (Chat Completions & Responses API) | `api.openai.com` |
| Google Gemini (Antigravity) | `cloudcode-pa.googleapis.com` (`:(stream)?generateContent`) |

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

## 📜 License

[MIT License](LICENSE)

## 🤝 Contributing

Contributions are welcome! Run `uv run lli-dev-setup` (or `lli-dev-setup`) once after cloning to install the repository's pre-commit hooks.

## 📞 Support

- **Bug Reports & Feature Requests**: [GitHub Issues](https://github.com/chouzz/llm-interceptor/issues)
- **Web UI Development**: See [`ui/README.md`](ui/README.md)
