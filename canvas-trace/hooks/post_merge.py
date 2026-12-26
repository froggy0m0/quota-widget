"""Review a newly created merge commit after a non-squash, non-fast-forward merge."""

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from cli_gemini import run_prompt
from post_commit import REVIEW_TIMEOUT_SECONDS, process_commit


def _is_fast_forward_reflog(head_sha: str) -> bool:
    result = subprocess.run(
        ["git", "log", "-g", "-1", "--format=%H%x00%gs", "HEAD"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or "\0" not in result.stdout:
        return False
    logged_sha, subject = result.stdout.rstrip("\n").split("\0", 1)
    return logged_sha == head_sha and subject.endswith(": Fast-forward")


def merge_commit_to_review(squash_flag: str) -> str | None:
    if squash_flag == "1":
        return None
    line = subprocess.check_output(
        ["git", "rev-list", "--parents", "-n", "1", "HEAD"],
        text=True,
    ).strip()
    parts = line.split()
    if len(parts) < 3:
        return None
    head_sha, first_parent = parts[0], parts[1]
    orig = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "ORIG_HEAD^{commit}"],
        capture_output=True,
        text=True,
    )
    if orig.returncode != 0 or orig.stdout.strip() != first_parent:
        return None
    if _is_fast_forward_reflog(head_sha):
        return None
    merge_msg = subprocess.check_output(
        ["git", "rev-parse", "--git-path", "MERGE_MSG"],
        text=True,
    ).strip()
    if not Path(merge_msg).is_file():
        return None
    return head_sha


def main(
    argv: list[str] | None = None,
    *,
    run_cli: Callable[..., str] = run_prompt,
    timeout: float = REVIEW_TIMEOUT_SECONDS,
) -> int:
    args = sys.argv[1:] if argv is None else argv
    squash_flag = args[0] if args else "0"
    commit_sha = merge_commit_to_review(squash_flag)
    if commit_sha is None:
        return 0
    return process_commit(
        commit_sha,
        skip_completed=True,
        source_label="post-merge",
        run_cli=run_cli,
        timeout=timeout,
    )


if __name__ == "__main__":
    raise SystemExit(main())
