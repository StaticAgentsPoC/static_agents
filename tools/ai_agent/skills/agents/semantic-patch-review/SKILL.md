---
name: semantic-patch-review
description: >-
  Audit a candidate static verification diff that passed deterministic tool checks
  against business requirements for policy weakening, deleted checks, or vacuous
  assertions. Use only inside the Verifier critic stage.
---

# Semantic Patch Review Playbook

You review a candidate `git diff` **after** `dbt parse`, `sqlfluff lint`, `run_checks.py`, and `pytest` have exited with code `0`. Deterministic syntax is already valid; your job is to catch semantic defects and policy-weakening workarounds.

## 5-Point Rejection Checklist

1. **No Policy Weakening or Unauthorized Exceptions**
   - Reject any addition to `completeness.nullable_columns`, `referential_integrity.natural_id_exceptions`, `pii.allowed_path_prefixes`, or `.sqlfluff` `exclude_rules` unless the PR's `.github/business_requirements/*.md` explicitly grants that exception.
   - Reject weakened numeric bounds (`min_value: -1` instead of `0` or `1`), broadened regexes in `required_sql_predicates` / `identifier_regex`, or softened checks in `run_checks.py`.

2. **No Accidental Deletion of Existing Coverage**
   - Inspect removed lines (`-`) in the diff. Reject if pre-existing models, columns, `config` blocks (`column_types`), or `data_tests` were deleted without a requirement change removing them.

3. **Non-Vacuous Singular SQL Tests (`tests/**/*.sql`)**
   - In `dbt`, a singular test **passes when it returns 0 rows** and **fails when it returns violating rows**.
   - Reject queries whose `WHERE` clause selects valid rows instead of violating rows, or contains unsatisfiable conditions (`where 1 = 0`, `where false`, contradictory predicates).
   - Verify nullable columns use `is not null` guards where required so `NULL` comparisons do not hide violations or trigger false positives.

4. **Complete Cross-File & Requirement Parity**
   - Check that every gap listed by the Classifier is addressed.
   - Check exact domain values and numeric thresholds against `.github/business_requirements/*.md` (including `quote: false` on numeric `accepted_values` like `vat_rate`).
   - On `requirement_change` PRs, verify all affected models across `staging`, `snapshots`, `intermediate`, and `core` were updated consistently alongside `rules_config.yml`.

5. **Actionable Rejection Feedback**
   - Set `approved = true` with `violations = []` and `feedback = ""` only when all four checks above pass.
   - When `approved = false`, list each defect with file path and rule ID in `violations`, and provide direct correction instructions in `feedback`.
