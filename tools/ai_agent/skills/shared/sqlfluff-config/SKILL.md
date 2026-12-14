---
name: sqlfluff-config
description: >-
  Configure SQLFluff 4.5.0 INI linting rules in root .sqlfluff and directory-scoped
  models/**/.sqlfluff files. Use when software or domain standards change SQL
  formatting, line length, indentation, capitalisation, aliasing, type-casting style,
  or blocked SQL data types/keywords. Do not use for dbt schema YAML or Python checks.
allowed_paths:
  - .sqlfluff
  - models/**/.sqlfluff
---

# SQLFluff 4.5.0 Configuration (`.sqlfluff` & `models/**/.sqlfluff`)

## Architecture & Directory Inheritance
- **Root `.sqlfluff`:** Defines repository-wide DuckDB + dbt templater settings (`max_line_length = 100`, 4-space indentation, lowercase `keywords`/`identifiers`/`functions`/`literals`/`types`, `aliasing = explicit`, and `exclude_rules = structure.column_order` so `ST06` does not conflict with `SW-COD-03` semantic column ordering).
- **Subdirectory overrides (`models/**/.sqlfluff`):** Inherit all settings from root `.sqlfluff` and add or override only domain-specific sections (for example, `models/core/finance/.sqlfluff` and `models/marts/finance/.sqlfluff` enforce `FIN-09`).

## Valid `SQLFluff 4.5.0` Section & Option Names
Use full `SQLFluff 4.5.0` rule paths in section headers:
- `[sqlfluff]`: `dialect = duckdb`, `templater = dbt`, `max_line_length = 100`, `exclude_rules = ...`
- `[sqlfluff:templater:dbt]`: `project_dir = .`, `profiles_dir = .`, `profile = reference_analytics`, `target = lint`
- `[sqlfluff:indentation]`: `indent_unit = space`, `tab_space_size = 4`
- `[sqlfluff:rules:capitalisation.keywords]` / `literals`: `capitalisation_policy = lower`
- `[sqlfluff:rules:capitalisation.identifiers]` / `functions` / `types`: `extended_capitalisation_policy = lower`
- `[sqlfluff:rules:aliasing.table]` / `aliasing.column`: `aliasing = explicit`
- `[sqlfluff:rules:convention.casting_style]`: `preferred_type_casting_style = cast`
- `[sqlfluff:rules:convention.blocked_words]`: `blocked_words = float,double,real` (comma-separated lowercase words, no spaces)

## Invariants & Anti-Weakening Rules
1. **Never alter `[sqlfluff:templater:dbt]` connection keys** (`project_dir`, `profiles_dir`, `profile`, `target = lint`) or `dialect = duckdb`.
2. **Never add rules to `exclude_rules`** to silence lint failures in a developer's SQL model; only exclude a rule when `.github/business_requirements/software_standards.md` explicitly removes or supersedes that requirement.
3. **Domain mirroring:** When a domain SQL rule applies to `finance` (or `sales` / `pii`), apply subdirectory `.sqlfluff` overrides consistently across both `models/core/<domain>/.sqlfluff` and `models/marts/<domain>/.sqlfluff` if both layers contain models for that domain.

## Minimal Subdirectory Override Example (`models/core/finance/.sqlfluff`)
```ini
[sqlfluff:rules:convention.casting_style]
preferred_type_casting_style = cast

[sqlfluff:rules:convention.blocked_words]
blocked_words = float,double,real
```
