---
name: dbt-generic-tests
description: >-
  Author and update dbt 1.10 YAML schema metadata and generic data_tests in
  models/**/_*.yml, snapshots/_snapshots.yml, and seeds/_seeds.yml. Use when adding
  or modifying columns, models, descriptions, not_null, unique, relationships,
  accepted_values, or dbt_utils.accepted_range checks. Do not use for multi-column
  SQL assertions in tests/*.sql or SQLFluff INI rules.
allowed_paths:
  - models/**/_*.yml
  - snapshots/_snapshots.yml
  - seeds/_seeds.yml
---

# dbt 1.10 Schema YAML & Generic Data Tests

## Target Files & Top-Level Keys
- `models/**/_*_models.yml` -> `version: 2` + `models:`
- `snapshots/_snapshots.yml` -> `version: 2` + `snapshots:`
- `seeds/_seeds.yml` -> `version: 2` + `seeds:`

## Layer-Specific Contracts (Enforced by `run_checks.py`)
1. **`staging`, `intermediate`, `core` (`models/**/_*_models.yml`):**
   - Declare every SQL `SELECT` column in **exact SQL order** (`1. pk (*_id)` -> `2. fk (*_id)` -> `3. attributes` -> `4. metrics` -> `5. booleans` -> `6. dates/timestamps`; `SW-COD-03`, `SW-DOC-01`).
   - Provide a non-empty `description` on every model and every column (`SW-DOC-02`).
   - **1st column (PK):** must end with `_id` and declare `[unique, not_null]` (`DQ-UNQ-01`). On `core` models, the 1st column must match `config(unique_key=...)` (`SW-ARC-04`).
   - **Non-nullable columns (`DQ-CMP-01`):** declare `not_null` on every column except those in `completeness.nullable_columns` (`pesel`, `b2b_nip`, `shipped_at`, `delivered_at`, `first_shipped_at`, `last_delivered_at`, `first_succeeded_at`, `first_order_at`, `last_order_at`, `dbt_valid_to`).
   - **Foreign keys (`DQ-CON-01`):** every `*_id` column after index 0 (unless in `referential_integrity.natural_id_exceptions`) must declare `relationships` to its target model and PK field.
   - **Enumerated domains (`DQ-VAL-01`):** columns in `enum_domains` must declare `accepted_values` with exact values matching `rules_config.yml`. Numeric enums (`vat_rate`) require `quote: false`.
   - **Numeric bounds (`DQ-VAL-02`):** `quantity` requires `dbt_utils.accepted_range` (`min_value: 1`, `inclusive: true`); columns ending in `_amount`, `_price`, `_cost`, `_fee`, `_count` or starting with `units_` require `dbt_utils.accepted_range` (`min_value: 0`, `inclusive: true`).
   - **Natural business keys (`SLS-07`):** `model.column` pairs in `unique_business_columns` require `unique` and `not_null`.
2. **`snapshots/_snapshots.yml`:**
   - Include `dbt`-generated SCD2 columns in order: `dbt_scd_id` as **1st column** (`[unique, not_null]`), then snapshot SQL columns, then `dbt_valid_from` (`[not_null]`) and `dbt_valid_to` (no `not_null`).
   - Retained natural keys listed in `natural_id_exceptions` (`snp_01_shop__addresses.address_id`, `snp_02_shop__products.product_id`) declare `[not_null]` without `relationships`.
3. **`models/marts/**/_*_models.yml` (`v_*` exposed views):**
   - Declare all projected columns in exact `1:1` SQL order with non-empty model and column `description`s.
   - **Do not** attach `data_tests` on `marts` views (tests run on the backing `core` tables).
4. **`seeds/_seeds.yml`:**
   - Provide non-empty `description` per seed and preserve any existing `config.column_types` mappings. Do not add `data_tests`.

## `dbt 1.10` Syntax Rules (Mandatory `arguments:` Block)
In `dbt 1.10`, parameterized generic tests **must** nest parameters under `arguments:`:

```yaml
version: 2

models:
  - name: stg_04_shop__categories
    description: Standardized product categories with statutory VAT rate.
    columns:
      - name: category_id
        description: Primary key of the product category.
        data_tests: [unique, not_null]
      - name: parent_category_id
        description: Foreign key to parent category.
        data_tests:
          - not_null
          - relationships:
              arguments:
                to: ref('stg_04_shop__categories')
                field: category_id
      - name: vat_rate
        description: Statutory VAT rate as a decimal fraction.
        data_tests:
          - not_null
          - accepted_values:
              arguments:
                values: [0.23, 0.08, 0.05, 0.00]
                quote: false
      - name: unit_price
        description: Net unit selling price.
        data_tests:
          - not_null
          - dbt_utils.accepted_range:
              arguments:
                min_value: 0
                inclusive: true
```
