"""Shared CLI helpers, console, and capture-config overrides."""

from __future__ import annotations

import re
import shlex
import socket
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import click
from rich.markup import escape

from lli.config import (
    SessionRuleConfig,
    get_default_trace_dir,
    get_legacy_trace_dirs,
)
from lli.db import TraceStore, is_legacy_session_dir
from lli.logger import get_console
from lli.session_resolver import sanitize_slug

if TYPE_CHECKING:
    from lli.config import LLIConfig

# Shared Rich console for coordinated output across Live displays and logging.
console = get_console()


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
                if entry.is_dir() and is_legacy_session_dir(entry):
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


def _glob_to_regex(glob_pattern: str) -> str:
    """Convert a glob-ish URL/host pattern to a regex string for mitmproxy ignore_hosts."""
    raw = glob_pattern.strip()
    candidate = raw
    if "://" in raw:
        parsed = urlparse(raw.replace("*", "x").replace("?", "x"))
        if parsed.netloc:
            candidate = parsed.netloc
    else:
        candidate = raw.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]

    escaped = re.escape(candidate)
    return escaped.replace(r"\*", ".*").replace(r"\?", ".")


def apply_capture_cli_overrides(
    config: LLIConfig,
    *,
    include: tuple[str, ...],
    exclude: tuple[str, ...],
    upstream_ca_cert: str | None,
    debug: bool,
) -> None:
    """Apply shared capture CLI flags (`--include`, `--exclude`, `--upstream-ca-cert`)."""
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


def _is_port_in_use(host: str, port: int) -> bool:
    """Return True if the given host:port combination is already bound."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return True
    return False
