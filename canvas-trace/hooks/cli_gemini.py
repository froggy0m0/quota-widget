"""Run prompts through the Gemini CLI in print mode."""

import json
import subprocess
from pathlib import Path


def build_command(prompt: str, *, timeout: float | None = None) -> list[str]:
    settings = {
        "permissions": {
            "allow": [
                f"command(git {subcommand} *)"
                for subcommand in ("show", "diff", "log", "ls-tree", "rev-parse", "cat-file", "status")
            ],
        },
    }
    command = [
        "agy", f"--print={prompt}", "--disable-slash-commands", "--output-format", "text",
        "--sandbox", "--settings", json.dumps(settings),
    ]
    if timeout is not None:
        command.extend(["--print-timeout", f"{int(timeout)}s"])
    return command


def run_prompt(prompt: str, *, timeout: float | None = None, cwd: Path | None = None) -> str:
    command = build_command(prompt, timeout=timeout)
    result = subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=timeout, cwd=cwd, check=True,
    )
    if not result.stdout.strip():
        raise subprocess.CalledProcessError(
            returncode=1, cmd=command, output=result.stdout,
            stderr=result.stderr or "empty output from agy print mode",
        )
    return result.stdout
