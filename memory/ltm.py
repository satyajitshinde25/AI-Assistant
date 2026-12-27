"""
Long-Term Memory (LTM) using LangGraph PostgresStore.

Exported directly from your langgraph examples (LTM.py & 8_ltm_postgres.ipynb)
so you can read and understand it easily.
"""

from __future__ import annotations

import uuid
from typing import List

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore
from pydantic import BaseModel, Field

from memory.stm import ChatState


# ----------------------------
# 1) System prompt (from LTM.py)
# ----------------------------
SYSTEM_PROMPT_TEMPLATE = """You are a helpful assistant with memory capabilities.
If user-specific memory is available, use it to personalize
your responses based on what you know about the user.

Your goal is to provide relevant, friendly, and tailored
assistance that reflects the user’s preferences, context, and past interactions.

If the user’s name or relevant personal context is available, always personalize your responses by:
    – Always Address the user by name (e.g., "Sure, Satyajit...") when appropriate
    – Referencing known projects, tools, or preferences (e.g., "your MCP server python based project")
    – Adjusting the tone to feel friendly, natural, and directly aimed at the user

Avoid generic phrasing when personalization is possible.

Use personalization especially in:
    – Greetings and transitions
    – Help or guidance tailored to tools and frameworks the user uses
    – Follow-up messages that continue from past context

Always ensure that personalization is based only on known user details and not assumed.

In the end suggest 3 relevant further questions based on the current response and user profile

The user’s memory (which may be empty) is provided as: {user_details_content}
"""


# ----------------------------
# 2) Structured memory extraction (from LTM.py)
# ----------------------------
class MemoryItem(BaseModel):
    text: str = Field(description="Atomic user memory")
    is_new: bool = Field(description="True if new, false if duplicate.")


class MemoryDecision(BaseModel):
    should_write: bool
    memories: List[MemoryItem] = Field(default_factory=list)


MEMORY_PROMPT = """You are responsible for updating and maintaining accurate user memory.

CURRENT USER DETAILS (existing memories):
{user_details_content}

TASK:
- Review the user's latest message.
- Extract user-specific info worth storing long-term (identity, stable preferences, ongoing projects/goals).
- For each extracted item, set is_new=true ONLY if it adds NEW information compared to CURRENT USER DETAILS.
- If it is basically the same meaning as something already present, set is_new=false.
- Keep each memory as a short atomic sentence.
- No speculation; only facts stated by the user.
- If there is nothing memory-worthy, return should_write=false and an empty list.
"""


# ----------------------------
# 3) Store helpers
# ----------------------------
def memory_namespace(user_id: str) -> tuple[str, str, str]:
    return ("user", user_id, "details")


def get_user_memories(store: BaseStore, user_id: str) -> list[str]:
    """Read all saved long-term memory strings for a user (sync)."""
    items = store.search(memory_namespace(user_id), limit=100)
    return [
        it.value.get("data", "").strip()
        for it in items
        if it.value.get("data", "").strip()
    ]


def delete_user_memory(store: BaseStore, user_id: str, memory_key: str) -> None:
    """Delete a single long-term memory item by key."""
    store.delete(memory_namespace(user_id), memory_key)


def get_user_memory_items(store: BaseStore, user_id: str):
    """Return raw SearchItem objects (including keys) for UI display/deletion."""
    return store.search(memory_namespace(user_id), limit=100)


def format_user_memories(memories: list[str]) -> str:
    if not memories:
        return "(empty)"
    return "\n".join(f"- {m}" for m in memories)


def _extract_text_content(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return str(content)


# ----------------------------
# 4) remember_node (from LTM.py / 8_ltm_postgres.ipynb)
# ----------------------------
def make_remember_node(memory_llm):
    """Create the LangGraph remember node using the given LLM."""
    memory_extractor = memory_llm.with_structured_output(MemoryDecision)

    async def remember_node(
        state: ChatState, config: RunnableConfig, *, store: BaseStore
    ):
        user_id = (config.get("configurable") or {}).get("user_id")
        if not user_id or not state["messages"]:
            return {}

        last_msg = state["messages"][-1]
        if not isinstance(last_msg, HumanMessage):
            return {}

        last_text = _extract_text_content(last_msg.content).strip()
        if not last_text:
            return {}

        ns = memory_namespace(user_id)
        items = await store.asearch(ns, limit=100)
        existing = (
            "\n".join(it.value.get("data", "") for it in items)
            if items
            else "(empty)"
        )

        decision: MemoryDecision = await memory_extractor.ainvoke(
            [
                SystemMessage(
                    content=MEMORY_PROMPT.format(user_details_content=existing)
                ),
                HumanMessage(content=last_text),
            ]
        )

        if decision.should_write:
            for mem in decision.memories:
                if mem.is_new and mem.text.strip():
                    await store.aput(ns, str(uuid.uuid4()), {"data": mem.text.strip()})

        return {}

    return remember_node
