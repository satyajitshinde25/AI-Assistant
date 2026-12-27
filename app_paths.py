"""
Central path helpers that work both in normal Python and when packaged as a Windows .exe.

When frozen via PyInstaller, __file__ lives inside a temporary _MEIPASS directory,
so persistent data (.env, OAuth tokens) MUST live in %LOCALAPPDATA%/AI-Assistant.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> Path:
    """Directory containing bundled read-only application code."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def get_data_dir() -> Path:
    """Writable directory for persistent user files (.env, OAuth tokens)."""
    if is_frozen():
        base = os.getenv("LOCALAPPDATA") or str(Path.home())
        data_dir = Path(base) / "AI-Assistant"
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir
    return Path(__file__).resolve().parent
