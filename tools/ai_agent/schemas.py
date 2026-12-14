"""Pydantic schemas shared by the Classifier, Rule Generator, and Verifier agents."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

PrStream = Literal["requirement_change", "code_change"]

SkillId = Literal[
    "dbt-generic-tests",
    "dbt-singular-tests",
    "sqlfluff-config",
    "custom-policy-yaml",
    "custom-validator-python",
]

RoleSkillId = Literal[
    "change-classification-audit",
    "patch-synthesis-workflow",
    "semantic-patch-review",
]

EditAction = Literal["create", "modify", "delete"]


class CoverageGap(BaseModel):
    """Missing or outdated static check mapped to a business requirement."""

    rule_id: str = Field(
        description="Rule ID from .github/business_requirements/*.md (e.g. 'DQ-CMP-01', 'FIN-09')."
    )
    target_path: str = Field(
        description="Repository-relative test or config file path to create or update."
    )
    summary: str = Field(
        description="Description of what check, assertion, or parameter is missing or outdated."
    )


class ClassificationResult(BaseModel):
    """Routing and gap analysis output from the Classifier agent."""

    pr_stream: PrStream = Field(
        description="Pull request stream: 'requirement_change' or 'code_change'."
    )
    needs_changes: bool = Field(
        description="True when static check files need updates; False otherwise."
    )
    impacted_rule_ids: list[str] = Field(
        default_factory=list,
        description="Requirement rule IDs affected by this pull request.",
    )
    selected_skills: list[SkillId] = Field(
        default_factory=list,
        description="Subset of SKILL.md modules needed by the Rule Generator.",
    )
    gaps: list[CoverageGap] = Field(
        default_factory=list,
        description="Static check gaps to resolve; empty when needs_changes is False.",
    )
    rationale: str = Field(
        description="Explanation of the classification and coverage check."
    )


class FileEdit(BaseModel):
    """File change restricted to allowlisted static check paths."""

    path: str = Field(
        description="Repository-relative path of the static test or config file."
    )
    action: EditAction = Field(
        description="Operation: 'create', 'modify', or 'delete'."
    )
    content: str = Field(
        default="",
        description="UTF-8 file content for 'create' or 'modify'; empty for 'delete'.",
    )
    addressed_rule_ids: list[str] = Field(
        default_factory=list,
        description="Requirement rule IDs covered by this edit.",
    )


class FilePatchSet(BaseModel):
    """Candidate static check patch produced by the Rule Generator agent."""

    edits: list[FileEdit] = Field(
        default_factory=list,
        description="Allowlisted file edits implementing the static checks.",
    )
    summary_markdown: str = Field(
        description="Markdown summary of generated checks for the PR preview comment."
    )


class CriticVerdict(BaseModel):
    """Review output from the Verifier agent after tool checks pass."""

    approved: bool = Field(
        description="True if the patch satisfies business requirements without weakening existing rules."
    )
    violations: list[str] = Field(
        default_factory=list,
        description="Defects, empty assertions, or rule bypasses found in the patch.",
    )
    feedback: str = Field(
        description="Correction instructions for the Rule Generator when approved is False."
    )
