"""Unit tests for schemas.py, llm_client.py, repo_tools.py, and context_builder.py."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, get_args

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context_builder
import llm_client
import repo_tools
import schemas


@dataclass(frozen=True)
class _FakeUsage:
    prompt_token_count: int = 120
    candidates_token_count: int = 45


@dataclass
class _FakeFnCall:
    name: str
    args: dict[str, Any]


@dataclass
class _FakeCandidate:
    content: Any = None


@dataclass
class _FakeResponse:
    text: str = ""
    parsed: Any = None
    function_calls: list[_FakeFnCall] | None = None
    candidates: list[_FakeCandidate] | None = None
    usage_metadata: _FakeUsage = _FakeUsage()


class _ScriptedModels:
    def __init__(self, steps: list[Any]) -> None:
        self._steps = list(steps)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        nxt = self._steps.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class _ScriptedSDK:
    def __init__(self, steps: list[Any]) -> None:
        self.models = _ScriptedModels(steps)


def test_llm_client_retries_on_429_and_parses_structured_output() -> None:
    expected = schemas.ClassificationResult(
        pr_stream="code_change",
        needs_changes=True,
        impacted_rule_ids=["DQ-CMP-01"],
        selected_skills=["dbt-generic-tests"],
        gaps=[
            schemas.CoverageGap(
                rule_id="DQ-CMP-01",
                target_path="models/staging/_stg_models.yml",
                summary="Missing not_null on discount_amount",
            )
        ],
        rationale="New non-nullable metric column added.",
    )
    sdk = _ScriptedSDK(
        [
            RuntimeError("HTTP 429 RESOURCE_EXHAUSTED: RPM quota hit"),
            _FakeResponse(text=f"```json\n{expected.model_dump_json()}\n```"),
        ]
    )
    slept: list[float] = []
    cfg = llm_client.LLMConfig(
        api_key="test-key",
        model="gemini-3.5-flash-lite",
        base_retry_delay_seconds=0.5,
    )
    client = llm_client.GeminiLLMClient(cfg, sdk_client=sdk, sleep_fn=slept.append)

    result = client.generate_structured(
        "Classify PR",
        schemas.ClassificationResult,
    )
    assert result == expected
    assert client.stats.total_requests == 2
    assert client.stats.retry_attempts == 1
    assert len(slept) == 1
    assert client.stats.prompt_tokens == 120


def test_llm_client_honors_server_retry_delay_on_429() -> None:
    expected = schemas.CriticVerdict(approved=True, violations=[], feedback="")
    sdk = _ScriptedSDK(
        [
            RuntimeError(
                "429 RESOURCE_EXHAUSTED. Please retry in 46.045s. {'retryDelay': '46s'}"
            ),
            _FakeResponse(parsed=expected),
        ]
    )
    slept: list[float] = []
    cfg = llm_client.LLMConfig(api_key="test-key", base_retry_delay_seconds=2.0)
    client = llm_client.GeminiLLMClient(cfg, sdk_client=sdk, sleep_fn=slept.append)

    verdict = client.generate_structured("Review patch", schemas.CriticVerdict)
    assert verdict.approved is True
    assert len(slept) == 1
    assert slept[0] >= 48.0


def test_llm_client_tool_loop_executes_tools_and_formats_schema() -> None:
    patch = schemas.FilePatchSet(
        edits=[
            schemas.FileEdit(
                path="tools/static_checks/rules_config.yml",
                action="modify",
                content="identifier_regex: '^[a-z]+$'\n",
                addressed_rule_ids=["SW-COD-01"],
            )
        ],
        summary_markdown="Updated identifier_regex.",
    )
    sdk = _ScriptedSDK(
        [
            # Turn 1: model calls read_repo_file
            _FakeResponse(
                function_calls=[_FakeFnCall(name="read_repo_file", args={"path": "rules_config.yml"})],
                candidates=[_FakeCandidate(content={"role": "model"})],
            ),
            # Turn 2: model stops calling tools and outputs prose (triggering final schema turn)
            _FakeResponse(text="I inspected the file and am ready to emit the patch."),
            # Turn 3: final schema-constrained turn
            _FakeResponse(parsed=patch),
        ]
    )
    client = llm_client.GeminiLLMClient(
        llm_client.LLMConfig(api_key="test-key"),
        sdk_client=sdk,
    )
    result = client.run_tool_loop_then_structured(
        "Synthesize patch",
        {"read_repo_file": lambda path: f"contents of {path}"},
        schemas.FilePatchSet,
    )
    assert result == patch
    assert len(client.stats.tool_calls) == 1
    assert client.stats.tool_calls[0].name == "read_repo_file"
    assert client.stats.total_requests == 3
    for recorded_call in sdk.models.calls:
        c = recorded_call["contents"]
        if isinstance(c, list):
            for msg in c:
                if isinstance(msg, dict) and "role" in msg:
                    assert msg["role"] in {"user", "model"}


def test_progressive_skill_discovery_and_readonly_tools(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "models/staging").mkdir(parents=True)
    (repo / "models/staging/stg_01.sql").write_text("select\n    order_id\nfrom raw\n", encoding="utf-8")
    (repo / "seeds").mkdir()
    (repo / "seeds/raw_orders.csv").write_text("order_id\n1\n", encoding="utf-8")

    skills_dir = tmp_path / "skills"
    (skills_dir / "shared/dbt-generic-tests").mkdir(parents=True)
    (skills_dir / "shared/dbt-generic-tests/SKILL.md").write_text(
        "---\n"
        "name: dbt-generic-tests\n"
        "description: Author dbt generic YAML schema tests.\n"
        "allowed_paths:\n"
        "  - models/**/_*.yml\n"
        "---\n"
        "# Full Manual Body\nUse not_null and unique.\n",
        encoding="utf-8",
    )

    manifest = {
        "nodes": {
            "model.ref.stg_01": {
                "name": "stg_01",
                "resource_type": "model",
                "original_file_path": "models/staging/stg_01.sql",
                "patch_path": "ref://models/staging/_stg_models.yml",
                "schema": "staging",
                "config": {"materialized": "view"},
                "description": "Staging orders",
                "columns": {"order_id": {"name": "order_id", "description": "PK"}},
            },
            "test.ref.not_null_stg_01_order_id": {
                "name": "not_null_stg_01_order_id",
                "resource_type": "test",
                "column_name": "order_id",
                "test_metadata": {"name": "not_null", "kwargs": {}},
            },
        },
        "parent_map": {"model.ref.stg_01": []},
        "child_map": {"model.ref.stg_01": ["test.ref.not_null_stg_01_order_id"]},
    }
    (repo / "target").mkdir()
    manifest_path = repo / "target/manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    headers = repo_tools.discover_skill_catalog(skills_dir)
    assert len(headers) == 1
    assert headers[0].skill_id == "dbt-generic-tests"
    assert "Full Manual Body" not in headers[0].description

    tools = repo_tools.build_readonly_repo_tools(
        repo,
        manifest_path=manifest_path,
        skills_root=skills_dir,
    )
    assert "2:     order_id" in tools["read_repo_file"]("models/staging/stg_01.sql")
    assert "Error" in tools["read_repo_file"]("../../etc/passwd")

    node_json = json.loads(tools["inspect_manifest_node"]("stg_01"))
    assert node_json["schema_yaml_path"] == "models/staging/_stg_models.yml"
    assert node_json["attached_tests"][0]["test_name"] == "not_null"

    # CSV seeds are skipped while SQL hits are returned
    hits = tools["search_repo_files"]("order_id", ".")
    assert "models/staging/stg_01.sql" in hits
    assert "raw_orders.csv" not in hits

    assert "Use not_null and unique." in tools["load_skill"]("dbt-generic-tests")


def test_real_repository_skills_comply_with_agentskills_spec() -> None:
    import re

    real_skills_root = Path(__file__).resolve().parent / "skills"
    headers = repo_tools.discover_skill_catalog(real_skills_root)
    discovered_ids = {h.skill_id for h in headers}
    assert discovered_ids == set(get_args(schemas.SkillId))

    for header in headers:
        assert re.fullmatch(r"[a-z0-9-]{1,64}", header.skill_id)
        assert 0 < len(header.description) <= 1024
        assert header.allowed_paths
        body = repo_tools.load_skill_markdown(real_skills_root, header.skill_id)
        assert len(body.splitlines()) < 250
        assert not body.startswith("Error:")

    for role_id in get_args(schemas.RoleSkillId):
        assert re.fullmatch(r"[a-z0-9-]{1,64}", role_id)
        role_body = repo_tools.load_role_skill(role_id, skills_root=real_skills_root)
        assert 10 < len(role_body.splitlines()) < 250


def _git(cwd: Path, *args: str) -> None:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(cwd),
        "GIT_AUTHOR_NAME": "Dev",
        "GIT_AUTHOR_EMAIL": "dev@example.com",
        "GIT_COMMITTER_NAME": "Dev",
        "GIT_COMMITTER_EMAIL": "dev@example.com",
    }
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)


def test_context_builder_dag_neighborhood_and_requirement_catalog(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".github/business_requirements").mkdir(parents=True)
    (repo / ".github/business_requirements/data_quality_standards.md").write_text(
        "Rule DQ-CMP-01 and FIN-04: vat_rate in [0.23, 0.08].\n", encoding="utf-8"
    )
    (repo / "tools/static_checks").mkdir(parents=True)
    (repo / "tools/static_checks/rules_config.yml").write_text("enum_domains: {}\n", encoding="utf-8")
    (repo / ".sqlfluff").write_text("[sqlfluff]\ndialect = duckdb\n", encoding="utf-8")
    (repo / "models/staging").mkdir(parents=True)
    (repo / "models/core").mkdir(parents=True)
    (repo / "models/marts").mkdir(parents=True)
    (repo / "models/staging/stg_orders.sql").write_text("select id from raw\n", encoding="utf-8")
    (repo / "models/core/fct_orders.sql").write_text("select id from stg\n", encoding="utf-8")
    (repo / "models/marts/v_fct_orders.sql").write_text("select id from fct\n", encoding="utf-8")
    (repo / "models/core/_core_models.yml").write_text("version: 2\nmodels: []\n", encoding="utf-8")

    manifest = {
        "nodes": {
            "model.ref.stg_orders": {
                "name": "stg_orders",
                "resource_type": "model",
                "original_file_path": "models/staging/stg_orders.sql",
                "patch_path": None,
                "schema": "staging",
                "config": {"materialized": "view"},
                "columns": {"id": {}},
            },
            "model.ref.fct_orders": {
                "name": "fct_orders",
                "resource_type": "model",
                "original_file_path": "models/core/fct_orders.sql",
                "patch_path": "ref://models/core/_core_models.yml",
                "schema": "core",
                "config": {"materialized": "incremental"},
                "columns": {"id": {}},
            },
            "model.ref.v_fct_orders": {
                "name": "v_fct_orders",
                "resource_type": "model",
                "original_file_path": "models/marts/v_fct_orders.sql",
                "patch_path": None,
                "schema": "sales",
                "config": {"materialized": "view"},
                "columns": {"id": {}},
            },
            "model.ref.unrelated_products": {
                "name": "unrelated_products",
                "resource_type": "model",
                "original_file_path": "models/staging/stg_products.sql",
                "patch_path": None,
                "schema": "staging",
                "config": {"materialized": "view"},
                "columns": {"product_id": {}},
            },
        },
        "parent_map": {
            "model.ref.stg_orders": [],
            "model.ref.fct_orders": ["model.ref.stg_orders"],
            "model.ref.v_fct_orders": ["model.ref.fct_orders"],
            "model.ref.unrelated_products": [],
        },
        "child_map": {
            "model.ref.stg_orders": ["model.ref.fct_orders"],
            "model.ref.fct_orders": ["model.ref.v_fct_orders"],
            "model.ref.v_fct_orders": [],
            "model.ref.unrelated_products": [],
        },
    }
    (repo / "target").mkdir()
    (repo / "target/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    _git(repo, "init", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")

    # 1. Code PR modifying fct_orders -> neighborhood includes 1-hop parent (stg_orders) + downstream (v_fct_orders), NOT unrelated_products
    _git(repo, "checkout", "-b", "feat/add-col")
    (repo / "models/core/fct_orders.sql").write_text("select id, total_amount from stg\n", encoding="utf-8")
    _git(repo, "commit", "-am", "add total_amount")

    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps(
            {
                "pull_request": {
                    "number": 12,
                    "title": "Add total_amount",
                    "body": "Adds order total metric",
                    "labels": [{"name": "sales"}],
                }
            }
        ),
        encoding="utf-8",
    )
    code_bundle = context_builder.build_agent_context(repo, base_ref="main", event_path=event_file)
    assert code_bundle.pr_stream == "code_change"
    assert code_bundle.external_pr.pr_number == 12
    assert code_bundle.external_pr.labels == ["sales"]
    scoped_names = {n["name"] for n in code_bundle.code_and_dag.impacted_neighborhood}
    assert scoped_names == {"stg_orders", "fct_orders", "v_fct_orders"}
    assert "models/core/_core_models.yml" in code_bundle.code_and_dag.related_schema_yamls
    assert "Add total_amount" in code_bundle.to_classifier_prompt()

    # 2. Requirement PR modifying data_quality_standards.md -> extracts diffed rule IDs & whole-repo catalog
    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "req/update-fin04")
    (repo / ".github/business_requirements/data_quality_standards.md").write_text(
        "Rule DQ-CMP-01 and FIN-04: vat_rate in [0.23, 0.08, 0.05].\n", encoding="utf-8"
    )
    _git(repo, "commit", "-am", "update FIN-04")

    req_bundle = context_builder.build_agent_context(repo, base_ref="main")
    assert req_bundle.pr_stream == "requirement_change"
    assert "FIN-04" in req_bundle.configuration.diffed_rule_ids
    assert len(req_bundle.code_and_dag.whole_repo_catalog) == 4
