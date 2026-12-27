"""
Single-account Google Drive MCP tools for a user.
"""

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from langchain.mcp import as_langchain_tool

from tools.get_drive_client import SERVER_URL, create_auth


async def get_drive_tools(
    user_id: str = "default",
    client_id: str | None = None,
    client_secret: str | None = None,
):
    """Connect to the user's single Google Drive MCP account and return drive_* tools."""
    auth = create_auth(
        user_id=user_id,
        client_id=client_id,
        client_secret=client_secret,
    )
    transport = StreamableHttpTransport(url=SERVER_URL, auth=auth)
    client = Client(transport)

    async with client:
        mcp_tools = await client.list_tools()

    tools = []
    for tool in mcp_tools:
        lc_tool = await as_langchain_tool(tool, client)
        description = lc_tool.description or ""
        base_name = (
            lc_tool.name[len("drive_"):]
            if lc_tool.name.startswith("drive_")
            else lc_tool.name
        )
        tools.append(
            lc_tool.model_copy(
                update={
                    "name": f"drive_{base_name}",
                    "description": f"[Google Drive] {description}",
                }
            )
        )
    return tools
