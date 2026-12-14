"""Verifier sub-agent: runs deterministic checks in /tmp sandbox, then LLM critic."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from context_builder import AgentContextBundle
from llm_client import GeminiLLMClient
from repo_tools import load_role_skill, load_skill_markdown
from schemas import ClassificationResult, CriticVerdict, FilePatchSet, SkillId
import verify_guard

from .classifier import infer_skills_for_paths

SANDBOX_SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "logs", "target"}


@dataclass(frozen=True)
class VerificationOutcome:
    """Result of deterministic sandbox execution and semantic review."""

    passed: bool
    stage: str
    diagnostics: str
    unified_diff: str
    touched_files: list[str]


class VerifierAgent:
    """Validates candidate edits with CLI analyzers in /tmp before running semantic critique."""

    def __init__(
        self,
        llm: GeminiLLMClient,
        repo_root: Path,
        *,
        skills_root: Path | None = None,
        run_cli_tools: bool = True,
    ) -> None:
        self._llm = llm
        self._repo_root = repo_root.resolve()
        self._skills_root = skills_root or (Path(__file__).resolve().parents[1] / "skills")
        self._run_cli_tools = run_cli_tools

    def verify(
        self,
        bundle: AgentContextBundle,
        classification: ClassificationResult,
        patch_set: FilePatchSet,
    ) -> VerificationOutcome:
        if not patch_set.edits:
            return VerificationOutcome(
                passed=False,
                stage="allowlist",
                diagnostics="FilePatchSet.edits is empty while needs_changes is True.",
                unified_diff="",
                touched_files=[],
            )

        forbidden = [e.path for e in patch_set.edits if not verify_guard.is_allowed_agent_path(e.path)]
        if forbidden:
            return VerificationOutcome(
                passed=False,
                stage="allowlist",
                diagnostics=f"Forbidden target path(s) rejected by allowlist: {', '.join(forbidden)}",
                unified_diff="",
                touched_files=[],
            )

        with tempfile.TemporaryDirectory(prefix="static_agent_sandbox_") as tmp_dir:
            sandbox = Path(tmp_dir) / "workspace"
            self._prepare_sandbox(sandbox)

            touched = sorted({e.path.strip().lstrip("/") for e in patch_set.edits})
            self._git_init_baseline(sandbox, touched)
            self._apply_edits(sandbox, patch_set)
            unified_diff = self._compute_git_diff(sandbox, touched)

            if not unified_diff.strip():
                return VerificationOutcome(
                    passed=False,
                    stage="empty_diff",
                    diagnostics="Edits produced an empty diff identical to baseline files.",
                    unified_diff="",
                    touched_files=[],
                )

            if self._run_cli_tools:
                cli_failure = self._run_deterministic_suite(sandbox, unified_diff, touched)
                if cli_failure is not None:
                    return cli_failure

        return self._run_semantic_critic(bundle, classification, unified_diff, touched)

    def _prepare_sandbox(self, sandbox: Path) -> None:
        sandbox.mkdir(parents=True, exist_ok=True)
        for entry in self._repo_root.iterdir():
            if entry.name in SANDBOX_SKIP_DIRS or entry.suffix.lower() == ".duckdb":
                continue
            dest = sandbox / entry.name
            if entry.name == "dbt_packages" and entry.is_dir():
                dest.symlink_to(entry, target_is_directory=True)
            elif entry.name == "seeds" and entry.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                for seed_item in entry.iterdir():
                    seed_dest = dest / seed_item.name
                    if seed_item.suffix.lower() == ".csv":
                        seed_dest.symlink_to(seed_item)
                    elif seed_item.is_file():
                        shutil.copy2(seed_item, seed_dest)
            elif entry.is_dir():
                shutil.copytree(
                    entry,
                    dest,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.duckdb"),
                )
            elif entry.is_file():
                shutil.copy2(entry, dest)

    @staticmethod
    def _run_git(sandbox: Path, args: list[str]) -> str:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Sandbox",
            "GIT_AUTHOR_EMAIL": "sandbox@local",
            "GIT_COMMITTER_NAME": "Sandbox",
            "GIT_COMMITTER_EMAIL": "sandbox@local",
        }
        res = subprocess.run(
            ["git", *args],
            cwd=sandbox,
            env=env,
            check=True,
            text=True,
            capture_output=True,
        )
        return res.stdout

    def _git_init_baseline(self, sandbox: Path, touched: list[str]) -> None:
        self._run_git(sandbox, ["init", "-q"])
        existing = [p for p in touched if (sandbox / p).exists()]
        if existing:
            self._run_git(sandbox, ["add", "-f", "--", *existing])
        self._run_git(sandbox, ["commit", "-q", "--allow-empty", "-m", "baseline"])

    @staticmethod
    def _apply_edits(sandbox: Path, patch_set: FilePatchSet) -> None:
        for edit in patch_set.edits:
            rel = edit.path.strip().lstrip("/")
            target = (sandbox / rel).resolve()
            if not target.is_relative_to(sandbox.resolve()):
                raise ValueError(f"Path escapes sandbox: {edit.path}")
            if edit.action == "delete":
                if target.exists():
                    target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                text = edit.content if edit.content.endswith("\n") else f"{edit.content}\n"
                target.write_text(text, encoding="utf-8")

    def _compute_git_diff(self, sandbox: Path, touched: list[str]) -> str:
        self._run_git(sandbox, ["add", "-f", "-A", "--", *touched])
        return self._run_git(sandbox, ["diff", "--cached", "--binary"])

    @staticmethod
    def _tool_env() -> dict[str, str]:
        venv_bin = str(Path(sys.executable).parent)
        current_path = os.environ.get("PATH", "")
        return {**os.environ, "PATH": f"{venv_bin}:{current_path}"}

    @staticmethod
    def _resolve_bin(name: str) -> str:
        candidate = Path(sys.executable).parent / name
        return str(candidate) if candidate.is_file() else name

    def _run_deterministic_suite(
        self,
        sandbox: Path,
        unified_diff: str,
        touched: list[str],
    ) -> VerificationOutcome | None:
        checks: list[tuple[str, list[str]]] = [
            ("dbt_parse", [self._resolve_bin("dbt"), "parse", "--profiles-dir", ".", "--target", "lint"]),
            (
                "sqlfluff",
                [
                    self._resolve_bin("sqlfluff"),
                    "lint",
                    "--nocolor",
                    "--disable-progress-bar",
                    "models/",
                    "snapshots/",
                    "tests/",
                ],
            ),
            ("run_checks", [sys.executable, "tools/static_checks/run_checks.py", "."]),
            ("pytest", [sys.executable, "-m", "pytest", "tools/static_checks/test_run_checks.py", "-q"]),
        ]
        env = self._tool_env()
        for stage, cmd in checks:
            proc = subprocess.run(
                cmd,
                cwd=sandbox,
                env=env,
                text=True,
                capture_output=True,
            )
            if proc.returncode != 0:
                combined = f"{proc.stdout}\n{proc.stderr}".strip()
                return VerificationOutcome(
                    passed=False,
                    stage=stage,
                    diagnostics=combined[-4000:],
                    unified_diff=unified_diff,
                    touched_files=touched,
                )
        return None

    def _run_semantic_critic(
        self,
        bundle: AgentContextBundle,
        classification: ClassificationResult,
        unified_diff: str,
        touched: list[str],
    ) -> VerificationOutcome:
        role_instructions = load_role_skill(
            "semantic-patch-review",
            skills_root=self._skills_root,
        )
        active_skills: list[SkillId] = list(classification.selected_skills)
        for sid in infer_skills_for_paths(touched):
            if sid not in active_skills:
                active_skills.append(sid)

        skill_blocks = [
            f"### Shared Skill: `{sid}`\n{load_skill_markdown(self._skills_root, sid)}"
            for sid in active_skills
        ]
        req_blocks = [
            f"### `{rpath}`\n{rtext}"
            for rpath, rtext in sorted(bundle.configuration.requirements_docs.items())
        ]
        gaps_json = json.dumps([g.model_dump() for g in classification.gaps], indent=2, ensure_ascii=False)

        prompt = (
            "## 1. Business Requirements\n"
            + "\n\n".join(req_blocks)
            + "\n\n## 2. Activated Domain Skills\n"
            + "\n\n".join(skill_blocks)
            + f"\n\n## 3. Pull Request Context & Expected Gaps\n"
            f"- Stream: `{bundle.pr_stream}`\n"
            f"- PR Changed Files: {', '.join(bundle.code_and_dag.changed_files) or '(none)'}\n"
            f"- Expected Gaps:\n```json\n{gaps_json}\n```\n"
            f"\n### Original PR Diff\n```diff\n{bundle.code_and_dag.unified_diff[:8000]}\n```\n"
            f"\n## 4. Candidate Static Verification Diff Under Review\n```diff\n{unified_diff}\n```"
        )

        verdict = self._llm.generate_structured(
            prompt,
            CriticVerdict,
            system_instruction=role_instructions,
        )
        if not verdict.approved:
            issues = "\n".join(f"- {v}" for v in verdict.violations)
            diag = f"Violations:\n{issues}\n\nFeedback:\n{verdict.feedback}".strip()
            return VerificationOutcome(
                passed=False,
                stage="semantic_critic",
                diagnostics=diag,
                unified_diff=unified_diff,
                touched_files=touched,
            )

        return VerificationOutcome(
            passed=True,
            stage="approved",
            diagnostics="",
            unified_diff=unified_diff,
            touched_files=touched,
        )
