---
name: custom-policy-yaml
description: >-
  Update declarative static verification parameters in tools/static_checks/rules_config.yml.
  Use when business requirements update PII columns or allowed zones, lifecycle-nullable
  columns, FK exceptions, enum_domains, numeric_ranges, unique_business_columns,
  required_singular_tests, column_order classification, or required_sql_predicates.
  Do not use when new Python AST check logic is needed in run_checks.py.
allowed_paths:
  - tools/static_checks/rules_config.yml
---

# Custom Static Policy Configuration (`tools/static_checks/rules_config.yml`)

## `RulesConfig` Schema Contract
`tools/static_checks/run_checks.py` validates `rules_config.yml` strictly with Pydantic (`RulesConfig`). Keep all top-level keys present and properly typed:

- `identifier_regex: str` — regex for model and column identifiers (`"^[a-z][a-z0-9_]*$"` for `SW-COD-01`).
- `pii`:
  - `classified_columns: list[str]` — PII column names (`PII-01`, `PII-02`).
  - `allowed_path_prefixes: list[str]` — repository path prefixes permitted to hold PII (`seeds/`, `models/staging/`, `snapshots/`, `models/core/pii/`, `models/marts/pii/`).
- `completeness`:
  - `require_descriptions: bool` — enforces non-empty model/seed/snapshot/column descriptions (`SW-DOC-02`).
  - `nullable_columns: list[str]` — columns exempt from mandatory `not_null` (`DQ-CMP-01`).
- `referential_integrity`:
  - `fk_suffix: str` (`"_id"`)
  - `natural_id_exceptions: list[str]` — `<model>.<column>` entries exempt from `relationships` (`DQ-CON-01`).
- `enum_domains: dict[str, list[str | float | int]]` — column name -> allowed values (`DQ-VAL-01`).
- `numeric_ranges`:
  - `min_one_columns: list[str]` — columns requiring `accepted_range` `min_value: 1` (`SLS-04`).
  - `non_negative_suffixes: list[str]` — suffixes requiring `accepted_range` `min_value: 0` (`_amount`, `_price`, `_cost`, `_fee`, `_count`).
  - `non_negative_prefixes: list[str]` — prefixes requiring `accepted_range` `min_value: 0` (`units_`).
- `unique_business_columns: list[str]` — `<model>.<column>` entries requiring `unique` (`SLS-07`).
- `required_singular_tests: list[str]` — singular SQL test stems required under `tests/<stem>.sql` (`DQ-CON-02`).
- `column_order`:
  - `metric_extra_suffixes: list[str]` (`["_rate"]`)
  - `boolean_prefixes: list[str]` (`["is_", "has_"]`)
  - `temporal_suffixes: list[str]` (`["_date", "_at"]`)
  - `temporal_exact: list[str]` (`["dbt_valid_from", "dbt_valid_to"]`)
- `required_sql_predicates: dict[str, str]` — `<model_name>: "<case-insensitive regex>"` checked against uncommented model SQL (`FIN-10`).

## Mandatory Cross-File Parity with `dbt` Tests
`run_checks.py` verifies that `dbt` schema/test files match `rules_config.yml`:
1. Changing `enum_domains` -> also update `accepted_values` in every affected model's `_*.yml` (`dbt-generic-tests`).
2. Changing `numeric_ranges` -> also add/update `dbt_utils.accepted_range` in every affected model's `_*.yml` (`dbt-generic-tests`).
3. Changing `unique_business_columns` -> also add/update `unique` in the target model's `_*.yml` (`dbt-generic-tests`).
4. Adding to `required_singular_tests` -> also create `tests/<stem>.sql` (`dbt-singular-tests`).
5. `pytest tools/static_checks/test_run_checks.py` runs synthetic fixtures (`order_status`, `required_singular_tests`) against `rules_config.yml`; if modifying those keys breaks a synthetic fixture, update `tools/static_checks/test_run_checks.py` accordingly.

## Anti-Weakening Rule
Never add entries to `nullable_columns`, `natural_id_exceptions`, or `pii.allowed_path_prefixes` to make a failing Code PR pass unless `.github/business_requirements/*.md` explicitly authorizes that exception.
