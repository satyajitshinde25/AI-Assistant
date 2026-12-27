
import os
import asyncio
from pathlib import Path

import httpx2
from dotenv import load_dotenv
from mcp import Client


# Load environment variables
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

GITHUB_SERVER_URL = "https://api.githubcopilot.com/mcp/"
GITHUB_TOKEN = os.getenv("GITHUB_PERSONAL_ACCESS_TOKEN")

if not GITHUB_TOKEN:
    raise ValueError("GitHub token missing from .env")


# GitHub authentication
class GitHubAuth(httpx2.Auth):

    def __init__(self, token):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


async def main():

    auth = GitHubAuth(GITHUB_TOKEN)

    async with Client(
        GITHUB_SERVER_URL,
        auth=auth
    ) as client:

        print("\nConnected to GitHub MCP!")

        # 1. Search repositories
        print("\n--- Testing Repository Search ---")

        search_result = await client.call_tool(
            "search_repositories",
            {
                "query": "user:satyajitshinde25",
                "perPage": 5
            }
        )

        print(search_result)

        # 2. Read a repository file
        print("\n--- Testing File Contents ---")

        file_result = await client.call_tool(
            "get_file_contents",
            {
                "owner": "satyajitshinde25",
                "repo": "MovieMind",
                "path": "README.md"
            }
        )

        print(file_result)


if __name__ == "__main__":
    asyncio.run(main())
