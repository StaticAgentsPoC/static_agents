"""Unit tests for tools/ai_agent/verify_guard.py and tools/ai_agent/stub_agent.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_guard  # noqa: E402


@pytest.mark.parametrize(
    "rel_path",
    [
        "models/staging/_stg_models.yml",
        "models/core/sales/_core_sales_models.yml",
        "models/marts/finance/_finance_models.yml",
        "snapshots/_snapshots.yml",
        "seeds/_seeds.yml",
        "tests/assert_fct_orders_chronology.sql",
        "tests/finance/assert_positive_margin.sql",
        ".sqlfluff",
        "models/core/finance/.sqlfluff",
        "tools/static_checks/rules_config.yml",
        "tools/static_checks/run_checks.py",
        "tools/static_checks/test_run_checks.py",
    ],
)
def test_allowed_static_test_paths(rel_path: str) -> None:
    assert verify_guard.is_allowed_agent_path(rel_path) is True


@pytest.mark.parametrize(
    "rel_path",
    [
        "models/staging/stg_07_shop__orders.sql",
        "models/core/sales/fct_orders.sql",
        "snapshots/snp_01_shop__addresses.sql",
        "macros/money.sql",
        "seeds/raw_shop__orders.csv",
        ".github/business_requirements/data_quality_standards.md",
        ".github/workflows/ci.yml",
        ".github/workflows/agent.yml",
        "dbt_project.yml",
        "profiles.yml",
        "packages.yml",
        "models/core/sales/not_prefixed.yml",
        "tools/ai_agent/verify_guard.py",
        "../models/staging/_stg_models.yml",
        "/etc/passwd",
        "",
    ],
)
def test_forbidden_paths_rejected(rel_path: str) -> None:
    assert verify_guard.is_allowed_agent_path(rel_path) is False


def _git_run(cwd: Path, *args: str, email: str = "dev@example.com", name: str = "Dev") -> str:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(cwd),
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
    }
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        check=True,
        text=True,
        capture_output=True,
    )
    return res.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git_run(repo, "init", "-b", "main")
    (repo / ".github/business_requirements").mkdir(parents=True)
    (repo / ".github/business_requirements/data_quality_standards.md").write_text(
        "# Rules\n", encoding="utf-8"
    )
    (repo / "models/staging").mkdir(parents=True)
    (repo / "models/staging/stg_01.sql").write_text("select 1 as id\n", encoding="utf-8")
    (repo / "tools/static_checks").mkdir(parents=True)
    (repo / "tools/static_checks/rules_config.yml").write_text(
        "# Config\nidentifier_regex: '^[a-z]+$'\n", encoding="utf-8"
    )
    _git_run(repo, "add", "-A")
    _git_run(repo, "commit", "-m", "initial")
    return repo


def test_pr_state_freshness_and_invalidation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _init_repo(tmp_path)
    main_sha = _git_run(repo, "rev-parse", "main")

    # 1. Human opens feature branch -> needs_generation=true
    _git_run(repo, "checkout", "-b", "feat/test")
    (repo / "models/staging/stg_01.sql").write_text("select 1 as order_id\n", encoding="utf-8")
    _git_run(repo, "commit", "-am", "feat: update col")
    c1_sha = _git_run(repo, "rev-parse", "HEAD")

    out_file = tmp_path / "gh_out_1.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))
    assert verify_guard.cmd_check_pr_state("main", cwd=repo) == 0
    parsed = dict(line.split("=", 1) for line in out_file.read_text().splitlines())
    assert parsed["already_applied_and_fresh"] == "false"
    assert parsed["needs_generation"] == "true"
    assert parsed["pr_stream"] == "code_change"

    # 2. Agent commits allowed file with matching provenance trailers -> already_applied_and_fresh=true
    (repo / "tools/static_checks/rules_config.yml").write_text(
        "# Config\n# watermark\nidentifier_regex: '^[a-z]+$'\n", encoding="utf-8"
    )
    _git_run(
        repo,
        "commit",
        "-am",
        f"chore(agent): apply checks\n\nAgent-Source-Head-SHA: {c1_sha}\nAgent-Base-Main-SHA: {main_sha}",
        email=verify_guard.AGENT_COMMITTER_EMAIL,
        name="Static Agent Bot",
    )
    out_file_2 = tmp_path / "gh_out_2.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file_2))
    assert verify_guard.cmd_check_pr_state("main", cwd=repo) == 0
    parsed_2 = dict(line.split("=", 1) for line in out_file_2.read_text().splitlines())
    assert parsed_2["already_applied_and_fresh"] == "true"
    assert parsed_2["needs_generation"] == "false"

    # 3. Target branch 'main' advances -> invalidates freshness!
    _git_run(repo, "checkout", "main")
    (repo / "models/staging/stg_02.sql").write_text("select 2 as id\n", encoding="utf-8")
    _git_run(repo, "add", "-A")
    _git_run(repo, "commit", "-m", "main advanced")
    _git_run(repo, "checkout", "feat/test")

    out_file_3 = tmp_path / "gh_out_3.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file_3))
    assert verify_guard.cmd_check_pr_state("main", cwd=repo) == 0
    parsed_3 = dict(line.split("=", 1) for line in out_file_3.read_text().splitlines())
    assert parsed_3["already_applied_and_fresh"] == "false"
    assert parsed_3["needs_generation"] == "true"


def test_requirements_scope_allows_agent_checks_but_blocks_human_mixed_files(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)

    # Human requirement change + agent static-check update -> PASSES
    _git_run(repo, "checkout", "-b", "req/vat-update")
    (repo / ".github/business_requirements/data_quality_standards.md").write_text(
        "# Updated VAT rules\n", encoding="utf-8"
    )
    _git_run(repo, "commit", "-am", "docs(req): update VAT")
    (repo / "tools/static_checks/rules_config.yml").write_text(
        "# Updated by agent\nidentifier_regex: '^[a-z]+$'\n", encoding="utf-8"
    )
    _git_run(
        repo,
        "commit",
        "-am",
        "chore(agent): update rules_config",
        email=verify_guard.AGENT_COMMITTER_EMAIL,
        name="Static Agent Bot",
    )
    assert verify_guard.cmd_check_requirements_scope("main", cwd=repo) == 0

    # Human tries to also edit SQL model in the same requirement PR -> FAILS
    (repo / "models/staging/stg_01.sql").write_text("select 99 as id\n", encoding="utf-8")
    _git_run(repo, "commit", "-am", "feat: sneak sql change")
    assert verify_guard.cmd_check_requirements_scope("main", cwd=repo) == 1


def test_stub_agent_modes(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    stub_script = Path(__file__).resolve().parent / "stub_agent.py"

    # Default mode: touches tools/static_checks/rules_config.yml (passes allowlist)
    out_ok = tmp_path / "out_ok"
    subprocess.run(
        [
            sys.executable,
            str(stub_script),
            "--repo-root",
            str(repo),
            "--pr-number",
            "7",
            "--pr-stream",
            "code_change",
            "--source-head-sha",
            "1111111122222222",
            "--base-main-sha",
            "3333333344444444",
            "--output-dir",
            str(out_ok),
        ],
        check=True,
    )
    meta_ok = json.loads((out_ok / "metadata.json").read_text(encoding="utf-8"))
    assert meta_ok["has_changes"] is True
    assert verify_guard.cmd_validate_patch(out_ok / "changes.patch") == 0

    # Forbidden test mode: touches models/staging/stg_07_shop__orders.sql -> rejected by guard
    (repo / "models/staging/stg_07_shop__orders.sql").write_text("select 1\n", encoding="utf-8")
    _git_run(repo, "add", "-A")
    _git_run(repo, "commit", "-m", "add stg_07")

    out_bad = tmp_path / "out_bad"
    subprocess.run(
        [
            sys.executable,
            str(stub_script),
            "--repo-root",
            str(repo),
            "--pr-number",
            "8",
            "--pr-stream",
            "code_change",
            "--source-head-sha",
            "1111111122222222",
            "--base-main-sha",
            "3333333344444444",
            "--pr-text",
            "Test [agent:test-forbidden]",
            "--output-dir",
            str(out_bad),
        ],
        check=True,
    )
    assert verify_guard.cmd_validate_patch(out_bad / "changes.patch") == 1
