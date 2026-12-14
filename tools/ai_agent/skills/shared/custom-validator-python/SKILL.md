---
name: custom-validator-python
description: >-
  Extend static Python validation logic in tools/static_checks/run_checks.py and
  its pytest suite in tools/static_checks/test_run_checks.py. Use only when a new
  business or architectural requirement introduces a structural check over
  manifest.json, SQL text, or YAML metadata that cannot be expressed via existing
  rules_config.yml parameters, dbt tests, or SQLFluff rules.
allowed_paths:
  - tools/static_checks/run_checks.py
  - tools/static_checks/test_run_checks.py
---

# Custom Python Static Validator (`run_checks.py` & `test_run_checks.py`)

## Execution Environment Constraints
`tools/static_checks/run_checks.py` runs inside an isolated `python:3.12.11-slim` Docker container with the repository mounted read-only (`/workspace:ro`):
- **Allowed imports only:** Python 3.12 standard library, `yaml` (`PyYAML`), and `pydantic` (`BaseModel`). Do **not** import `dbt`, `duckdb`, `sqlfluff`, or `google.genai` inside `run_checks.py`.
- **100% static & read-only:** Inspect `target/manifest.json`, `raw_code` strings, and YAML files only. Never open `.duckdb` files, write to `/workspace`, or make network requests.

## Extending `RulesConfig` & `run_validation`
1. Read `tools/static_checks/run_checks.py`, `tools/static_checks/rules_config.yml`, and `tools/static_checks/test_run_checks.py` via `read_repo_file` before making edits.
2. If adding a new configuration field to `RulesConfig` in `run_checks.py`:
   - Give the Pydantic field a sensible default so existing synthetic test fixtures in `test_run_checks.py` remain valid, **and** populate the explicit setting in `tools/static_checks/rules_config.yml` (via `custom-policy-yaml`).
3. Format violation strings consistently with existing checks:
   `f"[{node_or_column}] <clear violation message> (<RULE-ID>)."`
4. Preserve all existing checks in `run_validation()`; never delete or bypass pre-existing validations.

## Mandatory Paired Unit Tests (`test_run_checks.py`)
Every logic addition or modification in `run_checks.py` **must** include `pytest` coverage in `tools/static_checks/test_run_checks.py`:
- **Compliant case:** verifies `run_validation(...)` returns `[]` (including `test_real_repository_manifest_passes_validation` against the live repository).
- **Violation case:** constructs an in-memory/tmp synthetic `manifest.json` + `rules_config.yml` triggering the new rule and asserts the expected `(<RULE-ID>)` error message is returned.
