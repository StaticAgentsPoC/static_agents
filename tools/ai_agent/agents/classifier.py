"""Classifier sub-agent: routes PR stream, detects coverage gaps, and selects shared skills."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from context_builder import AgentContextBundle
from llm_client import GeminiLLMClient
from repo_tools import load_role_skill
from schemas import ClassificationResult, SkillId


def infer_skills_for_paths(paths: Iterable[str]) -> list[SkillId]:
    """Map allowlisted file paths to their owning shared domain skill IDs."""
    ordered: list[SkillId] = []

    def _add(skill_id: SkillId) -> None:
        if skill_id not in ordered:
            ordered.append(skill_id)

    for raw in paths:
        norm = raw.strip().replace("\\", "/").lstrip("/")
        if norm in {"snapshots/_snapshots.yml", "seeds/_seeds.yml"} or (
            norm.startswith("models/") and norm.endswith(".yml")
        ):
            _add("dbt-generic-tests")
        elif norm.startswith("tests/") and norm.endswith(".sql"):
            _add("dbt-singular-tests")
        elif norm == ".sqlfluff" or norm.endswith("/.sqlfluff"):
            _add("sqlfluff-config")
        elif norm == "tools/static_checks/rules_config.yml":
            _add("custom-policy-yaml")
        elif norm in {
            "tools/static_checks/run_checks.py",
            "tools/static_checks/test_run_checks.py",
        }:
            _add("custom-validator-python")
    return ordered


class ClassifierAgent:
    """Runs stream triage, coverage gap analysis, and shared skill selection."""

    def __init__(self, llm: GeminiLLMClient, *, skills_root: Path | None = None) -> None:
        self._llm = llm
        self._skills_root = skills_root

    def classify(self, bundle: AgentContextBundle) -> ClassificationResult:
        role_instructions = load_role_skill(
            "change-classification-audit",
            skills_root=self._skills_root,
        )
        result = self._llm.generate_structured(
            bundle.to_classifier_prompt(),
            ClassificationResult,
            system_instruction=role_instructions,
        )

        # Keep deterministic stream detection authoritative and normalize skill list
        result.pr_stream = bundle.pr_stream
        if not result.gaps or not result.needs_changes:
            result.needs_changes = False
            result.gaps = []
            result.selected_skills = []
            return result

        inferred = infer_skills_for_paths(gap.target_path for gap in result.gaps)
        merged_skills: list[SkillId] = list(result.selected_skills)
        for sid in inferred:
            if sid not in merged_skills:
                merged_skills.append(sid)
        result.selected_skills = merged_skills or ["dbt-generic-tests"]
        return result
