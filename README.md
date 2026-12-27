# ✦ AI Assistant

A **multi-user, local-first AI Assistant** built with **Google Gemini** (`gemini-2.5-flash`), **LangGraph**, **PostgreSQL** (Short-Term & Long-Term Memory), **Model Context Protocol (MCP)** tools, and **Human-in-the-Loop (HITL)** safety approvals.

Bring your own API keys, pick the exact tools you want enabled per user account, and approve every sensitive action (sending emails, deleting/editing files, GitHub writes, or shell commands) before it executes.

![Workflow](workflow.png)

---

## ✨ Key Features

- **Multi-User Accounts & Data Isolation** — Sign up / sign in with username and PBKDF2-hashed passwords stored in PostgreSQL. Every user gets completely isolated chats, long-term memories, API keys, tool toggles, and OAuth tokens.
- **Short-Term Memory (STM) with Rolling Summarization** — Uses LangGraph `PostgresSaver` for durable conversation checkpoints. Automatically summarizes older completed turns while keeping the last 2 turns verbatim so tool calls are never broken (`memory/stm.py`).
- **Long-Term Memory (LTM) Across All Chats** — Uses LangGraph `PostgresStore` under namespace `("user", user_id, "details")` to extract, deduplicate, and remember user facts, preferences, and ongoing projects (`memory/ltm.py`). Includes a built-in sidebar **Memory Inspector** to view and delete individual memories.
- **Bring Your Own API Keys & Tool Selector** — Users enter their own keys and toggle tool groups right inside **API Keys & Tools** in the sidebar (saved per user in Postgres, with optional `.env` fallback for local development).
- **Human-in-the-Loop (HITL) — ON by Default** — Pauses execution with **Approve / Reject** buttons before running sensitive actions (`tools/hitl.py` & `tools/shell_tool.py`):
  - Sending, replying, forwarding, deleting, or modifying Gmail messages
  - Deleting, moving, uploading, creating, or sharing Google Drive files
  - Writing, editing, deleting, moving, or creating local files
  - Creating, updating, deleting, merging, or commenting on GitHub resources
  - Executing **any** PowerShell command
- **Single-Account Gmail & Google Drive (MCP)** — Clean per-user single-account OAuth flow using encrypted token storage (`keyring` + `FileOAuthStore`), live connection badges, and one-click **Disconnect** buttons.
- **Windows `.exe` Packaging** — Includes `launcher.py` and `build_exe.ps1` (PyInstaller) to bundle the app into `dist\AI-Assistant\AI-Assistant.exe`.

---

## 🏗 Architecture

```text
START
  │
  ▼
remember      ──► Extracts NEW user facts (deduplicated) into PostgresStore (LTM)
  │
  ▼
chat_node     ──► Injects LTM facts + STM rolling summary + recent turns → Gemini
  │
  ├──(tool calls)──► tools (HITL pause/approve for risky actions) ──► chat_node
  ├──(> 2 turns)───► summarize (updates STM summary & prunes old turns) ──► END
  └──(otherwise)───► END
```

All persistence runs in a single **PostgreSQL 16** database:
- **`checkpoints` / `checkpoint_blobs` / `checkpoint_writes`** — LangGraph STM state & rolling summaries
- **`store`** — LangGraph LTM user memories
- **`users` / `user_settings`** — Auth credentials, per-user API keys & enabled tools
- **`chats` / `chat_messages`** — Sidebar metadata & full UI display history (tool logs + token usage stay visible even after STM trims older turns)

---

## 🧰 Available Tools & API Keys

| Tool Group | Default | Keys / Requirements | HITL Protected |
| :--- | :---: | :--- | :--- |
| **Utilities** (Weather, Stocks, Currency) | ON | `WEATHER_API_KEY`, `STOCK_API_KEY`, `EXCHANGE_API_KEY` | Read-only (no prompt) |
| **Web Search** (Tavily → DuckDuckGo → SearXNG) | ON | Optional `TAVILY_API_KEY` or `SEARXNG_URL` (DuckDuckGo needs no key) | Read-only (no prompt) |
| **Context7 Docs** (MCP) | OFF | Node.js / `npx` | Read-only (no prompt) |
| **GitHub** (MCP) | OFF | `GITHUB_PERSONAL_ACCESS_TOKEN` | Write/create/delete/merge actions |
| **Gmail — Single Account** (MCP) | OFF | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` + browser OAuth | Send/reply/delete/modify actions |
| **Google Drive — Single Account** (MCP) | OFF | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` + browser OAuth | Upload/create/move/delete/share actions |
| **Filesystem** (MCP) | OFF | Node.js / `npx` + allowed root folder | Write/edit/delete/move/create actions |
| **PowerShell Shell** | OFF | Local Windows PowerShell | **Every command** |

> `GOOGLE_API_KEY` (Gemini) is required for chat, memory extraction, and summarization.

---

## 🚀 Quick Start (From Source)

### Prerequisites
- Python **3.10+** (tested on Python 3.11)
- **Docker Desktop** (for PostgreSQL 16)
- **Node.js & `npx`** *(only needed if you enable Filesystem or Context7 MCP tools)*

### 1. Clone the repository
```powershell
git clone https://github.com/satyajitshinde25/AI-Assistant.git
cd AI-Assistant
```

### 2. Create a virtual environment & install dependencies
```powershell
python -m venv .venv-mcp
.\.venv-mcp\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Configure environment variables (optional fallback)
```powershell
Copy-Item .env.example .env
```
Edit `.env` to add `GOOGLE_API_KEY` or any optional keys. Users can also enter their own keys directly inside the app under **API Keys & Tools**.

### 4. Start PostgreSQL with Docker
```powershell
docker compose up -d
```
Default connection string: `postgresql://postgres:postgres@localhost:5442/postgres?sslmode=disable`

### 5. Run the Streamlit Web App
```powershell
.\.venv-mcp\Scripts\streamlit.exe run app.py
```
1. Open the browser URL printed by Streamlit.
2. Click **Create Account** to create your user workspace.
3. Open **API Keys & Tools** in the sidebar to add your keys, toggle tools, and click **Save & Apply**.

### Or run the CLI version
```powershell
.\.venv-mcp\Scripts\python.exe main.py
```

---

## 🔐 First-Time Google OAuth Setup (Gmail & Drive)

1. Go to **Google Cloud Console → APIs & Services → Credentials** and create an **OAuth Client ID** of type **Desktop App**.
2. Copy the **Client ID** and **Client Secret** into **API Keys & Tools** (or `.env`).
3. If your OAuth consent screen is in **Testing** mode, add each user's Gmail address under **OAuth consent screen → Test users**.
4. Check **Gmail** and/or **Google Drive** and click **Save & Apply**.
5. On first connection, your browser opens Google's consent page. After approval, encrypted tokens are saved per `user_id`.
6. To switch Google accounts later, click **Disconnect Gmail** or **Disconnect Drive** inside **API Keys & Tools**.

---

## 📦 Building the Windows `.exe`

```powershell
.\build_exe.ps1
```
Output: `dist\AI-Assistant\AI-Assistant.exe`

When launched as an `.exe`:
- Persistent config (`.env`) and encrypted OAuth tokens are stored under `%LOCALAPPDATA%\AI-Assistant\`.
- The launcher automatically checks PostgreSQL on `localhost:5442` and tries to run `docker compose up -d` if Docker is available.
- You can distribute the zipped `dist\AI-Assistant\` folder via **GitHub Releases**.

---

## 📁 Project Structure

```text
AI-Assistant/
├── app.py                   # Streamlit product frontend (Auth, Chat, Settings, Memory, HITL)
├── main.py                  # Async CLI runner (STM, LTM, HITL, all tools)
├── launcher.py              # Windows .exe launcher (checks Postgres, starts Streamlit)
├── app_paths.py             # Source vs frozen .exe data path helper
├── build_exe.ps1            # PyInstaller build script
├── docker-compose.yml       # PostgreSQL 16 (port 5442) with persistent volume
├── .env.example             # Environment variable template
├── requirements.txt         # Python dependencies
├── memory/
│   ├── db.py                # Postgres pool, AsyncCompatiblePostgresSaver, PostgresStore, schema
│   ├── stm.py               # ChatState, tool-safe rolling summarization & routing
│   ├── ltm.py               # Structured memory extraction (deduplicated) & store helpers
│   ├── auth.py              # PBKDF2 password hashing & per-user settings CRUD
│   └── chat_store.py        # Postgres CRUD for chat sidebar & display history
├── tools/
│   ├── hitl.py              # Universal HITL approval wrapper (default ON)
│   ├── runtime_keys.py      # ContextVar per-request API key isolation
│   ├── shell_tool.py        # PowerShell tool with mandatory approval
│   ├── filesystem.py        # Filesystem MCP client (configurable root folder)
│   ├── context7.py          # Context7 MCP docs client
│   ├── github_tools.py      # GitHub MCP client (per-user PAT)
│   ├── gmail_tools.py       # Single-account Gmail MCP tools
│   ├── get_email_client.py  # Gmail OAuth + disconnect/status helpers
│   ├── drive_tools.py       # Single-account Google Drive MCP tools
│   ├── get_drive_client.py  # Google Drive OAuth + disconnect/status helpers
│   ├── search_tool.py       # Multi-provider web search
│   ├── currency_conversion.py
│   ├── stock_price.py
│   └── weather_api.py
└── tests/
    ├── test_filesystem.py
    ├── test_github.py
    └── test_search_tool.py
```

---

## 🛡 Security Notes

- Passwords are stored as salted **PBKDF2-HMAC-SHA256** hashes (`120,000` iterations).
- `.env`, `.gmail_mcp_tokens/`, `.drive_mcp_tokens/`, `.venv-mcp/`, `build/`, and `dist/` are excluded via `.gitignore`.
- API keys entered by one user are scoped per request via `contextvars.ContextVar` so concurrent sessions never overwrite each other's keys.
- **HITL is enabled by default** and **Filesystem / PowerShell Shell are disabled by default**.
- *Before exposing this publicly on the internet*, add HTTPS, encrypted-at-rest API key storage in Postgres, and stricter sandboxing for local tools.

---

## 🗺 Roadmap

- [ ] One-click Windows installer (Inno Setup) & download/documentation landing page
- [ ] Optional zero-Docker SQLite mode for standalone desktop `.exe` users
- [ ] Automated encryption for API keys stored in PostgreSQL
- [ ] Export/import chat conversations & memories
