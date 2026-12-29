"""
mitmproxy addon for LLM Interceptor.

Handles traffic interception, data capture, and sensitive data masking.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import time
from collections.abc import Callable
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any
from uuid import uuid4

from mitmproxy import http
from mitmproxy.options import Options
from mitmproxy.tls import TlsData
from mitmproxy.tools.dump import DumpMaster

from lli.capture_sink import CaptureSink, CaptureTicket
from lli.config import LLIConfig
from lli.filters import URLFilter, mask_sensitive_query_params
from lli.logger import (
    get_logger,
    log_request_summary,
    log_streaming_progress,
    log_tls_handshake_failure,
)
from lli.providers import merge_single_exchange, normalize_non_streaming_response


@dataclass
class _InFlightFlow:
    """Per-flow state tracked between request() and response()/error()."""

    request_id: str
    started_at: float
    ticket: CaptureTicket | None = None


class WatchAddon:
    """
    mitmproxy addon for watch mode.

    Captures HTTP flows, masks sensitive fields, rebuilds streaming responses,
    and forwards normalized records to a CaptureSink.
    """

    def __init__(
        self,
        config: LLIConfig,
        watch_manager: CaptureSink,
        url_filter: URLFilter,
    ):
        """
        Initialize the watch addon.

        Args:
            config: LLI configuration
            watch_manager: CaptureSink implementation (WatchManager or AutoSessionManager)
            url_filter: URL filter for traffic selection
        """
        self.config = config
        self.watch_manager = watch_manager
        self.url_filter = url_filter
        self.masking_config = config.masking
        self._logger = get_logger()

        # Track in-flight requests keyed by id(flow)
        self._in_flight: dict[int, _InFlightFlow] = {}

    def update_config(self, config: LLIConfig) -> None:
        """Atomically replace filter and masking configuration on the running addon."""
        new_filter = URLFilter(config.filter)
        self.config = config
        self.url_filter = new_filter
        self.masking_config = config.masking

    def request(self, flow: http.HTTPFlow) -> None:
        """Handle an outgoing request."""
        url = flow.request.pretty_url
        masked_url = self._mask_url(url)
        method = flow.request.method

        self._logger.debug("Intercepted request: %s %s", method, masked_url)

        # Determine if we should capture this request
        should_capture = self.url_filter.should_capture(url, log_url=masked_url)

        # Log summary for all requests
        log_request_summary(method, masked_url, captured=should_capture)

        # Generate unique request ID and track timing for all requests
        request_id = str(uuid4())
        flow_id = id(flow)
        in_flight = _InFlightFlow(request_id=request_id, started_at=time.time())
        self._in_flight[flow_id] = in_flight

        if not should_capture:
            self._logger.debug("URL not matched, skipping: %s", masked_url)
            return

        # Keep raw headers/body before masking so session rules can inspect auth/session fields
        raw_headers = dict(flow.request.headers)
        headers = self._mask_headers(raw_headers)

        raw_body = self._parse_body(flow.request.content, flow.request.headers.get("content-type"))
        if raw_body and isinstance(raw_body, dict):
            body = self._mask_body_fields(raw_body)
        else:
            body = raw_body

        # Create request record
        record = {
            "type": "request",
            "id": request_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "method": method,
            "url": masked_url,
            "headers": headers,
            "body": body,
        }

        try:
            in_flight.ticket = self.watch_manager.capture_request(
                url,
                raw_headers,
                raw_body,
                record,
                masking_config=self.masking_config,
            )
            self._logger.debug("Captured request %s to %s", request_id[:8], masked_url)
        except Exception as exc:
            self._logger.error("Failed to record request %s: %s", request_id[:8], exc)

    def response(self, flow: http.HTTPFlow) -> None:
        """Handle a response."""
        url = flow.request.pretty_url
        masked_url = self._mask_url(url)
        method = flow.request.method
        status_code = flow.response.status_code

        flow_id = id(flow)
        in_flight = self._in_flight.get(flow_id)
        request_id = in_flight.request_id if in_flight else str(uuid4())
        start_time = in_flight.started_at if in_flight else time.time()
        latency_ms = (time.time() - start_time) * 1000
        has_active_ticket = in_flight is not None and in_flight.ticket is not None

        # Honor the request's capture decision if a ticket is already open so
        # mid-flight filter reloads never strand in-flight session counters.
        should_capture = (
            True if has_active_ticket else self.url_filter.should_capture(url, log_url=masked_url)
        )

        # Log summary for all responses
        log_request_summary(
            method,
            masked_url,
            status_code,
            latency_ms,
            captured=should_capture,
        )

        if not should_capture:
            # Cleanup and exit early if not capturing
            self._cleanup_flow(flow_id)
            return

        ticket = (
            in_flight.ticket
            if in_flight is not None and in_flight.ticket is not None
            else CaptureTicket(request_id=request_id)
        )
        response_handed_off = False

        try:
            # Check if this is a streaming response
            content_type = flow.response.headers.get("content-type", "")
            is_streaming = "text/event-stream" in content_type

            self._logger.debug(
                "Response received: %s %s (streaming=%s, content-type=%s)",
                status_code,
                masked_url,
                is_streaming,
                content_type,
            )

            resp_headers = self._mask_headers(dict(flow.response.headers))
            if is_streaming:
                # For streaming SSE responses, parse the complete body into chunks
                sse_events = self._parse_sse_body(flow.response.content)
                chunk_records: list[dict[str, Any]] = []

                # Build individual chunk records for each SSE event
                for chunk_index, event_content in enumerate(sse_events):
                    chunk_record = {
                        "type": "response_chunk",
                        "request_id": request_id,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "status_code": status_code,
                        "chunk_index": chunk_index,
                        "content": event_content,
                    }
                    chunk_records.append(chunk_record)
                    log_streaming_progress(request_id, chunk_index)

                # Build meta record with chunk count
                meta_record = {
                    "type": "response_meta",
                    "request_id": request_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "total_latency_ms": latency_ms,
                    "status_code": status_code,
                    "total_chunks": len(sse_events),
                }
                merged_resp = merge_single_exchange(
                    request_id,
                    chunk_records,
                    meta_record,
                    headers=resp_headers,
                )
                self.watch_manager.capture_response(
                    ticket,
                    merged_resp,
                    raw_chunks=chunk_records,
                    is_streaming=True,
                    chunk_count=len(sse_events),
                )
                response_handed_off = True
            else:
                # Non-streaming response - capture complete body
                body = self._parse_body(
                    flow.response.content, flow.response.headers.get("content-type")
                )

                record = {
                    "type": "response",
                    "request_id": request_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "status_code": status_code,
                    "headers": resp_headers,
                    "body": body,
                    "latency_ms": latency_ms,
                }
                normalized_resp = normalize_non_streaming_response(record)
                self.watch_manager.capture_response(
                    ticket,
                    normalized_resp,
                    is_streaming=False,
                )
                response_handed_off = True
        except Exception as exc:
            self._logger.error("Failed to record response %s: %s", request_id[:8], exc)
            if has_active_ticket and not response_handed_off:
                try:
                    self.watch_manager.capture_error(ticket)
                except Exception as cleanup_exc:
                    self._logger.error(
                        "Failed to release in-flight state for %s: %s",
                        request_id[:8],
                        cleanup_exc,
                    )
        finally:
            self._cleanup_flow(flow_id)

    def error(self, flow: http.HTTPFlow) -> None:
        """Handle failed flows so sink in-flight counters stay balanced."""
        flow_id = id(flow)
        in_flight = self._in_flight.get(flow_id)
        if in_flight is not None and in_flight.ticket is not None:
            self.watch_manager.capture_error(in_flight.ticket)
        self._cleanup_flow(flow_id)

    def responseheaders(self, flow: http.HTTPFlow) -> None:
        """Handle response headers (called before body is received)."""
        url = flow.request.pretty_url
        masked_url = self._mask_url(url)
        if not self.url_filter.should_capture(url, log_url=masked_url):
            return

        content_type = flow.response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            self._logger.debug("Detected streaming response for %s", masked_url)

    def in_flight_count(self) -> int:
        """Return the number of in-flight flows (request seen, response pending).

        Used by the run wrapper to drain pending responses before
        finalizing a capture session.
        """
        return len(self._in_flight)

    def tls_failed_server(self, data: TlsData) -> None:
        """Log TLS handshake failures with server context."""
        server = data.conn
        address = getattr(server, "address", None)
        host = getattr(server, "sni", None) or (address[0] if address else None)
        port = address[1] if address else None
        if host and port:
            target = f"https://{host}:{port}"
        elif host:
            target = host
        else:
            target = "unknown"
        log_tls_handshake_failure(target, getattr(server, "error", None))

    def _parse_sse_body(self, content: bytes | None) -> list[Any]:
        """Parse a complete SSE response body into individual events."""
        if not content:
            return []

        events: list[Any] = []
        try:
            text = content.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            raw_events = text.split("\n\n")

            for raw_event in raw_events:
                raw_event = raw_event.strip()
                if not raw_event:
                    continue

                event_type: str | None = None
                data_lines: list[str] = []

                for line in raw_event.split("\n"):
                    if line.startswith("data:"):
                        payload = line[5:]
                        if payload.startswith(" "):
                            payload = payload[1:]
                        data_lines.append(payload)
                    elif line.startswith("event:"):
                        event_type = line[6:].strip()

                if not data_lines:
                    continue

                data = "\n".join(data_lines).strip()
                if data == "[DONE]":
                    event_obj: Any = {"done": True}
                else:
                    try:
                        event_obj = json.loads(data)
                    except json.JSONDecodeError:
                        event_obj = {"raw": data}

                if event_type and isinstance(event_obj, dict):
                    event_obj["_event_type"] = event_type

                events.append(event_obj)

            return events

        except Exception as e:
            self._logger.debug("Failed to parse SSE body: %s", e)
            return [{"error": str(e), "raw": content[:500].hex() if content else ""}]

    def _parse_body(self, content: bytes | None, content_type: str | None) -> Any:
        """Parse request/response body based on content type."""
        if not content:
            return None

        try:
            if content_type and "json" in content_type:
                return json.loads(content.decode("utf-8"))

            try:
                text = content.decode("utf-8")
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return text
            except UnicodeDecodeError:
                return f"<binary content: {len(content)} bytes>"

        except Exception as e:
            self._logger.debug("Failed to parse body: %s", e)
            return f"<parse error: {e}>"

    def _mask_headers(self, headers: dict[str, str]) -> dict[str, str]:
        """Mask sensitive headers."""
        if not self.masking_config.mask_auth_headers:
            return headers

        masked = {}
        for key, value in headers.items():
            key_lower = key.lower()
            if key_lower in self.masking_config.sensitive_headers:
                masked[key] = self._mask_api_key(value)
            else:
                masked[key] = value

        return masked

    # Pre-compiled regex patterns for API key masking
    _MASK_PATTERNS = [
        (re.compile(r"(sk-[a-zA-Z0-9]{4})[a-zA-Z0-9]+"), r"\1***"),
        (re.compile(r"(AIza[0-9A-Za-z_-]{4})[0-9A-Za-z_-]+"), r"\1***"),
        (re.compile(r"(Bearer\s+).*", re.IGNORECASE), r"\1***MASKED***"),
        (re.compile(r"([a-zA-Z0-9]{8})[a-zA-Z0-9]{24,}"), r"\1***"),
    ]

    def _mask_url(self, url: str) -> str:
        """Mask sensitive API key query parameters in URLs."""
        if not self.masking_config.mask_auth_headers:
            return url
        return mask_sensitive_query_params(url, self.masking_config.mask_pattern)

    def _mask_api_key(self, value: str) -> str:
        """Mask an API key value."""
        masked = value
        for pattern, replacement in self._MASK_PATTERNS:
            masked = pattern.sub(replacement, masked)

        if masked == value and len(value) > 16:
            return value[:8] + self.masking_config.mask_pattern

        return masked

    def _mask_body_fields(self, body: dict[str, Any]) -> dict[str, Any]:
        """Mask sensitive fields in the request/response body."""
        if not self.masking_config.sensitive_body_fields:
            return body

        masked = copy.deepcopy(body)
        for field_path in self.masking_config.sensitive_body_fields:
            parts = field_path.split(".")
            self._mask_nested_field(masked, parts)

        return masked

    def _mask_nested_field(self, obj: dict[str, Any], path: list[str]) -> None:
        """Recursively mask a nested field."""
        if not path:
            return

        key = path[0]
        if key not in obj:
            return

        if len(path) == 1:
            obj[key] = self.masking_config.mask_pattern
        elif isinstance(obj[key], dict):
            self._mask_nested_field(obj[key], path[1:])

    def _cleanup_flow(self, flow_id: int) -> None:
        """Clean up tracking data for a completed flow."""
        self._in_flight.pop(flow_id, None)


def _suppress_mitmproxy_logs() -> None:
    """Keep mitmproxy's own loggers quiet and out of our console output."""
    mitmproxy_logger = logging.getLogger("mitmproxy")
    mitmproxy_logger.setLevel(logging.WARNING)
    mitmproxy_logger.propagate = False

    mitmproxy_console_logger = logging.getLogger("mitmproxy.console")
    mitmproxy_console_logger.setLevel(logging.WARNING)
    mitmproxy_console_logger.propagate = False


def apply_proxy_options(master: DumpMaster, config: LLIConfig) -> None:
    """Apply hot-reloadable mitmproxy options (`ssl_insecure`, `no_proxy`, `upstream_ca_cert`)."""
    logger = get_logger()
    updates: dict[str, Any] = {
        "ssl_insecure": config.proxy.ssl_insecure,
        "ignore_hosts": list(config.proxy.no_proxy) if config.proxy.no_proxy else [],
    }
    if config.proxy.upstream_ca_cert:
        ca_path = Path(config.proxy.upstream_ca_cert)
        if not ca_path.exists():
            raise FileNotFoundError(
                f"Upstream CA cert path does not exist: {config.proxy.upstream_ca_cert}"
            )
        if config.proxy.ssl_insecure:
            logger.warning(
                "Upstream CA cert is set but ssl_insecure=true; "
                "upstream verification will be skipped, reducing benefit of the CA."
            )
        updates["ssl_verify_upstream_trusted_ca"] = str(ca_path.resolve())
    else:
        updates["ssl_verify_upstream_trusted_ca"] = None
    master.options.update(**updates)


def create_watch_master(
    config: LLIConfig,
    watch_manager: CaptureSink,
) -> tuple[DumpMaster, WatchAddon]:
    """
    Create a configured DumpMaster with the watch addon attached.

    The master is not started yet; callers must run ``master.run()``
    (typically as an asyncio task) and call ``master.shutdown()`` to stop.

    Args:
        config: LLI configuration
        watch_manager: WatchManager instance for session management

    Returns:
        Tuple of (master, addon)
    """
    logger = get_logger()

    _suppress_mitmproxy_logs()

    url_filter = URLFilter(config.filter)

    # Create watch addon
    addon = WatchAddon(config, watch_manager, url_filter)

    # Upstream CA: validate path when set and warn if ssl_insecure is also on
    if config.proxy.upstream_ca_cert:
        ca_path = Path(config.proxy.upstream_ca_cert)
        if not ca_path.exists():
            raise FileNotFoundError(
                f"Upstream CA cert path does not exist: {config.proxy.upstream_ca_cert}"
            )
        if config.proxy.ssl_insecure:
            logger.warning(
                "Upstream CA cert is set but ssl_insecure=true; "
                "upstream verification will be skipped, reducing benefit of the CA."
            )

    # Configure mitmproxy options
    opts = Options(
        listen_host=config.proxy.host,
        listen_port=config.proxy.port,
        ssl_insecure=config.proxy.ssl_insecure,
    )
    if config.proxy.no_proxy:
        opts.update(ignore_hosts=config.proxy.no_proxy)
    if config.proxy.upstream_ca_cert:
        opts.update(
            ssl_verify_upstream_trusted_ca=str(Path(config.proxy.upstream_ca_cert).resolve())
        )

    # Create DumpMaster
    # Suppress mitmproxy's default console output by redirecting stdout temporarily
    null_stream = StringIO()

    # Redirect stdout during DumpMaster creation to suppress console output
    with redirect_stdout(null_stream):
        master = DumpMaster(opts)
        master.addons.add(addon)

    # Try to remove eventlog addon if it exists
    try:
        from mitmproxy.addons import eventstore

        for addon_name in list(master.addons.keys()):
            addon_instance = master.addons[addon_name]
            if isinstance(addon_instance, eventstore.EventStore):
                master.addons.remove(addon_name)
    except Exception:
        pass

    return master, addon


async def run_watch_proxy(
    config: LLIConfig,
    watch_manager: CaptureSink,
    *,
    on_ready: Callable[[DumpMaster, WatchAddon], None] | None = None,
) -> None:
    """
    Start the mitmproxy server in watch mode.

    Args:
        config: LLI configuration
        watch_manager: WatchManager instance for session management
        on_ready: Optional callback invoked with ``(master, addon)`` once created
    """
    logger = get_logger()
    logger.info("Starting watch proxy on %s:%d", config.proxy.host, config.proxy.port)

    master, addon = create_watch_master(config, watch_manager)
    if on_ready is not None:
        on_ready(master, addon)

    logger.info("Watch proxy initialized, monitoring traffic...")

    try:
        await master.run()
    except Exception as e:
        logger.error("Watch proxy error: %s", e)
        raise
