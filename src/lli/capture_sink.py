"""Capture sink interface between the mitmproxy addon and session managers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from lli.config import MaskingConfig


@dataclass(frozen=True)
class CaptureTicket:
    """Opaque handle linking an intercepted request to its response or error."""

    request_id: str
    session_id: str | None = None
    sequence_num: int | None = None


@runtime_checkable
class CaptureSink(Protocol):
    """Interface implemented by session managers that persist intercepted traffic."""

    def capture_request(
        self,
        url: str,
        raw_headers: Mapping[str, str],
        raw_body: Any,
        request_record: dict[str, Any],
        *,
        masking_config: MaskingConfig | None = None,
    ) -> CaptureTicket:
        """Accept an intercepted request and return a ticket for its response/error."""
        ...

    def capture_response(
        self,
        ticket: CaptureTicket,
        response_record: dict[str, Any],
        *,
        raw_chunks: list[dict[str, Any]] | None = None,
        is_streaming: bool = False,
        chunk_count: int | None = None,
    ) -> None:
        """Persist a completed (merged or non-streaming) response for a prior ticket."""
        ...

    def capture_error(self, ticket: CaptureTicket) -> None:
        """Release any in-flight state when a flow fails before response completion."""
        ...
