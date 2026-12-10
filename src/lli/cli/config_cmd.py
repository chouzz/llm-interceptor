"""`lli config` command implementation."""

from __future__ import annotations

import click

from lli.cli.common import console
from lli.config import get_default_trace_dir, load_config
from lli.db import DEFAULT_DB_FILENAME


@click.command()
@click.option("--cert-help", is_flag=True, help="Show certificate installation instructions")
@click.option("--proxy-help", is_flag=True, help="Show proxy configuration instructions")
@click.option("--show", is_flag=True, help="Show current configuration")
@click.pass_context
def config(
    ctx: click.Context,
    cert_help: bool,
    proxy_help: bool,
    show: bool,
) -> None:
    """
    Display configuration and setup help.

    Examples:

        lli config --cert-help

        lli config --proxy-help

        lli config --show
    """
    if cert_help:
        _show_cert_help()
    elif proxy_help:
        _show_proxy_help()
    elif show:
        _show_config(ctx.obj.get("config_path"))
    else:
        _show_cert_help()
        console.print()
        _show_proxy_help()


def _show_cert_help() -> None:
    """Display certificate installation instructions."""
    import lli.cli as cli_pkg

    cert_info = cli_pkg.get_cert_info()

    console.print("[bold cyan]Certificate Installation Guide[/]")
    console.print("=" * 50)
    console.print()

    console.print(f"[dim]Certificate path:[/] {cert_info['cert_path']}")
    exists_text = (
        "[green]Yes[/]" if cert_info["exists"] else "[yellow]No (will be generated on first run)[/]"
    )
    console.print(f"[dim]Certificate exists:[/] {exists_text}")
    console.print()

    console.print("[bold]macOS:[/]")
    console.print("  1. Run the proxy once to generate the certificate")
    console.print(f"  2. Open: {cert_info['cert_path']}")
    console.print("  3. Double-click to add to Keychain")
    console.print("  4. In Keychain Access, find 'mitmproxy'")
    console.print("  5. Double-click → Trust → 'Always Trust'")
    console.print()

    console.print("[bold]Linux:[/]")
    console.print("  # Ubuntu/Debian:")
    console.print(
        f"  sudo cp {cert_info['cert_path']} /usr/local/share/ca-certificates/mitmproxy.crt"
    )
    console.print("  sudo update-ca-certificates")
    console.print()
    console.print("  # Fedora/RHEL:")
    console.print(f"  sudo cp {cert_info['cert_path']} /etc/pki/ca-trust/source/anchors/")
    console.print("  sudo update-ca-trust")
    console.print()

    console.print("[bold]Windows:[/]")
    console.print(f"  1. Open: {cert_info['cert_path']}")
    console.print("  2. Click 'Install Certificate'")
    console.print("  3. Select 'Local Machine' → Next")
    console.print("  4. 'Place all certificates in the following store'")
    console.print("  5. Browse → 'Trusted Root Certification Authorities'")
    console.print("  6. Finish")


def _show_proxy_help() -> None:
    """Display proxy configuration instructions."""
    cfg = load_config()
    console.print("[bold cyan]Proxy Configuration Guide[/]")
    console.print("=" * 50)
    console.print()

    console.print("[bold]Environment Variables (Shell):[/]")
    console.print("  export HTTP_PROXY=http://127.0.0.1:9090")
    console.print("  export HTTPS_PROXY=http://127.0.0.1:9090")
    if cfg.proxy.no_proxy:
        console.print(f"  export NO_PROXY={','.join(cfg.proxy.no_proxy)}")
    console.print()

    console.print("[bold]Claude Code:[/]")
    console.print("  # Set in your shell before running claude:")
    console.print("  export HTTP_PROXY=http://127.0.0.1:9090")
    console.print("  export HTTPS_PROXY=http://127.0.0.1:9090")
    console.print("  claude")
    console.print()

    console.print("[bold]Cursor IDE:[/]")
    console.print("  # Add to your shell profile (.bashrc, .zshrc):")
    console.print("  export HTTP_PROXY=http://127.0.0.1:9090")
    console.print("  export HTTPS_PROXY=http://127.0.0.1:9090")
    console.print("  # Then restart Cursor from that terminal")
    console.print()

    console.print("[bold]curl:[/]")
    console.print("  curl -x http://127.0.0.1:9090 https://api.anthropic.com/v1/messages ...")
    console.print()

    console.print("[bold]Python requests:[/]")
    console.print("  import requests")
    console.print('  proxies = {"http": "http://127.0.0.1:9090", "https": "http://127.0.0.1:9090"}')
    console.print("  requests.post(url, proxies=proxies, verify=False)")
    console.print()
    console.print("[bold]LAN capture (listen on all interfaces):[/]")
    console.print("  lli watch --lan")
    console.print("  # It will print the detected LAN IP + port for you.")


def _show_config(config_path: str | None) -> None:
    """Display current configuration."""
    cfg = load_config(config_path)

    console.print("[bold cyan]Current Configuration[/]")
    console.print("=" * 50)
    console.print()

    console.print("[bold]Proxy:[/]")
    console.print(f"  Host: {cfg.proxy.host}")
    console.print(f"  Port: {cfg.proxy.port}")
    if cfg.proxy.no_proxy:
        console.print(f"  No-proxy: {', '.join(cfg.proxy.no_proxy)}")
    else:
        console.print("  No-proxy: (not set)")
    if cfg.proxy.upstream_ca_cert:
        console.print(f"  Upstream CA cert: {cfg.proxy.upstream_ca_cert}")
    else:
        console.print("  Upstream CA cert: (not set)")
    console.print()

    console.print("[bold]URL Filters:[/]")
    console.print("  Include patterns:")
    for pattern in cfg.filter.include_patterns:
        console.print(f"    - {pattern}")
    if cfg.filter.exclude_patterns:
        console.print("  Exclude patterns:")
        for pattern in cfg.filter.exclude_patterns:
            console.print(f"    - {pattern}")
    console.print()

    console.print("[bold]Storage:[/]")
    default_db = get_default_trace_dir() / DEFAULT_DB_FILENAME
    console.print(f"  Database path: {cfg.storage.db_path or default_db}")
    console.print(f"  Save raw chunks: {cfg.storage.save_raw_chunks}")
    console.print(f"  Capture idle traffic: {cfg.storage.capture_idle}")
    console.print()

    console.print("[bold]Masking:[/]")
    console.print(f"  Mask auth headers: {cfg.masking.mask_auth_headers}")
    console.print(f"  Sensitive headers: {', '.join(cfg.masking.sensitive_headers)}")
    console.print()

    console.print("[bold]Session Detection:[/]")
    console.print(f"  Mode: {cfg.session.mode}")
    console.print(f"  Idle timeout: {cfg.session.idle_timeout_seconds}s")
    console.print(f"  Fallback: {cfg.session.fallback} ({cfg.session.fallback_idle_seconds}s)")
    console.print(f"  Built-in rules: {cfg.session.enable_builtin_rules}")
    console.print(f"  Wildcard header: {cfg.session.enable_wildcard_header}")
    if cfg.session.rules:
        console.print("  Custom rules:")
        for rule in cfg.session.rules:
            source = rule.header or rule.body_path
            console.print(f"    - {rule.name}: {source}")
