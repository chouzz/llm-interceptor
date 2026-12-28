"""
FastAPI server for the LLM Interceptor UI.

Serves the React frontend and queries captured session data from SQLite.
"""

from __future__ import annotations

import logging
import mimetypes
import subprocess
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Any, Protocol

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from lli import __version__
from lli.config import get_default_trace_dir
from lli.db import TraceStore, resolve_db_path
from lli.metadata import (
    UsageMetrics,
)
from lli.metadata import (
    is_gemini_request as _is_gemini_request,
)
from lli.metadata import (
    is_openai_responses_request as _is_openai_responses_request,
)
from lli.metadata import (
    parse_iso_datetime as _parse_iso_datetime,
)
from lli.metadata import (
    parse_session_timestamp as _parse_session_timestamp,
)
from lli.watch import SessionContext

__all__ = [
    "AnnotationData",
    "AnnotationUpdateRequest",
    "ExchangeDetail",
    "ExchangeSummary",
    "RequestResponsePair",
    "ServerState",
    "SessionOverview",
    "SessionSummary",
    "StaticTracesProvider",
    "TracesSource",
    "UsageMetrics",
    "WatchStatus",
    "_is_gemini_request",
    "_is_openai_responses_request",
    "_validate_session_id",
    "create_app",
    "run_server",
]

logger = logging.getLogger("llm_interceptor.server")


class TracesSource(Protocol):
    """Anything that exposes a TraceStore (and maybe an active session).

    WatchManager and AutoSessionManager satisfy this structurally. `lli serve`
    uses StaticTracesProvider instead, since it runs without a capture process.
    """

    @property
    def output_dir(self) -> Path: ...

    @property
    def db_path(self) -> Path: ...

    @property
    def store(self) -> TraceStore: ...

    @property
    def current_session(self) -> SessionContext | None: ...


class StaticTracesProvider:
    """Traces source for standalone serving (`lli serve`)."""

    def __init__(
        self,
        output_dir: Path | str | None = None,
        *,
        db_path: Path | str | None = None,
    ) -> None:
        self.db_path = resolve_db_path(output_dir, db_path)
        self.output_dir = (
            Path(output_dir).expanduser() if output_dir is not None else self.db_path.parent
        )
        self.current_session: SessionContext | None = None
        self._store = TraceStore(self.db_path)

    @property
    def store(self) -> TraceStore:
        """Return the underlying SQLite TraceStore."""
        return self._store

    @property
    def watch_mode(self) -> str:
        """Report auto mode so standalone serve matches default watch empty state."""
        return "auto"

    def close(self) -> None:
        """Close any resources held by the provider."""
        self._store.close()


def _ensure_static_mime_types() -> None:
    """Force correct MIME types for static assets (especially on Windows)."""
    mimetypes.add_type("application/javascript", ".js")
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    mimetypes.add_type("image/svg+xml", ".svg")


class SessionSummary(BaseModel):
    """Summary information for a session."""

    id: str
    timestamp: datetime
    request_count: int
    total_latency_ms: float
    total_tokens: int
    duration_ms: int = 0
    failed_count: int = 0
    agent: str | None = None
    external_session_id: str | None = None
    status: str | None = None
    capture_mode: str | None = None
    session_note: str = ""


class ResponseToolCall(BaseModel):
    """Lightweight summary of a tool call emitted in a model response."""

    name: str
    id: str | None = None
    args_preview: str = ""
    args_truncated: bool = False


class ExchangeSummary(BaseModel):
    """Lightweight exchange metadata for the requests list."""

    id: str
    sequence_id: str
    timestamp: str
    request_method: str = "POST"
    request_url: str = ""
    status_code: int = 0
    latency_ms: float = 0.0
    provider: str = "unknown"
    model: str = "unknown-model"
    system_prompt_key: str = ""
    usage: UsageMetrics | None = None
    has_response: bool = False
    tool_names: list[str] = Field(default_factory=list)
    response_tool_calls: list[ResponseToolCall] = Field(default_factory=list)


class SessionOverview(BaseModel):
    """Fast session payload used for the requests list."""

    id: str
    exchanges: list[ExchangeSummary]


class RequestResponsePair(BaseModel):
    """Full request/response payload for a single exchange."""

    request: dict[str, Any] | None
    response: dict[str, Any] | None


class ExchangeDetail(BaseModel):
    """Detailed request/response payload and normalized metadata for a single exchange."""

    id: str
    sequence_id: str
    provider: str = "unknown"
    model: str = "unknown-model"
    system_prompt_key: str = ""
    usage: UsageMetrics | None = None
    tool_names: list[str] = Field(default_factory=list)
    response_tool_calls: list[ResponseToolCall] = Field(default_factory=list)
    pair: RequestResponsePair


class AnnotationData(BaseModel):
    """Annotation data for a session."""

    session_note: str = ""
    requests: dict[str, str] = Field(default_factory=dict)


MAX_SESSION_NOTE_LENGTH = 10_000
MAX_REQUEST_NOTE_LENGTH = 5_000
MAX_ANNOTATION_REQUESTS = 2_000
MAX_ANNOTATION_REQUEST_KEY_LENGTH = 64


class AnnotationUpdateRequest(BaseModel):
    """Validated input payload for updating session annotations."""

    session_note: str = Field(default="", max_length=MAX_SESSION_NOTE_LENGTH)
    requests: dict[str, str] = Field(
        default_factory=dict,
        max_length=MAX_ANNOTATION_REQUESTS,
    )

    @field_validator("requests")
    @classmethod
    def _validate_request_notes(cls, value: dict[str, str]) -> dict[str, str]:
        """Enforce bounded key and value lengths on per-request notes."""
        for seq_id, note in value.items():
            if len(seq_id) > MAX_ANNOTATION_REQUEST_KEY_LENGTH:
                raise ValueError(
                    f"Request annotation key exceeds {MAX_ANNOTATION_REQUEST_KEY_LENGTH} characters"
                )
            if len(note) > MAX_REQUEST_NOTE_LENGTH:
                raise ValueError(
                    f"Request annotation for {seq_id!r} exceeds "
                    f"{MAX_REQUEST_NOTE_LENGTH} characters"
                )
        return value


class WatchStatus(BaseModel):
    """High-level watch-mode status for the UI."""

    output_dir: str
    is_default_output_dir: bool = False
    has_sessions: bool
    active: bool
    session_id: str | None = None
    mode: str = "manual"
    active_sessions: list[str] = Field(default_factory=list)
    version: str = __version__
    commit: str | None = None


@lru_cache(maxsize=1)
def _get_git_commit() -> str | None:
    """Return the short Git commit SHA when running from the lli source tree, else None."""
    pkg_dir = Path(__file__).resolve().parent
    repo_root = pkg_dir.parent.parent
    # Guard against picking up an enclosing project's .git when installed into a .venv
    if not (
        pkg_dir.parent.name == "src"
        and (repo_root / "pyproject.toml").is_file()
        and (repo_root / ".git").exists()
    ):
        return None
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
        if res.returncode == 0:
            sha = res.stdout.strip()
            return sha or None
    except Exception:
        pass
    return None


class ServerState:
    """Shared state for the API server."""

    def __init__(self, traces: TracesSource) -> None:
        self.traces = traces


def _validate_session_id(session_id: str) -> None:
    """Validate session_id to block path traversal and malformed identifiers.

    Accepts legacy `session_*` IDs, auto-session slugs, raw UUIDs
    (e.g. X-Claude-Code-Session-Id), and imported custom session names.
    """
    if not session_id or not session_id.strip():
        raise HTTPException(status_code=400, detail="Invalid session ID format")
    if len(session_id) > 256:
        raise HTTPException(status_code=400, detail="Invalid session ID format")
    if "/" in session_id or "\\" in session_id or ".." in session_id:
        raise HTTPException(status_code=400, detail="Invalid session ID format")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in session_id):
        raise HTTPException(status_code=400, detail="Invalid session ID format")


def _row_to_session_summary(row: dict[str, Any]) -> SessionSummary:
    session_id = str(row["id"])
    ts = (
        _parse_iso_datetime(row.get("started_at"))
        or _parse_session_timestamp(session_id)
        or datetime.fromtimestamp(float(row.get("created_at") or 0))
    )
    return SessionSummary(
        id=session_id,
        timestamp=ts,
        request_count=int(row.get("request_count") or 0),
        total_latency_ms=float(row.get("total_latency_ms") or 0.0),
        total_tokens=int(row.get("total_tokens") or 0),
        duration_ms=int(row.get("duration_ms") or 0),
        failed_count=int(row.get("failed_count") or 0),
        agent=row.get("agent") if isinstance(row.get("agent"), str) else None,
        external_session_id=(
            row.get("external_session_id")
            if isinstance(row.get("external_session_id"), str)
            else None
        ),
        status=row.get("status") if isinstance(row.get("status"), str) else None,
        capture_mode=row.get("capture_mode") if isinstance(row.get("capture_mode"), str) else None,
        session_note=row.get("note") if isinstance(row.get("note"), str) else "",
    )


def _build_usage_metrics(row: dict[str, Any]) -> UsageMetrics | None:
    inp = row.get("input_tokens")
    out = row.get("output_tokens")
    tot = row.get("total_tokens")
    cache_read = row.get("cache_read_tokens")
    cache_write = row.get("cache_write_tokens")
    if inp is None and out is None and tot is None:
        return None
    return UsageMetrics(
        input_tokens=int(inp or 0),
        output_tokens=int(out or 0),
        total_tokens=int(tot or 0),
        cache_read_tokens=int(cache_read) if cache_read is not None else None,
        cache_write_tokens=int(cache_write) if cache_write is not None else None,
    )


def _parse_response_tool_calls(raw: object) -> list[ResponseToolCall]:
    if not isinstance(raw, list):
        return []
    result: list[ResponseToolCall] = []
    for item in raw:
        if isinstance(item, ResponseToolCall):
            result.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip():
            result.append(
                ResponseToolCall(
                    name=item["name"],
                    id=item.get("id") if isinstance(item.get("id"), str) else None,
                    args_preview=str(item.get("args_preview") or ""),
                    args_truncated=bool(item.get("args_truncated")),
                )
            )
    return result


def _row_to_exchange_summary(row: dict[str, Any]) -> ExchangeSummary:
    return ExchangeSummary(
        id=str(row["id"]),
        sequence_id=str(row["sequence_id"]),
        timestamp=str(row.get("timestamp") or ""),
        request_method=str(row.get("method") or "POST"),
        request_url=str(row.get("url") or ""),
        status_code=int(row["status_code"]) if row.get("status_code") is not None else 0,
        latency_ms=float(row.get("latency_ms") or 0.0),
        provider=str(row.get("provider") or "unknown"),
        model=str(row.get("model") or "unknown-model"),
        system_prompt_key=str(row.get("system_prompt_key") or ""),
        usage=_build_usage_metrics(row),
        has_response=bool(row.get("has_response")),
        tool_names=list(row.get("tool_names") or []),
        response_tool_calls=_parse_response_tool_calls(row.get("response_tool_calls")),
    )


def create_app(traces: TracesSource) -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(title="LLM Interceptor API")
    state = ServerState(traces)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.get("/api/status", response_model=WatchStatus)
    def get_status() -> WatchStatus:
        """Get watch-mode status metadata for the UI."""
        traces_dir = state.traces.output_dir
        has_sessions = state.traces.store.has_sessions()

        current_session = state.traces.current_session
        raw_mode = getattr(state.traces, "watch_mode", "manual")
        mode = raw_mode if isinstance(raw_mode, str) else "manual"
        raw_active = getattr(state.traces, "active_session_ids", None)
        if isinstance(raw_active, list):
            active_sessions = [str(s) for s in raw_active]
        elif current_session is not None:
            active_sessions = [current_session.session_id]
        else:
            active_sessions = []

        default_dir = get_default_trace_dir()
        try:
            is_default_output_dir = Path(traces_dir).resolve() == default_dir.resolve()
        except OSError:
            is_default_output_dir = Path(traces_dir) == default_dir

        return WatchStatus(
            output_dir=str(traces_dir),
            is_default_output_dir=is_default_output_dir,
            has_sessions=has_sessions,
            active=current_session is not None,
            session_id=current_session.session_id if current_session else None,
            mode=mode,
            active_sessions=active_sessions,
            version=__version__,
            commit=_get_git_commit(),
        )

    @app.get("/api/sessions", response_model=list[SessionSummary])
    def list_sessions() -> list[SessionSummary]:
        """List all captured sessions from SQLite."""
        rows = state.traces.store.list_sessions()
        return [_row_to_session_summary(row) for row in rows]

    @app.get("/api/sessions/{session_id}", response_model=SessionOverview)
    def get_session(session_id: str) -> SessionOverview:
        """Get a fast overview for a specific session."""
        _validate_session_id(session_id)
        started_at = perf_counter()

        session = state.traces.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")

        exchanges = [
            _row_to_exchange_summary(row)
            for row in state.traces.store.get_session_exchanges(session_id)
        ]
        overview = SessionOverview(id=session_id, exchanges=exchanges)
        logger.debug(
            "Served session overview %s in %.1fms (%d exchanges)",
            session_id,
            (perf_counter() - started_at) * 1000,
            len(overview.exchanges),
        )
        return overview

    @app.get("/api/sessions/{session_id}/exchanges/{sequence_id}", response_model=ExchangeDetail)
    def get_exchange_detail(session_id: str, sequence_id: str) -> ExchangeDetail:
        """Get the full request/response payload for a single exchange."""
        _validate_session_id(session_id)
        if state.traces.store.get_session(session_id) is None:
            raise HTTPException(status_code=404, detail="Session not found")

        detail = state.traces.store.get_exchange_detail(session_id, sequence_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Exchange not found")

        return ExchangeDetail(
            id=detail["id"],
            sequence_id=sequence_id,
            provider=detail["provider"],
            model=detail["model"],
            system_prompt_key=detail["system_prompt_key"],
            usage=_build_usage_metrics(detail),
            tool_names=detail["tool_names"],
            response_tool_calls=_parse_response_tool_calls(detail.get("response_tool_calls")),
            pair=RequestResponsePair(request=detail["request"], response=detail["response"]),
        )

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str) -> dict[str, bool]:
        """Delete a captured session and all its database records."""
        _validate_session_id(session_id)
        if state.traces.store.get_session(session_id) is None:
            raise HTTPException(status_code=404, detail="Session not found")

        delete_fn = getattr(state.traces, "delete_session", None)
        if callable(delete_fn):
            try:
                deleted = bool(delete_fn(session_id))
            except TimeoutError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        else:
            deleted = state.traces.store.delete_session(session_id)

        if not deleted:
            raise HTTPException(status_code=404, detail="Session not found")
        return {"ok": True}

    @app.get("/api/active")
    async def get_active_session() -> dict[str, Any]:
        """Get data for the currently active recording session."""
        current_session = state.traces.current_session
        if not current_session:
            return {"active": False, "session_id": None, "pairs": []}

        pairs = state.traces.store.get_session_pairs(current_session.session_id)
        return {
            "active": True,
            "session_id": current_session.session_id,
            "pairs": pairs,
        }

    @app.get("/api/sessions/{session_id}/annotations", response_model=AnnotationData)
    def get_annotations(session_id: str) -> AnnotationData:
        """Get annotations for a specific session."""
        _validate_session_id(session_id)
        data = state.traces.store.get_annotations(session_id)
        if data is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return AnnotationData(**data)

    @app.put("/api/sessions/{session_id}/annotations", response_model=AnnotationData)
    def update_annotations(
        session_id: str,
        annotations: AnnotationUpdateRequest,
    ) -> AnnotationData:
        """Update annotations for a specific session."""
        _validate_session_id(session_id)
        saved = state.traces.store.save_annotations(
            session_id,
            annotations.session_note,
            annotations.requests,
        )
        if not saved:
            raise HTTPException(status_code=404, detail="Session not found")
        return AnnotationData(
            session_note=annotations.session_note,
            requests=annotations.requests,
        )

    _ensure_static_mime_types()

    static_dir = Path(__file__).parent / "static"
    if static_dir.exists():
        if (static_dir / "assets").exists():
            app.mount("/assets", StaticFiles(directory=str(static_dir / "assets")), name="assets")
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")
    else:

        @app.get("/")
        async def index() -> dict[str, str]:
            return {"message": "UI not built. Run 'npm run build' in ui/ directory."}

    return app


def run_server(traces: TracesSource, host: str = "127.0.0.1", port: int = 48080) -> None:
    """Run the API server."""
    import uvicorn

    app = create_app(traces)
    config = uvicorn.Config(app, host=host, port=port, log_level="error")
    server = uvicorn.Server(config)
    server.run()
