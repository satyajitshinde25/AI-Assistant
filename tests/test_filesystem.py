
import asyncio

from tools.filesystem import get_filesystem_tools


async def main():

    tools = await get_filesystem_tools()

    print("\nAvailable Filesystem MCP Tools:\n")

    for tool in tools:
        print(f"Name: {tool.name}")
        print(f"Description: {tool.description}")
        print("-" * 50)


if __name__ == "__main__":
    asyncio.run(main())
