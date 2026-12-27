"""
Per-request API key storage using Python ContextVar.

Why this exists:
If multiple users use the app at the same time, mutating global os.environ
would leak one user's API key into another user's request.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar

_current_keys: ContextVar[dict[str, str]] = ContextVar("current_api_keys", default={})


def get_api_key(name: str, default: str | None = None) -> str | None:
    """Return user's key for the current turn, falling back to .env."""
    keys = _current_keys.get()
    value = keys.get(name)
    if value:
        return value.strip()
    env_value = os.getenv(name)
    if env_value:
        return env_value.strip()
    return default


@contextmanager
def use_api_keys(keys: dict[str, str] | None):
    """Temporarily activate a user's API keys for the current async task/thread."""
    token = _current_keys.set(dict(keys or {}))
    try:
        yield
    finally:
        _current_keys.reset(token)
