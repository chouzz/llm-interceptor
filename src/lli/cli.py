"""
Command-line interface for LLM Interceptor.

Provides the `lli` command with subcommands for watch,
merge, split, config, and stats.
"""

from __future__ import annotations

import asyncio
import re
import shlex
import socket
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlparse

import click
from rich.console import Group
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from lli import __version__
from lli.config import (
    SessionRuleConfig,
    get_cert_info,
    get_default_trace_dir,
    get_legacy_trace_dirs,
    load_config,
)
from lli.db import DEFAULT_DB_FILENAME, TraceStore, _is_legacy_session_dir, resolve_db_path
from lli.net import detect_primary_ipv4, reachable_host_for_listen_host
from lli.session_resolver import sanitize_slug

if TYPE_CHECKING:
    from lli.config import LLIConfig
    from lli.watch import AutoSessionManager, WatchManager

from lli.logger import get_console, setup_logger
from lli.merger import merge_streams
from lli.splitter import split_records
from lli.storage import count_records

# Use the shared console from logger module for coordinated output
# This ensures proper coordination between Live displays and logging
console = get_console()


@click.group()
@click.version_option(version=__version__)
@click.option(
    "--config",
    "-c",
    "config_path",
    type=click.Path(exists=True),
    help="Path to configuration file (TOML or YAML)",
)
@click.pass_context
def main(ctx: click.Context, config_path: str | None) -> None:
    """
    LLM Interceptor (LLI) - MITM Proxy for LLM Traffic Analysis.

    Intercept, analyze, and log communications between AI coding tools/agents
    and their backend LLM APIs.
    """
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config_path


@main.command()
@click.option(
    "--input",
    "-i",
    "input_file",
    type=click.Path(exists=True),
    required=True,
    help="Input JSONL file with raw streaming chunks",
)
@click.option(
    "--output",
    "-o",
    "output_file",
    type=click.Path(),
    required=True,
    help="Output JSONL file for merged records",
)
def merge(input_file: str, output_file: str) -> None:
    """
    Merge streaming response chunks into complete records.

    Reads a JSONL file containing raw streaming chunks and produces
    a new file with complete request-response pairs.

    Example:

        lli merge --input raw_trace.jsonl --output merged.jsonl
    """
    setup_logger("INFO")

    console.print(f"[cyan]Merging:[/] {input_file} → {output_file}")

    try:
        stats = merge_streams(input_file, output_file)

        # Display results
        table = Table(title="Merge Statistics", show_header=False)
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="green")

        table.add_row("Total Requests", str(stats["total_requests"]))
        table.add_row("Streaming Requests", str(stats["streaming_requests"]))
        table.add_row("Non-Streaming Requests", str(stats["non_streaming_requests"]))
        table.add_row("Incomplete Requests", str(stats["incomplete_requests"]))
        table.add_row("Total Chunks Processed", str(stats["total_chunks_processed"]))

        console.print()
        console.print(table)
        console.print(f"\n[green]✓ Output saved to:[/] {output_file}")

    except FileNotFoundError:
        console.print(f"[red]Error:[/] Input file not found: {input_file}")
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]Error:[/] {e}")
        sys.exit(1)


@main.command()
@click.option(
    "--input",
    "-i",
    "input_file",
    type=click.Path(exists=True),
    required=True,
    help="Input merged JSONL file",
)
@click.option(
    "--output-dir",
    "-o",
    "output_dir",
    type=click.Path(),
    default="./split_output",
    help="Output directory for split files (default: ./split_output)",
)
def split(input_file: str, output_dir: str) -> None:
    """
    Split merged JSONL into individual JSON files for analysis.

    Reads a merged JSONL file and produces individual JSON files
    for each request and response record.

    Output files are named: {index:03d}_{type}_{timestamp}.json
    Example files: 001_request_2025-11-26_14-12-47.json
                   001_response_2025-11-26_14-12-47.json

    Example:

        lli split --input merged.jsonl --output-dir ./analysis
    """
    setup_logger("INFO")

    console.print(f"[cyan]Splitting:[/] {input_file} → {output_dir}/")

    try:
        stats = split_records(input_file, output_dir)

        # Display results
        table = Table(title="Split Statistics", show_header=False)
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="green")

        table.add_row("Total Records", str(stats["total_records"]))
        table.add_row("Request Files", str(stats["request_files"]))
        table.add_row("Response Files", str(stats["response_files"]))
        table.add_row("Errors", str(stats["errors"]))

        console.print()
        console.print(table)
        console.print(f"\n[green]✓ Output saved to:[/] {output_dir}/")

    except FileNotFoundError:
        console.print(f"[red]Error:[/] Input file not found: {input_file}")
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]Error:[/] {e}")
        sys.exit(1)


@main.command()
@click.option(
    "--input",
    "-i",
    "input_file",
    type=click.Path(exists=True),
    required=True,
    help="Input raw global capture JSONL file (e.g. all_captured_*.jsonl)",
)
@click.option(
    "--output-dir",
    "-o",
    "output_dir",
    type=click.Path(),
    default="./resplit_output",
    show_default=True,
    help="Output directory for resplit session folders",
)
@click.option(
    "--session-header",
    multiple=True,
    help="Custom request header for session ID, e.g. 'X-My-Session-Id' or 'agent:X-Header'",
)
@click.option(
    "--fallback",
    type=click.Choice(["conversation_prefix", "idle_window", "unassigned", "ignore"]),
    default=None,
    help="Override fallback grouping strategy",
)
@click.option(
    "--idle-timeout",
    type=int,
    default=None,
    help="Override fallback idle window in seconds",
)
@click.pass_context
def resplit(
    ctx: click.Context,
    input_file: str,
    output_dir: str,
    session_header: tuple[str, ...],
    fallback: str | None,
    idle_timeout: int | None,
) -> None:
    """
    Re-split a global raw JSONL capture file into session directories.

    Applies the same session-ID rules, previous_response_id chaining, and
    conversation prefix lineage matching used by automatic `lli watch`.

    Example:

        lli resplit --input traces/all_captured_20261208.jsonl --output-dir ./traces
    """
    from lli.resplit import resplit_jsonl

    setup_logger("INFO")
    config = load_config(ctx.obj.get("config_path"))
    if session_header:
        cli_rules = [_parse_session_header_option(spec) for spec in session_header]
        config.session.rules = [*cli_rules, *config.session.rules]
    if fallback is not None:
        config.session.fallback = fallback  # type: ignore[assignment]
    if idle_timeout is not None:
        if idle_timeout < 1:
            raise click.BadParameter("--idle-timeout must be >= 1", param_hint="'--idle-timeout'")
        config.session.fallback_idle_seconds = idle_timeout

    console.print(f"[cyan]Resplitting:[/] {input_file} → {output_dir}/")

    try:
        stats = resplit_jsonl(
            input_file,
            output_dir,
            session_config=config.session,
            masking_config=config.masking,
        )

        table = Table(title="Resplit Statistics", show_header=False)
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="green")

        table.add_row("Total Requests", str(stats["total_requests"]))
        table.add_row("Sessions Created", str(stats["sessions_created"]))
        table.add_row("Request Files", str(stats["request_files"]))
        table.add_row("Response Files", str(stats["response_files"]))
        table.add_row("Ignored Requests", str(stats["ignored_requests"]))

        console.print()
        console.print(table)
        console.print(f"\n[green]✓ Sessions saved under:[/] {output_dir}/")
        if stats["sessions_created"] > 0:
            target_db = (
                resolve_db_path(None, config.storage.db_path) if config.storage.db_path else None
            )
            import_cmd = escape(_format_import_command(output_dir, target_db))
            console.print(
                f"[dim]Tip:[/] Run [bold]{import_cmd}[/] "
                "to load resplit sessions into SQLite (`lli.db`) for the Web UI and `lli stats`.",
                soft_wrap=True,
            )

    except FileNotFoundError:
        console.print(f"[red]Error:[/] Input file not found: {input_file}")
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]Error:[/] {e}")
        sys.exit(1)


@main.command()
@click.option(
    "--cert-help",
    is_flag=True,
    help="Show certificate installation instructions",
)
@click.option(
    "--proxy-help",
    is_flag=True,
    help="Show proxy configuration instructions",
)
@click.option(
    "--show",
    is_flag=True,
    help="Show current configuration",
)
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
        # Show all help by default
        _show_cert_help()
        console.print()
        _show_proxy_help()


def _show_cert_help() -> None:
    """Display certificate installation instructions."""
    cert_info = get_cert_info()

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
    config = load_config()
    console.print("[bold cyan]Proxy Configuration Guide[/]")
    console.print("=" * 50)
    console.print()

    console.print("[bold]Environment Variables (Shell):[/]")
    console.print("  export HTTP_PROXY=http://127.0.0.1:9090")
    console.print("  export HTTPS_PROXY=http://127.0.0.1:9090")
    if config.proxy.no_proxy:
        console.print(f"  export NO_PROXY={','.join(config.proxy.no_proxy)}")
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
    config = load_config(config_path)

    console.print("[bold cyan]Current Configuration[/]")
    console.print("=" * 50)
    console.print()

    # Proxy settings
    console.print("[bold]Proxy:[/]")
    console.print(f"  Host: {config.proxy.host}")
    console.print(f"  Port: {config.proxy.port}")
    if config.proxy.no_proxy:
        console.print(f"  No-proxy: {', '.join(config.proxy.no_proxy)}")
    else:
        console.print("  No-proxy: (not set)")
    if config.proxy.upstream_ca_cert:
        console.print(f"  Upstream CA cert: {config.proxy.upstream_ca_cert}")
    else:
        console.print("  Upstream CA cert: (not set)")
    console.print()

    # Filter settings
    console.print("[bold]URL Filters:[/]")
    console.print("  Include patterns:")
    for pattern in config.filter.include_patterns:
        console.print(f"    - {pattern}")
    if config.filter.exclude_patterns:
        console.print("  Exclude patterns:")
        for pattern in config.filter.exclude_patterns:
            console.print(f"    - {pattern}")
    console.print()

    # Storage settings
    console.print("[bold]Storage:[/]")
    default_db = get_default_trace_dir() / DEFAULT_DB_FILENAME
    console.print(f"  Database path: {config.storage.db_path or default_db}")
    console.print(f"  Save raw chunks: {config.storage.save_raw_chunks}")
    console.print(f"  Capture idle traffic: {config.storage.capture_idle}")
    console.print()

    # Masking settings
    console.print("[bold]Masking:[/]")
    console.print(f"  Mask auth headers: {config.masking.mask_auth_headers}")
    console.print(f"  Sensitive headers: {', '.join(config.masking.sensitive_headers)}")
    console.print()

    # Session settings
    console.print("[bold]Session Detection:[/]")
    console.print(f"  Mode: {config.session.mode}")
    console.print(f"  Idle timeout: {config.session.idle_timeout_seconds}s")
    console.print(
        f"  Fallback: {config.session.fallback} ({config.session.fallback_idle_seconds}s)"
    )
    console.print(f"  Built-in rules: {config.session.enable_builtin_rules}")
    console.print(f"  Wildcard header: {config.session.enable_wildcard_header}")
    if config.session.rules:
        console.print("  Custom rules:")
        for rule in config.session.rules:
            source = rule.header or rule.body_path
            console.print(f"    - {rule.name}: {source}")


@main.command()
@click.argument("target", type=click.Path(exists=True), required=False, default=None)
@click.pass_context
def stats(ctx: click.Context, target: str | None) -> None:
    """
    Display statistics for a SQLite trace database or legacy JSONL trace file.

    Examples:

        lli stats

        lli stats ./traces/lli.db

        lli stats my_trace.jsonl
    """
    setup_logger("INFO")
    config = load_config(ctx.obj.get("config_path") if ctx.obj else None)

    if target is None:
        target_path = resolve_db_path(get_default_trace_dir(), config.storage.db_path)
    else:
        target_path = Path(target).expanduser()
        if target_path.is_dir():
            target_path = resolve_db_path(target_path)

    if not target_path.exists():
        console.print(f"[red]Error:[/] Trace file not found: {target_path}")
        sys.exit(1)

    if target_path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
        store = TraceStore(target_path)
        try:
            summary = store.get_stats()
        finally:
            store.close()

        size_kb = summary["db_bytes"] / 1024.0
        size_str = f"{size_kb / 1024.0:.2f} MB" if size_kb >= 1024 else f"{size_kb:.1f} KB"

        table = Table(title=f"SQLite Trace Statistics ({target_path})")
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="green", justify="right")

        table.add_row("Database Size", size_str)
        table.add_row(
            "Sessions (Visible / Total)",
            f"{summary['sessions_visible']} / {summary['sessions_total']}",
        )
        table.add_row("Cancelled Sessions", str(summary["sessions_cancelled"]))
        table.add_row("Exchanges", str(summary["exchanges_total"]))
        table.add_row("Failed Exchanges", str(summary["exchanges_failed"]))
        table.add_row("Orphan Requests", str(summary["exchanges_orphan"]))
        table.add_row("Input Tokens", f"{summary['input_tokens']:,}")
        table.add_row("Output Tokens", f"{summary['output_tokens']:,}")
        table.add_row("Total Tokens", f"{summary['total_tokens']:,}")
        table.add_row("Total Latency", f"{summary['total_latency_ms']:.1f} ms")
        table.add_row("Raw SSE Chunks", str(summary["raw_chunks_total"]))
        console.print(table)

        if summary["top_models"]:
            model_table = Table(title="Top Models")
            model_table.add_column("Model", style="cyan")
            model_table.add_column("Exchanges", style="green", justify="right")
            model_table.add_column("Total Tokens", style="magenta", justify="right")
            for m in summary["top_models"]:
                model_table.add_row(m["model"], str(m["count"]), f"{m['total_tokens']:,}")
            console.print()
            console.print(model_table)
        return

    counts = count_records(target_path)

    table = Table(title=f"Statistics for {target_path}")
    table.add_column("Record Type", style="cyan")
    table.add_column("Count", style="green", justify="right")

    total = 0
    for record_type, count in sorted(counts.items()):
        table.add_row(record_type, str(count))
        total += count

    table.add_row("─" * 20, "─" * 10)
    table.add_row("[bold]Total[/]", f"[bold]{total}[/]")

    console.print(table)


@main.command("import")
@click.argument("source", type=click.Path(exists=True), required=False, default=None)
@click.option(
    "--db",
    "db_path",
    type=click.Path(),
    default=None,
    help="Target SQLite database path (default: <output-dir>/lli.db)",
)
@click.option(
    "--output-dir",
    "-o",
    "output_dir",
    type=click.Path(),
    default=None,
    help="Traces directory containing lli.db (default: ~/.lli)",
)
@click.option(
    "--overwrite",
    is_flag=True,
    default=False,
    help="Overwrite sessions that already exist in SQLite",
)
@click.pass_context
def import_traces(
    ctx: click.Context,
    source: str | None,
    db_path: str | None,
    output_dir: str | None,
    overwrite: bool,
) -> None:
    """
    Import legacy JSON session directories into SQLite (`lli.db`).

    SOURCE can be either a traces root directory containing session folders
    or a single session directory. When omitted, scans legacy default trace
    locations (`./traces`, the pre-v3.0.0 OS trace directory, and `~/.lli`).

    Examples:

        lli import

        lli import ./traces

        lli import ./traces/session_20260825_071449_354825 --overwrite
    """
    setup_logger("INFO")
    config = load_config(ctx.obj.get("config_path"))

    expanded_output_dir = Path(output_dir).expanduser() if output_dir is not None else None
    target_db = resolve_db_path(expanded_output_dir, db_path or config.storage.db_path)

    checked_candidates: list[Path] = []
    if source is not None:
        source_paths = [Path(source).expanduser()]
    elif expanded_output_dir is not None:
        source_paths = [expanded_output_dir]
    else:
        raw_candidates = [*get_legacy_trace_dirs(), get_default_trace_dir()]
        seen: set[Path] = set()
        for candidate in raw_candidates:
            resolved = _safe_resolve(candidate)
            if resolved in seen:
                continue
            seen.add(resolved)
            checked_candidates.append(candidate)
        source_paths = [
            p for p in checked_candidates if p.is_dir() and _count_legacy_session_dirs(p) > 0
        ]

    stats_res = {
        "sessions_imported": 0,
        "sessions_skipped": 0,
        "exchanges_imported": 0,
        "annotations_imported": 0,
        "errors": 0,
    }

    if not source_paths:
        checked_display = ", ".join(escape(str(p)) for p in checked_candidates)
        console.print(
            f"[yellow]No legacy JSON session folders found in:[/] {checked_display}\n"
            "Pass an explicit directory with [bold]lli import <path>[/] "
            "if your sessions are stored elsewhere."
        )
    else:
        store = TraceStore(target_db)
        try:
            for src in source_paths:
                console.print(f"[cyan]Importing:[/] {src} → {target_db}")
                res = store.import_legacy_path(src, overwrite=overwrite)
                for key in stats_res:
                    stats_res[key] += res[key]
        except Exception as exc:
            console.print(f"[red]Import failed:[/] {exc}")
            sys.exit(1)
        finally:
            store.close()

    table = Table(title="Import Summary", show_header=False)
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green", justify="right")
    table.add_row("Sessions Imported", str(stats_res["sessions_imported"]))
    table.add_row("Sessions Skipped", str(stats_res["sessions_skipped"]))
    table.add_row("Exchanges Imported", str(stats_res["exchanges_imported"]))
    table.add_row("Annotations Imported", str(stats_res["annotations_imported"]))
    table.add_row("Errors", str(stats_res["errors"]))

    console.print()
    console.print(table)
    if source_paths:
        console.print(f"\n[green]✓ Imported into:[/] {target_db}")


@main.command()
@click.argument("session_id")
@click.option(
    "--output-dir",
    "-o",
    "output_dir",
    type=click.Path(),
    required=True,
    help="Destination directory for exported JSON files",
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(),
    default=None,
    help="Source SQLite database path (default: <traces-dir>/lli.db)",
)
@click.option(
    "--traces-dir",
    type=click.Path(),
    default=None,
    help="Traces directory containing lli.db (default: ~/.lli)",
)
@click.option(
    "--overwrite",
    is_flag=True,
    default=False,
    help="Replace previous export files if destination directory is not empty",
)
@click.pass_context
def export(
    ctx: click.Context,
    session_id: str,
    output_dir: str,
    db_path: str | None,
    traces_dir: str | None,
    overwrite: bool,
) -> None:
    """
    Export a session from SQLite back into classic JSON files.

    Example:

        lli export session_20260825_071449_354825 -o ./exported_session
    """
    setup_logger("INFO")
    config = load_config(ctx.obj.get("config_path"))
    target_db = resolve_db_path(traces_dir, db_path or config.storage.db_path)

    if not target_db.exists():
        console.print(f"[red]Error:[/] Database not found: {target_db}")
        sys.exit(1)

    store = TraceStore(target_db)
    try:
        res = store.export_session_to_dir(
            session_id,
            Path(output_dir).expanduser(),
            overwrite=overwrite,
        )
    except KeyError:
        console.print(f"[red]Error:[/] Session not found: {session_id}")
        sys.exit(1)
    except Exception as exc:
        console.print(f"[red]Export failed:[/] {exc}")
        sys.exit(1)
    finally:
        store.close()

    console.print(
        f"[green]✓ Exported[/] [cyan]{res['session_id']}[/] "
        f"({res['request_files']} requests, {res['response_files']} responses) "
        f"→ [cyan]{res['output_dir']}[/]"
    )


@main.command()
@click.option(
    "--port",
    "-p",
    type=int,
    default=9090,
    show_default=True,
    help="Proxy server port (default: 9090)",
)
@click.option(
    "--lan",
    is_flag=True,
    help="Listen on the LAN (bind proxy to 0.0.0.0) and print a reachable LAN IP.",
)
@click.option(
    "--output-dir",
    "--log-dir",
    "-o",
    "output_dir",
    type=click.Path(),
    help="Root output directory (default: ~/.lli)",
)
@click.option(
    "--include",
    "-i",
    multiple=True,
    help="Additional URL patterns to include (glob pattern, e.g. '*api.example.com*')",
)
@click.option(
    "--exclude",
    "-x",
    multiple=True,
    help=(
        "URL patterns to exclude (glob). Excluded URLs won't be captured and will also be "
        "bypassed via mitmproxy ignore_hosts (best-effort)."
    ),
)
@click.option(
    "--debug",
    is_flag=True,
    help="Enable debug mode with verbose logging",
)
@click.option(
    "--ui/--no-ui",
    default=True,
    show_default=True,
    help="Launch the Web UI (use --no-ui to disable)",
)
@click.option(
    "--ui-host",
    default="127.0.0.1",
    show_default=True,
    help="Host interface for the web UI (use 0.0.0.0 to expose on the network)",
)
@click.option(
    "--ui-port",
    default=48080,
    show_default=True,
    type=int,
    help="Port for the web UI",
)
@click.option(
    "--upstream-ca-cert",
    type=click.Path(exists=False),
    default=None,
    help="Path to PEM or CA bundle for trusting upstream (e.g. corporate proxy) certificates",
)
@click.option(
    "--auto",
    "auto_mode",
    is_flag=True,
    default=False,
    help="Force automatic session-ID-based capture mode (default)",
)
@click.option(
    "--manual",
    "manual_mode",
    is_flag=True,
    default=False,
    help="Use legacy interactive Enter-to-start/stop capture mode",
)
@click.option(
    "--session-header",
    multiple=True,
    help=(
        "Custom request header for session ID, e.g. 'X-My-Session-Id' or "
        "'my-agent:X-My-Session-Id' (highest priority)"
    ),
)
@click.option(
    "--fallback",
    type=click.Choice(["conversation_prefix", "idle_window", "unassigned", "ignore"]),
    default=None,
    help="Override fallback grouping strategy in auto watch mode",
)
@click.option(
    "--idle-timeout",
    type=int,
    default=None,
    help="Idle timeout in seconds before closing an auto-captured session",
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(),
    default=None,
    help="SQLite database path (default: <output-dir>/lli.db)",
)
@click.option(
    "--save-raw-chunks",
    is_flag=True,
    default=False,
    help="Persist raw SSE chunks into SQLite (off by default)",
)
@click.pass_context
def watch(
    ctx: click.Context,
    port: int,
    lan: bool,
    output_dir: str,
    include: tuple[str, ...],
    exclude: tuple[str, ...],
    debug: bool,
    ui: bool,
    ui_host: str,
    ui_port: int,
    upstream_ca_cert: str | None,
    auto_mode: bool,
    manual_mode: bool,
    session_header: tuple[str, ...],
    fallback: str | None,
    idle_timeout: int | None,
    db_path: str | None,
    save_raw_chunks: bool,
) -> None:
    """
    Start watch mode for continuous session capture.

    By default, watch mode runs in automatic session-ID mode: incoming requests
    are grouped into separate SQLite sessions using explicit session headers
    (e.g. X-Claude-Code-Session-Id), custom rules, or fallback grouping, with no
    manual keypresses required.

    Use --manual for the legacy interactive Enter-to-start/stop capture loop.

    Examples:

        lli watch

        lli watch --session-header X-Cursor-Session-Id

        lli watch --session-header my-agent:X-My-Session-Id

        lli watch --manual

        lli watch --port 9090 --output-dir ./my_traces

        lli watch --include "*my-custom-api.com*"

        lli watch --exclude "*example.com/health*" --exclude "*example.com/metrics*"

        lli watch --upstream-ca-cert /path/to/corporate-ca.pem

    Configure your target application to use this proxy (replace the port as needed):

        export HTTP_PROXY=http://127.0.0.1:9090

        export HTTPS_PROXY=http://127.0.0.1:9090

        export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem
    """
    from lli.watch import AutoSessionManager, WatchManager

    if auto_mode and manual_mode:
        raise click.UsageError("--auto and --manual cannot be used together")
    if idle_timeout is not None and idle_timeout < 0:
        raise click.BadParameter("--idle-timeout must be >= 0", param_hint="'--idle-timeout'")

    # Load configuration
    config = load_config(ctx.obj.get("config_path"))

    if session_header:
        cli_rules = [_parse_session_header_option(spec) for spec in session_header]
        config.session.rules = [*cli_rules, *config.session.rules]
    if fallback is not None:
        config.session.fallback = fallback  # type: ignore[assignment]
    if idle_timeout is not None:
        config.session.idle_timeout_seconds = idle_timeout

    if manual_mode:
        effective_mode = "manual"
    elif auto_mode:
        effective_mode = "auto"
    else:
        effective_mode = config.session.mode

    # Apply CLI overrides only when explicitly provided
    port_source = ctx.get_parameter_source("port")
    if port_source == click.core.ParameterSource.DEFAULT:
        port = config.proxy.port
    else:
        config.proxy.port = port

    # Apply proxy host rules:
    # - With --lan: bind to all interfaces (0.0.0.0) and show LAN IP in help text.
    # - Without --lan: always default to loopback (127.0.0.1) as requested.
    if lan:
        config.proxy.host = "0.0.0.0"
    else:
        config.proxy.host = "127.0.0.1"

    # CLI override for upstream CA cert (explicit --upstream-ca-cert overrides config/env)
    if upstream_ca_cert is not None:
        config.proxy.upstream_ca_cert = upstream_ca_cert

    # Add custom glob patterns (user-provided via CLI)
    for pattern in include:
        config.filter.include_globs.append(pattern)

    # Exclude patterns provided via CLI:
    # - Always exclude from capture (filter.exclude_globs)
    # - Also bypass interception via mitmproxy ignore_hosts (proxy.no_proxy)
    #   so these requests don't get MITM'd.
    for pattern in exclude:
        config.filter.exclude_globs.append(pattern)
        config.proxy.no_proxy = config.proxy.no_proxy or []
        config.proxy.no_proxy.append(_glob_to_regex(pattern))

    if debug:
        config.logging.level = "DEBUG"

    # Determine output directory
    if output_dir is None:
        output_dir = str(get_default_trace_dir())
    else:
        output_dir = str(Path(output_dir).expanduser())

    # Setup logging
    setup_logger(config.logging.level, config.logging.log_file)

    # Check certificate
    cert_info = get_cert_info()
    if not cert_info["exists"]:
        console.print(
            "[yellow]⚠ mitmproxy CA certificate not found.[/]\n"
            "  Run 'lli config --cert-help' for installation instructions.\n"
            "  The certificate will be generated on first run.\n"
        )

    effective_db_path = resolve_db_path(output_dir, db_path or config.storage.db_path)
    effective_save_raw = save_raw_chunks or config.storage.save_raw_chunks

    # Create watch manager
    watch_manager: WatchManager | AutoSessionManager
    if effective_mode == "auto":
        watch_manager = AutoSessionManager(
            output_dir=output_dir,
            port=port,
            session_config=config.session,
            masking_config=config.masking,
            db_path=effective_db_path,
            save_raw_chunks=effective_save_raw,
            capture_idle=config.storage.capture_idle,
        )
    else:
        watch_manager = WatchManager(
            output_dir=output_dir,
            port=port,
            db_path=effective_db_path,
            save_raw_chunks=effective_save_raw,
            capture_idle=config.storage.capture_idle,
        )

    # Initialize watch manager before starting UI server so SQLite schema is ready
    watch_manager.initialize()
    _warn_legacy_sessions_if_empty(Path(output_dir), watch_manager.store)

    # Launch UI server if requested
    ui_url: str | None = None
    ui_status: Literal["started", "already_running", "disabled"] = "disabled"
    if ui:
        from lli.server import run_server

        ui_url = f"http://{reachable_host_for_listen_host(ui_host)}:{ui_port}"
        if _is_port_in_use(ui_host, ui_port):
            ui_status = "already_running"
        else:
            server_thread = threading.Thread(
                target=run_server,
                args=(watch_manager,),
                kwargs={"host": ui_host, "port": ui_port},
                daemon=True,
            )
            server_thread.start()
            ui_status = "started"

    # Display startup info
    _display_watch_banner(
        port,
        output_dir,
        watch_manager.db_path,
        config,
        lan=lan,
        mode=effective_mode,
        ui_url=ui_url,
        ui_status=ui_status,
        debug=debug,
    )

    # State for controlling the event loop
    stop_event = threading.Event()

    def run_proxy_in_thread() -> None:
        """Run the proxy in a separate thread."""
        from lli.proxy import run_watch_proxy

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(run_watch_proxy(config, watch_manager))
        except Exception as e:
            if not stop_event.is_set():
                console.print(f"[red]Proxy error:[/] {e}")
        finally:
            loop.close()

    # Start proxy in background thread
    proxy_thread = threading.Thread(target=run_proxy_in_thread, daemon=True)
    proxy_thread.start()

    try:
        if effective_mode == "auto":
            assert isinstance(watch_manager, AutoSessionManager)
            _run_auto_watch_loop(watch_manager, stop_event)
        else:
            assert isinstance(watch_manager, WatchManager)
            _run_watch_loop(watch_manager, stop_event)
    except KeyboardInterrupt:
        console.print("\n[cyan]Watch mode stopped.[/]")
    finally:
        stop_event.set()
        sessions_count = 0
        try:
            sessions_count = watch_manager.store.get_stats()["sessions_visible"]
        except Exception:
            pass
        watch_manager.shutdown()

        console.print(f"\n[green]Sessions in DB:[/] {sessions_count}")
        console.print(f"[green]Database:[/] {watch_manager.db_path.absolute()}")


@main.command()
@click.argument("command", nargs=-1, required=True)
@click.option(
    "--label",
    "-l",
    default=None,
    help="Label for the run directory (e.g. --label codex gives run_<ts>_codex)",
)
@click.option(
    "--output-dir",
    "-o",
    "output_root",
    type=click.Path(),
    default=None,
    help="Traces root directory for lli.db (default: ~/.lli)",
)
@click.option(
    "--include",
    "-i",
    multiple=True,
    help="Additional URL patterns to include (glob pattern, e.g. '*api.example.com*')",
)
@click.option(
    "--exclude",
    "-x",
    multiple=True,
    help="URL patterns to exclude (glob). Excluded URLs won't be captured and will also be "
    "bypassed via mitmproxy ignore_hosts (best-effort).",
)
@click.option(
    "--drain-timeout",
    type=float,
    default=15.0,
    show_default=True,
    help="Seconds to wait for in-flight responses after the command exits",
)
@click.option(
    "--upstream-ca-cert",
    type=click.Path(exists=False),
    default=None,
    help="Path to PEM or CA bundle for trusting upstream (e.g. corporate proxy) certificates",
)
@click.option(
    "--debug",
    is_flag=True,
    help="Enable debug mode with verbose logging",
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(),
    default=None,
    help="SQLite database path (default: <output-dir>/lli.db)",
)
@click.option(
    "--save-raw-chunks",
    is_flag=True,
    default=False,
    help="Persist raw SSE chunks into SQLite (off by default)",
)
@click.pass_context
def run(
    ctx: click.Context,
    command: tuple[str, ...],
    label: str | None,
    output_root: str | None,
    include: tuple[str, ...],
    exclude: tuple[str, ...],
    drain_timeout: float,
    upstream_ca_cert: str | None,
    debug: bool,
    db_path: str | None,
    save_raw_chunks: bool,
) -> None:
    """
    Run a command with automatic LLM traffic capture (no keypresses needed).

    Starts an ephemeral capture proxy, spawns COMMAND with proxy and CA
    environment variables injected, and when the command exits: drains
    in-flight responses, persists the session and run metadata into SQLite
    (`lli.db`), and exits with the command's exit code.

    Examples:

        lli run -- claude -p "fix the failing test"

        lli run --label codex -- codex exec "review src/"

        lli run --include "*my-llm.example.com*" -- curl -s https://api.example.com/health
    """
    from lli.runner import run_wrapped_command

    config = load_config(ctx.obj.get("config_path"))

    if upstream_ca_cert is not None:
        config.proxy.upstream_ca_cert = upstream_ca_cert

    for pattern in include:
        config.filter.include_globs.append(pattern)

    for pattern in exclude:
        config.filter.exclude_globs.append(pattern)
        config.proxy.no_proxy = config.proxy.no_proxy or []
        config.proxy.no_proxy.append(_glob_to_regex(pattern))

    if debug:
        config.logging.level = "DEBUG"

    setup_logger(config.logging.level, config.logging.log_file)

    cert_info = get_cert_info()
    if not cert_info["exists"]:
        console.print(
            "[yellow]⚠ mitmproxy CA certificate not found.[/]\n"
            "  It will be generated on first run; HTTPS interception may fail\n"
            "  for the wrapped command until it exists.\n"
        )

    console.print(f"[cyan]▶ lli run:[/] {' '.join(command)}")

    try:
        result = asyncio.run(
            run_wrapped_command(
                list(command),
                config=config,
                label=label,
                output_root=output_root,
                db_path=db_path,
                save_raw_chunks=True if save_raw_chunks else None,
                drain_timeout=drain_timeout,
            )
        )
    except Exception as e:
        console.print(f"[red]Run failed:[/] {e}")
        sys.exit(1)

    console.print()
    status = "interrupted" if result.interrupted else "finished"
    console.print(
        f"[green]✔[/] Session [cyan]{result.session_id}[/] {status} "
        f"(exit code {result.exit_code}, {result.requests_captured} requests captured)"
    )
    console.print(f"  Database: [cyan]{result.db_path}[/]")

    sys.exit(result.exit_code)


@main.command()
@click.option(
    "--host",
    default="127.0.0.1",
    show_default=True,
    help="Host interface to bind the web UI (use 0.0.0.0 to expose on the network)",
)
@click.option(
    "--port",
    "-p",
    default=48080,
    show_default=True,
    type=int,
    help="Port for the web UI",
)
@click.option(
    "--output-dir",
    "-o",
    "output_dir",
    type=click.Path(),
    default=None,
    help="Traces directory to serve (default: ~/.lli)",
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(),
    default=None,
    help="SQLite database path (default: <output-dir>/lli.db)",
)
@click.pass_context
def serve(
    ctx: click.Context,
    host: str,
    port: int,
    output_dir: str | None,
    db_path: str | None,
) -> None:
    """
    Start the web UI as a standalone, long-running server.

    Serves all captured sessions (from `lli watch` and `lli run`) and picks
    up new ones automatically as they are recorded. Keep this running in
    one terminal and capture from any other terminal.

    Examples:

        lli serve

        lli serve --port 48080 --output-dir ./traces
    """
    from lli.server import StaticTracesProvider, run_server

    setup_logger("INFO")
    config = load_config(ctx.obj.get("config_path") if ctx.obj else None)

    if output_dir is None:
        output_dir = str(get_default_trace_dir())
    else:
        output_dir = str(Path(output_dir).expanduser())

    if _is_port_in_use(host, port):
        ui_url = f"http://{reachable_host_for_listen_host(host)}:{port}"
        console.print(
            f"[red]Error:[/] Port {port} is already in use.\n"
            f"  If a web UI is already running at {ui_url}, just reuse it;\n"
            "  otherwise pick another port with --port."
        )
        sys.exit(1)

    traces_dir = Path(output_dir)
    effective_db_path = resolve_db_path(traces_dir, db_path or config.storage.db_path)
    provider = StaticTracesProvider(output_dir=traces_dir, db_path=effective_db_path)

    ui_url = f"http://{reachable_host_for_listen_host(host)}:{port}"
    console.print(
        Panel.fit(
            f"[bold cyan]LLI Web UI[/]\n[dim]Standalone session viewer[/]\n\n"
            f"Serving traces from: [cyan]{provider.db_path.absolute()}[/]\n"
            f"Analyze sessions at: [bold link={ui_url}]{ui_url}[/]\n\n"
            f"[dim]New sessions from `lli watch` / `lli run` appear automatically "
            "(Ctrl+C to stop).[/]",
            border_style="cyan",
        )
    )

    try:
        _warn_legacy_sessions_if_empty(traces_dir, provider.store)
        run_server(provider, host=host, port=port)
    except KeyboardInterrupt:
        console.print("\n[cyan]Web UI stopped.[/]")
    finally:
        provider.close()


def _format_import_command(
    source_dir: Path | str,
    db_path: Path | None = None,
) -> str:
    """Build a shell-safe `lli import` command string."""
    cmd = f"lli import {shlex.quote(str(source_dir))}"
    if db_path is not None:
        cmd = f"{cmd} --db {shlex.quote(str(db_path))}"
    return cmd


def _count_legacy_session_dirs(traces_dir: Path) -> int:
    """Count legacy JSON session subdirectories inside *traces_dir*."""
    try:
        if not traces_dir.is_dir():
            return 0
        count = 0
        for entry in traces_dir.iterdir():
            try:
                if entry.is_dir() and _is_legacy_session_dir(entry):
                    count += 1
            except OSError:
                continue
        return count
    except OSError:
        return 0


def _safe_resolve(path: Path) -> Path:
    """Resolve a path for comparison, falling back cleanly on OS errors."""
    try:
        return path.resolve()
    except OSError:
        return path


def _warn_legacy_sessions_if_empty(traces_dir: Path, store: TraceStore) -> None:
    """Warn when SQLite has no sessions while legacy JSON session folders exist."""
    try:
        if store.has_sessions():
            return
    except Exception:
        return

    candidates: list[Path] = [traces_dir]
    default_dir = get_default_trace_dir()
    if _safe_resolve(traces_dir) == _safe_resolve(default_dir):
        seen = {_safe_resolve(traces_dir)}
        for legacy_candidate in get_legacy_trace_dirs():
            try:
                resolved = _safe_resolve(legacy_candidate)
                if legacy_candidate.is_dir() and resolved not in seen:
                    seen.add(resolved)
                    candidates.append(legacy_candidate)
            except OSError:
                pass

    for legacy_dir in candidates:
        count = _count_legacy_session_dirs(legacy_dir)
        if count > 0:
            folder_word = "folder" if count == 1 else "folders"
            import_cmd = escape(_format_import_command(legacy_dir, store.db_path))
            traces_str = escape(str(legacy_dir))
            db_str = escape(str(store.db_path))
            console.print(
                f"[yellow]⚠ Found {count} legacy JSON session {folder_word} in {traces_str}, "
                f"while SQLite database {db_str} has no sessions yet.[/]\n"
                f"  Migrate existing sessions with: [bold]{import_cmd}[/]\n",
                soft_wrap=True,
            )
            return


def _parse_session_header_option(spec: str) -> SessionRuleConfig:
    """Parse `--session-header` CLI argument (`HEADER` or `AGENT:HEADER`)."""
    raw = spec.strip()
    if not raw:
        raise click.BadParameter("Session header cannot be empty", param_hint="'--session-header'")
    if ":" in raw:
        raw_name, raw_header = raw.split(":", 1)
        header = raw_header.strip()
        name = sanitize_slug(raw_name.strip())
    else:
        header = raw
        name = sanitize_slug(header)
    if not header:
        raise click.BadParameter(
            f"Invalid --session-header specification: {spec!r}",
            param_hint="'--session-header'",
        )
    return SessionRuleConfig(name=name, header=header)


def _build_ui_section_lines(
    ui_url: str | None,
    ui_status: Literal["started", "already_running", "disabled"],
) -> list[Text]:
    """Build Section 1 (Web UI) lines for the watch startup panel."""
    lines: list[Text] = [Text("1. Web UI (Browser — View & Analyze Sessions)", style="bold green")]
    if ui_status == "started" and ui_url:
        lines.append(Text.assemble("  Open:   ", (ui_url, f"bold link {ui_url}")))
    elif ui_status == "already_running" and ui_url:
        lines.append(Text.assemble("  Open:   ", (ui_url, f"bold link {ui_url}")))
        lines.append(
            Text(
                "  (port already in use; reusing running UI — pass --no-ui to hide)",
                style="yellow",
            )
        )
    else:
        lines.append(
            Text(
                "  Disabled (--no-ui). Run `lli serve` separately to open the Web UI.",
                style="dim",
            )
        )
    return lines


def _build_proxy_section_lines(
    proxy_host: str,
    port: int,
    output_dir: str,
    db_path: Path,
    config: LLIConfig,
    mode: str,
) -> list[Text]:
    """Build Section 2 (LLM Proxy) lines for the watch startup panel."""
    lines: list[Text] = [
        Text("2. LLM Proxy (Point Coding Agent Traffic Here)", style="bold cyan"),
        Text(f"  Listen: http://{proxy_host}:{port}"),
    ]
    if mode == "auto":
        lines.append(
            Text(
                f"  Mode:   auto (fallback: {config.session.fallback} @ "
                f"{config.session.fallback_idle_seconds}s, "
                f"idle {config.session.idle_timeout_seconds}s)"
            )
        )
        if config.session.rules:
            custom_desc = ", ".join(
                f"{r.name}({r.header or r.body_path})" for r in config.session.rules
            )
            lines.append(Text(f"  Custom Rules: {custom_desc}"))
    else:
        lines.append(Text("  Mode:   manual (Enter to start/stop session, Esc to cancel)"))

    lines.append(Text(f"  DB:     {db_path}"))
    lines.append(Text(f"  Output: {output_dir}"))

    if config.proxy.upstream_ca_cert:
        ca_path = Path(config.proxy.upstream_ca_cert)
        exists_hint = ("exists", "green") if ca_path.exists() else ("file not found", "yellow")
        lines.append(
            Text.assemble(
                f"  Upstream CA:  {config.proxy.upstream_ca_cert} (",
                exists_hint,
                ")",
            )
        )
    return lines


def _display_filter_summary(config: LLIConfig) -> None:
    """Display a compact one-line summary of active URL filter rules."""
    builtin_count = len(config.filter.include_patterns)
    parts = [f"{builtin_count} built-in provider" + ("" if builtin_count == 1 else "s")]
    if config.filter.include_globs:
        include_count = len(config.filter.include_globs)
        parts.append(f"{include_count} custom include" + ("" if include_count == 1 else "s"))
    exclude_total = len(config.filter.exclude_patterns) + len(config.filter.exclude_globs)
    if exclude_total:
        parts.append(f"{exclude_total} exclude rule" + ("" if exclude_total == 1 else "s"))
    summary = ", ".join(parts)
    console.print(
        f"[dim]URL Filters: {summary} (pass --debug to list patterns)[/]",
        soft_wrap=True,
        highlight=False,
    )
    console.print()


def _display_watch_banner(
    port: int,
    output_dir: str,
    db_path: Path,
    config: LLIConfig,
    lan: bool = False,
    mode: str = "auto",
    ui_url: str | None = None,
    ui_status: Literal["started", "already_running", "disabled"] = "disabled",
    debug: bool = False,
) -> None:
    """Display the watch mode startup banner."""
    subtitle = (
        "Automatic Session-ID Capture (Ctrl+C to stop)"
        if mode == "auto"
        else "Manual Interactive Capture (Enter to start/stop)"
    )
    proxy_host = (detect_primary_ipv4() or "<your_lan_ip>") if lan else "127.0.0.1"
    panel_lines = [
        *_build_ui_section_lines(ui_url, ui_status),
        Text(""),
        *_build_proxy_section_lines(proxy_host, port, output_dir, db_path, config, mode),
    ]

    console.print()
    console.print(
        Panel.fit(
            Group(*panel_lines),
            title="[bold cyan]LLI Watch Mode[/]",
            subtitle=f"[dim]{subtitle}[/]",
            border_style="cyan",
            highlight=False,
        )
    )
    console.print()

    console.print(
        "[dim]Run in another terminal before starting "
        "Claude Code / Codex / Agy or other coding agent:[/]",
        highlight=False,
        soft_wrap=True,
    )
    console.print(
        f"  export HTTP_PROXY=http://{proxy_host}:{port}",
        markup=False,
        highlight=False,
        soft_wrap=True,
    )
    console.print(
        f"  export HTTPS_PROXY=http://{proxy_host}:{port}",
        markup=False,
        highlight=False,
        soft_wrap=True,
    )
    if config.proxy.no_proxy:
        console.print(
            f"  export NO_PROXY={','.join(config.proxy.no_proxy)}",
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
    console.print(
        "  export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem",
        markup=False,
        highlight=False,
        soft_wrap=True,
    )
    console.print()

    if debug:
        _display_filter_rules(config)
    else:
        _display_filter_summary(config)


def _display_filter_rules(config: LLIConfig) -> None:
    """Display the current URL filter rules."""
    console.print("[bold cyan]URL Filter Rules:[/]", highlight=False, soft_wrap=True)

    # Built-in include patterns (regex)
    if config.filter.include_patterns:
        console.print("  [green]Include (built-in):[/]")
        for pattern in config.filter.include_patterns:
            # Extract domain name from regex pattern for display
            # e.g., ".*api\.anthropic\.com.*" -> "api.anthropic.com"
            display = pattern.replace(r".*", "").replace("\\.", ".")
            console.print(f"    [dim]•[/] {escape(display)}", soft_wrap=True, highlight=False)

    # User-provided include globs
    if config.filter.include_globs:
        console.print("  [green]Include (custom glob):[/]")
        for pattern in config.filter.include_globs:
            console.print(
                f"    [bold green]•[/] {escape(pattern)}", soft_wrap=True, highlight=False
            )

    # Exclude patterns
    if config.filter.exclude_patterns:
        console.print("  [red]Exclude (regex):[/]")
        for pattern in config.filter.exclude_patterns:
            display = pattern.replace(r".*", "").replace("\\.", ".")
            console.print(f"    [dim]•[/] {escape(display)}", soft_wrap=True, highlight=False)

    if config.filter.exclude_globs:
        console.print("  [red]Exclude (custom glob):[/]")
        for pattern in config.filter.exclude_globs:
            console.print(f"    [bold red]•[/] {escape(pattern)}", soft_wrap=True, highlight=False)

    console.print()


def _glob_to_regex(glob_pattern: str) -> str:
    """
    Convert a glob-ish URL/host pattern to a regex string.

    Used for mapping `--exclude` patterns to mitmproxy `ignore_hosts`, which expects regex.
    mitmproxy's `ignore_hosts` is evaluated against the request host in most setups,
    so we try to derive a host-oriented regex even if the user provides a full URL glob.
    """
    # Heuristic: prefer matching host portion if we can derive it.
    raw = glob_pattern.strip()
    candidate = raw

    # If it looks like a URL, parse it and use netloc.
    if "://" in raw:
        parsed = urlparse(raw.replace("*", "x").replace("?", "x"))
        if parsed.netloc:
            candidate = parsed.netloc
    else:
        # If it's a URL-ish glob without scheme, drop any path/query fragments.
        candidate = raw.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]

    # Escape regex meta, then replace glob wildcards.
    # Note: we do NOT anchor with ^/$ so substrings match.
    s = re.escape(candidate)
    s = s.replace(r"\*", ".*").replace(r"\?", ".")
    return s


def _build_auto_status_renderable(watch_manager: AutoSessionManager) -> Panel:
    """Build Rich renderable showing live auto-captured sessions."""
    snapshots = watch_manager.list_session_snapshots()
    if not snapshots:
        return Panel(
            f"[bold green]●[/] [green][AUTO][/] Listening on :{watch_manager.port} — "
            "waiting for LLM traffic (Ctrl+C to stop)",
            border_style="green",
        )

    table = Table(show_header=True, header_style="bold cyan", box=None, padding=(0, 1))
    table.add_column("Status", width=8)
    table.add_column("Agent", style="magenta")
    table.add_column("Session ID", style="cyan")
    table.add_column("External ID", style="dim")
    table.add_column("Reqs", justify="right")
    table.add_column("InFlight", justify="right")

    for snap in snapshots[:8]:
        status_label = "[green]active[/]" if snap["status"] == "active" else "[dim]closed[/]"
        ext_id = snap["external_session_id"] or "-"
        if len(ext_id) > 20:
            ext_id = f"{ext_id[:17]}..."
        table.add_row(
            status_label,
            snap["agent"],
            snap["session_id"],
            ext_id,
            str(snap["request_count"]),
            str(snap["in_flight"]),
        )

    active_count = sum(1 for s in snapshots if s["status"] == "active")
    return Panel(
        table,
        title=(
            f"[bold green]AUTO WATCH[/] :{watch_manager.port} "
            f"({active_count} active / {len(snapshots)} total)"
        ),
        border_style="green",
    )


def _run_auto_watch_loop(
    watch_manager: AutoSessionManager,
    stop_event: threading.Event,
) -> None:
    """Run non-interactive automatic watch loop until stop_event or KeyboardInterrupt."""
    if sys.stderr.isatty():
        with Live(
            _build_auto_status_renderable(watch_manager),
            console=console,
            refresh_per_second=2,
            transient=True,
        ) as live:
            while not stop_event.wait(1.0):
                live.update(_build_auto_status_renderable(watch_manager))
    else:
        while not stop_event.wait(1.0):
            pass


def _run_watch_loop(watch_manager: WatchManager, stop_event: threading.Event) -> None:
    """Run the main watch mode interaction loop."""
    from lli.watch import WatchState

    def _recording_status_text(session_id: str) -> str:
        return (
            f"[bold red]◉[/] [red][REC][/] Session [bold]{session_id}[/] recording  "
            f"[dim]Press [Enter] to STOP & PROCESS, [Esc] to CANCEL[/]"
        )

    while not stop_event.is_set():
        state = watch_manager.state

        if state == WatchState.IDLE:
            # Display IDLE status with spinner pinned at bottom
            idle_status_text = (
                f"[bold green]●[/] [green][IDLE][/] Monitoring on :{watch_manager.port}  "
                f"[dim]Press [Enter] to START Session {watch_manager.next_session_id}[/]"
            )

            with console.status(idle_status_text, spinner="dots", spinner_style="green"):
                try:
                    input()
                except EOFError:
                    break

            if stop_event.is_set():
                break

            # Start recording
            try:
                session = watch_manager.start_recording()
                session_id = session.session_id

                console.print(
                    f"\n[bold green]▶[/] [green][START][/] Session [bold]{session_id}[/] "
                    f"recording (requests: {session.request_count})"
                )

                # Display RECORDING status once to avoid spinner refresh noise
                with console.status(
                    _recording_status_text(session_id),
                    spinner="point",
                    spinner_style="red",
                ):
                    try:
                        key = _wait_for_enter_or_escape()
                    except EOFError:
                        break

                if stop_event.is_set():
                    break

                if key == "escape":
                    cancelled = watch_manager.cancel_recording()
                    console.print(
                        f"\n[bold yellow]✖[/] [yellow][CANCEL][/]"
                        f" Session [bold]{session_id}[/] cancelled "
                        f"(requests: {cancelled.request_count})."
                    )
                    console.print()
                else:
                    # Stop recording and process
                    session = watch_manager.stop_recording()
                    console.print(
                        f"\n[bold yellow]⏳[/] [yellow][BUSY][/] Processing "
                        f"Session [bold]{session_id}[/] "
                        f"(requests: {session.request_count})..."
                    )

                    # Process the session
                    db_target = watch_manager.process_session(session)
                    console.print(
                        f"  [green]✔[/] Saved session [cyan]{session_id}[/] to [cyan]{db_target}[/]"
                    )
                    console.print()

            except RuntimeError as e:
                console.print(f"[red]Error:[/] {e}")

        elif state == WatchState.RECORDING:
            # This branch handles the case where we enter the loop already in RECORDING state
            # (e.g., after an error or unexpected state transition)
            session_id = (
                watch_manager.current_session.session_id if watch_manager.current_session else "?"
            )
            with console.status(
                _recording_status_text(session_id),
                spinner="point",
                spinner_style="red",
            ):
                try:
                    key = _wait_for_enter_or_escape()
                except EOFError:
                    break

            if stop_event.is_set():
                break

            try:
                if key == "escape":
                    cancelled = watch_manager.cancel_recording()
                    console.print(
                        f"\n[bold yellow]✖[/] [yellow][CANCEL][/]"
                        f" Session [bold]{cancelled.session_id}[/] cancelled "
                        f"(requests: {cancelled.request_count})."
                    )
                    console.print()
                else:
                    # Stop recording and process
                    session = watch_manager.stop_recording()
                    session_id = session.session_id
                    console.print(
                        f"\n[bold yellow]⏳[/] [yellow][BUSY][/] Processing "
                        f"Session [bold]{session_id}[/] "
                        f"(requests: {session.request_count})..."
                    )

                    # Process the session
                    db_target = watch_manager.process_session(session)
                    console.print(
                        f"  [green]✔[/] Saved session [cyan]{session_id}[/] to [cyan]{db_target}[/]"
                    )
                    console.print()
            except RuntimeError as e:
                console.print(f"[red]Error processing session:[/] {e}")

        elif state == WatchState.PROCESSING:
            # Wait for processing to complete (should not normally reach here)
            import time

            time.sleep(0.1)


def _wait_for_enter_or_escape(
    timeout: float | None = None,
) -> Literal["enter", "escape"] | None:
    """
    Wait for a single keypress: Enter or Escape.

    Falls back to line-buffered input when stdin is not a TTY (e.g. piped).
    """
    if not sys.stdin.isatty():
        if timeout is None:
            input()
            return "enter"
        return None

    if sys.platform.startswith("win"):
        # Windows: use msvcrt for unbuffered key input
        import msvcrt
        import time

        if timeout is None:
            while True:
                ch = msvcrt.getwch()
                if ch in ("\r", "\n"):
                    return "enter"
                if ch == "\x1b":
                    return "escape"
        else:
            end_time = time.time() + timeout
            while time.time() < end_time:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\r", "\n"):
                        return "enter"
                    if ch == "\x1b":
                        return "escape"
                time.sleep(0.01)
            return None
    else:
        # POSIX: temporarily switch terminal to raw mode
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            if timeout is None:
                while True:
                    rlist, _, _ = select.select([fd], [], [])
                    if rlist:
                        ch = sys.stdin.read(1)
                        if ch in ("\r", "\n"):
                            return "enter"
                        if ch == "\x1b":
                            return "escape"
            else:
                rlist, _, _ = select.select([fd], [], [], timeout)
                if not rlist:
                    return None
                ch = sys.stdin.read(1)
                if ch in ("\r", "\n"):
                    return "enter"
                if ch == "\x1b":
                    return "escape"
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)

    return None


def _is_port_in_use(host: str, port: int) -> bool:
    """Return True if the given host:port combination is already bound."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return True
    return False


if __name__ == "__main__":
    main(obj={})
