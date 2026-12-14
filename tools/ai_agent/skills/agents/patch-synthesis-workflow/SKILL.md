---
name: patch-synthesis-workflow
description: >-
  Synthesize complete, allowlisted static verification file edits using read-only
  repository lookup tools and domain skills. Use only inside the Rule Generator
  agent. Do not use for initial PR classification or semantic review verdicts.
---

# Patch Synthesis Workflow Playbook

## Tool-First Read-Before-Write Procedure
1. `FileEdit.content` replaces the entire target file. Before modifying any existing file (`action = "modify"`), call `read_repo_file` to read its full contents (using multiple line ranges if the file exceeds 300 lines).
2. Preserve all unrelated models, columns, `data_tests`, `config` blocks, and comments verbatim. Never drop pre-existing checks that are still valid under `.github/business_requirements/*.md`.
3. Use `inspect_manifest_node` to verify exact upstream parent model names, primary keys, and projected columns before writing `relationships` or singular SQL joins.
4. Use `search_repo_files` to locate all occurrences of a column or rule across `models/` and `tests/` during `requirement_change` updates.
5. Use `load_skill` if you discover you need syntax rules for an artifact format that was not preloaded.

## Hard Write Boundary (Allowlist)
Every `FileEdit.path` must match one of these repository-relative patterns:
- `models/**/_*.yml`, `snapshots/_snapshots.yml`, `seeds/_seeds.yml`
- `tests/**/*.sql`
- `.sqlfluff`, `models/**/.sqlfluff`
- `tools/static_checks/rules_config.yml`
- `tools/static_checks/run_checks.py`, `tools/static_checks/test_run_checks.py`

Never emit edits targeting `models/**/*.sql`, `snapshots/**/*.sql`, `macros/**/*.sql`, `seeds/**/*.csv`, `.github/**`, `dbt_project.yml`, or `tools/ai_agent/**`.

## Handling Verifier Retry Diagnostics & Upstream SQL Defects
- When retry diagnostics report a YAML syntax error, `dbt parse` failure, `sqlfluff lint` violation in `tests/*.sql`, or a missing paired update between `rules_config.yml` and `_*.yml`, fix the generated static check files directly.
- **Anti-weakening rule:** If `run_checks.py` or `sqlfluff lint` fails because the developer's read-only `.sql` model violates a business or architecture rule (for example, wrong column group order in SQL `SELECT`, PII column leaked into an analytical layer, missing `is_incremental()`, or `float` cast in `finance`), **never** silence the failure by adding exceptions to `nullable_columns`, `natural_id_exceptions`, `pii.allowed_path_prefixes`, or `.sqlfluff` `exclude_rules`, and never weaken `run_checks.py`. Keep your static check edits faithful to `.github/business_requirements/*.md` and report the upstream `.sql` violation in `summary_markdown`.

## `summary_markdown` Format (For Developer PR Review)
Write a short bullet list naming each modified path, what was added or updated, and the exact rule IDs (`DQ-*`, `SLS-*`, `FIN-*`, `SW-*`, `PII-*`) enforced.
