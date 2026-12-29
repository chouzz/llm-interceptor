"""`lli watch` command implementation."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import click

from lli.cli.common import (
    _parse_session_header_option,
    _warn_legacy_sessions_if_empty,
    apply_capture_cli_overrides,
    console,
)
from lli.cli.watch_ui import _display_watch_banner
from lli.config import (
    LLIConfig,
    get_default_trace_dir,
    load_config,
    resolve_config_path,
)
from lli.config_reload import ConfigReloader
from lli.db import resolve_db_path
from lli.logger import setup_logger, update_log_level
from lli.net import reachable_host_for_listen_host
from lli.watch import AutoSessionManager, WatchManager

if TYPE_CHECKING:
    from mitmproxy.tools.dump import DumpMaster

    from lli.proxy import WatchAddon


@click.command()
@click.option("--port", "-p", default=9090, show_default=True, type=int, help="Proxy server port")
@click.option(
    "--lan",
    is_flag=True,
    default=False,
    help="Bind proxy to 0.0.0.0 so devices on your LAN can connect",
)
@click.option(
    "--output-dir",
    "--log-dir",
    "-o",
    "output_dir",
    default=None,
    type=click.Path(),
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
@click.option("--debug", is_flag=True, help="Enable debug logging")
@click.option(
    "--ui/--no-ui",
    default=True,
    show_default=True,
    help="Start the embedded web UI alongside the proxy",
)
@click.option(
    "--ui-host",
    default="127.0.0.1",
    show_default=True,
    help="Host interface to bind the web UI",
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
    type=click.Path(),
    default=None,
    help="Path to PEM file / CA bundle to trust for upstream HTTPS connections",
)
@click.option(
    "--auto",
    "auto_mode",
    is_flag=True,
    default=False,
    help="Force automatic session-ID-based capture (default)",
)
@click.option(
    "--manual",
    "manual_mode",
    is_flag=True,
    default=False,
    help="Use legacy manual Enter-to-start/stop capture mode",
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
    help="Fallback grouping strategy when no session ID matches",
)
@click.option(
    "--idle-timeout",
    type=int,
    default=None,
    help="Idle timeout in seconds before closing inactive sessions (0 disables)",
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
    output_dir: str | None,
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

    By default runs in automatic session-ID mode (`--auto`), grouping
    concurrent LLM traffic by session headers/fields without pressing Enter.
    Pass `--manual` for legacy Enter-to-start/stop capture.

    Examples:

        lli watch

        lli watch --manual

        lli watch --session-header X-My-Agent-Session

        lli watch --no-ui

        lli watch --port 8080 --output-dir ./my_traces

        lli watch --lan

        lli watch --include "*openai.azure.com*" --include "*bedrock*.amazonaws.com*"

        lli watch --exclude "*example.com/health*" --exclude "*example.com/metrics*"

        lli watch --upstream-ca-cert /path/to/corporate-ca.pem

    Configure your target application to use this proxy (replace the port as needed):

        export HTTP_PROXY=http://127.0.0.1:9090

        export HTTPS_PROXY=http://127.0.0.1:9090

        export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem
    """
    import lli.cli as cli_pkg

    if auto_mode and manual_mode:
        raise click.UsageError("--auto and --manual cannot be used together")
    if idle_timeout is not None and idle_timeout < 0:
        raise click.BadParameter("--idle-timeout must be >= 0", param_hint="'--idle-timeout'")

    explicit_config_path = ctx.obj.get("config_path")
    config = load_config(explicit_config_path)
    watched_config_path = resolve_config_path(explicit_config_path) or (
        Path(explicit_config_path).expanduser()
        if explicit_config_path
        else get_default_trace_dir() / "config.toml"
    )

    port_source = ctx.get_parameter_source("port")
    cli_port_override = port if port_source != click.core.ParameterSource.DEFAULT else None
    cli_session_rules = (
        [_parse_session_header_option(spec) for spec in session_header] if session_header else []
    )
    cli_mode_override: Literal["auto", "manual"] | None = (
        "manual" if manual_mode else ("auto" if auto_mode else None)
    )

    def apply_cli_overrides(cfg: LLIConfig) -> LLIConfig:
        if cli_session_rules:
            cfg.session.rules = [*cli_session_rules, *cfg.session.rules]
        if fallback is not None:
            cfg.session.fallback = fallback  # type: ignore[assignment]
        if idle_timeout is not None:
            cfg.session.idle_timeout_seconds = idle_timeout
        if cli_mode_override is not None:
            cfg.session.mode = cli_mode_override
        if cli_port_override is not None:
            cfg.proxy.port = cli_port_override
        cfg.proxy.host = "0.0.0.0" if lan else "127.0.0.1"
        if db_path is not None:
            cfg.storage.db_path = db_path
        if save_raw_chunks:
            cfg.storage.save_raw_chunks = True
        apply_capture_cli_overrides(
            cfg,
            include=include,
            exclude=exclude,
            upstream_ca_cert=upstream_ca_cert,
            debug=debug,
        )
        return cfg

    config = apply_cli_overrides(config)
    effective_mode = config.session.mode
    port = config.proxy.port

    if output_dir is None:
        output_dir = str(get_default_trace_dir())
    else:
        output_dir = str(Path(output_dir).expanduser())

    setup_logger(config.logging.level, config.logging.log_file)

    cert_info = cli_pkg.get_cert_info()
    if not cert_info["exists"]:
        console.print(
            "[yellow]⚠ mitmproxy CA certificate not found.[/]\n"
            "  Run 'lli config --cert-help' for installation instructions.\n"
            "  The certificate will be generated on first run.\n"
        )

    effective_db_path = resolve_db_path(output_dir, db_path or config.storage.db_path)
    effective_save_raw = save_raw_chunks or config.storage.save_raw_chunks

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

    watch_manager.initialize()
    _warn_legacy_sessions_if_empty(Path(output_dir), watch_manager.store)

    ui_url: str | None = None
    ui_status: Literal["started", "already_running", "disabled"] = "disabled"
    if ui:
        from lli.server import run_server

        ui_url = f"http://{reachable_host_for_listen_host(ui_host)}:{ui_port}"
        if cli_pkg._is_port_in_use(ui_host, ui_port):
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

    stop_event = threading.Event()
    proxy_state_lock = threading.Lock()
    proxy_state: dict[str, Any] = {
        "loop": None,
        "master": None,
        "addon": None,
        "latest_config": config.model_copy(deep=True),
        "pending_proxy_update": False,
    }

    def _schedule_proxy_options(
        loop: asyncio.AbstractEventLoop,
        master: DumpMaster,
        cfg: LLIConfig,
    ) -> None:
        from lli.proxy import apply_proxy_options

        def _apply_proxy() -> None:
            try:
                apply_proxy_options(master, cfg)
            except Exception as exc:
                console.print(f"[yellow]⚠ Failed to update proxy options:[/] {exc}")

        loop.call_soon_threadsafe(_apply_proxy)

    def on_proxy_ready(master: DumpMaster, addon: WatchAddon) -> None:
        with proxy_state_lock:
            loop = asyncio.get_running_loop()
            proxy_state["loop"] = loop
            proxy_state["master"] = master
            proxy_state["addon"] = addon
            latest: LLIConfig = proxy_state["latest_config"]
            pending_proxy: bool = proxy_state["pending_proxy_update"]
            proxy_state["pending_proxy_update"] = False

        addon.update_config(latest)
        if pending_proxy:
            _schedule_proxy_options(loop, master, latest)

    def run_proxy_in_thread() -> None:
        from lli.proxy import run_watch_proxy

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(
                run_watch_proxy(config, watch_manager, on_ready=on_proxy_ready)
            )
        except Exception as e:
            if not stop_event.is_set():
                console.print(f"[red]Proxy error:[/] {e}")
        finally:
            loop.close()

    def on_config_reload(
        new_config: LLIConfig,
        updated_sections: list[str],
        restart_required: list[str],
    ) -> None:
        with proxy_state_lock:
            loop: asyncio.AbstractEventLoop | None = proxy_state["loop"]
            master: DumpMaster | None = proxy_state["master"]
            addon: WatchAddon | None = proxy_state["addon"]
            proxy_state["latest_config"] = new_config.model_copy(deep=True)
            if "proxy" in updated_sections and (loop is None or master is None):
                proxy_state["pending_proxy_update"] = True

        if updated_sections:
            # Update addon first so any validation error leaves manager state untouched.
            if addon is not None and (
                "filter" in updated_sections
                or "masking" in updated_sections
                or "proxy" in updated_sections
            ):
                addon.update_config(new_config)

            if (
                "session" in updated_sections
                or "masking" in updated_sections
                or "storage" in updated_sections
            ):
                if isinstance(watch_manager, AutoSessionManager):
                    watch_manager.update_runtime_config(
                        session_config=new_config.session,
                        masking_config=new_config.masking,
                        save_raw_chunks=new_config.storage.save_raw_chunks,
                        capture_idle=new_config.storage.capture_idle,
                    )
                else:
                    watch_manager.update_runtime_config(
                        save_raw_chunks=new_config.storage.save_raw_chunks,
                        capture_idle=new_config.storage.capture_idle,
                    )

            if "logging" in updated_sections:
                update_log_level(new_config.logging.level)

            if "proxy" in updated_sections and loop is not None and master is not None:
                _schedule_proxy_options(loop, master, new_config)

            console.print(
                f"[green]↻ Config reloaded[/] ({watched_config_path}): "
                f"{', '.join(updated_sections)}"
            )

        if restart_required:
            console.print(
                f"[yellow]⚠ Config change requires restart:[/] {', '.join(restart_required)}"
            )

    def on_config_error(path: Path, exc: Exception) -> None:
        console.print(
            f"[yellow]⚠ Failed to reload {path}:[/] {exc} (keeping previous config)"
        )

    reloader = ConfigReloader(
        watched_config_path,
        config,
        on_config_reload,
        apply_overrides=apply_cli_overrides,
        on_error=on_config_error,
    )

    proxy_thread = threading.Thread(target=run_proxy_in_thread, daemon=True)
    proxy_thread.start()
    reloader.start()

    try:
        if effective_mode == "auto":
            assert isinstance(watch_manager, AutoSessionManager)
            cli_pkg._run_auto_watch_loop(watch_manager, stop_event)
        else:
            assert isinstance(watch_manager, WatchManager)
            cli_pkg._run_watch_loop(watch_manager, stop_event)
    except KeyboardInterrupt:
        console.print("\n[cyan]Watch mode stopped.[/]")
    finally:
        reloader.stop()
        stop_event.set()
        sessions_count = 0
        try:
            sessions_count = watch_manager.store.get_stats()["sessions_visible"]
        except Exception:
            pass
        watch_manager.shutdown()

        console.print(f"\n[green]Sessions in DB:[/] {sessions_count}")
        console.print(f"[green]Database:[/] {watch_manager.db_path.absolute()}")
