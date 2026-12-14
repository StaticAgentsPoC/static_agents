"""Unit and sandbox tests for Classifier, Rule Generator, Verifier, and main.py."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agents import VerifierAgent  # noqa: E402
import context_builder  # noqa: E402
import llm_client  # noqa: E402
import main as agent_main  # noqa: E402
import schemas  # noqa: E402
import verify_guard  # noqa: E402


@dataclass(frozen=True)
class _FakeUsage:
    prompt_token_count: int = 100
    candidates_token_count: int = 40


@dataclass
class _FakeResponse:
    text: str = ""
    parsed: Any = None
    function_calls: list[Any] | None = None
    candidates: list[Any] | None = None
    usage_metadata: _FakeUsage = _FakeUsage()


class _ScriptedModels:
    def __init__(self, steps: list[Any]) -> None:
        self._steps = list(steps)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        return self._steps.pop(0)


class _ScriptedSDK:
    def __init__(self, steps: list[Any]) -> None:
        self.models = _ScriptedModels(steps)


def _git(cwd: Path, *args: str) -> str:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(cwd),
        "GIT_AUTHOR_NAME": "Dev",
        "GIT_AUTHOR_EMAIL": "dev@example.com",
        "GIT_COMMITTER_NAME": "Dev",
        "GIT_COMMITTER_EMAIL": "dev@example.com",
    }
    res = subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)
    return res.stdout.strip()


def _init_mini_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".github/business_requirements").mkdir(parents=True)
    (repo / ".github/business_requirements/data_quality_standards.md").write_text(
        "Rule DQ-CON-02: assert order timestamps.\n",
        encoding="utf-8",
    )
    (repo / "tools/static_checks").mkdir(parents=True)
    (repo / "tools/static_checks/rules_config.yml").write_text(
        "identifier_regex: '^[a-z][a-z0-9_]*$'\nrequired_singular_tests: []\n",
        encoding="utf-8",
    )
    (repo / ".sqlfluff").write_text("[sqlfluff]\ndialect = duckdb\n", encoding="utf-8")
    (repo / "models/staging").mkdir(parents=True)
    (repo / "models/staging/stg_01.sql").write_text("select 1 as order_id\n", encoding="utf-8")

    _git(repo, "init", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")

    _git(repo, "checkout", "-b", "feat/order-ts")
    (repo / "models/staging/stg_01.sql").write_text(
        "select 1 as order_id, current_timestamp as ordered_at\n",
        encoding="utf-8",
    )
    _git(repo, "commit", "-am", "add ordered_at")
    return repo


def test_pipeline_noop_exits_after_single_classifier_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_mini_repo(tmp_path)
    sdk = _ScriptedSDK(
        [
            _FakeResponse(
                parsed=schemas.ClassificationResult(
                    pr_stream="code_change",
                    needs_changes=False,
                    impacted_rule_ids=["DQ-CMP-01"],
                    selected_skills=[],
                    gaps=[],
                    rationale="All checks already present.",
                )
            )
        ]
    )
    client = llm_client.GeminiLLMClient(llm_client.LLMConfig(api_key="test"), sdk_client=sdk)
    gh_out = tmp_path / "gh_out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))

    out_dir = tmp_path / "agent_out"
    rc = agent_main.run_pipeline(
        repo_root=repo,
        base_ref="main",
        pr_number=10,
        source_head_sha="aaaa1111bbbb2222",
        base_main_sha="cccc3333dddd4444",
        output_dir=out_dir,
        llm=client,
        run_cli_tools=False,
    )
    assert rc == 0
    assert client.stats.total_requests == 1
    assert (out_dir / "changes.patch").read_text(encoding="utf-8") == ""
    meta = json.loads((out_dir / "metadata.json").read_text(encoding="utf-8"))
    assert meta["has_changes"] is False
    assert "has_changes=false" in gh_out.read_text(encoding="utf-8")


def test_pipeline_recovers_via_verifier_retry_loop_and_emits_git_apply_patch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_mini_repo(tmp_path)

    classification = schemas.ClassificationResult(
        pr_stream="code_change",
        needs_changes=True,
        impacted_rule_ids=["DQ-CON-02"],
        selected_skills=["dbt-singular-tests"],  # Classifier forgot custom-policy-yaml; inferred from gap path
        gaps=[
            schemas.CoverageGap(
                rule_id="DQ-CON-02",
                target_path="tools/static_checks/rules_config.yml",
                summary="Register assert_order_ts singular test.",
            ),
            schemas.CoverageGap(
                rule_id="DQ-CON-02",
                target_path="tests/assert_order_ts.sql",
                summary="Add singular SQL chronology assertion.",
            ),
        ],
        rationale="New timestamp requires chronology test.",
    )

    # Attempt 1: Generator emits forbidden SQL model path -> rejected at allowlist (0 critic LLM calls)
    bad_patch_1 = schemas.FilePatchSet(
        edits=[
            schemas.FileEdit(
                path="models/staging/stg_01.sql",
                action="modify",
                content="select 1\n",
                addressed_rule_ids=["DQ-CON-02"],
            )
        ],
        summary_markdown="Attempted SQL edit.",
    )

    # Attempt 2: Generator emits vacuous singular test -> rejected by Stage 2 LLM Critic
    bad_patch_2 = schemas.FilePatchSet(
        edits=[
            schemas.FileEdit(
                path="tests/assert_order_ts.sql",
                action="create",
                content="select ord.order_id from {{ ref('stg_01') }} as ord where 1 = 0\n",
                addressed_rule_ids=["DQ-CON-02"],
            )
        ],
        summary_markdown="Added singular test.",
    )
    reject_verdict = schemas.CriticVerdict(
        approved=False,
        violations=["tests/assert_order_ts.sql uses vacuous 'where 1 = 0' and rules_config.yml was not updated."],
        feedback="Replace vacuous predicate and register assert_order_ts in rules_config.yml.",
    )

    # Attempt 3: Generator fixes both files -> approved by Stage 2 LLM Critic
    good_patch_3 = schemas.FilePatchSet(
        edits=[
            schemas.FileEdit(
                path="tools/static_checks/rules_config.yml",
                action="modify",
                content="identifier_regex: '^[a-z][a-z0-9_]*$'\nrequired_singular_tests:\n  - assert_order_ts\n",
                addressed_rule_ids=["DQ-CON-02"],
            ),
            schemas.FileEdit(
                path="tests/assert_order_ts.sql",
                action="create",
                content=(
                    "select ord.order_id\n"
                    "from {{ ref('stg_01') }} as ord\n"
                    "where ord.ordered_at is null\n"
                ),
                addressed_rule_ids=["DQ-CON-02"],
            ),
        ],
        summary_markdown="- Updated `rules_config.yml` and created `tests/assert_order_ts.sql` (`DQ-CON-02`).",
    )
    approve_verdict = schemas.CriticVerdict(approved=True, violations=[], feedback="")

    sdk = _ScriptedSDK(
        [
            _FakeResponse(parsed=classification),
            _FakeResponse(text=bad_patch_1.model_dump_json()),
            _FakeResponse(text=bad_patch_2.model_dump_json()),
            _FakeResponse(parsed=reject_verdict),
            _FakeResponse(text=good_patch_3.model_dump_json()),
            _FakeResponse(parsed=approve_verdict),
        ]
    )
    client = llm_client.GeminiLLMClient(llm_client.LLMConfig(api_key="test"), sdk_client=sdk)
    gh_out = tmp_path / "gh_out_ok.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))

    out_dir = tmp_path / "agent_out_ok"
    rc = agent_main.run_pipeline(
        repo_root=repo,
        base_ref="main",
        pr_number=11,
        source_head_sha="1111222233334444",
        base_main_sha="5555666677778888",
        output_dir=out_dir,
        max_attempts=3,
        llm=client,
        run_cli_tools=False,
    )
    assert rc == 0
    patch_file = out_dir / "changes.patch"
    assert verify_guard.cmd_validate_patch(patch_file) == 0

    meta = json.loads((out_dir / "metadata.json").read_text(encoding="utf-8"))
    assert meta["has_changes"] is True
    assert meta["attempts_used"] == 3
    assert set(meta["selected_skills"]) == {"dbt-singular-tests", "custom-policy-yaml"}
    assert "has_changes=true" in gh_out.read_text(encoding="utf-8")

    # Verify generated changes.patch applies cleanly with real `git apply`
    _git(repo, "apply", str(patch_file))
    assert (repo / "tests/assert_order_ts.sql").is_file()
    assert "assert_order_ts" in (repo / "tools/static_checks/rules_config.yml").read_text(encoding="utf-8")


def test_verifier_sandbox_runs_real_cli_suite_on_live_repo() -> None:
    real_repo = Path(__file__).resolve().parents[2]
    if not (real_repo / "dbt_packages").is_dir():
        pytest.skip("dbt_packages not installed in local repo")

    sdk = _ScriptedSDK([_FakeResponse(parsed=schemas.CriticVerdict(approved=True, violations=[], feedback=""))])
    client = llm_client.GeminiLLMClient(llm_client.LLMConfig(api_key="test"), sdk_client=sdk)

    bundle = context_builder.AgentContextBundle(
        pr_stream="requirement_change",
        code_and_dag=context_builder.CodeAndDagContext(changed_files=[], unified_diff=""),
        configuration=context_builder.extract_configuration_context(real_repo, base_ref="HEAD"),
        external_pr=context_builder.ExternalPRMetadata(pr_number=1, title="Test"),
    )
    classification = schemas.ClassificationResult(
        pr_stream="requirement_change",
        needs_changes=True,
        impacted_rule_ids=["SW-COD-01"],
        selected_skills=["custom-policy-yaml"],
        gaps=[
            schemas.CoverageGap(
                rule_id="SW-COD-01",
                target_path="tools/static_checks/rules_config.yml",
                summary="Verify sandbox CLI execution.",
            )
        ],
        rationale="Sandbox CLI smoke test.",
    )
    orig_cfg = (real_repo / "tools/static_checks/rules_config.yml").read_text(encoding="utf-8")
    patch_set = schemas.FilePatchSet(
        edits=[
            schemas.FileEdit(
                path="tools/static_checks/rules_config.yml",
                action="modify",
                content="# sandbox-verified\n" + orig_cfg,
                addressed_rule_ids=["SW-COD-01"],
            )
        ],
        summary_markdown="- Verified `/tmp` sandbox suite (`SW-COD-01`).",
    )

    verifier = VerifierAgent(client, real_repo, run_cli_tools=True)
    outcome = verifier.verify(bundle, classification, patch_set)
    assert outcome.passed is True, f"Failed at {outcome.stage}:\n{outcome.diagnostics}"
    assert outcome.stage == "approved"
    # Live repository file remains untouched
    assert (real_repo / "tools/static_checks/rules_config.yml").read_text(encoding="utf-8") == orig_cfg
