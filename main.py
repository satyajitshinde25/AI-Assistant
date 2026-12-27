"""
CLI entrypoint for the AI Assistant with:
- PostgreSQL STM (PostgresSaver + rolling summarization)
- PostgreSQL LTM (PostgresStore + duplicate-aware memory extraction)
- All tools (single-account Gmail/Drive, GitHub, Filesystem, Context7, Shell, Search, Utilities)
- Human-in-the-Loop (HITL) approval for sensitive actions
"""

import asyncio
import json
import logging

logging.getLogger("langchain_google_genai._function_utils").setLevel(logging.ERROR)

from dotenv import load_dotenv

load_dotenv()

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.store.base import BaseStore
from langgraph.types import Command

from memory.db import init_db
from memory.ltm import (
    SYSTEM_PROMPT_TEMPLATE,
    format_user_memories,
    make_remember_node,
    memory_namespace,
)
from memory.stm import ChatState, make_summarize_node, route_after_chat
from tools.context7 import get_context7_tools
from tools.currency_conversion import convert_currency, get_conversion_factor
from tools.drive_tools import get_drive_tools
from tools.filesystem import get_filesystem_tools
from tools.github_tools import create_github_tools, disconnect_github
from tools.gmail_tools import get_gmail_tools
from tools.hitl import apply_hitl
from tools.search_tool import search_tool
from tools.shell_tool import shell_tool
from tools.stock_price import get_stock_price
from tools.weather_api import get_weather

MODEL_NAME = "gemini-2.5-flash"


async def load_tools(user_id: str):
    tools = [
        search_tool,
        get_conversion_factor,
        convert_currency,
        get_stock_price,
        get_weather,
        shell_tool,
    ]
    github_client = None

    optional_loaders = [
        ("Filesystem", lambda: get_filesystem_tools()),
        ("Context7", lambda: get_context7_tools()),
        ("Gmail", lambda: get_gmail_tools(user_id=user_id)),
        ("Drive", lambda: get_drive_tools(user_id=user_id)),
    ]

    for label, loader in optional_loaders:
        try:
            loaded = await loader()
            tools.extend(loaded)
        except Exception as exc:
            print(f"[Skipped {label}] {exc}")

    try:
        gh_tools, github_client = await create_github_tools()
        tools.extend(gh_tools)
    except Exception as exc:
        print(f"[Skipped GitHub] {exc}")

    # Wrap sensitive actions (send email, delete/edit files, GitHub writes, etc.) with HITL
    tools = apply_hitl(tools)
    return tools, github_client


def _prompt_approval(interrupt_value: dict) -> bool:
    print("\n" + "=" * 60)
    print("APPROVAL REQUIRED (Human-in-the-Loop)")
    print("=" * 60)
    if interrupt_value.get("type") == "shell_command_approval":
        print(f"Command: {interrupt_value.get('command')}")
        print(f"Directory: {interrupt_value.get('working_directory')}")
    else:
        print(f"Tool: {interrupt_value.get('tool')}")
        print("Arguments:")
        print(json.dumps(interrupt_value.get("args", {}), indent=2, default=str))
    print("-" * 60)
    answer = input("Approve this action? [y/N]: ").strip().lower()
    return answer in ("y", "yes")


async def main():
    checkpointer, store = init_db()

    user_id = (await asyncio.to_thread(input, "User ID (default 'u1'): ")).strip() or "u1"
    thread_id = (
        await asyncio.to_thread(input, "Thread ID (default 'thread-1'): ")
    ).strip() or "thread-1"

    tools, github_client = await load_tools(user_id)
    print(f"\nTotal tools loaded: {len(tools)}")
    for t in tools:
        print(f"- {t.name}")

    base_llm = ChatGoogleGenerativeAI(model=MODEL_NAME, temperature=0.5)
    helper_llm = ChatGoogleGenerativeAI(model=MODEL_NAME, temperature=0)
    llm = base_llm.bind_tools(tools)

    async def chat_node(state: ChatState, config: RunnableConfig, *, store: BaseStore):
        uid = (config.get("configurable") or {}).get("user_id", "u1")
        items = await store.asearch(memory_namespace(uid), limit=100)
        memories = [it.value.get("data", "").strip() for it in items if it.value.get("data", "").strip()]

        system_messages = [
            SystemMessage(
                content=SYSTEM_PROMPT_TEMPLATE.format(
                    user_details_content=format_user_memories(memories)
                )
            )
        ]

        summary = state.get("summary", "")
        if summary:
            system_messages.append(
                SystemMessage(content=f"Conversation Summary:\n{summary}")
            )

        response = await llm.ainvoke(system_messages + state["messages"])
        return {"messages": [response]}

    remember_node = make_remember_node(helper_llm)
    summarize_node = make_summarize_node(helper_llm)

    graph = StateGraph(ChatState)
    graph.add_node("remember", remember_node)
    graph.add_node("chat_node", chat_node)
    graph.add_node("tools", ToolNode(tools))
    graph.add_node("summarize", summarize_node)

    graph.add_edge(START, "remember")
    graph.add_edge("remember", "chat_node")
    graph.add_conditional_edges(
        "chat_node",
        route_after_chat,
        {
            "tools": "tools",
            "summarize": "summarize",
            END: END,
        },
    )
    graph.add_edge("tools", "chat_node")
    graph.add_edge("summarize", END)

    chatbot = graph.compile(checkpointer=checkpointer, store=store)
    config = {"configurable": {"thread_id": thread_id, "user_id": user_id}}

    print(f"\nConnected! user_id='{user_id}', thread_id='{thread_id}'. Type 'exit' to quit.\n")
    try:
        while True:
            user_input = await asyncio.to_thread(input, "You: ")
            if user_input.strip().lower() == "exit":
                break
            if not user_input.strip():
                continue

            result = await chatbot.ainvoke(
                {"messages": [HumanMessage(content=user_input)]},
                config=config,
            )

            # Handle any Human-in-the-Loop approval interrupts
            while True:
                state = await chatbot.aget_state(config)
                if not state.interrupts:
                    break
                payload = state.interrupts[0].value
                approved = await asyncio.to_thread(_prompt_approval, payload)
                result = await chatbot.ainvoke(Command(resume=approved), config=config)

            print("\nAssistant:", result["messages"][-1].text, "\n")
    finally:
        await disconnect_github(github_client)


if __name__ == "__main__":
    asyncio.run(main())
