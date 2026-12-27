# AI Assistant — LangGraph + PostgreSQL Memory + MCP + HITL

A multi-user AI assistant powered by **Google Gemini** (`gemini-2.5-flash`), **LangGraph**, **PostgreSQL** (Short-Term & Long-Term Memory), **MCP tools**, and **Human-in-the-Loop (HITL)** approvals.

---

## Key Features

- **User Accounts & Isolation:** Sign up / sign in with username & hashed password stored in Postgres (`users` table). Each user gets isolated chats, memories, API keys, and tool toggles.
- **Short-Term Memory (STM):** LangGraph `PostgresSaver` stores conversation checkpoints and rolling summaries (`memory/stm.py`, adapted from `langgraph/stm.py` & `langgraph/summarixe.py`).
- **Long-Term Memory (LTM):** LangGraph `PostgresStore` extracts and deduplicates user facts across chats under namespace `("user", user_id, "details")` (`memory/ltm.py`, exported from `langgraph/LTM.py` & `8_ltm_postgres.ipynb`).
- **Per-User API Keys & Tool Selector:** Users enter their own API keys in the sidebar (**API Keys & Tools**) and enable/disable tools per account (saved in Postgres `user_settings`). Falls back to `.env` if left blank.
- **Single-Account Gmail & Drive:** Simplified to one Gmail account and one Google Drive account per user (isolated OAuth token storage per `user_id`).
- **Human-in-the-Loop (HITL):** Sensitive actions — sending/replying/deleting emails, modifying/deleting Drive or local files, GitHub writes, and non-read-only PowerShell commands — pause with an **Approve / Reject** prompt before running (`tools/hitl.py` & `tools/shell_tool.py`).
- **Memory Inspector:** View and delete saved long-term memories and inspect the current chat's rolling STM summary right in the sidebar.

---

## Project Structure

```text
PROJECT_3/
├── docker-compose.yml         # PostgreSQL 16 on localhost:5442
├── app.py                     # Streamlit product frontend (Auth, Chat, Settings, HITL)
├── main.py                    # CLI runner (STM, LTM, HITL, all tools)
├── requirements.txt           # Python dependencies
├── memory/
│   ├── db.py                  # Postgres pool, STM/LTM setup & app tables
│   ├── stm.py                 # ChatState, rolling summarization & routing
│   ├── ltm.py                 # MemoryItem/MemoryDecision, remember_node & store helpers
│   ├── auth.py                # Password-hashed user auth & per-user settings
│   └── chat_store.py          # Postgres CRUD for chat sidebar & display messages
└── tools/
    ├── hitl.py                # Universal HITL approval wrapper for sensitive tools
    ├── runtime_keys.py        # Per-request ContextVar API key isolation
    ├── shell_tool.py          # PowerShell tool with read-only allowlist + HITL
    ├── filesystem.py          # Filesystem MCP client (configurable root folder)
    ├── context7.py            # Context7 docs MCP client
    ├── github_tools.py        # GitHub MCP client (per-user PAT)
    ├── gmail_tools.py         # Single-account Gmail MCP tools
    ├── get_email_client.py    # Gmail OAuth helper (per user_id)
    ├── drive_tools.py         # Single-account Google Drive MCP tools
    ├── get_drive_client.py    # Google Drive OAuth helper (per user_id)
    ├── search_tool.py         # Web search (Tavily -> DuckDuckGo -> SearXNG)
    ├── currency_conversion.py # ExchangeRate-API tools
    ├── stock_price.py         # Alpha Vantage stock quote tool
    └── weather_api.py         # WeatherAPI tool
```

---

## Setup & Running

1. **Start PostgreSQL (Docker):**
   ```powershell
   docker compose up -d
   ```
   *(Default DB URL: `postgresql://postgres:postgres@localhost:5442/postgres?sslmode=disable`)*

2. **Install dependencies:**
   ```powershell
   .\.venv-mcp\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. **Run the Streamlit Web App:**
   ```powershell
   .\.venv-mcp\Scripts\streamlit.exe run app.py
   ```
   Create an account, open **API Keys & Tools** in the sidebar, add your keys (or leave blank to use `.env`), toggle the tools you want, and click **Save & Apply**.

4. **Or run the CLI:**
   ```powershell
   .\.venv-mcp\Scripts\python.exe main.py
   ```

---

## Optional: First-Time Google OAuth Setup (Gmail / Drive)

Users can enable **Gmail** or **Google Drive** (single account per user) inside **API Keys & Tools**:
1. Enter a Google Cloud **Desktop App** `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` (or set them in `.env`).
2. Check **Gmail** and/or **Google Drive** and click **Save & Apply**.
3. On the first connection, your browser opens Google's permission consent screen. Once approved, encrypted tokens are saved per `user_id` (and you can click **Disconnect Gmail / Drive** anytime to switch accounts).
4. If your Google Cloud OAuth app is in *Testing* mode, add the user's email under **OAuth consent screen → Test users**.

---

## Building the Windows `.exe`

```powershell
.\build_exe.ps1
```
This outputs `dist\AI-Assistant\AI-Assistant.exe`. When run as an `.exe`, persistent files (`.env` and OAuth tokens) are stored in `%LOCALAPPDATA%\AI-Assistant\`.

---

## Human-in-the-Loop (HITL)

HITL is **ON by default**. Before any modifying/sensitive action runs (sending/replying/deleting emails, writing/editing/deleting/moving Drive or local files, GitHub writes, or any PowerShell command), the app pauses and shows **Approve / Reject** buttons. You can toggle it inside **API Keys & Tools**.
