"""
Reusable Human-in-the-Loop (HITL) approval wrapper for sensitive tools.

ON BY DEFAULT: any action that sends/replies/deletes emails, writes/edits/deletes/moves
files, creates/updates/deletes GitHub items, or runs shell commands pauses via LangGraph
`interrupt(...)` and waits for the user to Approve or Reject.
"""

from __future__ import annotations

import asyncio
import inspect
import re
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt


_RISKY_WORDS_BY_PREFIX: dict[str, tuple[str, ...]] = {
    "gmail_": (
        "send", "reply", "forward", "delete", "trash", "untrash", "remove",
        "modify", "batch_modify", "update", "draft", "create_label",
        "delete_label", "archive", "spam", "insert", "import", "label",
        "mark", "star", "patch",
    ),
    "drive_": (
        "delete", "trash", "remove", "move", "rename", "update",
        "write", "create", "upload", "share", "permission", "copy",
        "patch", "append", "replace", "save", "comment",
    ),
    "github_": (
        "create", "update", "delete", "merge", "push", "write",
        "close", "reopen", "fork", "add_comment", "reply", "assign",
        "remove", "label", "review", "submit", "edit", "star", "patch",
    ),
}

_RISKY_EXACT_NAMES = {
    "write_file",
    "edit_file",
    "delete_file",
    "delete_directory",
    "move_file",
    "create_directory",
    "remove_file",
    "rename_file",
    "copy_file",
    "append_file",
    "patch_file",
}


def is_sensitive_tool(tool_name: str) -> bool:
    """Return True if a tool modifies data, sends messages, or deletes items."""
    name = tool_name.lower()

    if name == "execute_shell_command":
        # Handled inside tools/shell_tool.py (now defaults to requiring approval).
        return False

    if name in _RISKY_EXACT_NAMES:
        return True

    if re.search(
        r"(^|_)(delete|remove|trash|write|edit|move|rename|overwrite|upload|send|reply|forward|create|update|patch|append|modify)(_|$)",
        name,
    ):
        return True

    for prefix, keywords in _RISKY_WORDS_BY_PREFIX.items():
        if name.startswith(prefix):
            return any(kw in name for kw in keywords)

    return False


def _is_approved(approval: Any) -> bool:
    return approval is True or (
        isinstance(approval, dict) and approval.get("approved") is True
    )


def wrap_tool_with_hitl(tool: BaseTool) -> BaseTool:
    """Wrap a sensitive LangChain tool with LangGraph interrupt() approval."""
    if not is_sensitive_tool(tool.name):
        return tool

    async def approved_async(**kwargs):
        approval = interrupt(
            {
                "type": "tool_approval",
                "tool": tool.name,
                "args": kwargs,
                "message": (
                    f"Permission required before executing `{tool.name}`. "
                    "Review the arguments below and choose Approve or Reject."
                ),
            }
        )

        if not _is_approved(approval):
            return f"Action '{tool.name}' rejected by the user."

        if getattr(tool, "coroutine", None) is not None or inspect.iscoroutinefunction(
            getattr(tool, "func", None)
        ):
            return await tool.ainvoke(kwargs)
        return await asyncio.to_thread(tool.invoke, kwargs)

    return StructuredTool(
        name=tool.name,
        description=f"[Requires Approval] {tool.description or ''}".strip(),
        args_schema=tool.args_schema,
        coroutine=approved_async,
        metadata=getattr(tool, "metadata", None),
        handle_tool_error=getattr(tool, "handle_tool_error", True),
    )


def apply_hitl(tools: list[BaseTool], enabled: bool = True) -> list[BaseTool]:
    """Wrap every sensitive tool in a list with HITL approval when enabled (default ON)."""
    if not enabled:
        return tools
    return [wrap_tool_with_hitl(t) for t in tools]
