from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from langchain.mcp import as_langchain_tool


async def get_context7_tools():
    transport = StdioTransport(
        command="cmd",
        args=[
            "/c",
            "npx",
            "-y",
            "@upstash/context7-mcp@latest",
        ],
    )
    client = Client(transport)

    async with client:
        mcp_tools = await client.list_tools()
        return [await as_langchain_tool(tool, client) for tool in mcp_tools]
