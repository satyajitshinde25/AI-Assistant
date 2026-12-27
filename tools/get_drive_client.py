"""
Single-account Google Drive MCP OAuth client (isolated per user_id).

Includes helpers for:
- checking whether a user has already authorized Google Drive
- disconnecting / deleting stored OAuth tokens so a user can switch accounts
- using persistent app data directory when packaged as an .exe
"""

import asyncio
import os
import re
import secrets
import shutil
import sys
from pathlib import Path

import keyring
from dotenv import load_dotenv
from mcp import Client
from mcp.client.oauth import (
    BrowserAuth,
    FileOAuthStore,
    RegisteredClient,
    ServerSettings,
)

from app_paths import get_data_dir

DATA_DIR = get_data_dir()
load_dotenv(DATA_DIR / ".env")

SERVER_URL = "https://drivemcp.googleapis.com/mcp/v1"
ISSUER = "https://accounts.google.com"
TOKEN_DIR = DATA_DIR / ".drive_mcp_tokens"
KEYRING_SERVICE = "local-ai-assistant-drive-mcp"


def _safe_id(user_id: str) -> str:
    cleaned = (user_id or "default").strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]+", cleaned):
        raise ValueError(
            f"Invalid user_id '{user_id}'. Use only letters, digits, '_' or '-'."
        )
    return cleaned


def get_user_token_dir(user_id: str = "default") -> Path:
    return TOKEN_DIR / _safe_id(user_id)


def is_drive_authorized(user_id: str = "default") -> bool:
    """Return True if an encrypted OAuth token store exists for this user."""
    token_file = get_user_token_dir(user_id) / "oauth.sqlite3"
    return token_file.exists() and token_file.stat().st_size > 0


def disconnect_drive(user_id: str = "default") -> None:
    """Delete stored Google Drive OAuth tokens for this user so they can re-authorize."""
    user_dir = get_user_token_dir(user_id)
    if user_dir.exists():
        shutil.rmtree(user_dir, ignore_errors=True)
    try:
        keyring.delete_password(KEYRING_SERVICE, f"oauth-store-key-{_safe_id(user_id)}")
    except Exception:
        pass


def get_token_store(user_id: str = "default"):
    safe_uid = _safe_id(user_id)
    keyring_username = f"oauth-store-key-{safe_uid}"
    user_token_dir = get_user_token_dir(safe_uid)
    user_token_dir.mkdir(parents=True, exist_ok=True)

    encryption_key = keyring.get_password(KEYRING_SERVICE, keyring_username)
    if encryption_key is None:
        encryption_key = secrets.token_hex(32)
        keyring.set_password(KEYRING_SERVICE, keyring_username, encryption_key)

    return FileOAuthStore(str(user_token_dir), encryption_key=encryption_key)


def create_auth(
    user_id: str = "default",
    client_id: str | None = None,
    client_secret: str | None = None,
):
    cid = (client_id or os.getenv("GOOGLE_CLIENT_ID") or "").strip()
    csecret = (client_secret or os.getenv("GOOGLE_CLIENT_SECRET") or "").strip()

    if not cid:
        raise ValueError(
            "GOOGLE_CLIENT_ID missing. Add it in API Keys & Tools (or .env)."
        )
    if not csecret:
        raise ValueError(
            "GOOGLE_CLIENT_SECRET missing. Add it in API Keys & Tools (or .env)."
        )

    registered_client = RegisteredClient(
        issuer=ISSUER,
        client_id=cid,
        client_secret=csecret,
    )
    server_settings = ServerSettings(
        client=registered_client,
        resource=SERVER_URL,
    )
    return BrowserAuth(
        client_name="AI Assistant (Drive)",
        store=get_token_store(user_id),
        server_settings={SERVER_URL: server_settings},
    )


async def connect_drive_mcp(user_id: str = "default"):
    auth = create_auth(user_id=user_id)
    print(f"\nConnecting to Google Drive MCP for user '{user_id}'...")
    print("A browser window will open for Google sign-in and permission approval.")
    async with Client(SERVER_URL, auth=auth) as client:
        result = await client.list_tools()
        print(f"Connected! Total Drive tools: {len(result.tools)}")
        for tool in result.tools:
            print(f"- {tool.name}")


if __name__ == "__main__":
    uid = sys.argv[1] if len(sys.argv) > 1 else "default"
    asyncio.run(connect_drive_mcp(uid))
