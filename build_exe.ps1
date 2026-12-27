# Build Windows executable package: dist\AI-Assistant\AI-Assistant.exe
$ErrorActionPreference = "Stop"

$python = ".\.venv-mcp\Scripts\python.exe"
$pyinstaller = ".\.venv-mcp\Scripts\pyinstaller.exe"

if (-not (Test-Path $pyinstaller)) {
    Write-Host "Installing PyInstaller..." -ForegroundColor Cyan
    & $python -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "Building AI-Assistant.exe..." -ForegroundColor Cyan
& $pyinstaller `
    --noconfirm `
    --clean `
    --onedir `
    --name "AI-Assistant" `
    --add-data "app.py;." `
    --add-data "app_paths.py;." `
    --add-data "docker-compose.yml;." `
    --add-data ".env.example;." `
    --add-data "memory;memory" `
    --add-data "tools;tools" `
    --collect-all "streamlit" `
    --collect-all "altair" `
    --collect-all "langgraph" `
    --collect-all "psycopg" `
    --collect-all "fastmcp" `
    --collect-data "mcp" `
    --collect-submodules "mcp.client" `
    --exclude-module "mcp.cli" `
    --copy-metadata "streamlit" `
    --copy-metadata "langchain-core" `
    --copy-metadata "langchain-google-genai" `
    --copy-metadata "langgraph" `
    --copy-metadata "langgraph-checkpoint-postgres" `
    --hidden-import "psycopg_binary" `
    --hidden-import "psycopg_pool" `
    --hidden-import "langgraph.checkpoint.postgres" `
    --hidden-import "langgraph.store.postgres" `
    --hidden-import "memory.db" `
    --hidden-import "memory.stm" `
    --hidden-import "memory.ltm" `
    --hidden-import "memory.auth" `
    --hidden-import "memory.chat_store" `
    --hidden-import "tools.hitl" `
    --hidden-import "tools.runtime_keys" `
    --hidden-import "tools.search_tool" `
    --hidden-import "tools.shell_tool" `
    --hidden-import "tools.filesystem" `
    --hidden-import "tools.context7" `
    --hidden-import "tools.github_tools" `
    --hidden-import "tools.gmail_tools" `
    --hidden-import "tools.get_email_client" `
    --hidden-import "tools.drive_tools" `
    --hidden-import "tools.get_drive_client" `
    --hidden-import "tools.currency_conversion" `
    --hidden-import "tools.stock_price" `
    --hidden-import "tools.weather_api" `
    --hidden-import "keyring.backends.Windows" `
    launcher.py

if ($LASTEXITCODE -ne 0) {
    Write-Host "`nBuild FAILED with exit code $LASTEXITCODE." -ForegroundColor Red
    exit $LASTEXITCODE
}

Write-Host "`nBuild complete! Output:" -ForegroundColor Green
Write-Host "  dist\AI-Assistant\AI-Assistant.exe" -ForegroundColor Green
