"""Find or create a GitHub PR after a successful push."""

import argparse
import html
import json
import re
import shlex
import subprocess
from pathlib import Path
from urllib.parse import quote
import sys
sys.dont_write_bytecode = True  # 대상 저장소에 __pycache__ 생성을 막는다.

DRAFT_REQUIRED = 2
REVIEW_NEXT_STEP = "[PR] 다음 단계: canvas-trace/WORKFLOW.md의 PR 교차검토와 병합 절차를 수행하세요."
LOCAL_FILE_URI_RE = re.compile(r"(?<![A-Za-z0-9+.-])file://", re.IGNORECASE)
LOCAL_ABS_PATH_RE = re.compile(r"^(?:/(?!/)|[A-Za-z]:[/\\]|\\\\)")
WINDOWS_PATH_RE = re.compile(r"^(?:[A-Za-z]:[/\\]|\\\\)")
FENCE_OPEN_RE = re.compile(r"^(?:[ \t]*>[ \t]*)*[ \t]*(`{3,}|~{3,})(.*)$")
MARKDOWN_LINK_RE = re.compile(
    r"\[(?:\\.|[^\[\]]|\[(?:\\.|[^\]])*\])*\]\([ \t\r\n]*(?:<([^>\n]+)>|([^)\s]+))"
)
REF_LINK_DEF_RE = re.compile(
    r"^[ \t]*\[(?:\\.|[^\]\n])+\]:(?:[ \t]*\r?\n[ \t]*|[ \t]*)(?:<([^>\n]+)>|(\S+))",
    re.MULTILINE,
)
HTML_ATTR_LINK_RE = re.compile(
    r"\b(?:href|src)[ \t]*=[ \t]*(?:\"([^\"]+)\"|'([^']+)'|([^\s>]+))",
    re.IGNORECASE,
)
AUTOLINK_RE = re.compile(r"<([^\s<>]+)>")
INLINE_SPAN_BREAK_RE = re.compile(
    r"\r?\n(?:[ \t]*\r?\n|[ \t]*(?:#{1,6}(?:[ \t]|$)|>|[-*+][ \t]|\d+[.)][ \t]|`{3,}|~{3,}|(?:[-*_][ \t]*){3,}(?:\r?\n|$)|={1,}[ \t]*(?:\r?\n|$)))"
)


def _strip_markdown_code(text: str, *, allow_fences: bool = True) -> str:
    """Remove closed Markdown code fences and single-block inline code spans."""
    lines = text.splitlines(keepends=True)
    kept_lines: list[str] = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if allow_fences and (match := FENCE_OPEN_RE.match(line.rstrip("\r\n"))):
            fence, info = match.groups()
            if fence[0] == "~" or "`" not in info:
                close_re = re.compile(rf"^(?:[ \t]*>[ \t]*)*[ \t]*{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$")
                end = idx + 1
                while end < len(lines) and not close_re.match(lines[end].rstrip("\r\n")):
                    end += 1
                if end < len(lines):
                    kept_lines.append("\n")  # Keep paragraph separation across removed fences.
                    idx = end + 1
                    continue
        kept_lines.append(line)
        idx += 1

    plain = "".join(kept_lines)
    out: list[str] = []
    pos = 0
    while pos < len(plain):
        if plain[pos] == "\\" and pos + 1 < len(plain):
            out.append(plain[pos : pos + 2])
            pos += 2
        elif plain[pos] == "`":
            tick_end = pos
            while tick_end < len(plain) and plain[tick_end] == "`":
                tick_end += 1
            ticks = plain[pos:tick_end]
            # Inline code spans cannot cross blank lines or new block boundaries.
            break_match = INLINE_SPAN_BREAK_RE.search(plain, tick_end)
            block_end = break_match.start() if break_match else len(plain)
            search = tick_end
            close = -1
            while (candidate := plain.find(ticks, search, block_end)) != -1:
                after = candidate + len(ticks)
                before_tick = candidate > 0 and plain[candidate - 1] == "`"
                after_tick = after < len(plain) and plain[after] == "`"
                if not before_tick and not after_tick:
                    close = candidate
                    break
                search = candidate + 1
            if close != -1:
                pos = close + len(ticks)
                continue
            out.append(ticks)
            pos = tick_end
        else:
            out.append(plain[pos])
            pos += 1
    return "".join(out)


def _is_local_target(target: str) -> bool:
    decoded = html.unescape(target).strip()
    return bool(LOCAL_FILE_URI_RE.search(decoded) or LOCAL_ABS_PATH_RE.match(decoded))


def _contains_local_link(text: str, *, allow_fences: bool = True) -> bool:
    stripped = _strip_markdown_code(text, allow_fences=allow_fences)
    if LOCAL_FILE_URI_RE.search(html.unescape(stripped)):
        return True
    for pattern in (MARKDOWN_LINK_RE, REF_LINK_DEF_RE, HTML_ATTR_LINK_RE):
        for match in pattern.finditer(stripped):
            target = next(group for group in match.groups() if group is not None)
            if _is_local_target(target):
                return True
    for match in AUTOLINK_RE.finditer(stripped):
        decoded = html.unescape(match.group(1)).strip()
        if LOCAL_FILE_URI_RE.search(decoded) or WINDOWS_PATH_RE.match(decoded):
            return True
    return False


def validate_pr_text(title: str, body: str) -> None:
    """Reject local file URIs or local absolute path links in PR title or body."""
    if _contains_local_link(title, allow_fences=False) or _contains_local_link(body):
        raise ValueError(
            "PR 제목이나 본문에 로컬 파일 경로(file:// 또는 PC 절대 경로 링크)가 포함되어 있습니다. "
            "GitHub URL이나 저장소 상대 경로로 바꿔 주세요."
        )


def gh_api(endpoint: str, *args: str, payload: dict | None = None) -> object:
    method = "GET" if payload is None else "POST"
    return json.loads(subprocess.check_output(
        ["gh", "api", "--hostname", "github.com", "--method", method, endpoint, *args],
        input=None if payload is None else json.dumps(payload),
        text=True, stderr=subprocess.PIPE, timeout=30,
    ))


def create_pr(repository: str, branch: str, target: str, commit: str, *, title: str, body: str) -> str:
    validate_pr_text(title, body)
    endpoint = f"repos/{repository}"
    work_ref = f"{endpoint}/git/ref/heads/{quote(branch, safe='/')}"
    target_ref = f"{endpoint}/git/ref/heads/{quote(target, safe='/')}"
    target_commit = gh_api(target_ref)["object"]["sha"]
    if not isinstance(target_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", target_commit):
        raise ValueError("원격 대상 브랜치의 커밋 SHA가 올바르지 않습니다.")
    if gh_api(work_ref)["object"]["sha"] != commit:
        raise ValueError("원격 작업 브랜치가 지정한 커밋을 가리키지 않습니다.")
    pr = gh_api(f"{endpoint}/pulls", "--input", "-", payload={
        "head": branch, "base": target, "title": title, "body": body, "draft": False,
    })
    return pr["html_url"]


def check_pr(
    repository: str, branch: str, target: str, *,
    commit: str | None = None, title: str | None = None, body: str | None = None,
) -> int:
    if title is not None or body is not None:
        if commit is None or not (title and title.strip() and body and body.strip()):
            print("[PR] 초안을 제출하려면 커밋 SHA와 비어 있지 않은 제목·본문이 모두 필요합니다.", file=sys.stderr)
            return 1
        try:
            validate_pr_text(title, body)
        except ValueError as error:
            print(f"[PR] {error}", file=sys.stderr)
            return 1
    owner = repository.split("/", 1)[0]
    try:
        pulls = gh_api(
            f"repos/{repository}/pulls", "-f", "state=open",
            "-f", f"head={owner}:{branch}", "-F", "per_page=2",
        )
        if not isinstance(pulls, list):
            raise ValueError("expected a list")
        matches = [
            (pr["base"]["ref"], pr["html_url"])
            for pr in pulls
            if pr["head"]["repo"]["full_name"].casefold() == repository.casefold()
            and pr["head"]["ref"] == branch
        ]
        if any(not isinstance(base, str) or not isinstance(url, str) for base, url in matches):
            raise ValueError("expected PR target and URL")
    except subprocess.CalledProcessError as error:
        print(f"[PR] 조회 실패 ({branch}): {(error.stderr or '').strip() or error.returncode}", file=sys.stderr)
        return 1
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"[PR] 조회 결과를 확인할 수 없습니다 ({branch}): {error}", file=sys.stderr)
        return 1

    if len(matches) != len(pulls) or len(matches) > 1:
        print(f"[PR] 열린 PR을 하나로 확정할 수 없습니다 ({branch}).", file=sys.stderr)
        return 1
    if not matches:
        if commit is None:
            print(f"[PR] 열린 PR이 없습니다 ({branch}).")
            return 0
        if title is None or body is None:
            command = shlex.join([
                sys.executable, str(Path(__file__).resolve()), f"--repo={repository}",
                f"--branch={branch}", f"--target={target}", f"--commit={commit}",
                "--title=PR 제목", "--body-file=pr-body.md",
            ])
            print(f"[PR] DRAFT_REQUIRED repo={repository} branch={branch} target={target} commit={commit}")
            print("메인 Gemini 세션에서 지정된 커밋을 기준으로 제목과 본문을 작성한 뒤 제출하세요.")
            print(command)
            return DRAFT_REQUIRED
        try:
            url = create_pr(repository, branch, target, commit, title=title, body=body)
        except subprocess.CalledProcessError as error:
            print(f"[PR] 생성 실패 ({branch}): {(error.stderr or '').strip() or error}", file=sys.stderr)
            return 1
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"[PR] 생성 실패 ({branch}): {error}", file=sys.stderr)
            return 1
        print(f"[PR] 신규 PR: {url}")
        print(REVIEW_NEXT_STEP)
        return 0

    base, url = matches[0]
    if base != target:
        print(f"[PR] 대상 불일치 ({branch}): 검증 대상 '{target}', 기존 PR 대상 '{base}'. {url}", file=sys.stderr)
        return 1

    print(f"[PR] 기존 PR: {url}")
    print(REVIEW_NEXT_STEP)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="GitHub repository as OWNER/REPO")
    parser.add_argument("--branch", required=True, help="Pushed branch in that repository")
    parser.add_argument("--target", required=True, help="Target branch used by pre-push")
    parser.add_argument("--commit", help="Verified pushed commit SHA. Omit to only check for an open PR.")
    parser.add_argument("--title", help="PR title written by the main agent.")
    parser.add_argument("--body-file", help="UTF-8 PR body file, or - to read from stdin.")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", args.repo) or args.repo.endswith(("/.", "/..")):
        parser.error("--repo must be OWNER/REPO")
    if args.commit is not None and not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args.commit):
        parser.error("--commit must be a full commit SHA")
    try:
        body = None
        if args.body_file is not None:
            body = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text(encoding="utf-8")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"[PR] 초안 본문을 읽을 수 없습니다: {error}", file=sys.stderr)
        return 1
    return check_pr(args.repo, args.branch, args.target, commit=args.commit, title=args.title, body=body)


if __name__ == "__main__":
    sys.exit(main())
