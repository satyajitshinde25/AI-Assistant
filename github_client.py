
import os
import asyncio
from pathlib import Path

import httpx2
from dotenv import load_dotenv
from mcp import Client


# Load project-root .env
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

GITHUB_SERVER_URL = "https://api.githubcopilot.com/mcp/"
GITHUB_TOKEN = os.getenv("GITHUB_PERSONAL_ACCESS_TOKEN")

if not GITHUB_TOKEN:
    raise ValueError("GITHUB_PERSONAL_ACCESS_TOKEN missing from .env")


class GitHubAuth(httpx2.Auth):

    def __init__(self, token: str):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


async def connect_github():

    auth = GitHubAuth(GITHUB_TOKEN)

    async with Client(
        GITHUB_SERVER_URL,
        auth=auth
    ) as client:

        print("\nConnected to GitHub MCP server!")

        result = await client.list_tools()

        github_tools = result.tools

        print(f"\nAvailable GitHub tools: {len(github_tools)}")

        for tool in github_tools:
            print(f"\nTool: {tool.name}")
            print(f"Description: {tool.description}")

        return github_tools


if __name__ == "__main__":
    asyncio.run(connect_github())
