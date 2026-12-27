"""
PostgreSQL connection pool and setup helpers for:
- STM (LangGraph PostgresSaver checkpointer)
- LTM (LangGraph PostgresStore)
- App tables (users, user_settings, chats, chat_messages)
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from dotenv import load_dotenv
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.store.postgres import PostgresStore
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app_paths import get_data_dir

load_dotenv(get_data_dir() / ".env")

DEFAULT_DB_URL = "postgresql://postgres:postgres@localhost:5442/postgres?sslmode=disable"


def get_database_url() -> str:
    return os.getenv("DATABASE_URL") or DEFAULT_DB_URL


class AsyncCompatiblePostgresSaver(PostgresSaver):
    """
    Uses the standard sync PostgresSaver inside async LangGraph graphs.

    Why this exists:
    On Windows, stdio MCP tools (filesystem, context7, shell) need ProactorEventLoop,
    while psycopg async needs SelectorEventLoop. Delegating async checkpoint calls to
    a worker thread keeps BOTH Postgres and all MCP tools working cleanly.
    """

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        items: list[CheckpointTuple] = await asyncio.to_thread(
            lambda: list(self.list(config, filter=filter, before=before, limit=limit))
        )
        for item in items:
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await asyncio.to_thread(
            self.put, config, checkpoint, metadata, new_versions
        )

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        await asyncio.to_thread(self.delete_thread, thread_id)


_pool: ConnectionPool | None = None
_checkpointer: AsyncCompatiblePostgresSaver | None = None
_store: PostgresStore | None = None


def get_pool() -> ConnectionPool:
    """Create (once) and return the shared Postgres connection pool."""
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            conninfo=get_database_url(),
            min_size=1,
            max_size=10,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
            open=True,
        )
    return _pool


def get_checkpointer() -> AsyncCompatiblePostgresSaver:
    """Return the shared PostgresSaver checkpointer (STM)."""
    global _checkpointer
    if _checkpointer is None:
        _checkpointer = AsyncCompatiblePostgresSaver(get_pool())
    return _checkpointer


def get_store() -> PostgresStore:
    """Return the shared PostgresStore (LTM)."""
    global _store
    if _store is None:
        _store = PostgresStore(get_pool())
    return _store


def init_db() -> tuple[AsyncCompatiblePostgresSaver, PostgresStore]:
    """Create LangGraph STM/LTM tables and app tables if they do not exist."""
    pool = get_pool()
    checkpointer = get_checkpointer()
    store = get_store()

    # Auto-create LangGraph checkpoint & store tables
    checkpointer.setup()
    store.setup()

    # Create simple app tables for auth, user settings, and chat UI history
    ddl_statements = [
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
            api_keys JSONB NOT NULL DEFAULT '{}'::jsonb,
            enabled_tools JSONB NOT NULL DEFAULT '{}'::jsonb,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS chats (
            thread_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT 'New chat',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS chat_messages (
            id SERIAL PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES chats(thread_id) ON DELETE CASCADE,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            tools_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            usage_json JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_chats_user_id ON chats(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_thread_id ON chat_messages(thread_id)",
    ]
    with pool.connection() as conn:
        for stmt in ddl_statements:
            conn.execute(stmt)

    return checkpointer, store
