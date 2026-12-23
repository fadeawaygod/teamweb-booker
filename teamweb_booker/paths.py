"""Locate writable settings independently of bundled resources."""
from __future__ import annotations

import sys
from pathlib import Path


def application_root() -> Path:
    """Return the executable directory for portable builds, or the source root."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent
