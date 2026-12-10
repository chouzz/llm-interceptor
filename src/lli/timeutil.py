"""Shared datetime parsing and comparison helpers."""

from __future__ import annotations

from datetime import datetime


def parse_iso_datetime_aware(raw: object) -> datetime | None:
    """Parse an ISO-8601 timestamp string, preserving timezone info if present."""
    if not isinstance(raw, str) or not raw:
        return None
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def elapsed_seconds(now: datetime, earlier: datetime) -> float:
    """Compute elapsed seconds safely across naive and timezone-aware datetimes."""
    if now.tzinfo is not None and earlier.tzinfo is None:
        earlier = earlier.replace(tzinfo=now.tzinfo)
    elif now.tzinfo is None and earlier.tzinfo is not None:
        earlier = earlier.replace(tzinfo=None)
    return (now - earlier).total_seconds()
