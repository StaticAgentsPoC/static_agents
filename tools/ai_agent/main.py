#!/usr/bin/env python3
"""CLI entrypoint running Classifier -> Rule Generator -> Verifier (up to K attempts)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agents import ClassifierAgent, RetryFeedback, RuleGeneratorAgent, VerificationOutcome, VerifierAgent
from context_builder import build_agent_context
from llm_client import GeminiLLMClient, LLMConfig
from schemas import ClassificationResult, FilePatchSet
from verify_guard import STICKY_MARKER


def _write_github_output(key: str, val: str) -> None:
    out_path = os.environ.get("GITHUB_OUTPUT")
    if out_path:
        with Path(out_path).open("a", encoding="utf-8") as handle:
            handle.write(f"{key}={val}\n")


def _stats_dict(llm: GeminiLLMClient) -> dict[str, Any]:
    return {
        "model": llm.config.model,
        "total_requests": llm.stats.total_requests,
        "retry_attempts": llm.stats.retry_attempts,
        "prompt_tokens": llm.stats.prompt_tokens,
        "output_tokens": llm.stats.output_tokens,
        "tool_calls_count": len(llm.stats.tool_calls),
    }


def _format_noop_comment(
    classification: ClassificationResult,
    short_head: str,
    short_main: str,
) -> str:
    rules = ", ".join(f"`{r}`" for r in classification.impacted_rule_ids) or "none"
    return (
        f"{STICKY_MARKER}\n"
        "### Static Verification Agent: No Test Updates Required\n"
        f"- **Stream:** `{classification.pr_stream}`\n"
        f"- **Verified PR head / `main`:** `{short_head}` / `{short_main}`\n"
        f"- **Evaluated rules:** {rules}\n"
        f"- **Assessment:** {classification.rationale}\n"
    )


def _format_proposal_comment(
    classification: ClassificationResult,
    patch_set: FilePatchSet,
    outcome: VerificationOutcome,
    short_head: str,
    short_main: str,
) -> str:
    rules = ", ".join(f"`{r}`" for r in classification.impacted_rule_ids) or "see summary"
    files = ", ".join(f"`{p}`" for p in outcome.touched_files)
    return (
        f"{STICKY_MARKER}\n"
        "### Static Verification Agent: Proposed Test/Rule Updates (Awaiting Approval)\n"
        f"- **Stream:** `{classification.pr_stream}`\n"
        f"- **Bound to PR head / `main`:** `{short_head}` / `{short_main}`\n"
        f"- **Impacted rules:** {rules}\n"
        f"- **Touched files:** {files}\n\n"
        f"#### Summary of Changes\n{patch_set.summary_markdown.strip()}\n\n"
        "Review the diff below, then click **Review deployments -> Approve** on **`agent-apply`** "
        "to commit these updates onto the PR branch:\n\n"
        f"```diff\n{outcome.unified_diff.strip()}\n```\n"
    )


def _format_failure_comment(
    classification: ClassificationResult,
    last_outcome: VerificationOutcome,
    max_attempts: int,
    short_head: str,
    short_main: str,
) -> str:
    return (
        f"{STICKY_MARKER}\n"
        "### Static Verification Agent: Verification Failed\n"
        f"- **Stream:** `{classification.pr_stream}`\n"
        f"- **PR head / `main`:** `{short_head}` / `{short_main}`\n"
        f"- **Failed stage (after {max_attempts} attempt(s)):** `{last_outcome.stage}`\n"
        f"- **Classifier assessment:** {classification.rationale}\n\n"
        "#### Verification Diagnostics\n"
        f"```\n{last_outcome.diagnostics.strip()[:3000]}\n```\n"
    )


def run_pipeline(
    *,
    repo_root: Path,
    base_ref: str,
    pr_number: int,
    source_head_sha: str,
    base_main_sha: str,
    output_dir: Path,
    max_attempts: int = 3,
    llm: GeminiLLMClient | None = None,
    skills_root: Path | None = None,
    run_cli_tools: bool = True,
) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    patch_path = output_dir / "changes.patch"
    meta_path = output_dir / "metadata.json"
    comment_path = output_dir / "preview_comment.md"

    client = llm or GeminiLLMClient(LLMConfig.from_env())
    bundle = build_agent_context(
        repo_root,
        base_ref=base_ref,
        pr_number=pr_number,
        skills_root=skills_root,
        run_dbt_parse_if_missing=run_cli_tools,
    )

    classifier = ClassifierAgent(client, skills_root=skills_root)
    classification = classifier.classify(bundle)

    short_head = source_head_sha[:8]
    short_main = base_main_sha[:8]

    if not classification.needs_changes:
        patch_path.write_text("", encoding="utf-8")
        metadata = {
            "pr_number": pr_number,
            "pr_stream": classification.pr_stream,
            "source_head_sha": source_head_sha,
            "base_main_sha": base_main_sha,
            "has_changes": False,
            "verification_passed": True,
            "failed_stage": None,
            "touched_files": [],
            "impacted_rule_ids": classification.impacted_rule_ids,
            "selected_skills": [],
            "attempts_used": 0,
            "llm_stats": _stats_dict(client),
        }
        meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        comment_path.write_text(
            _format_noop_comment(classification, short_head, short_main),
            encoding="utf-8",
        )
        _write_github_output("has_changes", "false")
        return 0

    generator = RuleGeneratorAgent(client, repo_root, skills_root=skills_root)
    verifier = VerifierAgent(
        client,
        repo_root,
        skills_root=skills_root,
        run_cli_tools=run_cli_tools,
    )

    retries: list[RetryFeedback] = []
    last_outcome: VerificationOutcome | None = None

    for attempt in range(1, max_attempts + 1):
        patch_set = generator.generate(bundle, classification, retries=retries)
        outcome = verifier.verify(bundle, classification, patch_set)
        if outcome.passed:
            patch_path.write_text(outcome.unified_diff, encoding="utf-8")
            metadata = {
                "pr_number": pr_number,
                "pr_stream": classification.pr_stream,
                "source_head_sha": source_head_sha,
                "base_main_sha": base_main_sha,
                "has_changes": True,
                "verification_passed": True,
                "failed_stage": None,
                "touched_files": outcome.touched_files,
                "impacted_rule_ids": classification.impacted_rule_ids,
                "selected_skills": classification.selected_skills,
                "attempts_used": attempt,
                "llm_stats": _stats_dict(client),
            }
            meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            comment_path.write_text(
                _format_proposal_comment(
                    classification,
                    patch_set,
                    outcome,
                    short_head,
                    short_main,
                ),
                encoding="utf-8",
            )
            _write_github_output("has_changes", "true")
            return 0

        last_outcome = outcome
        retries.append(
            RetryFeedback(
                attempt=attempt,
                stage=outcome.stage,
                diagnostics=outcome.diagnostics,
                previous_diff=outcome.unified_diff,
            )
        )

    assert last_outcome is not None
    patch_path.write_text("", encoding="utf-8")
    metadata = {
        "pr_number": pr_number,
        "pr_stream": classification.pr_stream,
        "source_head_sha": source_head_sha,
        "base_main_sha": base_main_sha,
        "has_changes": False,
        "verification_passed": False,
        "failed_stage": last_outcome.stage,
        "touched_files": last_outcome.touched_files,
        "impacted_rule_ids": classification.impacted_rule_ids,
        "selected_skills": classification.selected_skills,
        "attempts_used": max_attempts,
        "llm_stats": _stats_dict(client),
    }
    meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    comment_path.write_text(
        _format_failure_comment(
            classification,
            last_outcome,
            max_attempts,
            short_head,
            short_main,
        ),
        encoding="utf-8",
    )
    _write_github_output("has_changes", "false")
    print(
        f"::error::Agent verification failed after {max_attempts} attempt(s) at '{last_outcome.stage}'.",
        file=sys.stderr,
    )
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--pr-number", type=int, required=True)
    parser.add_argument("--source-head-sha", required=True)
    parser.add_argument("--base-main-sha", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--max-attempts", type=int, default=3)
    args = parser.parse_args()

    return run_pipeline(
        repo_root=args.repo_root,
        base_ref=args.base_ref,
        pr_number=args.pr_number,
        source_head_sha=args.source_head_sha,
        base_main_sha=args.base_main_sha,
        output_dir=args.output_dir,
        max_attempts=args.max_attempts,
    )


if __name__ == "__main__":
    sys.exit(main())
