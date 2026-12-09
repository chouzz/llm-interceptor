# Troubleshooting

Common issues and verified fixes when capturing or viewing LLM traffic.

---

## 1. SSL Certificate Errors (`SSL: CERTIFICATE_VERIFY_FAILED`)

**Symptom:** Client tools fail TLS verification when routed through `lli watch`.

**Fixes:**

1. Ensure the mitmproxy CA exists and is trusted by your OS:
   ```bash
   lli config --cert-help
   ```
   Follow the macOS, Linux, or Windows instructions in [HTTPS & Certificates](https-and-certificates.md).
2. For automated runs, prefer `lli run -- <command>`, which injects `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, and `NODE_EXTRA_CA_CERTS` automatically without requiring system-wide CA installation (as long as `~/.mitmproxy/mitmproxy-ca-cert.pem` has been generated).

---

## 2. Node.js Apps Ignoring Proxy or CA

**Symptom:** Requests hang, fail with self-signed certificate errors, or bypass LLI when running Node.js-based tools (Claude Code, Codex CLI, OpenCode, Cursor).

**Fixes:**

- Node.js ignores OS root stores unless `NODE_EXTRA_CA_CERTS` is set. Export all three variables in the same shell where you start the tool:
  ```bash
  export HTTP_PROXY=http://127.0.0.1:9090
  export HTTPS_PROXY=http://127.0.0.1:9090
  export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem
  ```
- For desktop editors like **Cursor**, launch the app from a terminal where these variables are exported (or define them in your shell profile).
- Or wrap one-shot commands directly with `lli run -- claude -p "..."`.

---

## 3. TLS Handshake Errors Behind a Corporate Proxy

**Symptom:** LLI logs `[TLS] https://...` handshake failures when connecting upstream behind a corporate proxy or to internal endpoints signed by a company CA.

**Fixes:**

1. Point LLI to your company's root or intermediate CA bundle:
   ```bash
   lli watch --upstream-ca-cert /path/to/corporate-ca.pem
   # or set LLI_UPSTREAM_CA_CERT=/path/to/corporate-ca.pem
   # or set proxy.upstream_ca_cert in lli.toml
   ```
2. Verify the path with `lli config --show` (LLI exits at startup if the configured file does not exist).
3. To skip MITM interception for specific internal hosts altogether, pass `--exclude "*internal.corp*"` or configure `proxy.no_proxy` / `LLI_NO_PROXY`.

---

## 4. No Traffic Captured

**Symptom:** `lli watch` is running, but no sessions or requests appear.

**Checklist:**

1. **Check proxy variables**: Ensure `HTTP_PROXY` and `HTTPS_PROXY` match `lli watch`'s proxy port (default `http://127.0.0.1:9090`).
2. **Check URL filters**: Requests that appear in logs as `[SKIP]` did not match `filter.include_patterns`. Run `lli config --show` to view active patterns and pass `--include "*my-custom-api.com*"` for custom or self-hosted endpoints.
3. **Check where `lli.db` was written**: By default, LLI writes to `~/.lli/lli.db` across Linux, macOS, and Windows (unless overridden via `-o` / `--output-dir`, `--db`, `storage.db_path`, or `LLI_DB_PATH`). Check the `DB:` line printed by `lli watch`.
4. **Check capture mode**:
   - In `--manual` mode, traffic sent while `IDLE` (before pressing `Enter`) is dropped unless `storage.capture_idle = true`.
   - In auto mode with `--fallback ignore`, traffic lacking an explicit session rule or wildcard header is dropped unless `storage.capture_idle = true`.

---

## 5. Port Conflicts (`48080` Web UI / `9090` Proxy)

### Web UI Port `48080` Already in Use

- **`lli watch`**: Prints a `port already in use; reusing running UI` hint under the **1. Web UI** section assuming another `lli serve` or `lli watch` is already serving on `48080`. Capture continues normally; pass `--no-ui` to silence the notice or `--ui-port <port>` to start another UI instance.
- **`lli serve`**: Exits with status `1` if `--port` (`48080`) is already bound. Reuse the running Web UI or pass `--port <other_port>`.

### Proxy Port `9090` Already in Use

- Run `lli watch --port <other_port>` and point `HTTP_PROXY` / `HTTPS_PROXY` to the new port.
- Or use `lli run -- <command>`, which binds an ephemeral random loopback port (`127.0.0.1:0`) and never conflicts with `9090`.

---

## 6. Legacy Sessions Not Showing After Upgrade

**Symptom:** You have existing `session_*` folders on disk from an earlier version of LLI, but `lli serve`, `lli watch`, or `lli stats` shows no sessions.

**Cause:** LLI now reads sessions from SQLite (`~/.lli/lli.db` by default) rather than scanning legacy JSON directories directly. When SQLite is empty and legacy session folders are detected in `./traces/` or `--output-dir`, `lli watch` and `lli serve` print a migration warning.

**Fix:** Import your existing folders into `lli.db`:

```bash
lli import ./traces
```

Use `lli import <dir> --db <path>` if your database lives elsewhere, and pass `--overwrite` if you want to replace existing session IDs already in SQLite.

> **Have an existing SQLite database (`lli.db`) from a previous default path?**
> Earlier releases defaulted to `./traces/lli.db` (when `./traces` existed) or an OS directory (`~/.cache/llm-interceptor/lli.db` on Linux, `~/Library/Logs/llm-interceptor/lli.db` on macOS, `%LOCALAPPDATA%\llm-interceptor\traces\lli.db` on Windows). Because `lli import` only imports legacy JSON session folders, either pass `--db <old_path>` / set `LLI_DB_PATH=<old_path>`, or move the stopped database file (including any `-wal`/`-shm` files while no LLI process is running) to `~/.lli/lli.db`.
