"""Run prompts through the Codex CLI with host user skills disabled."""

import json
import os
import subprocess
from pathlib import Path


def _host_skill_files() -> list[Path]:
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    roots = (Path.home() / ".agents" / "skills", codex_home / "skills")
    seen: set[str] = set()
    files: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            if entry.name.startswith("."):
                continue
            skill_file = entry / "SKILL.md"
            if not skill_file.is_file():
                continue
            for candidate in (skill_file, skill_file.resolve()):
                key = str(candidate)
                if key not in seen:
                    seen.add(key)
                    files.append(candidate)
    return files


def disabled_skills_config(skill_files: list[Path] | None = None) -> str | None:
    targets = _host_skill_files() if skill_files is None else skill_files
    if not targets:
        return None
    entries = ",".join(
        f"{{path={json.dumps(str(path), ensure_ascii=False)},enabled=false}}"
        for path in targets
    )
    return f"skills.config=[{entries}]"


def build_command(skill_files: list[Path] | None = None) -> list[str]:
    command = ["codex", "-a", "never", "exec", "--sandbox", "read-only", "--ephemeral", "--color", "never"]
    config = disabled_skills_config(skill_files)
    if config:
        command.extend(["-c", config])
    command.append("-")
    return command


def run_prompt(prompt: str, *, timeout: float | None = None, cwd: Path | None = None) -> str:
    result = subprocess.run(
        build_command(),
        input=prompt,
        text=True,
        stdout=subprocess.PIPE,
        timeout=timeout,
        cwd=cwd,
        check=True,
    )
    return result.stdout
