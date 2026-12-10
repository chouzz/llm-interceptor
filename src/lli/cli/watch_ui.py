"""Terminal UI banners and interactive loops for `lli watch`."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from rich.console import Group
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from lli.cli.common import console
from lli.watch import AutoSessionManager, WatchManager, WatchState

if TYPE_CHECKING:
    from lli.config import LLIConfig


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


def _display_filter_rules(config: LLIConfig) -> None:
    """Display the current URL filter rules."""
    console.print("[bold cyan]URL Filter Rules:[/]", highlight=False, soft_wrap=True)

    if config.filter.include_patterns:
        console.print("  [green]Include (built-in):[/]")
        for pattern in config.filter.include_patterns:
            display = pattern.replace(r".*", "").replace("\\.", ".")
            console.print(f"    [dim]•[/] {escape(display)}", soft_wrap=True, highlight=False)

    if config.filter.include_globs:
        console.print("  [green]Include (custom glob):[/]")
        for pattern in config.filter.include_globs:
            console.print(
                f"    [bold green]•[/] {escape(pattern)}", soft_wrap=True, highlight=False
            )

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
    import lli.cli as cli_pkg

    subtitle = (
        "Automatic Session-ID Capture (Ctrl+C to stop)"
        if mode == "auto"
        else "Manual Interactive Capture (Enter to start/stop)"
    )
    proxy_host = (cli_pkg.detect_primary_ipv4() or "<your_lan_ip>") if lan else "127.0.0.1"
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

    def _recording_status_text(session_id: str) -> str:
        return (
            f"[bold red]◉[/] [red][REC][/] Session [bold]{session_id}[/] recording  "
            f"[dim]Press [Enter] to STOP & PROCESS, [Esc] to CANCEL[/]"
        )

    while not stop_event.is_set():
        state = watch_manager.state

        if state == WatchState.IDLE:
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

            try:
                session = watch_manager.start_recording()
                session_id = session.session_id

                console.print(
                    f"\n[bold green]▶[/] [green][START][/] Session [bold]{session_id}[/] "
                    f"recording (requests: {session.request_count})"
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

                if key == "escape":
                    cancelled = watch_manager.cancel_recording()
                    console.print(
                        f"\n[bold yellow]✖[/] [yellow][CANCEL][/]"
                        f" Session [bold]{session_id}[/] cancelled "
                        f"(requests: {cancelled.request_count})."
                    )
                    console.print()
                else:
                    session = watch_manager.stop_recording()
                    console.print(
                        f"\n[bold yellow]⏳[/] [yellow][BUSY][/] Processing "
                        f"Session [bold]{session_id}[/] "
                        f"(requests: {session.request_count})..."
                    )

                    db_target = watch_manager.process_session(session)
                    console.print(
                        f"  [green]✔[/] Saved session [cyan]{session_id}[/] to [cyan]{db_target}[/]"
                    )
                    console.print()

            except RuntimeError as e:
                console.print(f"[red]Error:[/] {e}")

        elif state == WatchState.RECORDING:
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
                    session = watch_manager.stop_recording()
                    session_id = session.session_id
                    console.print(
                        f"\n[bold yellow]⏳[/] [yellow][BUSY][/] Processing "
                        f"Session [bold]{session_id}[/] "
                        f"(requests: {session.request_count})..."
                    )

                    db_target = watch_manager.process_session(session)
                    console.print(
                        f"  [green]✔[/] Saved session [cyan]{session_id}[/] to [cyan]{db_target}[/]"
                    )
                    console.print()
            except RuntimeError as e:
                console.print(f"[red]Error processing session:[/] {e}")

        elif state == WatchState.PROCESSING:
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
