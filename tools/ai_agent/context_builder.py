"""Context builder collecting Git/dbt DAG state, rule configs, and PR metadata."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.request

from repo_tools import (
    SkillHeader,
    discover_skill_catalog,
    strip_package_prefix,
    summarize_manifest_node,
)
from schemas import PrStream
from verify_guard import REQ_PREFIX, STICKY_MARKER, _git

RULE_ID_PATTERN = re.compile(r"\b(?:DQ-[A-Z]+-\d+|SLS-\d+|FIN-\d+|SW-[A-Z]+-\d+|PII-\d+)\b")


@dataclass
class ExternalPRMetadata:
    """Pull request metadata from GITHUB_EVENT_PATH and PR review comments."""

    pr_number: int | None = None
    title: str = ""
    body: str = ""
    labels: list[str] = field(default_factory=list)
    qa_review_comments: list[str] = field(default_factory=list)


@dataclass
class CodeAndDagContext:
    """Git diff and dbt manifest context."""

    changed_files: list[str]
    unified_diff: str
    impacted_neighborhood: list[dict[str, Any]] = field(default_factory=list)
    related_schema_yamls: dict[str, str] = field(default_factory=dict)
    whole_repo_catalog: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ConfigurationContext:
    """Business requirements, static check configs, and SKILL headers."""

    requirements_docs: dict[str, str]
    requirements_diff: str
    diffed_rule_ids: list[str]
    rules_config_yml: str
    sqlfluff_configs: dict[str, str]
    skill_catalog: list[SkillHeader]


@dataclass
class AgentContextBundle:
    """Context bundle passed to the Classifier and Rule Generator."""

    pr_stream: PrStream
    code_and_dag: CodeAndDagContext
    configuration: ConfigurationContext
    external_pr: ExternalPRMetadata

    def to_classifier_prompt(self) -> str:
        """Render prompt sections for the Classifier agent."""
        sections: list[str] = [
            "## 1. Pull Request Metadata\n"
            f"- Stream: `{self.pr_stream}`\n"
            f"- PR Number: `{self.external_pr.pr_number or 'local'}`\n"
            f"- Title: {self.external_pr.title or '(none)'}\n"
            f"- Labels: {', '.join(self.external_pr.labels) or '(none)'}\n"
            f"- Description:\n{self.external_pr.body or '(empty)'}"
        ]
        if self.external_pr.qa_review_comments:
            qa_txt = "\n".join(f"  - {c}" for c in self.external_pr.qa_review_comments[:10])
            sections.append(f"### QA Review Comments\n{qa_txt}")

        skill_lines = [
            f"- `{h.skill_id}` (paths: {', '.join(h.allowed_paths) or 'static-check files'}): {h.description}"
            for h in self.configuration.skill_catalog
        ]
        sections.append(
            "## 2. Available Agent Skills\n"
            + ("\n".join(skill_lines) if skill_lines else "(no skills discovered)")
        )

        if self.pr_stream == "requirement_change" and self.configuration.requirements_diff:
            sections.append(
                "## 3. Business Requirements Diff\n"
                f"Diffed Rule IDs: {', '.join(self.configuration.diffed_rule_ids) or 'check diff'}\n"
                f"```diff\n{self.configuration.requirements_diff}\n```"
            )
        req_blocks = [
            f"### `{rel_path}`\n{content}"
            for rel_path, content in sorted(self.configuration.requirements_docs.items())
        ]
        sections.append("## 4. Business Requirements Documents\n" + "\n\n".join(req_blocks))

        sqlfluff_blocks = [
            f"### `{rel_path}`\n```ini\n{content}\n```"
            for rel_path, content in sorted(self.configuration.sqlfluff_configs.items())
        ]
        sections.append(
            "## 5. Static Checker Configurations\n"
            f"### `tools/static_checks/rules_config.yml`\n```yaml\n{self.configuration.rules_config_yml}\n```\n\n"
            + "\n\n".join(sqlfluff_blocks)
        )

        changed_list = "\n".join(f"- `{p}`" for p in self.code_and_dag.changed_files) or "- (none)"
        sections.append(
            f"## 6. Changed Files\n{changed_list}\n\n"
            f"### Git Diff\n```diff\n{self.code_and_dag.unified_diff or '(empty diff)'}\n```"
        )

        if self.pr_stream == "code_change":
            sections.append(
                "## 7. Affected dbt DAG Neighborhood\n"
                + json.dumps(self.code_and_dag.impacted_neighborhood, indent=2, ensure_ascii=False)
            )
            if self.code_and_dag.related_schema_yamls:
                yml_blocks = [
                    f"### `{ypath}`\n```yaml\n{ycontent}\n```"
                    for ypath, ycontent in sorted(self.code_and_dag.related_schema_yamls.items())
                ]
                sections.append("## 8. Schema YAML Files for Scoped Models\n" + "\n\n".join(yml_blocks))
        else:
            sections.append(
                "## 7. Repository dbt Resource & Test Catalog\n"
                + json.dumps(self.code_and_dag.whole_repo_catalog, indent=2, ensure_ascii=False)
            )

        return "\n\n".join(sections)


def ensure_manifest(repo_root: Path, *, run_dbt_parse_if_missing: bool = False) -> dict[str, Any]:
    """Load target/manifest.json, optionally running `dbt parse --target lint` when absent."""
    manifest_file = repo_root / "target" / "manifest.json"
    if not manifest_file.is_file() and run_dbt_parse_if_missing:
        manifest_file.parent.mkdir(parents=True, exist_ok=True)
        venv_dbt = Path(sys.executable).parent / "dbt"
        dbt_bin = str(venv_dbt) if venv_dbt.is_file() else "dbt"
        subprocess.run(
            [dbt_bin, "parse", "--profiles-dir", ".", "--target", "lint"],
            cwd=repo_root,
            check=True,
            text=True,
            capture_output=True,
        )
    if not manifest_file.is_file():
        return {}
    return json.loads(manifest_file.read_text(encoding="utf-8"))


def _compute_dag_neighborhood_ids(manifest: dict[str, Any], seed_node_ids: list[str]) -> list[str]:
    """Return modified nodes, 1-hop upstream parents, and downstream dependents."""
    nodes = manifest.get("nodes", {})
    parent_map = manifest.get("parent_map", {})
    child_map = manifest.get("child_map", {})
    visited: set[str] = set(seed_node_ids)

    for uid in seed_node_ids:
        for parent_id in parent_map.get(uid, []):
            if parent_id in nodes and nodes[parent_id].get("resource_type") in {"model", "snapshot", "seed"}:
                visited.add(parent_id)

    queue: deque[str] = deque(seed_node_ids)
    while queue:
        curr = queue.popleft()
        for child_id in child_map.get(curr, []):
            if child_id not in visited and child_id in nodes:
                if nodes[child_id].get("resource_type") in {"model", "snapshot"}:
                    visited.add(child_id)
                    queue.append(child_id)

    return sorted(visited)


def _build_whole_repo_catalog(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Index models, snapshots, seeds, and singular tests from manifest.json."""
    nodes = manifest.get("nodes", {})
    catalog: list[dict[str, Any]] = []

    for uid in sorted(nodes):
        node = nodes[uid]
        rtype = node.get("resource_type")
        if rtype == "test" and node.get("test_metadata") is None:
            catalog.append(
                {
                    "unique_id": uid,
                    "resource_type": "singular_test",
                    "name": node.get("name"),
                    "file_path": node.get("original_file_path"),
                    "depends_on": (node.get("depends_on") or {}).get("nodes", []),
                }
            )
        elif rtype in {"seed", "model", "snapshot"}:
            summary = summarize_manifest_node(manifest, uid)
            catalog.append(
                {
                    "unique_id": uid,
                    "name": summary["name"],
                    "resource_type": rtype,
                    "file_path": summary["file_path"],
                    "schema_yaml_path": summary["schema_yaml_path"],
                    "database_schema": summary["database_schema"],
                    "materialized": summary["materialized"],
                    "columns": [c["name"] for c in summary["columns"]],
                    "attached_tests": summary["attached_tests"],
                }
            )
    return catalog


def extract_code_and_dag_context(
    repo_root: Path,
    *,
    base_ref: str,
    pr_stream: PrStream,
    manifest: dict[str, Any],
    max_diff_chars: int = 35_000,
) -> CodeAndDagContext:
    """Extract Git diff plus DAG neighborhood (Code PR) or resource catalog (Requirement PR)."""
    changed_files = [
        p for p in _git(["diff", "--name-only", f"{base_ref}...HEAD"], cwd=repo_root).splitlines() if p
    ]
    non_csv_paths = [p for p in changed_files if not (p.startswith("seeds/") and p.endswith(".csv"))]
    raw_diff = (
        _git(["diff", f"{base_ref}...HEAD", "--", *non_csv_paths], cwd=repo_root)
        if non_csv_paths
        else ""
    )
    if len(raw_diff) > max_diff_chars:
        raw_diff = raw_diff[:max_diff_chars] + "\n... (diff truncated)"

    if pr_stream == "requirement_change" or not manifest:
        return CodeAndDagContext(
            changed_files=changed_files,
            unified_diff=raw_diff,
            whole_repo_catalog=_build_whole_repo_catalog(manifest) if manifest else [],
        )

    changed_set = set(changed_files)
    seed_ids = [
        uid
        for uid, node in manifest.get("nodes", {}).items()
        if node.get("resource_type") in {"model", "snapshot", "seed"}
        and (
            node.get("original_file_path") in changed_set
            or strip_package_prefix(node.get("patch_path")) in changed_set
        )
    ]

    neighborhood = [
        summarize_manifest_node(manifest, uid)
        for uid in _compute_dag_neighborhood_ids(manifest, seed_ids)
    ]

    yaml_paths = {s.get("schema_yaml_path") for s in neighborhood if s.get("schema_yaml_path")}
    yaml_paths.update(
        cpath for cpath in changed_files if cpath.endswith(".yml") and Path(cpath).name.startswith("_")
    )
    yaml_files = {
        ypath: (repo_root / ypath).read_text(encoding="utf-8")
        for ypath in sorted(yaml_paths)
        if ypath and (repo_root / ypath).is_file()
    }

    return CodeAndDagContext(
        changed_files=changed_files,
        unified_diff=raw_diff,
        impacted_neighborhood=neighborhood,
        related_schema_yamls=yaml_files,
    )


def extract_configuration_context(
    repo_root: Path,
    *,
    base_ref: str,
    skills_root: Path | None = None,
) -> ConfigurationContext:
    """Load business requirements, static check configs, and SKILL headers."""
    req_dir = repo_root / ".github" / "business_requirements"
    req_docs = (
        {
            md.relative_to(repo_root).as_posix(): md.read_text(encoding="utf-8")
            for md in sorted(req_dir.glob("*.md"))
        }
        if req_dir.is_dir()
        else {}
    )

    try:
        req_diff = _git(["diff", f"{base_ref}...HEAD", "--", REQ_PREFIX], cwd=repo_root)
    except subprocess.CalledProcessError:
        req_diff = ""

    rules_cfg_path = repo_root / "tools" / "static_checks" / "rules_config.yml"
    rules_cfg_text = rules_cfg_path.read_text(encoding="utf-8") if rules_cfg_path.is_file() else ""

    sqlfluff_map: dict[str, str] = {}
    root_sf = repo_root / ".sqlfluff"
    if root_sf.is_file():
        sqlfluff_map[".sqlfluff"] = root_sf.read_text(encoding="utf-8")
    models_dir = repo_root / "models"
    if models_dir.is_dir():
        for sf_file in sorted(models_dir.rglob(".sqlfluff")):
            sqlfluff_map[sf_file.relative_to(repo_root).as_posix()] = sf_file.read_text(encoding="utf-8")

    resolved_skills = skills_root or (Path(__file__).resolve().parent / "skills")
    return ConfigurationContext(
        requirements_docs=req_docs,
        requirements_diff=req_diff,
        diffed_rule_ids=sorted(set(RULE_ID_PATTERN.findall(req_diff))),
        rules_config_yml=rules_cfg_text,
        sqlfluff_configs=sqlfluff_map,
        skill_catalog=discover_skill_catalog(resolved_skills),
    )


def fetch_github_pr_metadata(
    *,
    repository: str = "",
    pr_number: int | None = None,
    github_token: str = "",
    event_path: Path | None = None,
    fallback_title: str = "",
    fallback_body: str = "",
) -> ExternalPRMetadata:
    """Read PR metadata from GITHUB_EVENT_PATH and fetch human PR comments via REST API."""
    resolved_event = event_path or (
        Path(os.environ["GITHUB_EVENT_PATH"]) if os.environ.get("GITHUB_EVENT_PATH") else None
    )
    title, body = fallback_title, fallback_body
    labels: list[str] = []
    resolved_pr = pr_number

    if resolved_event and resolved_event.is_file():
        try:
            pr_obj = json.loads(resolved_event.read_text(encoding="utf-8")).get("pull_request") or {}
            resolved_pr = resolved_pr or pr_obj.get("number")
            title = str(pr_obj.get("title") or title)
            body = str(pr_obj.get("body") or body)
            labels = [
                str(lbl["name"])
                for lbl in (pr_obj.get("labels") or [])
                if isinstance(lbl, dict) and lbl.get("name")
            ]
        except (OSError, json.JSONDecodeError):
            pass

    repo_slug = repository or os.environ.get("GITHUB_REPOSITORY", "").strip()
    token = github_token or os.environ.get("GITHUB_TOKEN", "").strip()
    qa_notes: list[str] = []

    if repo_slug and resolved_pr and token:
        url = f"https://api.github.com/repos/{repo_slug}/issues/{resolved_pr}/comments?per_page=100"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "static-agents-ci",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
                items = json.loads(resp.read().decode("utf-8"))
            if isinstance(items, list):
                for item in items:
                    cbody = str((item or {}).get("body") or "").strip()
                    author = str(((item or {}).get("user") or {}).get("login") or "reviewer")
                    if cbody and STICKY_MARKER not in cbody and not author.endswith("[bot]"):
                        qa_notes.append(f"@{author}: {cbody[:400]}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            pass

    return ExternalPRMetadata(
        pr_number=resolved_pr,
        title=title,
        body=body,
        labels=labels,
        qa_review_comments=qa_notes,
    )


def build_agent_context(
    repo_root: Path,
    *,
    base_ref: str = "origin/main",
    pr_number: int | None = None,
    repository: str = "",
    github_token: str = "",
    event_path: Path | None = None,
    fallback_title: str = "",
    fallback_body: str = "",
    skills_root: Path | None = None,
    run_dbt_parse_if_missing: bool = False,
) -> AgentContextBundle:
    """Assemble code/DAG, configuration, and PR metadata into one bundle."""
    changed_files = [
        p for p in _git(["diff", "--name-only", f"{base_ref}...HEAD"], cwd=repo_root).splitlines() if p
    ]
    pr_stream: PrStream = (
        "requirement_change"
        if any(p.startswith(REQ_PREFIX) for p in changed_files)
        else "code_change"
    )
    manifest = ensure_manifest(repo_root, run_dbt_parse_if_missing=run_dbt_parse_if_missing)

    return AgentContextBundle(
        pr_stream=pr_stream,
        code_and_dag=extract_code_and_dag_context(
            repo_root,
            base_ref=base_ref,
            pr_stream=pr_stream,
            manifest=manifest,
        ),
        configuration=extract_configuration_context(
            repo_root,
            base_ref=base_ref,
            skills_root=skills_root,
        ),
        external_pr=fetch_github_pr_metadata(
            repository=repository,
            pr_number=pr_number,
            github_token=github_token,
            event_path=event_path,
            fallback_title=fallback_title,
            fallback_body=fallback_body,
        ),
    )
