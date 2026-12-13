#!/usr/bin/env python3
"""MVP shell stub generator for testing GitHub Environment approval buttons end-to-end.

Modes controlled via optional tags in PR title or body:
- Default: updates a harmless verification watermark comment in tools/static_checks/rules_config.yml.
- [agent:noop]: simulates 'no static test changes required' (skips Button 2).
- [agent:test-forbidden]: emits a patch targeting models/staging/stg_07_shop__orders.sql to verify guard rejection.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

WATERMARK_PREFIX = "# static-agent-mvp-watermark:"


def _git_diff(repo_root: Path) -> str:
    res = subprocess.run(
        ["git", "diff", "--binary"],
        cwd=repo_root,
        check=True,
        text=True,
        capture_output=True,
    )
    return res.stdout


def _restore_file(repo_root: Path, rel_path: str) -> None:
    subprocess.run(
        ["git", "checkout", "--", rel_path],
        cwd=repo_root,
        check=True,
        text=True,
        capture_output=True,
    )


def _write_github_output(key: str, val: str) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with Path(out).open("a", encoding="utf-8") as handle:
            handle.write(f"{key}={val}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--pr-number", required=True)
    parser.add_argument("--pr-stream", required=True)
    parser.add_argument("--source-head-sha", required=True)
    parser.add_argument("--base-main-sha", required=True)
    parser.add_argument("--pr-text", default="")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    out_dir: Path = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    patch_path = out_dir / "changes.patch"
    meta_path = out_dir / "metadata.json"
    comment_path = out_dir / "preview_comment.md"

    tag_text = args.pr_text.lower()
    short_head = args.source_head_sha[:8]
    short_main = args.base_main_sha[:8]

    if "[agent:noop]" in tag_text:
        patch_path.write_text("", encoding="utf-8")
        metadata = {
            "pr_number": int(args.pr_number),
            "pr_stream": args.pr_stream,
            "source_head_sha": args.source_head_sha,
            "base_main_sha": args.base_main_sha,
            "has_changes": False,
            "touched_files": [],
        }
        meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        comment_path.write_text(
            "<!-- static-agent-sticky-comment -->\n"
            "### ✅ Static Verification Agent — No Test Updates Required\n"
            f"- **Detected stream:** `{args.pr_stream}`\n"
            f"- **Verified PR head / `main`:** `{short_head}` / `{short_main}`\n"
            "- **Result:** Existing static rules and tests already cover this change (`no-op`).\n",
            encoding="utf-8",
        )
        _write_github_output("has_changes", "false")
        return 0

    if "[agent:test-forbidden]" in tag_text:
        target_rel = "models/staging/stg_07_shop__orders.sql"
    else:
        target_rel = "tools/static_checks/rules_config.yml"

    target_file = args.repo_root / target_rel
    original = target_file.read_text(encoding="utf-8")
    watermark_line = (
        f"{WATERMARK_PREFIX} pr={args.pr_number} stream={args.pr_stream} "
        f"head={short_head} main={short_main}"
    )

    lines = [ln for ln in original.splitlines() if not ln.startswith(WATERMARK_PREFIX)]
    updated = "\n".join([lines[0], watermark_line, *lines[1:]]) + "\n"
    target_file.write_text(updated, encoding="utf-8")

    try:
        patch_text = _git_diff(args.repo_root)
    finally:
        _restore_file(args.repo_root, target_rel)

    patch_path.write_text(patch_text, encoding="utf-8")
    metadata = {
        "pr_number": int(args.pr_number),
        "pr_stream": args.pr_stream,
        "source_head_sha": args.source_head_sha,
        "base_main_sha": args.base_main_sha,
        "has_changes": True,
        "touched_files": [target_rel],
    }
    meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")

    comment_md = (
        "<!-- static-agent-sticky-comment -->\n"
        "### 🔍 Static Verification Agent — Proposed Test/Rule Updates (Awaiting Approval)\n"
        f"- **Detected stream:** `{args.pr_stream}`\n"
        f"- **Bound to PR head / `main`:** `{short_head}` / `{short_main}`\n"
        f"- **Touched static-test files:** `{target_rel}`\n\n"
        "Review the diff preview below, then click **Review deployments → Approve** on **`agent-apply`** "
        "to commit these updates onto the PR branch (any new PR commit or `main` update automatically invalidates this proposal):\n\n"
        f"```diff\n{patch_text.strip()}\n```\n"
    )
    comment_path.write_text(comment_md, encoding="utf-8")
    _write_github_output("has_changes", "true")
    return 0


if __name__ == "__main__":
    sys.exit(main())
