from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from langchain.mcp import as_langchain_tool
from pathlib import Path

from app_paths import get_data_dir

DEFAULT_ROOT = str(get_data_dir())


async def get_filesystem_tools(root_dir: str | None = None):
    """Connect to Filesystem MCP scoped to root_dir (default: PROJECT_3)."""
    target_dir = (root_dir or DEFAULT_ROOT).strip()
    if not Path(target_dir).exists():
        raise ValueError(f"Filesystem folder does not exist: {target_dir}")

    transport = StdioTransport(
        command="cmd",
        args=[
            "/c",
            "npx",
            "-y",
            "@modelcontextprotocol/server-filesystem",
            target_dir,
        ],
    )
    client = Client(transport)

    async with client:
        mcp_tools = await client.list_tools()
        return [await as_langchain_tool(tool, client) for tool in mcp_tools]
