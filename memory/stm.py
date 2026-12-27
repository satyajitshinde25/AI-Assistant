"""
Short-Term Memory (STM) with rolling conversation summarization.

Exported cleanly from your langgraph examples (stm.py & summarixe.py)
and main.py tool-safe turn summarization.
"""

from __future__ import annotations

import textwrap
from typing import Annotated, TypedDict

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.graph import END
from langgraph.graph.message import add_messages


# Keep this many complete recent user turns verbatim in STM state.
KEEP_LAST_TURNS = 2


class ChatState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    summary: str


def truncate_content(content, limit: int = 3000) -> str:
    """Prevent huge tool outputs from blowing up the summarizer prompt."""
    text = str(content)
    if len(text) > limit:
        return text[:limit] + "\n[Output truncated]"
    return text


def format_messages_for_summary(messages: list[BaseMessage]) -> str:
    """Convert LangChain messages (including tool calls/outputs) into plain text."""
    lines: list[str] = []
    for msg in messages:
        if isinstance(msg, HumanMessage):
            lines.append(f"User: {msg.content}")
        elif isinstance(msg, AIMessage):
            if msg.content:
                lines.append(f"Assistant: {msg.content}")
            if msg.tool_calls:
                calls = ", ".join(
                    f"{tc['name']}({tc['args']})" for tc in msg.tool_calls
                )
                lines.append(f"Assistant tool calls: {calls}")
        elif isinstance(msg, ToolMessage):
            lines.append(
                f"Tool ({msg.name or 'unknown'}): "
                f"{truncate_content(msg.content)}"
            )
        else:
            lines.append(f"{msg.type}: {msg.content}")
    return "\n".join(lines)


def make_summarize_node(summarizer_llm, keep_last_turns: int = KEEP_LAST_TURNS):
    """Create the LangGraph summarize node using the given LLM."""

    async def summarize_conversation(state: ChatState):
        messages = state["messages"]
        existing_summary = state.get("summary", "")

        # Find all user message positions so we never cut inside a tool call turn.
        human_indices = [
            i for i, msg in enumerate(messages) if isinstance(msg, HumanMessage)
        ]

        if len(human_indices) <= keep_last_turns:
            return {}

        cutoff = human_indices[-keep_last_turns]
        messages_to_summarize = messages[:cutoff]

        prompt = textwrap.dedent("""\
            You are a conversation summarizer.

            Existing summary:
            {existing_summary}

            Update this summary using the older conversation messages.

            Preserve:
            - Important user facts
            - User preferences
            - Previous decisions
            - Ongoing tasks
            - Relevant technical context

            Do not invent information.
            Avoid unnecessary details.""").replace(
            "{existing_summary}", existing_summary or "(empty)"
        )

        transcript = format_messages_for_summary(messages_to_summarize)

        summary_messages = [
            SystemMessage(content=prompt),
            HumanMessage(
                content=(
                    f"Older conversation messages:\n{transcript}\n\n"
                    "Generate the updated summary."
                )
            ),
        ]

        response = await summarizer_llm.ainvoke(summary_messages)

        return {
            "summary": response.text,
            "messages": [
                RemoveMessage(id=msg.id)
                for msg in messages_to_summarize
                if msg.id
            ],
        }

    return summarize_conversation


def route_after_chat(state: ChatState, keep_last_turns: int = KEEP_LAST_TURNS):
    """Route to tools if requested, else summarize old turns if needed, else END."""
    last_message = state["messages"][-1]

    # Execute tools first
    if isinstance(last_message, AIMessage) and last_message.tool_calls:
        return "tools"

    # Summarize only after the assistant finishes responding
    human_count = sum(
        1 for msg in state["messages"] if isinstance(msg, HumanMessage)
    )
    if human_count > keep_last_turns:
        return "summarize"

    return END
