# Capturing Hermes Agent Traffic with LLI

You can capture all LLM API traffic from [Hermes Agent](https://github.com/NousResearch/hermes-agent) (Gateway, WebUI, Discord/Telegram/Cron, and CLI) into `~/.lli/lli.db` using `lli` as a local HTTPS proxy—without needing a separate Hermes plugin.

Because `lli` recognizes `X-Hermes-Session-Id` and `x-opencode-session` out of the box, configuring Hermes's built-in `session_affinity_header` keeps multi-turn conversations, subagents, context compression, and auxiliary calls grouped under a single `lli` session.

---

## 1. Ensure the mitmproxy CA Certificate Exists

If you haven't run `lli` before, start `lli watch` once (or `mitmdump --version`) so `~/.mitmproxy/mitmproxy-ca-cert.pem` is generated:

```bash
ls -la ~/.mitmproxy/mitmproxy-ca-cert.pem
```

See [HTTPS & Certificates](https-and-certificates.md) for OS-level certificate details.

---

## 2. Start `lli watch`

Start the proxy and embedded Web UI (add `--include` for any custom provider domains not in the default filter list, such as Zhipu Coding Plan):

```bash
lli watch --port 9090 --include "*open.bigmodel.cn*"
```

> If port `9090` is already in use on your machine, pass `--port 9091` (and update `HTTP_PROXY`/`HTTPS_PROXY` below to match).

---

## 3. Enable `session_affinity_header` in `~/.hermes/config.yaml`

Without a session header, `lli` falls back to `conversation_prefix`, which can split a conversation when Hermes spawns a subagent or runs context compression.

Hermes natively supports injecting a stable session header per custom provider route via `session_affinity_header` (this value is preserved across subagent trees, compaction, and auxiliary calls). Add a `providers` entry matching your `base_url` in `~/.hermes/config.yaml`:

```yaml
model:
  default: glm-5.4
  provider: zai
  base_url: https://open.bigmodel.cn/api/coding/paas/v4

providers:
  zai-coding:
    base_url: https://open.bigmodel.cn/api/coding/paas/v4
    session_affinity_header: X-Hermes-Session-Id
```

> If you use OpenCode (`opencode.ai`), Hermes already sends `x-opencode-session` automatically, which `lli` also recognizes by default.

---

## 4. Configure `hermes-gateway.service` (systemd)

Create a systemd drop-in override so updates to `hermes-gateway.service` won't overwrite your proxy settings:

```bash
mkdir -p ~/.config/systemd/user/hermes-gateway.service.d
cat <<'EOF' > ~/.config/systemd/user/hermes-gateway.service.d/lli-proxy.conf
[Service]
Environment="HTTP_PROXY=http://127.0.0.1:9090"
Environment="HTTPS_PROXY=http://127.0.0.1:9090"
Environment="NO_PROXY=localhost,127.0.0.1,::1,discord.com,gateway.discord.gg,api.telegram.org"
Environment="SSL_CERT_FILE=/home/USER/.mitmproxy/mitmproxy-ca-cert.pem"
Environment="REQUESTS_CA_BUNDLE=/home/USER/.mitmproxy/mitmproxy-ca-cert.pem"
EOF
```

Replace `/home/USER` with your actual `$HOME` path (and adjust the port if you used `--port 9091`), then reload and restart:

```bash
systemctl --user daemon-reload
systemctl --user restart hermes-gateway.service
```

> **Why `NO_PROXY` matters:** Adding non-LLM domains (such as Discord/Telegram gateways) to `NO_PROXY` ensures they bypass the proxy completely instead of being TLS-decrypted by `mitmproxy`.

---

## 5. One-Off CLI Captures (`hermes` CLI)

Standalone `hermes` CLI invocations run in-process rather than through `hermes-gateway.service`. Wrap them directly with `lli run` (or export the proxy environment variables above in your shell):

```bash
lli run --include "*open.bigmodel.cn*" -- hermes --tui -p "hello"
```

*(Note: when `lli watch` is already running on a port, you can either export `HTTP_PROXY`/`HTTPS_PROXY`/`SSL_CERT_FILE` in your shell to send CLI traffic to the running `lli watch` instance, or use `lli run` with an ephemeral proxy.)*

---

## 6. Inspecting Captured Traffic

Open the embedded Web UI at `http://127.0.0.1:48080`, or query `~/.lli/lli.db` directly:

```bash
lli stats
```
