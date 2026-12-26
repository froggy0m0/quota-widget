"""Validate work canvases against the staged Git snapshot."""

import re
import subprocess
import sys
from pathlib import PurePosixPath

from canonical_review import CANONICAL_PATH, CANVAS_PATH, GLOSSARY_PATH, INDEX_PATH, is_tool_path

CANVAS_NAME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_.+\.md")
LINK_LINE = re.compile(r"\[([^\[\]`]+)\]\((https?://[^\s()]+)\)")
DECISION_FIELD = r"(?m)^ +[-*] \*\*{}\*\*[ \t]*(?:—|:|-)[ \t]*\S"


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args]).decode(errors="surrogateescape")


def markdown_change_reason(path: str, status: str) -> str | None:
    if status == "M":
        before = git("show", f"HEAD:{path}").splitlines()
        after = git("show", f":{path}").splitlines()
        if len(before) == len(after):
            changes = [(old, new) for old, new in zip(before, after) if old != new]
            if changes and all(
                (old_link := LINK_LINE.fullmatch(old))
                and (new_link := LINK_LINE.fullmatch(new))
                and old_link[2] == new_link[2]
                for old, new in changes
            ) and not any(re.match(r"\s*(?:```|~~~|<|---$)", line) for line in before):
                return None

            for old, new in changes:
                pattern = r"\s*(?:python3? -m )?pip install ([\w.-]+)==([^\s]+)\s*"
                old_install = re.fullmatch(pattern, old)
                new_install = re.fullmatch(pattern, new)
                if (old_install and new_install and old_install[1] == new_install[1]
                        and old_install[2] != new_install[2]):
                    return f"설치 명령의 {old_install[1]} 버전이 {old_install[2]}에서 {new_install[2]}로 바뀌었습니다."
    return "Markdown 변경이 실행에 영향을 주는지 확인할 수 없습니다."


def canvas_problem(path: str) -> str | None:
    import yaml

    staged_entry = git("ls-files", "--stage", "--", f":(literal){path}")
    if not staged_entry.startswith(("100644 ", "100755 ")):
        return "일반 Markdown 파일을 스테이징해 주세요."
    if not CANVAS_NAME.fullmatch(PurePosixPath(path).name):
        return "파일명은 YYYY-MM-DD_작업명.md 형식이어야 합니다."
    lines = git("show", f":{path}").splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        return "파일 맨 위에 YAML frontmatter를 넣어 주세요."
    boundary = lines.index("---", 1)
    try:
        metadata = yaml.safe_load("\n".join(lines[1:boundary]))
    except yaml.YAMLError:
        return "YAML frontmatter를 읽을 수 없습니다."
    if not isinstance(metadata, dict) or metadata.get("type") != "Work Canvas":
        return "YAML에 type: Work Canvas를 적어 주세요."
    for key in ("title", "description"):
        if not isinstance(metadata.get(key), str) or not metadata[key].strip():
            return f"YAML의 {key}를 채워 주세요."

    sections: dict[str, list[str]] = {}
    current = []
    fence = ""
    for line in lines[boundary + 1:]:
        marker = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if marker:
            fence = marker[1]
            continue
        heading = re.fullmatch(r"## +(.+?)\s*", line)
        if heading:
            current = sections.setdefault(heading[1], [])
        else:
            current.append(line)

    for heading in ("작업 배경과 해결할 문제", "요구사항과 작업 범위"):
        if not any(line.strip() for line in sections.get(heading, [])):
            return f"‘{heading}’에 내용을 채워 주세요."
    reasons = "\n".join(sections.get("REASONS", []))
    topics = re.split(r"(?m)^\d+\. +\S.*$", reasons)[1:]
    decision = DECISION_FIELD.format(r"(?:처음 결정|변경 [0-9]+)")
    reason = DECISION_FIELD.format("이유")
    if not topics:
        return "REASONS에 번호가 붙은 결정 주제를 하나 이상 적어 주세요."
    for topic in topics:
        decisions = list(re.finditer(decision, topic))
        if not decisions or not re.match(DECISION_FIELD.format("처음 결정"), decisions[0][0]):
            return "REASONS의 각 결정 주제에 처음 결정을 채워 주세요."
        for index, entry in enumerate(decisions):
            end = decisions[index + 1].start() if index + 1 < len(decisions) else len(topic)
            if not re.search(reason, topic[entry.end():end]):
                return "REASONS의 각 결정과 변경에 이유를 채워 주세요."
    return None


def main() -> int:
    entries = git("diff", "--cached", "--name-status", "--no-renames", "-z").split("\0")
    canvases = []
    required = []
    for status, path in zip(entries[::2], entries[1::2]):
        if path.startswith(CANVAS_PATH) and status in {"A", "M"}:
            canvases.append(path)
        elif is_tool_path(path):
            continue
        elif path in {INDEX_PATH, GLOSSARY_PATH} or (path.startswith(CANONICAL_PATH) and path.endswith(".md")):
            continue
        elif path.lower().endswith(".md"):
            reason = markdown_change_reason(path, status)
            if reason:
                required.append((path, reason))
        else:
            required.append((path, "이 변경에는 작업 캔버스가 필요합니다."))

    for path in canvases:
        if problem := canvas_problem(path):
            print(f"[pre-commit] {path} — {problem} git add로 다시 스테이징해 주세요.", file=sys.stderr)
            return 1
    if required and not canvases:
        path, reason = required[0]
        print(f"[pre-commit] {path} — {reason}", file=sys.stderr)
        print("[pre-commit] 캔버스를 작성하거나 갱신한 뒤 git add로 함께 스테이징해 주세요.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ModuleNotFoundError as error:
        if error.name != "yaml":
            raise
        sys.exit("[pre-commit] 캔버스 검사에 PyYAML이 필요합니다. 훅을 실행하는 Python 환경에 설치해 주세요.")
