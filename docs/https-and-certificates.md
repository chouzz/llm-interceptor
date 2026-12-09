# HTTPS & Certificates

LLM Interceptor (`lli`) acts as an HTTPS man-in-the-middle (MITM) proxy powered by `mitmproxy`. For TLS connections to succeed during `lli watch`, two trust legs exist:

1. **Client → LLI**: Your client tool (Claude Code, Codex CLI, Python, curl, etc.) must trust the **mitmproxy CA certificate** (`~/.mitmproxy/mitmproxy-ca-cert.pem`).
2. **LLI → Upstream**: LLI must trust the **destination server or corporate proxy CA**. System root certificates are used by default; corporate networks with custom CAs need `--upstream-ca-cert`.

> **Tip for `lli run`:** System-wide CA installation is **not** required for `lli run`. Once `~/.mitmproxy/mitmproxy-ca-cert.pem` exists (generated automatically on first proxy startup), `lli run` automatically exports `NODE_EXTRA_CA_CERTS`, `SSL_CERT_FILE`, and `REQUESTS_CA_BUNDLE` to the child process.

---

## 1. Generating & Inspecting the mitmproxy CA

The CA certificate is created in `~/.mitmproxy/mitmproxy-ca-cert.pem` (`%USERPROFILE%\.mitmproxy\mitmproxy-ca-cert.pem` on Windows) the first time an LLI proxy starts.

To generate it quickly or check whether it already exists:

```bash
# Check path and existence, plus print OS instructions
lli config --cert-help
```

If `Certificate exists: No`, start `lli watch` once (then press `Ctrl+C` after the banner appears) to initialize `~/.mitmproxy/`.

---

## 2. Installing & Trusting the mitmproxy CA

### macOS

```bash
open ~/.mitmproxy/mitmproxy-ca-cert.pem
```

1. Double-click the certificate to add it to **Keychain Access**.
2. Find **`mitmproxy`** in Keychain Access and double-click it.
3. Expand **Trust** and set **When using this certificate** to **Always Trust**.

### Linux

**Ubuntu / Debian:**

```bash
sudo cp ~/.mitmproxy/mitmproxy-ca-cert.pem /usr/local/share/ca-certificates/mitmproxy.crt
sudo update-ca-certificates
```

**Fedora / RHEL:**

```bash
sudo cp ~/.mitmproxy/mitmproxy-ca-cert.pem /etc/pki/ca-trust/source/anchors/
sudo update-ca-trust
```

### Windows

1. Open `%USERPROFILE%\.mitmproxy\mitmproxy-ca-cert.pem` (or `mitmproxy-ca-cert.p12` / `mitmproxy-ca-cert.cer` in `%USERPROFILE%\.mitmproxy\`).
2. Click **Install Certificate**.
3. Select **Local Machine** → **Next**.
4. Choose **Place all certificates in the following store** → **Browse** → **Trusted Root Certification Authorities**.
5. Click **Finish**.

---

## 3. Node.js Tools (`NODE_EXTRA_CA_CERTS`)

Node.js bundles its own trusted CA list and ignores OS certificate stores by default. For Node.js-based tools (such as Claude Code, Codex CLI, OpenCode, or Cursor launched from a terminal), always set `NODE_EXTRA_CA_CERTS` when using `lli watch`:

```bash
export HTTP_PROXY=http://127.0.0.1:9090
export HTTPS_PROXY=http://127.0.0.1:9090
export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem
```

For OpenSSL or Python clients that do not read the OS trust store (or when you prefer not to install the CA system-wide), you can also set:

```bash
export SSL_CERT_FILE=~/.mitmproxy/mitmproxy-ca-cert.pem
export REQUESTS_CA_BUNDLE=~/.mitmproxy/mitmproxy-ca-cert.pem
```

(`lli run` sets `NODE_EXTRA_CA_CERTS`, `SSL_CERT_FILE`, and `REQUESTS_CA_BUNDLE` automatically.)

---

## 4. Corporate Proxies & Custom Upstream CAs

If you capture traffic behind a corporate proxy or against an internal gateway signed by a company CA, LLI's upstream TLS connection may fail because mitmproxy only trusts standard system CAs by default.

Provide the PEM file or CA bundle containing your company root/intermediate CA using any of these three options:

- **CLI flag** (`lli watch` or `lli run`):
  ```bash
  lli watch --upstream-ca-cert /path/to/corporate-ca.pem
  lli run --upstream-ca-cert /path/to/corporate-ca.pem -- claude -p "hello"
  ```
- **Config file (`lli.toml`)**:
  ```toml
  [proxy]
  upstream_ca_cert = "/path/to/corporate-ca.pem"
  ```
- **Environment variable**:
  ```bash
  export LLI_UPSTREAM_CA_CERT=/path/to/corporate-ca.pem
  ```

Verify the resolved path with:

```bash
lli config --show
```

> **Note:** If `upstream_ca_cert` points to a file that does not exist when the proxy starts, LLI exits with an error (`Upstream CA cert path does not exist`).

---

## 5. Bypassing Domains (`no_proxy` / `--exclude`) & `ssl_insecure`

### Bypassing Interception (`proxy.no_proxy`, `LLI_NO_PROXY`, `--exclude`)

To pass hosts through without TLS interception:

- **`--exclude` / `-x` (CLI host/domain glob pattern, `lli watch` and `lli run`)**:
  ```bash
  lli watch --exclude "*telemetry.example.com*" --exclude "*internal.corp*"
  ```
  Excluded patterns are added both to LLI's URL filter (`filter.exclude_globs`) and (with any URL path stripped) converted to host regexes appended to mitmproxy's `ignore_hosts` (`proxy.no_proxy`, best-effort). Because mitmproxy's `ignore_hosts` operates at the host/TLS level, passing a path pattern like `*example.com/health*` via `--exclude` will bypass TLS interception for the entire host (`example.com`). To ignore specific URL paths while still intercepting other requests on the same host, set `filter.exclude_globs` in config instead.
- **`proxy.no_proxy` in `lli.toml` or `LLI_NO_PROXY` env var (regexes for `ignore_hosts`)**:
  ```toml
  [proxy]
  no_proxy = ["localhost", "127.0.0.1"]
  ```
  ```bash
  export LLI_NO_PROXY="localhost,127.0.0.1"
  ```
  Values in `proxy.no_proxy` are passed directly to mitmproxy's `ignore_hosts` option (which expects regex patterns) and printed as `NO_PROXY` guidance in `lli watch` and `lli config --proxy-help`.
- Note that `lli run` automatically exports `NO_PROXY=localhost,127.0.0.1,::1` (and lowercase `no_proxy`) to the wrapped child command.

### Disabling Upstream Verification (`ssl_insecure`)

For isolated local test endpoints with self-signed certificates, you can disable upstream SSL verification in `lli.toml`:

```toml
[proxy]
ssl_insecure = true
```

> **Warning:** Setting `ssl_insecure = true` disables upstream certificate validation completely and is not recommended for production. If both `upstream_ca_cert` and `ssl_insecure = true` are set, LLI logs a warning because upstream verification is skipped.
