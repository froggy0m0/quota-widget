"""Push one work branch and find or create its PR after Git succeeds."""

import argparse
import re
import subprocess
import sys
sys.dont_write_bytecode = True  # 대상 저장소에 __pycache__ 생성을 막는다.

from open_pr import check_pr


def push_and_check(remote: str, branch: str) -> int:
    ref = f"refs/heads/{branch}"
    try:
        subprocess.run(["git", "check-ref-format", ref], check=True)
        urls = subprocess.check_output(
            ["git", "remote", "get-url", "--push", "--all", "--", remote], text=True,
        ).splitlines()
        match = re.fullmatch(
            r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
            r"([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?",
            urls[0] if len(urls) == 1 else "",
        )
        if not match:
            print("[push] GitHub.com 저장소 한 곳을 가리키는 push 원격을 지정해 주세요.", file=sys.stderr)
            return 1

        config_command = ["git", "config", "--local", "--get", f"branch.{branch}.canvasTracePrBase"]
        config = subprocess.run(config_command, capture_output=True, text=True)
        if config.returncode not in (0, 1):
            print("[push] 로컬 Git 설정에서 PR 대상을 읽을 수 없습니다.", file=sys.stderr)
            return 1
        target = config.stdout.rstrip("\n") if config.returncode == 0 else "main"
        subprocess.run(["git", "check-ref-format", f"refs/heads/{target}"], check=True)

        commit = subprocess.check_output(["git", "rev-parse", "--verify", ref], text=True).strip()
        result = subprocess.run(["git", "push", "--", remote, f"{ref}:{ref}"])
        if result.returncode:
            return result.returncode

        current = subprocess.run(config_command, capture_output=True, text=True)
        if (current.returncode, current.stdout) != (config.returncode, config.stdout):
            print("[PR] push는 성공했지만 PR 대상 설정이 바뀌어 조회를 중단합니다.", file=sys.stderr)
            return 1
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"[push] 작업 브랜치를 처리할 수 없습니다: {error}", file=sys.stderr)
        return 1

    return check_pr(match[1], branch, target, commit=commit)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--branch", required=True, help="Local work branch to push")
    args = parser.parse_args()
    return push_and_check(args.remote, args.branch)


if __name__ == "__main__":
    sys.exit(main())
