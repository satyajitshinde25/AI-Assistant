"""
GitHub MCP tools wired per user with their own Personal Access Token (PAT).
"""

from __future__ import annotations

from typing import Any

import httpx2
from langchain_core.tools import StructuredTool
from mcp import Client

from tools.runtime_keys import get_api_key

GITHUB_SERVER_URL = "https://api.githubcopilot.com/mcp/"


class GitHubAuth(httpx2.Auth):
    def __init__(self, token: str):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


def format_result(result: Any) -> str:
    structured = getattr(result, "structuredContent", None)
    if structured is None:
        structured = getattr(result, "structured_content", None)
    if structured is not None:
        return str(structured)

    content = getattr(result, "content", None)
    if content:
        output = []
        for item in content:
            text = getattr(item, "text", None)
            output.append(text if text is not None else str(item))
        return "\n".join(output)

    return str(result)


async def create_github_tools(token: str | None = None) -> tuple[list[StructuredTool], Client]:
    """
    Connect to GitHub MCP with the provided PAT (or GITHUB_PERSONAL_ACCESS_TOKEN from .env).
    Returns (tools, client) so callers can cleanly disconnect per user session.
    """
    github_token = (token or get_api_key("GITHUB_PERSONAL_ACCESS_TOKEN") or "").strip()
    if not github_token:
        raise ValueError(
            "GitHub Personal Access Token is missing. Add it in Settings or .env."
        )

    client = Client(GITHUB_SERVER_URL, auth=GitHubAuth(github_token))
    await client.__aenter__()

    try:
        mcp_tools = await client.list_tools()
    except Exception:
        await client.__aexit__(None, None, None)
        raise

    def make_executor(target_tool_name: str):
        async def execute_tool(**kwargs):
            result = await client.call_tool(target_tool_name, kwargs)
            return format_result(result)

        return execute_tool

    langchain_tools: list[StructuredTool] = []
    for mcp_tool in mcp_tools.tools:
        tool_display_name = (
            mcp_tool.name
            if mcp_tool.name.startswith("github_")
            else f"github_{mcp_tool.name}"
        )
        description = mcp_tool.description or f"GitHub tool: {mcp_tool.name}"
        langchain_tools.append(
            StructuredTool.from_function(
                coroutine=make_executor(mcp_tool.name),
                name=tool_display_name,
                description=f"[GitHub] {description}",
                args_schema=mcp_tool.inputSchema,
            )
        )

    return langchain_tools, client


async def disconnect_github(client: Client | None) -> None:
    if client is not None:
        try:
            await client.__aexit__(None, None, None)
        except Exception:
            pass
