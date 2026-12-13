#!/usr/bin/env python3
"""Deterministic path-allowlist, SHA-freshness, and PR-scope guards for the CI agent."""

from __future__ import annotations

import argparse
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

AGENT_COMMITTER_EMAIL = "static-agent@users.noreply.github.com"
TRAILER_SOURCE_HEAD = "Agent-Source-Head-SHA"
TRAILER_BASE_MAIN = "Agent-Base-Main-SHA"
REQ_PREFIX = ".github/business_requirements/"


def is_allowed_agent_path(raw_path: str) -> bool:
    """Return True iff raw_path is an allowed static-test or static-rule artifact."""
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/"):
        return False
    posix = PurePosixPath(cleaned)
    if ".." in posix.parts:
        return False
    norm = posix.as_posix()

    # Explicitly block all dbt transformation SQL, macros, seed CSVs, and .github files
    if norm.startswith(".github/"):
        return False
    if norm.startswith(("models/", "snapshots/", "macros/")) and norm.endswith(".sql"):
        return False
    if norm.startswith("seeds/") and norm.endswith(".csv"):
        return False

    # 1. dbt metadata & generic test YAML schemas (_*.yml only)
    if norm in {"snapshots/_snapshots.yml", "seeds/_seeds.yml"}:
        return True
    if norm.startswith("models/") and norm.endswith(".yml") and posix.name.startswith("_"):
        return True

    # 2. dbt singular data-test assertions under tests/
    if norm.startswith("tests/") and norm.endswith(".sql"):
        return True

    # 3. SQLFluff configuration files (root or model subdirectories)
    if norm == ".sqlfluff" or (norm.startswith("models/") and posix.name == ".sqlfluff"):
        return True

    # 4. Custom static checker rules & validator module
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
    """Extract all source/target repository paths referenced in a unified diff."""
    paths: set[str] = set()
    for line in patch_text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            if len(parts) >= 4:
                for token in (parts[2], parts[3]):
                    if token.startswith(("a/", "b/")):
                        paths.add(token[2:])
        elif line.startswith(("--- ", "+++ ")):
            target = line[4:].split("\t", 1)[0].strip()
            if target != "/dev/null":
                if target.startswith(("a/", "b/")):
                    target = target[2:]
                paths.add(target)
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


def cmd_check_pr_state(base_ref: str, cwd: Path | None = None) -> int:
    head_sha = _git(["rev-parse", "HEAD"], cwd=cwd)
    main_sha = _git(["rev-parse", base_ref], cwd=cwd)
    committer_email = _git(["log", "-1", "--format=%ce", "HEAD"], cwd=cwd)
    commit_body = _git(["log", "-1", "--format=%B", "HEAD"], cwd=cwd)
    trailers = parse_trailers(commit_body)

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
                p
                for p in _git(["diff", "--name-only", "HEAD~1", "HEAD"], cwd=cwd).splitlines()
                if p
            ]
        except subprocess.CalledProcessError:
            parent_sha = ""
            head_files = []

        if (
            parent_sha
            and trailers.get(TRAILER_SOURCE_HEAD) == parent_sha
            and trailers.get(TRAILER_BASE_MAIN) == main_sha
            and head_files
            and all(is_allowed_agent_path(p) for p in head_files)
        ):
            already_fresh = True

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
        print("::error::Non-empty patch contains no recognizable file headers.", file=sys.stderr)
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


def cmd_validate_apply(metadata_file: Path, patch_file: Path, base_ref: str, cwd: Path | None = None) -> int:
    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    live_head = _git(["rev-parse", "HEAD"], cwd=cwd)
    live_main = _git(["rev-parse", base_ref], cwd=cwd)

    expected_head = metadata.get("source_head_sha", "")
    expected_main = metadata.get("base_main_sha", "")

    if live_head != expected_head:
        print(
            f"::error::Stale agent proposal: PR head moved from {expected_head} to {live_head}.",
            file=sys.stderr,
        )
        return 1
    if live_main != expected_main:
        print(
            f"::error::Stale agent proposal: target branch {base_ref} moved from {expected_main} to {live_main}.",
            file=sys.stderr,
        )
        return 1

    meta_files = metadata.get("touched_files", [])
    forbidden_meta = [p for p in meta_files if not is_allowed_agent_path(p)]
    if forbidden_meta:
        print(
            f"::error::Metadata lists forbidden path(s): {', '.join(forbidden_meta)}",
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

    # Guard against unattributed changes hidden inside merge commits
    unaccounted = set(net_changed) - (human_files | agent_files)
    human_effective = human_files | unaccounted

    has_req = any(p.startswith(REQ_PREFIX) for p in net_changed)
    if has_req:
        human_outside_req = sorted(p for p in human_effective if not p.startswith(REQ_PREFIX))
        if human_outside_req:
            print(
                "::error::Human commits in a requirement PR may modify only "
                f"{REQ_PREFIX}. Mixed files detected: {', '.join(human_outside_req)}",
                file=sys.stderr,
            )
            return 1
        net_outside_req = [p for p in net_changed if not p.startswith(REQ_PREFIX)]
        illegal_outside = [p for p in net_outside_req if not is_allowed_agent_path(p)]
        if illegal_outside:
            print(
                f"::error::Non-allowlisted files present in requirement PR: {', '.join(illegal_outside)}",
                file=sys.stderr,
            )
            return 1

    print("Scope check passed.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_state = sub.add_parser("check-pr-state")
    p_state.add_argument("--base-ref", default="origin/main")

    p_patch = sub.add_parser("validate-patch")
    p_patch.add_argument("--patch", type=Path, required=True)

    p_apply = sub.add_parser("validate-apply")
    p_apply.add_argument("--metadata", type=Path, required=True)
    p_apply.add_argument("--patch", type=Path, required=True)
    p_apply.add_argument("--base-ref", default="origin/main")

    p_scope = sub.add_parser("check-requirements-scope")
    p_scope.add_argument("--base-ref", default="origin/main")

    args = parser.parse_args()
    if args.command == "check-pr-state":
        return cmd_check_pr_state(args.base_ref)
    if args.command == "validate-patch":
        return cmd_validate_patch(args.patch)
    if args.command == "validate-apply":
        return cmd_validate_apply(args.metadata, args.patch, args.base_ref)
    if args.command == "check-requirements-scope":
        return cmd_check_requirements_scope(args.base_ref)
    return 1


if __name__ == "__main__":
    sys.exit(main())
