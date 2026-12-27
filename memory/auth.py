"""
Simple username + hashed password authentication and per-user settings stored in Postgres.

Uses only Python's standard library (hashlib.pbkdf2_hmac + secrets) so no extra packages are needed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from typing import Any

from memory.db import get_pool


DEFAULT_ENABLED_TOOLS: dict[str, bool] = {
    "utilities": True,
    "search": True,
    "context7": False,
    "github": False,
    "gmail": False,
    "drive": False,
    "filesystem": False,  # Off by default for safety
    "shell": False,       # Off by default for safety
    "hitl": True,         # Human-in-the-Loop approval ON by default
}


def _hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        120_000,
    ).hex()
    return f"{salt}${digest}"


def _verify_password(password: str, stored_hash: str) -> bool:
    if "$" not in stored_hash:
        return False
    salt, _ = stored_hash.split("$", 1)
    expected = _hash_password(password, salt)
    return hmac.compare_digest(expected, stored_hash)


def register_user(username: str, password: str) -> tuple[bool, str, dict[str, Any] | None]:
    """Create a new user account in Postgres."""
    clean_username = username.strip().lower()
    if not clean_username or len(clean_username) < 3:
        return False, "Username must be at least 3 characters.", None
    if len(password) < 4:
        return False, "Password must be at least 4 characters.", None

    user_id = f"u_{uuid.uuid4().hex[:10]}"
    pw_hash = _hash_password(password)

    pool = get_pool()
    with pool.connection() as conn:
        existing = conn.execute(
            "SELECT user_id FROM users WHERE username = %s",
            (clean_username,),
        ).fetchone()
        if existing:
            return False, "Username already exists. Please sign in.", None

        conn.execute(
            """
            INSERT INTO users (user_id, username, password_hash)
            VALUES (%s, %s, %s)
            """,
            (user_id, clean_username, pw_hash),
        )
        conn.execute(
            """
            INSERT INTO user_settings (user_id, api_keys, enabled_tools)
            VALUES (%s, %s::jsonb, %s::jsonb)
            """,
            (user_id, json.dumps({}), json.dumps(DEFAULT_ENABLED_TOOLS)),
        )

    return True, "Account created!", {"user_id": user_id, "username": clean_username}


def authenticate_user(username: str, password: str) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify username and password against Postgres."""
    clean_username = username.strip().lower()
    if not clean_username or not password:
        return False, "Please enter both username and password.", None

    pool = get_pool()
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT user_id, username, password_hash FROM users WHERE username = %s",
            (clean_username,),
        ).fetchone()

    if not row or not _verify_password(password, row["password_hash"]):
        return False, "Invalid username or password.", None

    return True, "Signed in!", {"user_id": row["user_id"], "username": row["username"]}


def get_user_settings(user_id: str) -> tuple[dict[str, str], dict[str, Any]]:
    """Return (api_keys, enabled_tools) saved for this user."""
    pool = get_pool()
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT api_keys, enabled_tools FROM user_settings WHERE user_id = %s",
            (user_id,),
        ).fetchone()

    if not row:
        return {}, dict(DEFAULT_ENABLED_TOOLS)

    api_keys = row["api_keys"] if isinstance(row["api_keys"], dict) else {}
    saved_tools = row["enabled_tools"] if isinstance(row["enabled_tools"], dict) else {}
    enabled_tools = {**DEFAULT_ENABLED_TOOLS, **saved_tools}
    return api_keys, enabled_tools


def save_user_settings(
    user_id: str,
    api_keys: dict[str, str],
    enabled_tools: dict[str, Any],
) -> None:
    """Save or update user's API keys and enabled tool toggles in Postgres."""
    clean_keys = {k: (v or "").strip() for k, v in api_keys.items() if (v or "").strip()}
    pool = get_pool()
    with pool.connection() as conn:
        conn.execute(
            """
            INSERT INTO user_settings (user_id, api_keys, enabled_tools, updated_at)
            VALUES (%s, %s::jsonb, %s::jsonb, NOW())
            ON CONFLICT (user_id)
            DO UPDATE SET
                api_keys = EXCLUDED.api_keys,
                enabled_tools = EXCLUDED.enabled_tools,
                updated_at = NOW()
            """,
            (user_id, json.dumps(clean_keys), json.dumps(enabled_tools)),
        )
