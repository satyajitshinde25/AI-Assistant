"""
Streamlit Product Frontend for the AI Assistant.

Features:
- User Login / Signup (PBKDF2 hashed passwords in Postgres)
- Per-user API keys & Tool Selector (saved in Postgres)
- Single-account Gmail & Google Drive OAuth status, first-time consent tips & Disconnect
- Postgres STM (PostgresSaver + rolling summarization)
- Postgres LTM (PostgresStore + duplicate-aware memory extraction + Memory Viewer)
- Human-in-the-Loop (HITL) ON by default for files, emails, Drive, GitHub writes, and shell
"""

import asyncio
import html
import json
import logging
import os
import queue
import threading
import time
import uuid
from typing import Any

logging.getLogger("langchain_google_genai._function_utils").setLevel(logging.ERROR)

from dotenv import load_dotenv

from app_paths import get_data_dir

DATA_DIR = get_data_dir()
load_dotenv(DATA_DIR / ".env")

import streamlit as st
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.store.base import BaseStore
from langgraph.types import Command

from memory.auth import (
    DEFAULT_ENABLED_TOOLS,
    authenticate_user,
    get_user_settings,
    register_user,
    save_user_settings,
)
from memory.chat_store import (
    create_chat,
    delete_chat,
    list_chats,
    load_chat_messages,
    save_chat_message,
    update_chat_title,
)
from memory.db import init_db
from memory.ltm import (
    SYSTEM_PROMPT_TEMPLATE,
    delete_user_memory,
    format_user_memories,
    get_user_memory_items,
    make_remember_node,
    memory_namespace,
)
from memory.stm import ChatState, make_summarize_node, route_after_chat
from tools.context7 import get_context7_tools
from tools.currency_conversion import convert_currency, get_conversion_factor
from tools.drive_tools import get_drive_tools
from tools.filesystem import get_filesystem_tools
from tools.get_drive_client import disconnect_drive, is_drive_authorized
from tools.get_email_client import disconnect_gmail, is_gmail_authorized
from tools.github_tools import create_github_tools, disconnect_github
from tools.gmail_tools import get_gmail_tools
from tools.hitl import apply_hitl
from tools.runtime_keys import use_api_keys
from tools.search_tool import search_tool
from tools.shell_tool import shell_tool
from tools.stock_price import get_stock_price
from tools.weather_api import get_weather

MODEL_NAME = "gemini-2.5-flash"

API_KEY_FIELDS = [
    ("GOOGLE_API_KEY", "Gemini API Key", "Required for chat, memory & summary"),
    ("TAVILY_API_KEY", "Tavily API Key", "Optional (falls back to DuckDuckGo)"),
    ("SEARXNG_URL", "SearXNG URL", "Optional self-hosted search URL"),
    ("WEATHER_API_KEY", "WeatherAPI Key", "For weather tool"),
    ("STOCK_API_KEY", "Alpha Vantage Key", "For stock quotes tool"),
    ("EXCHANGE_API_KEY", "ExchangeRate-API Key", "For currency conversion tool"),
    ("GITHUB_PERSONAL_ACCESS_TOKEN", "GitHub PAT", "For GitHub MCP tools"),
    ("GOOGLE_CLIENT_ID", "Google OAuth Client ID", "Desktop App OAuth ID for Gmail / Drive"),
    ("GOOGLE_CLIENT_SECRET", "Google OAuth Client Secret", "Desktop App OAuth Secret for Gmail / Drive"),
]

TOOL_LABELS = [
    ("utilities", "Utilities (Weather, Stocks, Currency)"),
    ("search", "Web Search (Tavily / DuckDuckGo / SearXNG)"),
    ("context7", "Context7 Docs (MCP)"),
    ("github", "GitHub (MCP)"),
    ("gmail", "Gmail — Single Account (MCP)"),
    ("drive", "Google Drive — Single Account (MCP)"),
    ("filesystem", "Filesystem Access (MCP — Off by default)"),
    ("shell", "PowerShell Shell (Off by default)"),
]

STARTER_PROMPTS = [
    "What do you remember about me?",
    "Search latest AI agent news",
    "Check weather in Pune",
    "Convert 100 USD to INR",
]


# ---------------------------------------------------------------------------
# Persistent background asyncio event loop (keeps MCP clients & Postgres ready)
# ---------------------------------------------------------------------------


class UserAgentSession:
    def __init__(self):
        self.chatbot = None
        self.tools: list[Any] = []
        self.tool_groups: dict[str, list[str]] = {}
        self.load_errors: dict[str, str] = {}
        self.github_client = None
        self.config_signature: str = ""
        self.hitl_enabled: bool = True


class AsyncRuntime:
    def __init__(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, name="mcp-asyncio-loop", daemon=True
        )
        self._thread.start()
        self._lock = threading.Lock()
        self.checkpointer, self.store = init_db()
        self.sessions: dict[str, UserAgentSession] = {}

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def run(self, coro, timeout: float | None = 240):
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=timeout)

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def ensure_user_agent(
        self,
        user_id: str,
        api_keys: dict[str, str],
        enabled_tools: dict[str, Any],
        force_reload: bool = False,
    ) -> UserAgentSession:
        signature = json.dumps(
            {"keys": api_keys, "tools": enabled_tools}, sort_keys=True
        )
        with self._lock:
            existing = self.sessions.get(user_id)
            if (
                existing is not None
                and not force_reload
                and existing.config_signature == signature
            ):
                return existing

            session = self.run(
                self._build_user_graph(user_id, api_keys, enabled_tools, existing),
                timeout=240,
            )
            session.config_signature = signature
            self.sessions[user_id] = session
            return session

    def get_thread_state(self, session: UserAgentSession, thread_id: str, user_id: str):
        if session.chatbot is None:
            return None
        config = {"configurable": {"thread_id": thread_id, "user_id": user_id}}
        try:
            return self.run(session.chatbot.aget_state(config), timeout=15)
        except Exception:
            return None

    async def _build_user_graph(
        self,
        user_id: str,
        api_keys: dict[str, str],
        enabled_tools: dict[str, Any],
        old_session: UserAgentSession | None,
    ) -> UserAgentSession:
        if old_session and old_session.github_client is not None:
            await disconnect_github(old_session.github_client)

        session = UserAgentSession()
        hitl_on = bool(enabled_tools.get("hitl", True))
        session.hitl_enabled = hitl_on

        all_tools: list[Any] = []
        groups: dict[str, list[str]] = {}
        errors: dict[str, str] = {}

        async def try_load(label: str, loader):
            try:
                loaded = await loader()
                all_tools.extend(loaded)
                groups[label] = [t.name for t in loaded]
            except Exception as exc:
                errors[label] = f"{type(exc).__name__}: {exc}"

        if enabled_tools.get("utilities", True):
            util = [get_conversion_factor, convert_currency, get_stock_price, get_weather]
            all_tools.extend(util)
            groups["Utilities"] = [t.name for t in util]

        if enabled_tools.get("search", True):
            all_tools.append(search_tool)
            groups["Web Search"] = [search_tool.name]

        if enabled_tools.get("context7", False):
            await try_load("Context7", get_context7_tools)

        if enabled_tools.get("filesystem", False):
            fs_root = api_keys.get("FILESYSTEM_ROOT") or str(DATA_DIR)
            await try_load("Filesystem", lambda: get_filesystem_tools(root_dir=fs_root))

        if enabled_tools.get("shell", False):
            all_tools.append(shell_tool)
            groups["PowerShell Shell"] = [shell_tool.name]

        if enabled_tools.get("github", False):
            try:
                gh_token = api_keys.get("GITHUB_PERSONAL_ACCESS_TOKEN")
                gh_tools, gh_client = await create_github_tools(token=gh_token)
                session.github_client = gh_client
                all_tools.extend(gh_tools)
                groups["GitHub"] = [t.name for t in gh_tools]
            except Exception as exc:
                errors["GitHub"] = f"{type(exc).__name__}: {exc}"

        google_cid = api_keys.get("GOOGLE_CLIENT_ID")
        google_csecret = api_keys.get("GOOGLE_CLIENT_SECRET")

        if enabled_tools.get("gmail", False):
            await try_load(
                "Gmail",
                lambda: get_gmail_tools(
                    user_id=user_id,
                    client_id=google_cid,
                    client_secret=google_csecret,
                ),
            )

        if enabled_tools.get("drive", False):
            await try_load(
                "Google Drive",
                lambda: get_drive_tools(
                    user_id=user_id,
                    client_id=google_cid,
                    client_secret=google_csecret,
                ),
            )

        # HITL is ON by default: requires approval before risky file/email/Drive/GitHub actions.
        all_tools = apply_hitl(all_tools, enabled=hitl_on)

        gemini_key = api_keys.get("GOOGLE_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not gemini_key:
            errors["Gemini LLM"] = (
                "Missing GOOGLE_API_KEY. Open API Keys & Tools in the sidebar to add your Gemini API key."
            )
            session.tools = all_tools
            session.tool_groups = groups
            session.load_errors = errors
            return session

        base_llm = ChatGoogleGenerativeAI(
            model=MODEL_NAME,
            google_api_key=gemini_key,
            temperature=0.5,
            streaming=True,
        )
        helper_llm = ChatGoogleGenerativeAI(
            model=MODEL_NAME,
            google_api_key=gemini_key,
            temperature=0,
        )
        llm = base_llm.bind_tools(all_tools) if all_tools else base_llm

        async def chat_node(
            state: ChatState, config: RunnableConfig, *, store: BaseStore
        ):
            uid = (config.get("configurable") or {}).get("user_id", user_id)
            items = await store.asearch(memory_namespace(uid), limit=100)
            memories = [
                it.value.get("data", "").strip()
                for it in items
                if it.value.get("data", "").strip()
            ]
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
        if all_tools:
            graph.add_node("tools", ToolNode(all_tools))
        graph.add_node("summarize", summarize_node)

        graph.add_edge(START, "remember")
        graph.add_edge("remember", "chat_node")

        if all_tools:
            graph.add_conditional_edges(
                "chat_node",
                route_after_chat,
                {"tools": "tools", "summarize": "summarize", END: END},
            )
            graph.add_edge("tools", "chat_node")
        else:
            graph.add_conditional_edges(
                "chat_node",
                route_after_chat,
                {"summarize": "summarize", END: END},
            )

        graph.add_edge("summarize", END)

        session.tools = all_tools
        session.tool_groups = groups
        session.load_errors = errors
        session.chatbot = graph.compile(
            checkpointer=self.checkpointer,
            store=self.store,
        )
        return session


@st.cache_resource(show_spinner=False)
def get_runtime() -> AsyncRuntime:
    return AsyncRuntime()


# ---------------------------------------------------------------------------
# Helpers: content parsing, streaming, HITL resume
# ---------------------------------------------------------------------------


def extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return ""


def truncate_preview(value: Any, max_len: int = 700) -> str:
    if isinstance(value, (dict, list)):
        try:
            text = json.dumps(value, indent=2, ensure_ascii=False, default=str)
        except Exception:
            text = str(value)
    else:
        text = str(value)
    if len(text) > max_len:
        return text[:max_len] + "\n... [truncated]"
    return text


def serialize_lc_input(tool_input: Any) -> str:
    if tool_input is None:
        return "{}"
    return truncate_preview(tool_input, max_len=500)


def stream_agent_input(
    runtime: AsyncRuntime,
    session: UserAgentSession,
    graph_input: Any,
    thread_id: str,
    user_id: str,
    api_keys: dict[str, str],
):
    """Run LangGraph astream_events on the background loop and yield UI events."""
    event_queue: queue.Queue = queue.Queue()
    sentinel = object()
    config = {"configurable": {"thread_id": thread_id, "user_id": user_id}}

    async def producer():
        try:
            with use_api_keys(api_keys):
                async for event in session.chatbot.astream_events(
                    graph_input,
                    config=config,
                    version="v2",
                ):
                    kind = event.get("event")
                    name = event.get("name", "")
                    run_id = event.get("run_id", "")
                    data = event.get("data", {})
                    metadata = event.get("metadata", {}) or {}
                    node_name = metadata.get("langgraph_node", "")

                    # Stream only chat_node tokens (hide remember / summarize LLM calls)
                    if kind == "on_chat_model_stream" and node_name == "chat_node":
                        chunk = data.get("chunk")
                        if chunk is not None:
                            text = extract_text(chunk.content)
                            if text:
                                event_queue.put(("token", text))

                    elif kind == "on_chat_model_end" and node_name == "chat_node":
                        output = data.get("output")
                        usage = getattr(output, "usage_metadata", None)
                        if usage:
                            event_queue.put(("usage", dict(usage)))

                    elif kind == "on_tool_start":
                        event_queue.put(
                            (
                                "tool_start",
                                {
                                    "id": run_id,
                                    "name": name,
                                    "input": serialize_lc_input(data.get("input")),
                                    "started_at": time.time(),
                                },
                            )
                        )

                    elif kind == "on_tool_end":
                        raw_output = data.get("output")
                        if hasattr(raw_output, "content"):
                            raw_output = extract_text(raw_output.content) or raw_output.content
                        event_queue.put(
                            (
                                "tool_end",
                                {
                                    "id": run_id,
                                    "name": name,
                                    "output": truncate_preview(raw_output),
                                    "ended_at": time.time(),
                                },
                            )
                        )

                    elif kind == "on_tool_error":
                        event_queue.put(
                            (
                                "tool_error",
                                {
                                    "id": run_id,
                                    "name": name,
                                    "error": str(data.get("error", "Unknown tool error")),
                                    "ended_at": time.time(),
                                },
                            )
                        )

                state = await session.chatbot.aget_state(config)
                if state.interrupts:
                    event_queue.put(("interrupt", state.interrupts[0].value))

        except Exception as exc:
            event_queue.put(("error", f"{type(exc).__name__}: {exc}"))
        finally:
            event_queue.put(sentinel)

    runtime.submit(producer())

    while True:
        item = event_queue.get()
        if item is sentinel:
            break
        yield item


# ---------------------------------------------------------------------------
# Styling
# ---------------------------------------------------------------------------

CUSTOM_CSS = """
<style>
.stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
    background-color: #050507 !important;
}
[data-testid="stHeader"] {
    background-color: rgba(5, 5, 7, 0.85) !important;
    backdrop-filter: blur(10px);
}
#MainMenu, footer, [data-testid="stDecoration"] {
    display: none !important;
}
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #0b0c10 0%, #070709 100%) !important;
    border-right: 1px solid #1b1d24;
}
.sidebar-brand {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    font-size: 1.12rem;
    font-weight: 700;
    color: #f8fafc;
    letter-spacing: -0.02em;
    padding: 0 0.25rem 0.6rem 0.25rem;
}
.brand-dot {
    width: 10px;
    height: 10px;
    border-radius: 999px;
    background: linear-gradient(135deg, #3b82f6, #8b5cf6);
    box-shadow: 0 0 12px rgba(99, 102, 241, 0.8);
}
.sidebar-stats {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0.45rem;
    margin: 0.35rem 0 0.65rem 0;
}
.stat-card {
    background: #101218;
    border: 1px solid #1f222c;
    border-radius: 10px;
    padding: 0.48rem 0.6rem;
}
.stat-label {
    font-size: 0.68rem;
    color: #7c8596;
    text-transform: uppercase;
    letter-spacing: 0.04em;
}
.stat-value {
    font-size: 0.84rem;
    font-weight: 600;
    color: #e5e7eb;
    margin-top: 0.1rem;
}
[data-testid="stSidebar"] .stButton > button {
    width: 100%;
    text-align: left;
    justify-content: flex-start;
    background: transparent;
    color: #d1d5db;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 0.42rem 0.68rem;
    font-size: 0.86rem;
    transition: all 0.15s ease;
}
[data-testid="stSidebar"] .stButton > button:hover {
    background: #171a22;
    color: #ffffff;
    border-color: #272b36;
}
[data-testid="stSidebar"] .new-chat-btn .stButton > button {
    background: linear-gradient(135deg, #1d4ed8 0%, #4338ca 100%);
    border: 1px solid rgba(255,255,255,0.12);
    color: #ffffff;
    font-weight: 600;
    justify-content: center;
    margin-bottom: 0.4rem;
}
[data-testid="stSidebar"] .new-chat-btn .stButton > button:hover {
    filter: brightness(1.1);
}
[data-testid="stSidebar"] .active-chat .stButton > button {
    background: #171a22;
    color: #ffffff;
    border-color: #303645;
}
.sidebar-section-label {
    font-size: 0.7rem;
    font-weight: 600;
    color: #6b7280;
    text-transform: uppercase;
    padding: 0.7rem 0.35rem 0.3rem 0.35rem;
    letter-spacing: 0.06em;
}
.sidebar-footer {
    display: flex;
    align-items: center;
    gap: 0.65rem;
    padding: 0.75rem 0.35rem 0.3rem 0.35rem;
    margin-top: 0.75rem;
    border-top: 1px solid #1b1d24;
}
.sidebar-avatar {
    width: 32px;
    height: 32px;
    border-radius: 999px;
    background: linear-gradient(135deg, #2563eb, #7c3aed);
    color: #ffffff;
    font-size: 0.75rem;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}
.sidebar-user-name {
    font-size: 0.85rem;
    font-weight: 600;
    color: #f3f4f6;
}
.sidebar-user-sub {
    font-size: 0.72rem;
    color: #7c8596;
}
.block-container {
    max-width: 860px;
    padding-top: 2rem;
    padding-bottom: 6rem;
}
.empty-hero {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    min-height: 36vh;
    text-align: center;
}
.empty-hero h1 {
    font-size: 2.05rem;
    font-weight: 600;
    background: linear-gradient(90deg, #f8fafc 0%, #93c5fd 60%, #c4b5fd 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    margin-bottom: 0.45rem;
    letter-spacing: -0.02em;
}
.empty-hero p {
    font-size: 0.92rem;
    color: #8b94a7;
    margin: 0;
}
[data-testid="stChatMessage"] {
    background-color: transparent !important;
    padding: 0.65rem 0.35rem !important;
}
[data-testid="stChatMessage"] p, [data-testid="stChatMessage"] li {
    color: #e5e7eb;
    font-size: 0.96rem;
    line-height: 1.62;
}
.meta-line {
    font-size: 0.75rem;
    color: #737b8c;
    margin-top: 0.35rem;
    line-height: 1.45;
}
.tool-chip {
    display: inline-block;
    background: #111319;
    border: 1px solid #242833;
    color: #cbd5e1;
    border-radius: 999px;
    padding: 0.14rem 0.56rem;
    font-size: 0.72rem;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    margin: 0.15rem 0.25rem 0.15rem 0;
}
.status-ok {
    color: #34d399;
    font-size: 0.78rem;
    font-weight: 600;
}
.status-off {
    color: #9ca3af;
    font-size: 0.78rem;
}
.hitl-card {
    background: linear-gradient(180deg, #1d1507 0%, #141008 100%);
    border: 1px solid #b45309;
    border-radius: 14px;
    padding: 0.95rem 1.1rem;
    margin: 0.7rem 0 0.5rem 0;
}
.hitl-title {
    color: #fbbf24;
    font-weight: 700;
    font-size: 0.95rem;
    margin-bottom: 0.25rem;
}
.memory-pill {
    background: #101218;
    border: 1px solid #222632;
    border-radius: 8px;
    padding: 0.38rem 0.55rem;
    font-size: 0.78rem;
    color: #d1d5db;
    margin-bottom: 0.3rem;
}
.top-bar {
    position: fixed;
    top: 0.8rem;
    right: 1.4rem;
    z-index: 999;
    display: flex;
    gap: 0.45rem;
    pointer-events: none;
}
.top-pill {
    background: rgba(16, 18, 24, 0.92);
    border: 1px solid #262b38;
    color: #cbd5e1;
    border-radius: 999px;
    padding: 0.26rem 0.75rem;
    font-size: 0.74rem;
    font-weight: 500;
}
.top-pill-hitl-on {
    border-color: #059669;
    color: #34d399;
}
.top-pill-hitl-off {
    border-color: #d97706;
    color: #fbbf24;
}
[data-testid="stBottom"] {
    background: linear-gradient(180deg, rgba(5,5,7,0) 0%, #050507 35%) !important;
}
[data-testid="stChatInput"] {
    max-width: 780px;
    margin: 0 auto;
}
[data-testid="stChatInput"] > div {
    background-color: #13151b !important;
    border: 1px solid #2a2f3d !important;
    border-radius: 28px !important;
}
[data-testid="stStatusWidget"], [data-testid="stExpander"] {
    background-color: #0d0f14 !important;
    border: 1px solid #1e222d !important;
    border-radius: 12px !important;
}
</style>
"""


def render_tool_records(tools_used: list[dict[str, Any]], label: str | None = None):
    if not tools_used:
        return
    if label is None:
        label = f"Used {len(tools_used)} tool" + ("s" if len(tools_used) != 1 else "")
    with st.expander(label, expanded=False):
        for entry in tools_used:
            status_icon = "✓" if entry.get("status") == "done" else "✗"
            duration = entry.get("duration")
            dur_text = f" · {duration:.2f}s" if duration is not None else ""
            st.markdown(
                f"<span class='tool-chip'>{status_icon} {html.escape(entry['name'])}{dur_text}</span>",
                unsafe_allow_html=True,
            )
            if entry.get("input"):
                st.caption("Input")
                st.code(entry["input"], language="json")
            if entry.get("output"):
                st.caption("Output")
                st.code(entry["output"], language="text")
            if entry.get("error"):
                st.error(entry["error"])


def render_meta_line(tools_used: list[dict[str, Any]], usage: dict[str, int] | None):
    tool_names = [t["name"] for t in tools_used] if tools_used else []
    tools_text = html.escape(", ".join(tool_names)) if tool_names else "none"
    parts = [f"Tools called: {tools_text}"]
    if usage:
        total = usage.get("total_tokens", 0)
        inp = usage.get("input_tokens", 0)
        out = usage.get("output_tokens", 0)
        parts.append(f"Tokens used: {total} (in: {inp}, out: {out})")
    st.markdown(
        f"<div class='meta-line'>{'<br>'.join(parts)}</div>",
        unsafe_allow_html=True,
    )


def render_turn_stream(
    runtime: AsyncRuntime,
    session: UserAgentSession,
    graph_input: Any,
    thread_id: str,
    user_id: str,
    api_keys: dict[str, str],
):
    """Stream a single turn (or HITL resume) and persist assistant response if completed."""
    with st.chat_message("assistant"):
        status_container = st.empty()
        tool_list_placeholder = None
        response_placeholder = st.empty()

        streamed_text = ""
        tools_used: list[dict[str, Any]] = []
        tools_by_id: dict[str, dict[str, Any]] = {}
        usage_totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        status_box = None
        error_msg = None
        hitl_payload = None

        def _ensure_status_box():
            nonlocal status_box, tool_list_placeholder
            if status_box is None:
                status_box = status_container.status("Running tools...", expanded=True)
                with status_box:
                    tool_list_placeholder = st.empty()

        def _refresh_tool_chips():
            if tool_list_placeholder is not None:
                with tool_list_placeholder.container():
                    for t in tools_used:
                        icon = "⏳" if t["status"] == "running" else ("✓" if t["status"] == "done" else "✗")
                        dur = f" · {t['duration']:.2f}s" if t.get("duration") is not None else ""
                        st.markdown(
                            f"<span class='tool-chip'>{icon} {html.escape(t['name'])}{dur}</span>",
                            unsafe_allow_html=True,
                        )

        for event_type, payload in stream_agent_input(
            runtime, session, graph_input, thread_id, user_id, api_keys
        ):
            if event_type == "tool_start":
                _ensure_status_box()
                entry = {
                    "id": payload["id"],
                    "name": payload["name"],
                    "input": payload["input"],
                    "output": "",
                    "error": "",
                    "status": "running",
                    "started_at": payload["started_at"],
                    "duration": None,
                }
                tools_used.append(entry)
                tools_by_id[payload["id"]] = entry
                status_box.update(label=f"Calling `{payload['name']}`...")
                _refresh_tool_chips()

            elif event_type == "tool_end":
                _ensure_status_box()
                entry = tools_by_id.get(payload["id"])
                if entry is None:
                    # Resumed HITL tool finished without a fresh tool_start in this stream
                    entry = {
                        "id": payload["id"],
                        "name": payload["name"],
                        "input": "",
                        "output": payload["output"],
                        "error": "",
                        "status": "done",
                        "started_at": payload["ended_at"],
                        "duration": 0.0,
                    }
                    tools_used.append(entry)
                    tools_by_id[payload["id"]] = entry
                else:
                    entry["status"] = "done"
                    entry["output"] = payload["output"]
                    entry["duration"] = max(0.0, payload["ended_at"] - entry["started_at"])
                _refresh_tool_chips()

            elif event_type == "tool_error":
                _ensure_status_box()
                entry = tools_by_id.get(payload["id"])
                if entry is None:
                    entry = {
                        "id": payload["id"],
                        "name": payload["name"],
                        "input": "",
                        "output": "",
                        "error": payload["error"],
                        "status": "error",
                        "started_at": payload["ended_at"],
                        "duration": 0.0,
                    }
                    tools_used.append(entry)
                    tools_by_id[payload["id"]] = entry
                else:
                    entry["status"] = "error"
                    entry["error"] = payload["error"]
                    entry["duration"] = max(0.0, payload["ended_at"] - entry["started_at"])
                _refresh_tool_chips()

            elif event_type == "token":
                streamed_text += payload
                response_placeholder.markdown(streamed_text + "▌")

            elif event_type == "usage":
                usage_totals["input_tokens"] += payload.get("input_tokens", 0)
                usage_totals["output_tokens"] += payload.get("output_tokens", 0)
                usage_totals["total_tokens"] += payload.get("total_tokens", 0)

            elif event_type == "interrupt":
                hitl_payload = payload

            elif event_type == "error":
                error_msg = payload

        if status_box is not None:
            has_err = any(t["status"] == "error" for t in tools_used)
            label = (
                "Waiting for your approval..."
                if hitl_payload
                else f"Used {len(tools_used)} tool" + ("s" if len(tools_used) != 1 else "")
            )
            status_box.update(
                label=label,
                state="error" if has_err else ("running" if hitl_payload else "complete"),
                expanded=False,
            )

        if error_msg:
            response_placeholder.error(f"Error: {error_msg}")
            return

        if hitl_payload:
            st.session_state.pending_hitl = hitl_payload
            st.rerun()
            return

        st.session_state.pending_hitl = None
        final_text = streamed_text or "_(No text response)_"
        response_placeholder.markdown(final_text)
        render_meta_line(tools_used, usage_totals)
        clean_tools = [
            {
                "name": t["name"],
                "input": t["input"],
                "output": t["output"],
                "error": t["error"],
                "status": t["status"],
                "duration": t["duration"],
            }
            for t in tools_used
        ]
        save_chat_message(thread_id, "assistant", final_text, clean_tools, usage_totals)
        st.rerun()


# ---------------------------------------------------------------------------
# App entry + Auth Gate
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="AI Assistant",
    page_icon="✦",
    layout="wide",
    initial_sidebar_state="expanded",
)
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

try:
    runtime = get_runtime()
except Exception as exc:
    st.error(
        f"Could not connect to PostgreSQL: {exc}\n\n"
        "Make sure Postgres is running (`docker compose up -d`) and `DATABASE_URL` in `.env` is correct."
    )
    st.stop()


def render_auth_screen():
    st.markdown(
        """
        <div style='text-align:center; margin-top: 8vh; margin-bottom: 1.6rem;'>
            <div style='display:inline-flex;align-items:center;gap:0.5rem;margin-bottom:0.6rem;'>
                <span class='brand-dot'></span>
                <span style='color:#93c5fd;font-size:0.85rem;font-weight:600;letter-spacing:0.06em;text-transform:uppercase;'>Local AI Workspace</span>
            </div>
            <h1 style='color:#f8fafc; font-size:2.35rem; font-weight:700; margin-bottom:0.4rem; letter-spacing:-0.02em;'>✦ AI Assistant</h1>
            <p style='color:#8b94a7; font-size:0.95rem;'>Private chats · Long-term memory · Bring your own API keys · Human-in-the-Loop safety</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _, col, _ = st.columns([1, 1.25, 1])
    with col:
        tab_login, tab_signup = st.tabs(["Sign In", "Create Account"])
        with tab_login:
            with st.form("login_form"):
                username = st.text_input("Username")
                password = st.text_input("Password", type="password")
                submitted = st.form_submit_button("Sign In", type="primary", use_container_width=True)
            if submitted:
                ok, msg, user = authenticate_user(username, password)
                if ok and user:
                    st.session_state.user = user
                    st.session_state.pop("active_chat_id", None)
                    st.session_state.pop("pending_hitl", None)
                    st.rerun()
                else:
                    st.error(msg)

        with tab_signup:
            with st.form("signup_form"):
                new_user = st.text_input("Choose a username (min 3 chars)")
                new_pass = st.text_input("Choose a password (min 4 chars)", type="password")
                submitted = st.form_submit_button("Create Account", type="primary", use_container_width=True)
            if submitted:
                ok, msg, user = register_user(new_user, new_pass)
                if ok and user:
                    st.session_state.user = user
                    st.session_state.pop("active_chat_id", None)
                    st.session_state.pop("pending_hitl", None)
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)


if "user" not in st.session_state or not st.session_state.user:
    render_auth_screen()
    st.stop()

user = st.session_state.user
user_id: str = user["user_id"]
username: str = user["username"]

api_keys, enabled_tools = get_user_settings(user_id)

user_chats = list_chats(user_id)
if "active_chat_id" not in st.session_state or all(
    c["thread_id"] != st.session_state.active_chat_id for c in user_chats
):
    if user_chats:
        st.session_state.active_chat_id = user_chats[0]["thread_id"]
    else:
        new_id = str(uuid.uuid4())[:8]
        create_chat(new_id, user_id, "New chat")
        st.session_state.active_chat_id = new_id
        user_chats = list_chats(user_id)

active_chat_id: str = st.session_state.active_chat_id

with st.spinner("Loading tools... (check your browser if Google asks for permission)"):
    session = runtime.ensure_user_agent(user_id, api_keys, enabled_tools)

tool_count = len(session.tools)
ltm_items = get_user_memory_items(runtime.store, user_id)
hitl_badge_cls = "top-pill-hitl-on" if session.hitl_enabled else "top-pill-hitl-off"
hitl_badge_text = "🛡 HITL ON" if session.hitl_enabled else "⚠ HITL OFF"

st.markdown(
    f"<div class='top-bar'>"
    f"<span class='top-pill {hitl_badge_cls}'>{hitl_badge_text}</span>"
    f"<span class='top-pill'>{MODEL_NAME} · {tool_count} tools</span>"
    f"</div>",
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.markdown(
        "<div class='sidebar-brand'><span class='brand-dot'></span> AI Assistant</div>",
        unsafe_allow_html=True,
    )

    st.markdown("<div class='new-chat-btn'>", unsafe_allow_html=True)
    if st.button("＋  New chat", key="new_chat_btn", use_container_width=True):
        new_id = str(uuid.uuid4())[:8]
        create_chat(new_id, user_id, "New chat")
        st.session_state.active_chat_id = new_id
        st.session_state.pending_hitl = None
        st.rerun()
    st.markdown("</div>", unsafe_allow_html=True)

    st.markdown(
        f"""
        <div class='sidebar-stats'>
            <div class='stat-card'>
                <div class='stat-label'>Tools</div>
                <div class='stat-value'>{tool_count} active</div>
            </div>
            <div class='stat-card'>
                <div class='stat-label'>Memories</div>
                <div class='stat-value'>{len(ltm_items)} saved</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # --- API Keys, Google OAuth & Tool Selector ---
    with st.expander("⚙  API Keys & Tools", expanded=False):
        with st.form("settings_form"):
            st.caption("Leave blank to use local `.env` fallback (if present).")
            new_keys: dict[str, str] = {}
            for env_name, label, help_text in API_KEY_FIELDS:
                is_secret = "URL" not in env_name and "CLIENT_ID" not in env_name
                new_keys[env_name] = st.text_input(
                    label,
                    value=api_keys.get(env_name, ""),
                    type="password" if is_secret else "default",
                    help=help_text,
                    key=f"key_{env_name}",
                )

            st.divider()
            st.markdown("**Safety (Human-in-the-Loop)**")
            hitl_checked = st.checkbox(
                "🛡 Require Approval before file/email/Drive/GitHub/shell actions",
                value=bool(enabled_tools.get("hitl", True)),
                help="Recommended ON. Pauses with Approve/Reject before any sensitive action runs.",
                key="tool_toggle_hitl",
            )

            st.divider()
            st.markdown("**Enable / Disable Tools**")
            new_enabled: dict[str, bool] = {"hitl": hitl_checked}
            for key_name, label in TOOL_LABELS:
                new_enabled[key_name] = st.checkbox(
                    label,
                    value=bool(
                        enabled_tools.get(
                            key_name, DEFAULT_ENABLED_TOOLS.get(key_name, False)
                        )
                    ),
                    key=f"tool_toggle_{key_name}",
                )

            new_keys["FILESYSTEM_ROOT"] = st.text_input(
                "Filesystem Folder",
                value=api_keys.get("FILESYSTEM_ROOT", str(DATA_DIR)),
                help="Folder allowed when Filesystem tool is enabled.",
            )

            save_btn = st.form_submit_button("Save & Apply", type="primary", use_container_width=True)

        if save_btn:
            save_user_settings(user_id, new_keys, new_enabled)
            with st.spinner("Applying settings (check browser if Google asks permission)..."):
                runtime.ensure_user_agent(user_id, new_keys, new_enabled, force_reload=True)
            st.success("Saved!")
            st.rerun()

        st.divider()
        st.markdown("**Google Account Status**")
        st.caption(
            "First time you enable Gmail/Drive, your browser opens Google's permission page. "
            "Use a *Desktop App* OAuth Client ID & Secret (add your email as a Test User in Google Cloud if in Testing mode)."
        )
        gmail_ok = is_gmail_authorized(user_id)
        drive_ok = is_drive_authorized(user_id)
        gmail_badge = (
            "<span class='status-ok'>● Connected</span>"
            if gmail_ok
            else "<span class='status-off'>○ Not authorized</span>"
        )
        drive_badge = (
            "<span class='status-ok'>● Connected</span>"
            if drive_ok
            else "<span class='status-off'>○ Not authorized</span>"
        )
        gcol1, gcol2 = st.columns(2)
        with gcol1:
            st.markdown(f"Gmail: {gmail_badge}", unsafe_allow_html=True)
            if gmail_ok and st.button("Disconnect Gmail", key="disc_gmail", use_container_width=True):
                disconnect_gmail(user_id)
                runtime.ensure_user_agent(user_id, api_keys, enabled_tools, force_reload=True)
                st.rerun()
        with gcol2:
            st.markdown(f"Drive: {drive_badge}", unsafe_allow_html=True)
            if drive_ok and st.button("Disconnect Drive", key="disc_drive", use_container_width=True):
                disconnect_drive(user_id)
                runtime.ensure_user_agent(user_id, api_keys, enabled_tools, force_reload=True)
                st.rerun()

    # --- Connected Tools Status ---
    with st.expander(f"🧰  Active tools ({tool_count})", expanded=False):
        for group_name, names in session.tool_groups.items():
            st.markdown(f"**{group_name}** ({len(names)})")
            if names:
                chips = "".join(
                    f"<span class='tool-chip'>{html.escape(n)}</span>" for n in names
                )
                st.markdown(chips, unsafe_allow_html=True)
        for group_name, err in session.load_errors.items():
            st.warning(f"**{group_name}**: {err}")

    # --- Memory Inspector (LTM + STM Summary) ---
    with st.expander("🧠  Memory (LTM & STM)", expanded=False):
        st.caption("Long-Term Memories (shared across all your chats):")
        if not ltm_items:
            st.caption("_No long-term memories saved yet._")
        else:
            for item in ltm_items:
                text = item.value.get("data", "")
                if not text:
                    continue
                mcols = st.columns([5, 1])
                with mcols[0]:
                    st.markdown(
                        f"<div class='memory-pill'>{html.escape(text)}</div>",
                        unsafe_allow_html=True,
                    )
                with mcols[1]:
                    if st.button("×", key=f"del_mem_{item.key}", help="Forget"):
                        delete_user_memory(runtime.store, user_id, item.key)
                        st.rerun()

        st.divider()
        st.caption("Current Chat Summary (STM):")
        snap = runtime.get_thread_state(session, active_chat_id, user_id)
        summary_text = snap.values.get("summary", "") if snap and snap.values else ""
        if summary_text:
            st.caption(summary_text)
        else:
            st.caption("_No summary yet (created after 2+ turns)._")

    # --- Recent Chats ---
    st.markdown("<div class='sidebar-section-label'>Recents</div>", unsafe_allow_html=True)
    for chat in user_chats:
        cid = chat["thread_id"]
        is_active = cid == active_chat_id
        wrapper_cls = "active-chat" if is_active else ""
        cols = st.columns([5, 1])
        with cols[0]:
            st.markdown(f"<div class='{wrapper_cls}'>", unsafe_allow_html=True)
            if st.button(
                chat["title"] or "New chat",
                key=f"chat_{cid}",
                use_container_width=True,
            ):
                st.session_state.active_chat_id = cid
                st.session_state.pending_hitl = None
                st.rerun()
            st.markdown("</div>", unsafe_allow_html=True)
        with cols[1]:
            if st.button("×", key=f"del_{cid}", help="Delete chat"):
                delete_chat(cid)
                st.session_state.pending_hitl = None
                st.rerun()

    initials = username[:2].upper()
    st.markdown(
        f"""
        <div class='sidebar-footer'>
            <div class='sidebar-avatar'>{html.escape(initials)}</div>
            <div>
                <div class='sidebar-user-name'>{html.escape(username)}</div>
                <div class='sidebar-user-sub'>PostgreSQL · STM + LTM</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button("Sign out", key="logout_btn", use_container_width=True):
        st.session_state.clear()
        st.rerun()


# ---------------------------------------------------------------------------
# Main Chat Canvas
# ---------------------------------------------------------------------------

history = load_chat_messages(active_chat_id)
queued_prompt = None

if session.load_errors.get("Gemini LLM"):
    st.warning(session.load_errors["Gemini LLM"])

if not history:
    st.markdown(
        f"""
        <div class='empty-hero'>
            <h1>Hi {html.escape(username)}, what's on your mind?</h1>
            <p>Your conversations, memories, and settings are stored securely in PostgreSQL.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if session.chatbot is not None:
        scols = st.columns(2)
        for idx, suggestion in enumerate(STARTER_PROMPTS):
            with scols[idx % 2]:
                if st.button(suggestion, key=f"starter_{idx}", use_container_width=True):
                    queued_prompt = suggestion
else:
    for msg in history:
        with st.chat_message(msg["role"]):
            if msg["role"] == "assistant" and msg.get("tools"):
                render_tool_records(msg["tools"])
            st.markdown(msg["content"])
            if msg["role"] == "assistant":
                render_meta_line(msg.get("tools", []), msg.get("usage"))


# ---------------------------------------------------------------------------
# HITL Approval Card (if graph is paused waiting for approval)
# ---------------------------------------------------------------------------

if session.chatbot is not None:
    pending = st.session_state.get("pending_hitl")
    if pending is None:
        snap = runtime.get_thread_state(session, active_chat_id, user_id)
        if snap and snap.interrupts:
            pending = snap.interrupts[0].value
            st.session_state.pending_hitl = pending

    if pending:
        is_shell = pending.get("type") == "shell_command_approval"
        title = (
            "⚠ Permission Required — PowerShell Command"
            if is_shell
            else f"⚠ Permission Required — {pending.get('tool', 'Sensitive Action')}"
        )
        st.markdown(
            f"<div class='hitl-card'><div class='hitl-title'>{html.escape(title)}</div>"
            f"<div style='color:#e5e7eb;font-size:0.86rem;'>{html.escape(pending.get('message', 'Review before approving.'))}</div></div>",
            unsafe_allow_html=True,
        )
        if is_shell:
            st.code(pending.get("command", ""), language="powershell")
            st.caption(f"Working directory: `{pending.get('working_directory', '')}`")
        else:
            st.code(json.dumps(pending.get("args", {}), indent=2, default=str), language="json")

        c1, c2, _ = st.columns([1, 1, 3])
        approve_clicked = c1.button("✓ Approve", type="primary", use_container_width=True)
        reject_clicked = c2.button("✗ Reject", use_container_width=True)

        if approve_clicked or reject_clicked:
            decision = True if approve_clicked else False
            st.session_state.pending_hitl = None
            render_turn_stream(
                runtime,
                session,
                Command(resume=decision),
                active_chat_id,
                user_id,
                api_keys,
            )


# ---------------------------------------------------------------------------
# Prompt Input
# ---------------------------------------------------------------------------

typed_prompt = st.chat_input(
    "Ask anything...",
    disabled=session.chatbot is None or bool(st.session_state.get("pending_hitl")),
)
prompt = typed_prompt or queued_prompt

if prompt and session.chatbot is not None:
    if not history:
        clean_title = prompt.strip().replace("\n", " ")
        title = (clean_title[:34] + "…") if len(clean_title) > 35 else clean_title
        update_chat_title(active_chat_id, title)

    save_chat_message(active_chat_id, "user", prompt)
    with st.chat_message("user"):
        st.markdown(prompt)

    render_turn_stream(
        runtime,
        session,
        {"messages": [HumanMessage(content=prompt)]},
        active_chat_id,
        user_id,
        api_keys,
    )
