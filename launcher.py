"""
Windows .exe launcher for AI Assistant.

What it does:
1. Ensures persistent data folder (%LOCALAPPDATA%/AI-Assistant) and default .env exist.
2. Checks if PostgreSQL is reachable on localhost:5442; if not and Docker is available,
   attempts to start it using docker-compose.yml.
3. Launches the Streamlit app cleanly and opens the browser.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from app_paths import get_bundle_dir, get_data_dir

DEFAULT_DB_URL = "postgresql://postgres:postgres@localhost:5442/postgres?sslmode=disable"


def ensure_env_file(data_dir: Path, bundle_dir: Path) -> Path:
    env_path = data_dir / ".env"
    if not env_path.exists():
        example = bundle_dir / ".env.example"
        if example.exists():
            shutil.copy2(example, env_path)
        else:
            env_path.write_text(f"DATABASE_URL={DEFAULT_DB_URL}\n", encoding="utf-8")
        print(f"Created default config file at: {env_path}")
    return env_path


def _parse_host_port(db_url: str) -> tuple[str, int]:
    parsed = urlparse(db_url)
    return parsed.hostname or "localhost", parsed.port or 5432


def is_port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_postgres(data_dir: Path, bundle_dir: Path) -> None:
    db_url = os.getenv("DATABASE_URL") or DEFAULT_DB_URL
    env_path = data_dir / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("DATABASE_URL="):
                db_url = line.split("=", 1)[1].strip() or db_url
                break

    host, port = _parse_host_port(db_url)
    if is_port_open(host, port):
        print(f"PostgreSQL is running at {host}:{port}.")
        return

    print(f"PostgreSQL not detected at {host}:{port}.")
    compose_file = bundle_dir / "docker-compose.yml"
    docker = shutil.which("docker")
    if docker and compose_file.exists() and host in ("localhost", "127.0.0.1"):
        print("Attempting to start PostgreSQL with Docker Compose...")
        try:
            subprocess.run(
                [docker, "compose", "-f", str(compose_file), "up", "-d"],
                check=False,
            )
            for _ in range(20):
                if is_port_open(host, port):
                    print("PostgreSQL started successfully!")
                    return
                time.sleep(1)
        except Exception as exc:
            print(f"Could not start Docker Postgres automatically: {exc}")

    print(
        "\n[WARNING] PostgreSQL is still not reachable.\n"
        "Please start Docker Desktop and run 'docker compose up -d', "
        "or update DATABASE_URL in:\n"
        f"  {env_path}\n"
    )


def main():
    bundle_dir = get_bundle_dir()
    data_dir = get_data_dir()
    app_script = bundle_dir / "app.py"

    print("=" * 55)
    print("  AI Assistant — Starting Local Workspace")
    print("=" * 55)
    print(f"Data folder: {data_dir}")

    ensure_env_file(data_dir, bundle_dir)
    ensure_postgres(data_dir, bundle_dir)

    if str(bundle_dir) not in sys.path:
        sys.path.insert(0, str(bundle_dir))

    from streamlit.web import cli as stcli

    sys.argv = [
        "streamlit",
        "run",
        str(app_script),
        "--global.developmentMode=false",
        "--server.headless=false",
        "--server.port=8501",
    ]
    raise SystemExit(stcli.main())


if __name__ == "__main__":
    main()
