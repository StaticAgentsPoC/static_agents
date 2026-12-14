"""Rule Generator sub-agent: loads selected skills and synthesizes static check edits."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from context_builder import AgentContextBundle
from llm_client import GeminiLLMClient
from repo_tools import build_readonly_repo_tools, load_role_skill, load_skill_markdown
from schemas import ClassificationResult, FilePatchSet


@dataclass(frozen=True)
class RetryFeedback:
    """Diagnostics returned by Verifier from a rejected attempt."""

    attempt: int
    stage: str
    diagnostics: str
    previous_diff: str


class RuleGeneratorAgent:
    """Synthesizes allowlisted static verification file edits using read-only lookup tools."""

    def __init__(
        self,
        llm: GeminiLLMClient,
        repo_root: Path,
        *,
        skills_root: Path | None = None,
        max_tool_rounds: int = 5,
    ) -> None:
        self._llm = llm
        self._repo_root = repo_root.resolve()
        self._skills_root = skills_root or (Path(__file__).resolve().parents[1] / "skills")
        self._max_tool_rounds = max_tool_rounds

    def generate(
        self,
        bundle: AgentContextBundle,
        classification: ClassificationResult,
        *,
        retries: list[RetryFeedback] | None = None,
    ) -> FilePatchSet:
        role_instructions = load_role_skill(
            "patch-synthesis-workflow",
            skills_root=self._skills_root,
        )
        tools = build_readonly_repo_tools(
            self._repo_root,
            skills_root=self._skills_root,
        )
        prompt = self._build_prompt(bundle, classification, retries or [])
        return self._llm.run_tool_loop_then_structured(
            prompt,
            tools,
            FilePatchSet,
            system_instruction=role_instructions,
            max_tool_rounds=self._max_tool_rounds,
        )

    def _build_prompt(
        self,
        bundle: AgentContextBundle,
        classification: ClassificationResult,
        retries: list[RetryFeedback],
    ) -> str:
        sections: list[str] = []

        skill_blocks = [
            f"### Shared Skill: `{sid}`\n{load_skill_markdown(self._skills_root, sid)}"
            for sid in classification.selected_skills
        ]
        sections.append("## 1. Activated Domain Skills\n" + "\n\n".join(skill_blocks))

        gaps_json = json.dumps(
            [g.model_dump() for g in classification.gaps],
            indent=2,
            ensure_ascii=False,
        )
        sections.append(
            "## 2. Classification & Coverage Gaps to Resolve\n"
            f"- Stream: `{classification.pr_stream}`\n"
            f"- Impacted Rule IDs: {', '.join(classification.impacted_rule_ids) or '(none)'}\n"
            f"- Rationale: {classification.rationale}\n\n"
            f"### Target Gaps\n```json\n{gaps_json}\n```"
        )

        req_blocks = [
            f"### `{rpath}`\n{rtext}"
            for rpath, rtext in sorted(bundle.configuration.requirements_docs.items())
        ]
        sections.append("## 3. Business Requirements\n" + "\n\n".join(req_blocks))

        sections.append(
            "## 4. Pull Request Diff & Active Configs\n"
            f"### Changed Files\n"
            + ("\n".join(f"- `{p}`" for p in bundle.code_and_dag.changed_files) or "- (none)")
            + f"\n\n### Git Diff\n```diff\n{bundle.code_and_dag.unified_diff or '(empty)'}\n```\n\n"
            f"### `tools/static_checks/rules_config.yml`\n"
            f"```yaml\n{bundle.configuration.rules_config_yml}\n```"
        )

        if bundle.pr_stream == "code_change" and bundle.code_and_dag.impacted_neighborhood:
            sections.append(
                "## 5. Scoped dbt Neighborhood\n```json\n"
                + json.dumps(bundle.code_and_dag.impacted_neighborhood, indent=2, ensure_ascii=False)
                + "\n```"
            )

        if retries:
            retry_blocks = [
                f"### Attempt {item.attempt} Rejected at `{item.stage}`\n"
                f"**Diagnostics:**\n```\n{item.diagnostics}\n```\n"
                + (
                    f"**Previous Diff:**\n```diff\n{item.previous_diff[:4000]}\n```"
                    if item.previous_diff
                    else ""
                )
                for item in retries
            ]
            sections.append(
                "## 6. Previous Verification Failures (Fix Without Weakening Policies)\n"
                + "\n\n".join(retry_blocks)
            )

        return "\n\n".join(sections)
