"""Apply a read-only CLI's proposed canonical documents in a separate commit."""

import json
import os
import re
import stat
import subprocess
import tempfile
from functools import partial
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit

from canonical_review import CANONICAL_PATH, INDEX_PATH, repository_root

PLACEHOLDER_LINE = re.compile(r"^- 아직 등록된 정본이 없다\..*$")
INDEX_SECTION_HEADING = "## 등록된 정본"
FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
INDEX_LINK_RE = re.compile(r"^\s*[-*]\s+\[(?:\\.|[^\]])*\]\((?:<([^>]+)>|([^)\s]+))\)")
INITIAL_INDEX_TEMPLATE = """# Knowledge Index

이 디렉터리는 프로젝트의 작업 캔버스, 정본 문서, 용어집을 관리한다.

- 작업 캔버스: `canvas-trace/knowledge/canvases/YYYY-MM-DD_작업명.md`
- 정본 문서: `canvas-trace/knowledge/canonical/주제명.md`
- 용어집: `canvas-trace/knowledge/glossary.md` (첫 용어 확정 시 생성)
- 작업 시작·캔버스 작성·커밋 복구·PR 교차검토 절차: [에이전트 작업 흐름 실행 지침](../WORKFLOW.md)

## 등록된 정본

- 아직 등록된 정본이 없다. 정본 문서가 추가되면 이 목록에 상대 경로 링크를 연결한다.
"""


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "--literal-pathspecs", *args], cwd=root)


def validate_canonical_content(name: str, content: str) -> str:
    try:
        import yaml
    except ModuleNotFoundError as error:
        if error.name != "yaml":
            raise
        raise ValueError("정본 YAML 검증에 PyYAML이 필요합니다.") from error

    lines = content.splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError(f"정본 파일 맨 위에 YAML frontmatter가 필요합니다: {name}")
    boundary = lines.index("---", 1)
    try:
        metadata = yaml.safe_load("\n".join(lines[1:boundary]))
    except yaml.YAMLError as error:
        raise ValueError(f"정본 YAML frontmatter를 읽을 수 없습니다: {name} ({error})") from error
    if not isinstance(metadata, dict) or metadata.get("type") != "Canonical":
        raise ValueError(f"정본 YAML에 type: Canonical이 필요합니다: {name}")
    for key in ("title", "description"):
        if not isinstance(metadata.get(key), str) or not metadata[key].strip():
            raise ValueError(f"정본 YAML의 {key}를 채워 주세요: {name}")
    body = "\n".join(lines[boundary + 1 :]).strip()
    if not body:
        raise ValueError(f"정본 본문 내용이 비어 있습니다: {name}")
    return metadata["title"].strip()


def _normalize_index_target(target: str) -> str | None:
    try:
        parts = urlsplit(target.strip())
    except ValueError:
        return None
    if parts.scheme or parts.netloc:
        return None
    path = parts.path
    if path.startswith("./"):
        path = path[2:]
    if not path:
        return None
    return quote(unquote(path), safe="/")


def _format_markdown_link(title: str, rel_path: str) -> tuple[str, str]:
    escaped_title = title.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    encoded_path = quote(rel_path, safe="/")
    return encoded_path, f"- [{escaped_title}]({encoded_path})"


def _find_closing_backticks(
    lines: list[str], start_line: int, start_pos: int, ticks: str
) -> tuple[int, int] | None:
    tick_len = len(ticks)
    for j in range(start_line, len(lines)):
        line = lines[j]
        if j > start_line:
            if not line.strip():
                return None
            if match := FENCE_OPEN_RE.match(line):
                fence, info = match.groups()
                if fence[0] == "~" or "`" not in info:
                    return None
        search_from = start_pos if j == start_line else 0
        close = line.find(ticks, search_from)
        while close != -1:
            before_is_tick = close > 0 and line[close - 1] == "`"
            after_is_tick = close + tick_len < len(line) and line[close + tick_len] == "`"
            if not before_is_tick and not after_is_tick:
                return j, close + tick_len
            close = line.find(ticks, close + 1)
    return None


def _parse_index_lines(lines: list[str]) -> tuple[list[str], list[bool], list[bool], bool, bool]:
    visible_lines: list[str] = []
    in_fence: list[bool] = []
    starts_in_comment: list[bool] = []
    fence_char = ""
    fence_len = 0
    in_comment = False
    code_end: tuple[int, int] | None = None

    for line_idx, line in enumerate(lines):
        if fence_char:
            starts_in_comment.append(False)
            in_fence.append(True)
            visible_lines.append("")
            if re.match(rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", line):
                fence_char = ""
                fence_len = 0
            continue
        if not in_comment and code_end is None:
            if match := FENCE_OPEN_RE.match(line):
                fence, info = match.groups()
                if fence[0] == "~" or "`" not in info:
                    fence_char = fence[0]
                    fence_len = len(fence)
                    starts_in_comment.append(False)
                    in_fence.append(True)
                    visible_lines.append("")
                    continue

        starts_in_comment.append(in_comment)
        in_fence.append(False)
        pos = 0
        out_parts: list[str] = []
        while pos < len(line):
            if code_end is not None:
                end_line, end_pos = code_end
                if line_idx < end_line:
                    out_parts.append(line[pos:])
                    pos = len(line)
                else:
                    out_parts.append(line[pos:end_pos])
                    pos = end_pos
                    code_end = None
            elif in_comment:
                end = line.find("-->", pos)
                if end == -1:
                    pos = len(line)
                else:
                    in_comment = False
                    pos = end + 3
            elif line[pos] == "\\" and pos + 1 < len(line):
                out_parts.append(line[pos : pos + 2])
                pos += 2
            elif line[pos] == "`":
                tick_end = pos
                while tick_end < len(line) and line[tick_end] == "`":
                    tick_end += 1
                ticks = line[pos:tick_end]
                out_parts.append(ticks)
                pos = tick_end
                found = _find_closing_backticks(lines, line_idx, tick_end, ticks)
                if found is not None:
                    code_end = found
            elif line.startswith("<!--", pos):
                in_comment = True
                pos += 4
            else:
                out_parts.append(line[pos])
                pos += 1
        visible_lines.append("".join(out_parts))

    return visible_lines, in_fence, starts_in_comment, bool(fence_char), in_comment


def _existing_index_targets(visible_lines: list[str]) -> set[str]:
    targets: set[str] = set()
    for line in visible_lines:
        if match := INDEX_LINK_RE.match(line):
            raw_target = match.group(1) or match.group(2)
            normalized = _normalize_index_target(raw_target)
            if normalized is not None:
                targets.add(normalized)
    return targets


def _updated_index_content(current: str, entries: list[tuple[str, str]]) -> str | None:
    lines = current.splitlines()
    visible_lines, in_fence, starts_in_comment, unclosed_fence, unclosed_comment = _parse_index_lines(lines)
    existing_targets = _existing_index_targets(visible_lines)
    new_bullets: list[str] = []
    for rel_path, title in entries:
        encoded_path, bullet = _format_markdown_link(title, rel_path)
        if encoded_path not in existing_targets:
            existing_targets.add(encoded_path)
            new_bullets.append(bullet)
    if not new_bullets:
        return None
    if unclosed_fence or unclosed_comment:
        raise ValueError(
            "knowledge/index.md에 닫히지 않은 코드 블록이나 HTML 주석이 있어 정본 목록을 자동 갱신할 수 없습니다."
        )

    heading_index = next(
        (
            i
            for i, line in enumerate(lines)
            if not in_fence[i]
            and not starts_in_comment[i]
            and line.startswith("## ")
            and visible_lines[i].strip() == INDEX_SECTION_HEADING
        ),
        None,
    )
    if heading_index is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(INDEX_SECTION_HEADING)
        lines.append("")
        lines.extend(new_bullets)
    else:
        section_end = next(
            (
                i
                for i in range(heading_index + 1, len(lines))
                if not in_fence[i] and not starts_in_comment[i] and lines[i].startswith("## ")
            ),
            len(lines),
        )
        section_lines = [
            lines[i]
            for i in range(heading_index + 1, section_end)
            if not (
                not in_fence[i]
                and visible_lines[i].strip() == lines[i].strip()
                and PLACEHOLDER_LINE.fullmatch(lines[i].strip())
            )
        ]
        while section_lines and not section_lines[-1].strip():
            section_lines.pop()
        if not section_lines or section_lines[0].strip():
            section_lines.insert(0, "")
        section_lines.extend(new_bullets)
        if section_end < len(lines):
            section_lines.append("")
        lines[heading_index + 1 : section_end] = section_lines

    return "\n".join(lines) + "\n"


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.lstat().st_mode) if path.exists() else 0o644
    fd, tmp_name = tempfile.mkstemp(prefix=".canonical-", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except Exception:
            os.close(fd)
            raise
        with handle:
            handle.write(data)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _check_safe_path(name: str, root: Path) -> Path:
    relative = PurePosixPath(name)
    if (
        relative.is_absolute()
        or relative.as_posix() != name
        or ".." in relative.parts
        or ".git" in relative.parts
    ):
        raise ValueError(f"허용되지 않은 파일 경로입니다: {name}")
    path = root
    for component in relative.parts:
        path = path / component
        if path.is_symlink():
            raise ValueError(f"허용되지 않은 파일 경로입니다: {name}")
    tracked = bool(git(root, "ls-files", "--", name))
    if path.exists() and (not tracked or not path.is_file()):
        raise ValueError(f"정본 수정안과 충돌하는 로컬 파일이 있습니다: {name}")
    return path


def commit_proposal(source_sha: str, proposal: str, *, root: Path | None = None) -> tuple[str, str]:
    root = repository_root() if root is None else root
    run_git = partial(git, root)
    data = json.loads(proposal)
    if not isinstance(data, dict):
        raise ValueError("정본 수정안은 JSON 객체여야 합니다.")
    reason = data.get("reason")
    files = data.get("files")
    if not isinstance(reason, str) or not reason.strip() or not isinstance(files, dict) or not files:
        raise ValueError("정본 수정안에 갱신 이유와 변경할 파일이 필요합니다.")

    previous: dict[str, bytes | None] = {}
    index_entries: list[tuple[str, str]] = []
    files_to_write: dict[str, str] = {}

    for name, content in files.items():
        relative = PurePosixPath(name)
        if (
            not name.startswith(CANONICAL_PATH)
            or relative.suffix != ".md"
            or not isinstance(content, str)
            or not content.strip()
        ):
            raise ValueError(f"정본 Markdown 파일만 수정할 수 있습니다: {name}")
        path = _check_safe_path(name, root)
        title = validate_canonical_content(name, content)
        previous[name] = path.read_bytes() if path.exists() else None
        files_to_write[name] = content
        rel_from_knowledge = "canonical/" + name.removeprefix(CANONICAL_PATH)
        index_entries.append((rel_from_knowledge, title))

    index_path = _check_safe_path(INDEX_PATH, root)
    if index_path.exists():
        current_index = index_path.read_text(encoding="utf-8")
        updated_index = _updated_index_content(current_index, index_entries)
        if updated_index is not None:
            previous[INDEX_PATH] = index_path.read_bytes()
            files_to_write[INDEX_PATH] = updated_index
    else:
        updated_index = _updated_index_content(INITIAL_INDEX_TEMPLATE, index_entries)
        if updated_index is not None:
            previous[INDEX_PATH] = None
            files_to_write[INDEX_PATH] = updated_index

    encoded_files: dict[str, bytes] = {}
    for name, content in files_to_write.items():
        try:
            encoded_files[name] = content.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError(f"정본 파일을 UTF-8로 인코딩할 수 없습니다: {name} ({error})") from error

    paths = list(encoded_files)
    if run_git("rev-parse", "HEAD").decode().strip() != source_sha:
        raise ValueError("검토 중에 현재 커밋이 바뀌어 정본을 갱신할 수 없습니다.")

    existing_or_tracked = [
        name for name in paths if (root / name).exists() or bool(run_git("ls-files", "--", name))
    ]
    if existing_or_tracked and run_git("status", "--porcelain", "-z", "--", *existing_or_tracked):
        raise ValueError("정본 수정 대상에 커밋하지 않은 변경이 있습니다.")

    written = []
    try:
        for name, raw_bytes in encoded_files.items():
            _atomic_write_bytes(root / name, raw_bytes)
            written.append(name)
        run_git("add", "--", *paths)
        run_git(
            "commit", "--only", "-m", "정본 갱신",
            "-m", f"Source-Commit: {source_sha}", "--", *paths,
        )
    except Exception:
        if written and run_git("rev-parse", "HEAD").decode().strip() == source_sha:
            for name in written:
                path = root / name
                old_content = previous[name]
                if old_content is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_write_bytes(path, old_content)
            staged_paths = [
                name for name in written if run_git("diff", "--cached", "--name-only", "--", name)
            ]
            if staged_paths:
                run_git("add", "-A", "--", *staged_paths)
        raise

    canonical_sha = run_git("rev-parse", "HEAD").decode().strip()
    return canonical_sha, reason.strip()
