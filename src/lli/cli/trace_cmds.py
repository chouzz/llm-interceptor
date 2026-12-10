"""Trace management and standalone Web UI commands (`stats`, `import`, `export`, `serve`)."""

from __future__ import annotations

import sys
from pathlib import Path

import click
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from lli.cli.common import (
    _count_legacy_session_dirs,
    _safe_resolve,
    _warn_legacy_sessions_if_empty,
    console,
)
from lli.config import get_default_trace_dir, get_legacy_trace_dirs, load_config
from lli.db import TraceStore, resolve_db_path
from lli.logger import setup_logger
from lli.net import reachable_host_for_listen_host


@click.command()
@click.argument("target", type=click.Path(exists=True), required=False, default=None)
@click.pass_context
def stats(ctx: click.Context, target: str | None) -> None:
    """
    Display statistics for a SQLite trace database.

    Examples:

        lli stats

        lli stats ./traces/lli.db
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

    if target_path.suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
        console.print(
            f"[red]Error:[/] Unsupported trace file: {target_path} "
            "(only SQLite databases such as lli.db are supported)"
        )
        sys.exit(1)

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


@click.command("import")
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


@click.command()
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


@click.command()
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
    import lli.cli as cli_pkg
    from lli.server import StaticTracesProvider, run_server

    setup_logger("INFO")
    config = load_config(ctx.obj.get("config_path") if ctx.obj else None)

    if output_dir is None:
        output_dir = str(get_default_trace_dir())
    else:
        output_dir = str(Path(output_dir).expanduser())

    if cli_pkg._is_port_in_use(host, port):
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
