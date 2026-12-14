"""Read-only repository lookup tools and SKILL.md loader for the AI agent."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any

import yaml

EXCLUDED_SEARCH_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "target", "dbt_packages", "logs"}
BINARY_SUFFIXES = {".duckdb", ".pyc", ".png", ".pdf"}


@dataclass(frozen=True)
class SkillHeader:
    """Frontmatter summary loaded into the Classifier."""

    skill_id: str
    description: str
    allowed_paths: list[str]


def _split_frontmatter(raw_markdown: str) -> tuple[dict[str, Any], str]:
    """Split optional YAML frontmatter (`--- ... ---`) from a SKILL.md file."""
    text = raw_markdown.lstrip()
    if not text.startswith("---\n"):
        return {}, raw_markdown
    end_idx = text.find("\n---\n", 4)
    if end_idx == -1:
        return {}, raw_markdown
    parsed = yaml.safe_load(text[4:end_idx]) or {}
    return (parsed if isinstance(parsed, dict) else {}), text[end_idx + 5 :].strip()


def _resolve_shared_dir(skills_root: Path) -> Path:
    shared_sub = skills_root / "shared"
    return shared_sub if shared_sub.is_dir() else skills_root


def discover_skill_catalog(skills_root: Path) -> list[SkillHeader]:
    """Read frontmatter headers of shared SKILL.md modules."""
    shared_dir = _resolve_shared_dir(skills_root)
    if not shared_dir.is_dir():
        return []
    headers: list[SkillHeader] = []
    for skill_md in sorted(shared_dir.glob("*/SKILL.md")):
        meta, _ = _split_frontmatter(skill_md.read_text(encoding="utf-8"))
        skill_id = str(meta.get("name") or skill_md.parent.name).strip()
        desc = str(meta.get("description") or "").strip()
        allowed = meta.get("allowed_paths") or []
        if isinstance(allowed, str):
            allowed = [allowed]
        headers.append(
            SkillHeader(
                skill_id=skill_id,
                description=desc,
                allowed_paths=[str(p) for p in allowed],
            )
        )
    return headers


def load_skill_markdown(skills_root: Path, skill_id: str) -> str:
    """Load the body of a shared SKILL.md module by identifier."""
    shared_dir = _resolve_shared_dir(skills_root)
    clean_id = skill_id.strip()
    candidate = (shared_dir / clean_id / "SKILL.md").resolve()
    if not candidate.is_relative_to(shared_dir.resolve()) or not candidate.is_file():
        available = [h.skill_id for h in discover_skill_catalog(shared_dir)]
        return f"Error: skill '{clean_id}' not found. Available: {', '.join(available) or 'none'}."
    raw = candidate.read_text(encoding="utf-8")
    _, body = _split_frontmatter(raw)
    return body or raw


def load_role_skill(role_skill_id: str, *, skills_root: Path | None = None) -> str:
    """Load the private procedural SKILL.md body for a sub-agent role."""
    base = skills_root or (Path(__file__).resolve().parent / "skills")
    agents_dir = (base / "agents").resolve()
    clean_id = role_skill_id.strip()
    candidate = (agents_dir / clean_id / "SKILL.md").resolve()
    if not candidate.is_relative_to(agents_dir) or not candidate.is_file():
        raise FileNotFoundError(f"Role skill '{clean_id}' not found under {agents_dir}.")
    raw = candidate.read_text(encoding="utf-8")
    _, body = _split_frontmatter(raw)
    return body or raw


def _safe_resolve_in_repo(repo_root: Path, rel_path: str) -> Path | None:
    root = repo_root.resolve()
    candidate = (root / rel_path.strip().lstrip("/")).resolve()
    if not candidate.is_relative_to(root):
        return None
    rel_parts = candidate.relative_to(root).parts
    if rel_parts and rel_parts[0] == ".git":
        return None
    return candidate


def _is_binary_file(path: Path) -> bool:
    return path.suffix.lower() in BINARY_SUFFIXES


def strip_package_prefix(patch_path: str | None) -> str | None:
    """Strip dbt package prefix ('pkg://models/...') from patch_path."""
    if not patch_path:
        return None
    return patch_path.split("://", 1)[1] if "://" in patch_path else patch_path


def summarize_manifest_node(manifest: dict[str, Any], unique_id: str) -> dict[str, Any]:
    """Return metadata and attached tests for a single dbt node in manifest.json."""
    nodes = manifest.get("nodes", {})
    node = nodes.get(unique_id)
    if node is None:
        return {"error": f"Node '{unique_id}' not found in manifest.json."}

    attached_tests: list[dict[str, Any]] = []
    for child_id in manifest.get("child_map", {}).get(unique_id, []):
        child = nodes.get(child_id)
        if not child or child.get("resource_type") != "test":
            continue
        test_meta = child.get("test_metadata")
        if test_meta:
            attached_tests.append(
                {
                    "kind": "generic",
                    "test_name": test_meta.get("name"),
                    "column_name": child.get("column_name"),
                    "kwargs": test_meta.get("kwargs", {}),
                }
            )
        else:
            attached_tests.append(
                {
                    "kind": "singular",
                    "name": child.get("name"),
                    "sql_path": child.get("original_file_path"),
                }
            )

    cfg = node.get("config") or {}
    columns_summary = [
        {"name": col_name, "description": (col_info or {}).get("description", "")}
        for col_name, col_info in (node.get("columns") or {}).items()
    ]

    return {
        "unique_id": unique_id,
        "name": node.get("name"),
        "resource_type": node.get("resource_type"),
        "file_path": node.get("original_file_path"),
        "schema_yaml_path": strip_package_prefix(node.get("patch_path")),
        "database_schema": node.get("schema"),
        "materialized": cfg.get("materialized"),
        "unique_key": cfg.get("unique_key"),
        "description": node.get("description", ""),
        "columns": columns_summary,
        "upstream_parents": [
            pid for pid in manifest.get("parent_map", {}).get(unique_id, []) if not pid.startswith("macro.")
        ],
        "downstream_children": [
            cid for cid in manifest.get("child_map", {}).get(unique_id, []) if not cid.startswith("test.")
        ],
        "attached_tests": attached_tests,
    }


def build_readonly_repo_tools(
    repo_root: Path,
    *,
    manifest_path: Path | None = None,
    skills_root: Path | None = None,
) -> dict[str, Callable[..., str]]:
    """Create the 4 read-only lookup functions exposed to the Rule Generator."""
    resolved_root = repo_root.resolve()
    resolved_manifest = manifest_path or (resolved_root / "target" / "manifest.json")
    resolved_skills = skills_root or (Path(__file__).resolve().parent / "skills")
    manifest_cache: dict[str, Any] | None = None

    def _get_manifest() -> dict[str, Any]:
        nonlocal manifest_cache
        if manifest_cache is None:
            manifest_cache = (
                json.loads(resolved_manifest.read_text(encoding="utf-8"))
                if resolved_manifest.is_file()
                else {}
            )
        return manifest_cache

    def read_repo_file(path: str, start_line: int = 1, end_line: int = 300) -> str:
        """Read numbered lines from a repository text file.

        Args:
            path: Repository-relative file path.
            start_line: 1-based start line.
            end_line: 1-based end line (max 400 lines per call).
        """
        target = _safe_resolve_in_repo(resolved_root, path)
        if target is None or not target.is_file():
            return f"Error: file '{path}' does not exist."
        if _is_binary_file(target):
            return f"Error: binary file '{path}' cannot be read as text."

        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        lo = max(1, int(start_line))
        hi = min(len(lines), max(lo, min(int(end_line), lo + 399)))
        snippet = "\n".join(f"{idx}: {lines[idx - 1]}" for idx in range(lo, hi + 1))
        return f"File: {path} (lines {lo}-{hi} of {len(lines)})\n{snippet}"

    def inspect_manifest_node(node_name: str) -> str:
        """Inspect a dbt model, snapshot, or seed in target/manifest.json.

        Args:
            node_name: Model name (e.g. 'fct_orders') or unique_id.
        """
        manifest = _get_manifest()
        if not manifest:
            return "Error: target/manifest.json is not available."
        nodes = manifest.get("nodes", {})
        target_id = node_name.strip()
        if target_id not in nodes:
            matches = [
                uid
                for uid, info in nodes.items()
                if info.get("name") == target_id
                and info.get("resource_type") in {"model", "snapshot", "seed"}
            ]
            if not matches:
                return f"Error: dbt resource '{node_name}' not found in manifest.json."
            target_id = matches[0]
        return json.dumps(summarize_manifest_node(manifest, target_id), indent=2, ensure_ascii=False)

    def search_repo_files(pattern: str, directory: str = "models") -> str:
        """Search repository text files with a regular expression (skips CSV seeds).

        Args:
            pattern: Regular expression pattern.
            directory: Repository-relative directory ('.' for whole repository).
        """
        base = _safe_resolve_in_repo(resolved_root, directory)
        if base is None or not base.exists():
            return f"Error: directory '{directory}' does not exist."
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            return f"Error: invalid regex '{pattern}': {exc}"

        files_to_scan = [base] if base.is_file() else sorted(base.rglob("*"))
        hits: list[str] = []
        for candidate in files_to_scan:
            if not candidate.is_file() or _is_binary_file(candidate):
                continue
            rel = candidate.relative_to(resolved_root)
            if any(part in EXCLUDED_SEARCH_DIRS for part in rel.parts):
                continue
            if rel.as_posix().startswith("seeds/") and candidate.suffix.lower() == ".csv":
                continue
            try:
                text = candidate.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for line_no, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    hits.append(f"{rel.as_posix()}:{line_no}: {line.strip()}")
                    if len(hits) >= 60:
                        return "\n".join(hits) + "\n... (truncated at 60 matches)"
        return "\n".join(hits) if hits else f"No matches for '{pattern}' in '{directory}'."

    def load_skill(skill_name: str) -> str:
        """Load the body of a shared SKILL.md module.

        Args:
            skill_name: Skill identifier (e.g. 'dbt-generic-tests').
        """
        return load_skill_markdown(resolved_skills, skill_name)

    return {
        "read_repo_file": read_repo_file,
        "inspect_manifest_node": inspect_manifest_node,
        "search_repo_files": search_repo_files,
        "load_skill": load_skill,
    }
