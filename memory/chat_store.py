"""
Postgres CRUD helpers for chat sidebar metadata and full UI message history.

Why separate from PostgresSaver checkpoints?
STM summarization removes older messages from LangGraph state to keep prompts small,
while the chat UI still shows the full conversation, tool logs, and token usage.
"""

from __future__ import annotations

import json
from typing import Any

from memory.db import get_checkpointer, get_pool


def list_chats(user_id: str) -> list[dict[str, Any]]:
    """Return all chats for a user, newest first."""
    pool = get_pool()
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT thread_id, title, created_at
            FROM chats
            WHERE user_id = %s
            ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_chat(thread_id: str, user_id: str, title: str = "New chat") -> None:
    pool = get_pool()
    with pool.connection() as conn:
        conn.execute(
            """
            INSERT INTO chats (thread_id, user_id, title)
            VALUES (%s, %s, %s)
            ON CONFLICT (thread_id) DO NOTHING
            """,
            (thread_id, user_id, title),
        )


def update_chat_title(thread_id: str, title: str) -> None:
    clean = (title or "").strip()
    if not clean:
        return
    pool = get_pool()
    with pool.connection() as conn:
        conn.execute(
            "UPDATE chats SET title = %s WHERE thread_id = %s",
            (clean, thread_id),
        )


def delete_chat(thread_id: str) -> None:
    """Delete chat UI history AND its LangGraph checkpoint state."""
    pool = get_pool()
    with pool.connection() as conn:
        conn.execute("DELETE FROM chats WHERE thread_id = %s", (thread_id,))
    try:
        get_checkpointer().delete_thread(thread_id)
    except Exception:
        pass


def load_chat_messages(thread_id: str) -> list[dict[str, Any]]:
    """Return ordered display messages for a chat."""
    pool = get_pool()
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT role, content, tools_json, usage_json
            FROM chat_messages
            WHERE thread_id = %s
            ORDER BY id ASC
            """,
            (thread_id,),
        ).fetchall()

    messages: list[dict[str, Any]] = []
    for row in rows:
        item: dict[str, Any] = {
            "role": row["role"],
            "content": row["content"],
        }
        if row["tools_json"]:
            item["tools"] = row["tools_json"]
        if row["usage_json"]:
            item["usage"] = row["usage_json"]
        messages.append(item)
    return messages


def save_chat_message(
    thread_id: str,
    role: str,
    content: str,
    tools: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
) -> None:
    pool = get_pool()
    with pool.connection() as conn:
        conn.execute(
            """
            INSERT INTO chat_messages (thread_id, role, content, tools_json, usage_json)
            VALUES (%s, %s, %s, %s::jsonb, %s::jsonb)
            """,
            (
                thread_id,
                role,
                content,
                json.dumps(tools or []),
                json.dumps(usage) if usage is not None else None,
            ),
        )
