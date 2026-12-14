---
name: dbt-singular-tests
description: >-
  Author and update multi-column or cross-model dbt singular SQL data tests under
  tests/**/*.sql. Use when enforcing row-level chronological, accounting, or
  cross-table invariants that single-column generic YAML tests cannot express.
  Do not use for single-column not_null, unique, accepted_values, or accepted_range checks.
allowed_paths:
  - tests/**/*.sql
---

# dbt Singular SQL Tests (`tests/**/*.sql`)

## Semantics & Naming
- File path: `tests/assert_<model_or_domain>_<invariant>.sql` (lowercase `snake_case`).
- **Failing-row contract:** A `dbt` singular test **passes when the query returns 0 rows** and **fails when it returns 1 or more rows**. The `WHERE` clause must select rows that **violate** the business rule (never valid rows, and never a vacuous `where 1 = 0`).
- Reference models exclusively through `{{ ref('model_name') }}` (never hardcode schema or table names).
- Guard nullable timestamps or optional attributes with `is not null` checks so `NULL` values are handled according to the business rule.

## DuckDB & `SQLFluff 4.5.0` Compliance (`sqlfluff lint tests/`)
`Verifier` lints `tests/` with `SQLFluff` (`dialect = duckdb`, `templater = dbt`). Every singular test SQL file must obey:
- **Lowercase everywhere:** all SQL keywords (`select`, `from`, `where`, `and`, `or`, `is not null`, `cast`, `as`), functions, types, aliases, and identifiers must be lowercase (`CP01`–`CP05`).
- **Indentation & line length:** 4-space indentation, max `100` characters per line (`LT01`, `LT02`, `LT05`).
- **Explicit aliasing & qualification:** always use explicit `as` for table and column aliases (`from {{ ref('fct_orders') }} as ord`), qualify every column with its table alias (`ord.order_id`), and never use `select *` (`AL01`, `AL02`, `AM04`, `RF02`).
- **Trailing newline & no trailing semicolon:** end the query without a `;` (dbt wraps singular tests inside a subquery) and end the file with a single newline.

## Coupled Policy Registration
When a business requirement mandates a permanent singular SQL test (such as `DQ-CON-02`), also register its filename stem (`assert_<name>`) under `required_singular_tests` in `tools/static_checks/rules_config.yml` (using `custom-policy-yaml`) so `run_checks.py` verifies its presence statically.

## Minimal Repository Example (`tests/assert_fct_orders_chronology.sql`)
```sql
-- Singular test: order lifecycle timestamps must be chronological
-- (ordered_at <= first_shipped_at <= last_delivered_at). Returns violating rows.
select
    ord.order_id,
    ord.ordered_at,
    ord.first_shipped_at,
    ord.last_delivered_at
from {{ ref('fct_orders') }} as ord
where
    (ord.first_shipped_at is not null and ord.first_shipped_at < ord.ordered_at)
    or (
        ord.last_delivered_at is not null
        and ord.first_shipped_at is not null
        and ord.last_delivered_at < ord.first_shipped_at
    )
```
