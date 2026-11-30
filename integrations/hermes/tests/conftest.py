"""Pytest configuration for the Hermes llm-inspector plugin test suite."""

from __future__ import annotations

import sys
from pathlib import Path

HERMES_ROOT = Path(__file__).resolve().parent.parent
if str(HERMES_ROOT) not in sys.path:
    sys.path.insert(0, str(HERMES_ROOT))
