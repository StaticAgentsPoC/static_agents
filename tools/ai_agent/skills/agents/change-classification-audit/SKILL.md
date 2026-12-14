---
name: change-classification-audit
description: >-
  Classify pull request stream, audit static test and rule coverage against
  business requirements, and select the minimal set of shared domain skills.
  Use only inside the Classifier agent. Do not use for file editing or diff critique.
---

# Change Classification & Coverage Audit Playbook

## Responsibilities
1. Confirm the pull request stream (`requirement_change` when `.github/business_requirements/*.md` changed, otherwise `code_change`).
2. Compare the repository state (`manifest.json` nodes/tests, `_*.yml` schemas, `rules_config.yml`, `.sqlfluff`) against `.github/business_requirements/data_quality_standards.md` and `software_standards.md`.
3. Decide whether static verification files require updates (`needs_changes`).
4. Output concrete `gaps` and the minimal `selected_skills` list needed by the Rule Generator.

## Audit Rules by Stream

### A. `code_change` Pull Requests
Inspect modified models, snapshots, seeds, and their impacted DAG neighborhood:
- **SQL-to-YAML parity & order (`SW-DOC-01`, `SW-DOC-02`, `SW-COD-03`):** Every projected SQL column (plus `dbt_scd_id`, `dbt_valid_from`, `dbt_valid_to` on snapshots) must appear in the layer `_*.yml` file in exact SQL `SELECT` order with a non-empty `description`. Exposed `marts` (`v_*`) views also require `1:1` columns and descriptions (without `data_tests`).
- **Primary & natural keys (`DQ-UNQ-01`, `SLS-07`):** 1st column PK in `staging`, `snapshots`, `intermediate`, and `core` requires `unique` + `not_null`. Listed natural keys require `unique` + `not_null`.
- **Completeness (`DQ-CMP-01`):** Every column in `staging`, `snapshots`, `intermediate`, and `core` not listed in `completeness.nullable_columns` requires `not_null`.
- **Foreign keys (`DQ-CON-01`):** Any `*_id` column after index 0 (unless in `natural_id_exceptions`) requires `relationships` pointing to its upstream PK.
- **Enums & numeric bounds (`DQ-VAL-01`, `DQ-VAL-02`):** Columns matching `enum_domains` require `accepted_values`; `quantity` requires `dbt_utils.accepted_range >= 1`; columns ending in `_amount`, `_price`, `_cost`, `_fee`, `_count` or starting with `units_` require `dbt_utils.accepted_range >= 0`.

### B. `requirement_change` Pull Requests
Inspect the diff in `.github/business_requirements/*.md` against the whole-repository catalog and active configs:
- Identify every added, tightened, relaxed, or removed rule (`DQ-*`, `SLS-*`, `FIN-*`, `SW-*`, `PII-*`).
- Check every warehouse model/column affected by that rule, not just a single table.

## Coupled Multi-Skill Selection Rules
`tools/static_checks/run_checks.py` cross-checks `rules_config.yml` against `dbt` tests. Select **both** skills when coupled rules change:
- Enum domain change (`DQ-VAL-01`, `SLS-01..03`, `FIN-01..06`) -> select `custom-policy-yaml` **and** `dbt-generic-tests`.
- Numeric bound rule change (`DQ-VAL-02`, `SLS-04..06`, `FIN-07..08`) -> select `custom-policy-yaml` **and** `dbt-generic-tests`.
- Natural business key list change (`SLS-07`) -> select `custom-policy-yaml` **and** `dbt-generic-tests`.
- Required multi-column singular SQL test change (`DQ-CON-02`) -> select `dbt-singular-tests` **and** `custom-policy-yaml` (`required_singular_tests`).
- New structural/AST rule not expressible via existing `rules_config.yml` keys or `.sqlfluff` -> select `custom-validator-python` (and `custom-policy-yaml` if adding a new config key).

## Upstream SQL Immutability & No-Op Rules
- **Immutable transformation SQL:** The agent can never edit `models/**/*.sql`, `snapshots/**/*.sql`, `macros/**/*.sql`, or `seeds/*.csv`.
- **Upstream SQL defects:** If a `code_change` PR introduces a defect in `.sql` (such as wrong SQL column order under `SW-COD-03`, PII column leak under `PII-02`, `JOIN` in `staging` under `SW-ARC-01`, or missing `FIN-10` filter), do **not** propose gaps that weaken `rules_config.yml` or `.sqlfluff` to hide the defect. Include only legitimate missing test/metadata gaps (if any) and note the upstream SQL violation in `rationale`.
- **Fast `no-op` exit:** When existing static checks already cover the change (or only upstream `.sql` fixes are needed with zero missing static checks), set `needs_changes = false`, `gaps = []`, and `selected_skills = []`.
