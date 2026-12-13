"""Resolve the comparison start for a Git pre-push update."""

import subprocess


class PushRangeError(Exception):
    """The comparison range could not be resolved."""


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def comparison_start(
    local_ref: str, local_sha: str, remote: str, target_tips: dict[str, str]
) -> str:
    if not local_ref.startswith("refs/heads/"):
        raise PushRangeError("push 대상의 로컬 작업 브랜치를 확인할 수 없습니다.")

    branch = local_ref.removeprefix("refs/heads/")
    config = git("config", "--local", "--get", f"branch.{branch}.canvasTracePrBase")
    if config.returncode not in (0, 1):
        raise PushRangeError("로컬 Git 설정에서 PR 대상 브랜치를 읽을 수 없습니다.")
    target = config.stdout.rstrip("\n") if config.returncode == 0 else "main"
    target_ref = f"refs/heads/{target}"
    if not target or git("check-ref-format", target_ref).returncode:
        raise PushRangeError(f"PR 대상 브랜치 '{target}'의 로컬 Git 설정을 확인해 주세요.")

    if target_ref not in target_tips:
        result = git("ls-remote", "--exit-code", "--heads", "--", remote, target_ref)
        if result.returncode == 2:
            if git("show-ref", "--verify", "--quiet", target_ref).returncode == 0:
                raise PushRangeError(
                    f"PR 대상 브랜치 '{target}'가 로컬에만 있습니다. "
                    "대상 브랜치를 먼저 원격에 올린 뒤 다시 push하세요."
                )
            raise PushRangeError(
                f"PR 대상 브랜치 '{target}'를 찾을 수 없어 검증을 중단합니다. "
                "로컬 Git 설정을 확인해 주세요."
            )
        if result.returncode:
            raise PushRangeError(f"원격에서 PR 대상 브랜치 '{target}'를 조회하지 못했습니다.")
        for line in result.stdout.splitlines():
            sha, separator, ref = line.partition("\t")
            if separator and ref == target_ref:
                target_tips[target_ref] = sha
                break
        else:
            raise PushRangeError(f"원격에서 PR 대상 브랜치 '{target}'의 끝 커밋을 확인하지 못했습니다.")

    target_sha = target_tips[target_ref]
    if git("cat-file", "-t", target_sha).stdout.strip() != "commit":
        raise PushRangeError(
            f"PR 대상 브랜치 '{target}'의 커밋 {target_sha}가 로컬에 없습니다. "
            "커밋을 가져온 뒤 다시 push하세요."
        )

    bases = git("merge-base", "--all", target_sha, local_sha)
    commits = bases.stdout.splitlines()
    if bases.returncode or len(commits) != 1:
        raise PushRangeError(f"PR 대상 브랜치 '{target}'와 비교할 공통 조상을 하나로 정할 수 없습니다.")
    return commits[0]
