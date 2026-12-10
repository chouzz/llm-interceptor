"""`lli run` command implementation."""

from __future__ import annotations

import asyncio
import sys

import click

from lli.cli.common import apply_capture_cli_overrides, console
from lli.config import load_config
from lli.logger import setup_logger
from lli.runner import DEFAULT_DRAIN_TIMEOUT


@click.command()
@click.argument("command", nargs=-1, required=True)
@click.option(
    "--label",
    "-l",
    default=None,
    help="Optional label for this run (recorded in session metadata)",
)
@click.option(
    "--output-dir",
    "-o",
    "output_root",
    type=click.Path(),
    default=None,
    help="Traces directory containing lli.db (default: ~/.lli)",
)
@click.option(
    "--include",
    "-i",
    multiple=True,
    help="Additional URL glob pattern to capture (can be specified multiple times)",
)
@click.option(
    "--exclude",
    "-x",
    multiple=True,
    help="URL glob pattern to exclude/ignore (can be specified multiple times)",
)
@click.option(
    "--drain-timeout",
    type=float,
    default=DEFAULT_DRAIN_TIMEOUT,
    show_default=True,
    help="Seconds to wait for in-flight responses after the command exits",
)
@click.option(
    "--upstream-ca-cert",
    type=click.Path(),
    default=None,
    help="Path to PEM file / CA bundle to trust for upstream HTTPS connections",
)
@click.option("--debug", is_flag=True, help="Enable debug logging")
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
    import lli.cli as cli_pkg
    from lli.runner import run_wrapped_command

    config = load_config(ctx.obj.get("config_path"))
    apply_capture_cli_overrides(
        config,
        include=include,
        exclude=exclude,
        upstream_ca_cert=upstream_ca_cert,
        debug=debug,
    )

    setup_logger(config.logging.level, config.logging.log_file)

    cert_info = cli_pkg.get_cert_info()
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
