from typing import Any

import requests
from ddgs import DDGS
from dotenv import load_dotenv
from langchain_core.tools import tool
from tavily import TavilyClient

from tools.runtime_keys import get_api_key

load_dotenv()


def normalize_results(results: list[dict], provider: str) -> list[dict]:
    return [
        {
            "title": result.get("title", ""),
            "url": result.get("url", ""),
            "content": result.get("content", ""),
            "provider": provider,
        }
        for result in results
    ]


def search_tavily(query: str, max_results: int) -> list[dict]:
    api_key = get_api_key("TAVILY_API_KEY")
    if not api_key:
        raise ValueError("Tavily API key is missing")
    client = TavilyClient(api_key=api_key)
    response = client.search(
        query=query,
        max_results=max_results,
        search_depth="basic",
    )
    results = [
        {
            "title": item.get("title", ""),
            "url": item.get("url", ""),
            "content": item.get("content", ""),
            "score": item.get("score", 0.0),
        }
        for item in response["results"]
    ]
    return normalize_results(results, "tavily")


def search_duckduckgo(query: str, max_results: int) -> list[dict]:
    """Search the web using DuckDuckGo (no API key required)."""
    results = []
    with DDGS() as ddgs:
        for item in ddgs.text(query, max_results=max_results):
            results.append(
                {
                    "title": item.get("title", ""),
                    "url": item.get("href", ""),
                    "content": item.get("body", ""),
                }
            )
    return normalize_results(results, "duckduckgo")


def search_searxng(query: str, max_results: int) -> list[dict]:
    """Search the web using a SearXNG instance."""
    searxng_url = get_api_key("SEARXNG_URL")
    if not searxng_url:
        raise ValueError("SearXNG URL is missing")

    response = requests.get(
        f"{searxng_url.rstrip('/')}/search",
        params={"q": query, "format": "json"},
        timeout=10,
    )
    response.raise_for_status()
    data = response.json()
    results = [
        {
            "title": item.get("title", ""),
            "url": item.get("url", ""),
            "content": item.get("content", ""),
        }
        for item in data.get("results", [])[:max_results]
    ]
    return normalize_results(results, "searxng")


@tool
def search_tool(query: str, max_result: int = 5) -> dict[str, Any]:
    """
    Search the internet using multiple search providers.

    Provider priority:
    1. Tavily
    2. DuckDuckGo
    3. SearXNG
    """
    query = query.strip()
    if not query:
        return {
            "success": False,
            "provider": None,
            "results": [],
            "error": "Search query could not be empty.",
        }
    max_results = max(1, min(max_result, 10))
    providers = [
        ("tavily", search_tavily),
        ("duckduckgo", search_duckduckgo),
        ("searxng", search_searxng),
    ]
    errors = []
    for provider_name, provider_function in providers:
        try:
            results = provider_function(query, max_results)
            if results:
                return {
                    "success": True,
                    "provider": provider_name,
                    "query": query,
                    "total_results": len(results),
                    "results": results,
                }
            errors.append(f"{provider_name}: No results returned")
        except Exception as error:
            errors.append(f"{provider_name}: {str(error)}")

    return {
        "success": False,
        "provider": None,
        "query": query,
        "results": [],
        "error": "All search providers failed",
        "details": errors,
    }
