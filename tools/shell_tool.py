
import asyncio
import base64
import re
import shutil
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field
from langchain_core.tools import StructuredTool
from langgraph.types import interrupt


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300
MAX_OUTPUT_LENGTH = 20000

POWERSHELL = (
    shutil.which("pwsh")
    or shutil.which("powershell")
)

if not POWERSHELL:
    raise RuntimeError("PowerShell was not found on this system.")


# --------------------------------------------------
# INPUT SCHEMA
# --------------------------------------------------

class ShellInput(BaseModel):

    command: str = Field(
        description="PowerShell command or script to execute."
    )

    working_directory: Optional[str] = Field(
        default=None,
        description=(
            "Working directory relative to the project root, "
            "or an absolute path inside the project root."
        )
    )

    timeout: int = Field(
        default=DEFAULT_TIMEOUT,
        ge=1,
        le=MAX_TIMEOUT,
        description="Maximum execution time in seconds."
    )


# --------------------------------------------------
# WORKING DIRECTORY VALIDATION
# --------------------------------------------------

def get_working_directory(path: Optional[str]) -> Path:

    if not path:
        return BASE_DIR

    requested = Path(path)

    if not requested.is_absolute():
        requested = BASE_DIR / requested

    resolved = requested.resolve()
    root = BASE_DIR.resolve()

    if not resolved.is_relative_to(root):
        raise ValueError(
            "Working directory must remain inside PROJECT_3."
        )

    if not resolved.exists() or not resolved.is_dir():
        raise ValueError("Working directory does not exist.")

    return resolved


# --------------------------------------------------
# RISK ASSESSMENT
# --------------------------------------------------

SAFE_COMMANDS = [
    r"pwd",
    r"get-location",
    r"get-childitem",
    r"dir",
    r"ls",
    r"git\s+status",
    r"git\s+log",
    r"git\s+diff",
    r"git\s+branch\s+--list",
    r"python\s+--version",
    r"python\s+-V",
    r"where\.exe",
    r"whoami",
    r"hostname",
    r"systeminfo",
]


def requires_approval(command: str) -> bool:
    """
    HITL is ON by default: require explicit user approval for every shell command.
    """
    return True


# --------------------------------------------------
# OUTPUT FORMATTER
# --------------------------------------------------

def format_output(
    stdout: str,
    stderr: str,
    return_code: int
) -> str:

    output = (
        f"Exit code: {return_code}\n\n"
        f"STDOUT:\n{stdout or '(empty)'}\n\n"
        f"STDERR:\n{stderr or '(empty)'}"
    )

    if len(output) > MAX_OUTPUT_LENGTH:
        output = (
            output[:MAX_OUTPUT_LENGTH]
            + "\n\n[Output truncated]"
        )

    return output


# --------------------------------------------------
# SHELL EXECUTION
# --------------------------------------------------

async def run_shell(
    command: str,
    working_directory: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT
) -> str:

    if not command or not command.strip():
        return "Error: Empty command."

    try:
        cwd = get_working_directory(working_directory)

    except (ValueError, OSError) as error:
        return f"Directory error: {error}"

    # Human approval for commands outside the safe read-only set.
    if requires_approval(command):

        approval = interrupt({
            "type": "shell_command_approval",
            "command": command,
            "working_directory": str(cwd),
            "timeout": timeout,
            "message": (
                "The agent wants to execute this PowerShell command. "
                "Review it before approving."
            )
        })

        approved = (
            approval is True
            or (
                isinstance(approval, dict)
                and approval.get("approved") is True
            )
        )

        if not approved:
            return "Command rejected by the user."

    # Encode PowerShell script as UTF-16LE Base64.
    script = f"""
$global:LASTEXITCODE = 0
& {{
{command}
}}
if ($?) {{
    exit 0
}}
elseif ($null -ne $LASTEXITCODE) {{
    exit $LASTEXITCODE
}}
else {{
    exit 1
}}
"""

    encoded_script = base64.b64encode(
        script.encode("utf-16le")
    ).decode("ascii")

    try:

        process = await asyncio.create_subprocess_exec(
            POWERSHELL,
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-EncodedCommand",
            encoded_script,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=timeout
            )

        except asyncio.TimeoutError:

            process.kill()

            await process.communicate()

            return (
                f"Execution timed out after {timeout} seconds. "
                "The process was terminated."
            )

        return format_output(
            stdout.decode("utf-8", errors="replace"),
            stderr.decode("utf-8", errors="replace"),
            process.returncode
        )

    except Exception as error:
        return f"Shell execution error: {str(error)}"


# --------------------------------------------------
# LANGCHAIN TOOL
# --------------------------------------------------

shell_tool = StructuredTool.from_function(
    coroutine=run_shell,
    name="execute_shell_command",
    description=(
        "Execute PowerShell commands and scripts on the local Windows "
        "machine. Supports Python, Git, pip, file operations, package "
        "installation, development servers and other PowerShell commands. "
        "Working directories are restricted to the project directory. "
        "Commands outside the automatic read-only set require human approval. "
        "Always inspect command output and report execution errors."
    ),
    args_schema=ShellInput,
)
