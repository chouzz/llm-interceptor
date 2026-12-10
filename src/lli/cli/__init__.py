"""Command-line interface package for LLM Interceptor (`lli`)."""

from __future__ import annotations

import click

from lli import __version__
from lli.cli.common import (
    _count_legacy_session_dirs,
    _is_port_in_use,
    _parse_session_header_option,
    _warn_legacy_sessions_if_empty,
    console,
)
from lli.cli.config_cmd import config
from lli.cli.run_cmd import run
from lli.cli.trace_cmds import export, import_traces, serve, stats
from lli.cli.watch_cmd import watch
from lli.cli.watch_ui import _run_auto_watch_loop, _run_watch_loop
from lli.config import get_cert_info
from lli.net import detect_primary_ipv4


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


main.add_command(config)
main.add_command(stats)
main.add_command(import_traces)
main.add_command(export)
main.add_command(watch)
main.add_command(run)
main.add_command(serve)

__all__ = [
    "_count_legacy_session_dirs",
    "_is_port_in_use",
    "_parse_session_header_option",
    "_run_auto_watch_loop",
    "_run_watch_loop",
    "_warn_legacy_sessions_if_empty",
    "console",
    "detect_primary_ipv4",
    "get_cert_info",
    "main",
]
