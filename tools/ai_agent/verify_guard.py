#!/usr/bin/env python3
"""Guards and PR comment helper for the CI agent.
Verifies path allowlist, commit SHA freshness, and PR scope isolation.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import urllib.request

AGENT_COMMITTER_EMAIL = "static-agent@users.noreply.github.com"
TRAILER_SOURCE_HEAD = "Agent-Source-Head-SHA"
TRAILER_BASE_MAIN = "Agent-Base-Main-SHA"
REQ_PREFIX = ".github/business_requirements/"
STICKY_MARKER = "<!-- static-agent-sticky-comment -->"


def is_allowed_agent_path(raw_path: str) -> bool:
    """Return True if raw_path is an allowlisted static test or config path."""
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/"):
        return False
    posix = PurePosixPath(cleaned)
    if ".." in posix.parts:
        return False
    norm = posix.as_posix()

    if norm.startswith(".github/"):
        return False
    if norm.startswith(("models/", "snapshots/", "macros/")) and norm.endswith(".sql"):
        return False
    if norm.startswith("seeds/") and norm.endswith(".csv"):
        return False

    if norm in {"snapshots/_snapshots.yml", "seeds/_seeds.yml"}:
        return True
    if norm.startswith("models/") and norm.endswith(".yml") and posix.name.startswith("_"):
        return True
    if norm.startswith("tests/") and norm.endswith(".sql"):
        return True
    if norm == ".sqlfluff" or (norm.startswith("models/") and posix.name == ".sqlfluff"):
        return True
    if norm in {
        "tools/static_checks/rules_config.yml",
        "tools/static_checks/run_checks.py",
        "tools/static_checks/test_run_checks.py",
    }:
        return True

    return False


def _git(args: list[str], cwd: Path | None = None) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
    )
    return res.stdout.strip()


def extract_patch_paths(patch_text: str) -> list[str]:
    """Extract repository file paths referenced in unified diff headers."""
    paths: set[str] = set()
    for line in patch_text.splitlines():
        if line.startswith(("--- ", "+++ ")):
            target = line[4:].split("\t", 1)[0].strip()
            if target != "/dev/null":
                paths.add(target[2:] if target.startswith(("a/", "b/")) else target)
    return sorted(paths)


def parse_trailers(commit_body: str) -> dict[str, str]:
    trailers: dict[str, str] = {}
    for line in commit_body.splitlines():
        match = re.match(r"^([A-Za-z0-9-]+):\s*(\S+)\s*$", line.strip())
        if match:
            trailers[match.group(1)] = match.group(2)
    return trailers


def _write_github_outputs(values: dict[str, str]) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    for key, val in values.items():
        print(f"{key}={val}")
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as handle:
            for key, val in values.items():
                handle.write(f"{key}={val}\n")


def _format_init_comment(pr_stream: str, head_sha: str, main_sha: str, already_fresh: bool) -> str:
    short_head, short_main = head_sha[:8], main_sha[:8]
    if already_fresh:
        return (
            f"{STICKY_MARKER}\n"
            "### ✅ Static Verification Agent — Updates Applied & Synced\n"
            f"- **Stream:** `{pr_stream}`\n"
            f"- **Verified PR head / `main`:** `{short_head}` / `{short_main}`\n"
            "- **Next step:** Wait for `CI Static Analysis` to finish before final PR review & merge.\n"
        )
    return (
        f"{STICKY_MARKER}\n"
        "### ⏳ Static Verification Agent — Pending QA Sign-Off\n"
        f"- **Detected stream:** `{pr_stream}`\n"
        f"- **Current PR head / `main`:** `{short_head}` / `{short_main}`\n"
        "- **Next step:** Complete Technical / Business QA review first, then click "
        "**Review deployments → Approve** on **`agent-generate`** below to generate static test updates.\n"
    )


def cmd_check_pr_state(
    base_ref: str,
    cwd: Path | None = None,
    comment_out: Path | None = None,
) -> int:
    head_sha = _git(["rev-parse", "HEAD"], cwd=cwd)
    main_sha = _git(["rev-parse", base_ref], cwd=cwd)
    committer_email = _git(["log", "-1", "--format=%ce", "HEAD"], cwd=cwd)
    trailers = parse_trailers(_git(["log", "-1", "--format=%B", "HEAD"], cwd=cwd))

    changed_all = [
        p for p in _git(["diff", "--name-only", f"{base_ref}...HEAD"], cwd=cwd).splitlines() if p
    ]
    pr_stream = (
        "requirement_change"
        if any(p.startswith(REQ_PREFIX) for p in changed_all)
        else "code_change"
    )

    already_fresh = False
    if committer_email == AGENT_COMMITTER_EMAIL:
        try:
            parent_sha = _git(["rev-parse", "HEAD~1"], cwd=cwd)
            head_files = [
                p for p in _git(["diff", "--name-only", "HEAD~1", "HEAD"], cwd=cwd).splitlines() if p
            ]
        except subprocess.CalledProcessError:
            parent_sha, head_files = "", []

        if (
            parent_sha
            and trailers.get(TRAILER_SOURCE_HEAD) == parent_sha
            and trailers.get(TRAILER_BASE_MAIN) == main_sha
            and head_files
            and all(is_allowed_agent_path(p) for p in head_files)
        ):
            already_fresh = True

    if comment_out is not None:
        comment_out.parent.mkdir(parents=True, exist_ok=True)
        comment_out.write_text(
            _format_init_comment(pr_stream, head_sha, main_sha, already_fresh),
            encoding="utf-8",
        )

    _write_github_outputs(
        {
            "head_sha": head_sha,
            "main_sha": main_sha,
            "pr_stream": pr_stream,
            "already_applied_and_fresh": "true" if already_fresh else "false",
            "needs_generation": "false" if already_fresh else "true",
        }
    )
    return 0


def cmd_validate_patch(patch_file: Path) -> int:
    patch_text = patch_file.read_text(encoding="utf-8")
    if not patch_text.strip():
        print("Patch is empty (no-op); allowlist check passed.")
        return 0
    paths = extract_patch_paths(patch_text)
    if not paths:
        print("::error::Non-empty patch contains no file headers.", file=sys.stderr)
        return 1
    forbidden = [p for p in paths if not is_allowed_agent_path(p)]
    if forbidden:
        print(
            f"::error::Agent patch touches forbidden path(s): {', '.join(forbidden)}",
            file=sys.stderr,
        )
        return 1
    print(f"Patch allowlist verified ({len(paths)} file(s)): {', '.join(paths)}")
    return 0


def cmd_validate_apply(
    metadata_file: Path,
    patch_file: Path,
    base_ref: str,
    cwd: Path | None = None,
) -> int:
    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    live_head = _git(["rev-parse", "HEAD"], cwd=cwd)
    live_main = _git(["rev-parse", base_ref], cwd=cwd)

    expected_head = metadata.get("source_head_sha", "")
    expected_main = metadata.get("base_main_sha", "")

    if live_head != expected_head:
        print(
            f"::error::Stale proposal: PR head moved from {expected_head} to {live_head}.",
            file=sys.stderr,
        )
        return 1
    if live_main != expected_main:
        print(
            f"::error::Stale proposal: {base_ref} moved from {expected_main} to {live_main}.",
            file=sys.stderr,
        )
        return 1

    return cmd_validate_patch(patch_file)


def cmd_check_requirements_scope(base_ref: str, cwd: Path | None = None) -> int:
    net_changed = [
        p for p in _git(["diff", "--name-only", f"{base_ref}...HEAD"], cwd=cwd).splitlines() if p
    ]
    if not net_changed:
        print("No changed files detected; scope check passed.")
        return 0

    commits_raw = _git(
        ["log", "--no-merges", "--format=%H%x09%ce", f"{base_ref}..HEAD"], cwd=cwd
    )
    human_files: set[str] = set()
    agent_files: set[str] = set()

    for line in commits_raw.splitlines():
        if not line.strip():
            continue
        sha, email = line.split("\t", 1)
        touched = [
            p
            for p in _git(
                ["diff-tree", "--no-commit-id", "--name-only", "-r", "-m", sha], cwd=cwd
            ).splitlines()
            if p
        ]
        if email.strip() == AGENT_COMMITTER_EMAIL:
            forbidden = [p for p in touched if not is_allowed_agent_path(p)]
            if forbidden:
                print(
                    f"::error::Agent commit {sha[:8]} modified forbidden path(s): {', '.join(forbidden)}",
                    file=sys.stderr,
                )
                return 1
            agent_files.update(touched)
        else:
            human_files.update(touched)

    human_effective = human_files | (set(net_changed) - (human_files | agent_files))
    if any(p.startswith(REQ_PREFIX) for p in net_changed):
        human_outside_req = sorted(p for p in human_effective if not p.startswith(REQ_PREFIX))
        if human_outside_req:
            print(
                f"::error::Human commits in a requirement PR may modify only {REQ_PREFIX}. "
                f"Mixed files: {', '.join(human_outside_req)}",
                file=sys.stderr,
            )
            return 1
        illegal_outside = [
            p for p in net_changed if not p.startswith(REQ_PREFIX) and not is_allowed_agent_path(p)
        ]
        if illegal_outside:
            print(
                f"::error::Non-allowlisted files in requirement PR: {', '.join(illegal_outside)}",
                file=sys.stderr,
            )
            return 1

    print("Scope check passed.")
    return 0


def cmd_upsert_comment(
    pr_number: int,
    body_file: Path,
    *,
    repository: str = "",
    github_token: str = "",
) -> int:
    """Create or update the sticky agent comment on a GitHub pull request."""
    repo_slug = repository or os.environ.get("GITHUB_REPOSITORY", "").strip()
    token = github_token or os.environ.get("GITHUB_TOKEN", "").strip()
    if not repo_slug or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required.", file=sys.stderr)
        return 1

    body = body_file.read_text(encoding="utf-8")
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "static-agents-ci",
        "Content-Type": "application/json",
    }
    list_url = f"https://api.github.com/repos/{repo_slug}/issues/{pr_number}/comments?per_page=100"
    req = urllib.request.Request(list_url, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
        comments = json.loads(resp.read().decode("utf-8"))

    existing_id = next(
        (c["id"] for c in comments if STICKY_MARKER in str(c.get("body") or "")),
        None,
    )
    payload = json.dumps({"body": body}).encode("utf-8")
    if existing_id is not None:
        target_url = f"https://api.github.com/repos/{repo_slug}/issues/comments/{existing_id}"
        method = "PATCH"
    else:
        target_url = f"https://api.github.com/repos/{repo_slug}/issues/{pr_number}/comments"
        method = "POST"

    write_req = urllib.request.Request(target_url, data=payload, headers=headers, method=method)
    with urllib.request.urlopen(write_req, timeout=15):  # noqa: S310
        pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_state = sub.add_parser("check-pr-state")
    p_state.add_argument("--base-ref", default="origin/main")
    p_state.add_argument("--comment-out", type=Path, default=None)

    p_patch = sub.add_parser("validate-patch")
    p_patch.add_argument("--patch", type=Path, required=True)

    p_apply = sub.add_parser("validate-apply")
    p_apply.add_argument("--metadata", type=Path, required=True)
    p_apply.add_argument("--patch", type=Path, required=True)
    p_apply.add_argument("--base-ref", default="origin/main")

    p_scope = sub.add_parser("check-requirements-scope")
    p_scope.add_argument("--base-ref", default="origin/main")

    p_comment = sub.add_parser("upsert-comment")
    p_comment.add_argument("--pr-number", type=int, required=True)
    p_comment.add_argument("--body-file", type=Path, required=True)

    args = parser.parse_args()
    if args.command == "check-pr-state":
        return cmd_check_pr_state(args.base_ref, comment_out=args.comment_out)
    if args.command == "validate-patch":
        return cmd_validate_patch(args.patch)
    if args.command == "validate-apply":
        return cmd_validate_apply(args.metadata, args.patch, args.base_ref)
    if args.command == "check-requirements-scope":
        return cmd_check_requirements_scope(args.base_ref)
    if args.command == "upsert-comment":
        return cmd_upsert_comment(args.pr_number, args.body_file)
    return 1


if __name__ == "__main__":
    sys.exit(main())
