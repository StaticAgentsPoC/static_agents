# Software Engineering Standards (IEEE SWEBOK / ISO/IEC TR 19759 & ISO/IEC 25010)

Repository-wide architectural, coding, and documentation standards supporting **ISO/IEC 25010** *Maintainability* (*Modularity*, *Analyzability*, *Modifiability*). Rules marked **`[Cross-Cutting]`** simultaneously enforce an **ISO/IEC 25012** data-quality property.

> **Prefix Legend:** `SW-ARC` (*Software — Architecture & Design*) · `SW-COD` (*Software — Coding & Construction*) · `SW-DOC` (*Software — Documentation & Metadata*).

## 1. Architectural & Design Standards (SWEBOK — Software Design)
- **`SW-ARC-01` — Strict DAG layer flow:**
  - `staging` (`view`, `schema: staging`): strict `1:1` over `raw_*` seeds; **sole** layer allowed to `ref('raw_*')`; `JOIN` and `GROUP BY` are forbidden.
  - `snapshots` (`snapshot`, `schema: snapshots`): SCD Type 2 (`strategy='timestamp'`, `unique_key`, `updated_at='updated_at'`), referencing `staging` only.
  - `intermediate` (`view`, `schema: intermediate`): joins/aggregations over `staging`, `snapshots`, or lower-wave `intermediate` (`wave > max(upstream_wave)`); cannot reference `raw_*`, `core`, or `marts`.
  - `core` (`incremental`, `schema: core`): physical storage tables referencing `staging`, `snapshots`, or `intermediate` (or `core` rollups); cannot reference `raw_*` or `marts`.
  - `marts` (`view`, `schemas: sales, finance, pii`): `1:1` consumer views over `core` tables (`v_<core_table_name>`).
- **`SW-ARC-02` — View-only exposure & zero full-refresh:** Consumer models in `marts` must be materialized **exclusively as `view`s** (exposing physical `table` or `incremental` models is forbidden). Full-refresh `table` models are forbidden in `core`.
- **`SW-ARC-03` `[Cross-Cutting]` — 3NF normalization:** Every model represents one atomic entity/event grain; non-key columns depend strictly on the primary key (no transitive foreign attributes `a -> b -> c`, no redundant intra-row derived sums).
- **`SW-ARC-04` `[Cross-Cutting]` — Incremental merge contract:** Every `core` model must use `materialized='incremental'` (`incremental_strategy='delete+insert'`), declare `unique_key` matching its 1st PK column, and guard batch predicates with `{% if is_incremental() %}` on `updated_at`.

## 2. Coding Standards (SWEBOK — Software Construction)
- **`SW-COD-01` — Lowercase `snake_case`:** All filenames, model names, CTEs, aliases, SQL keywords/functions, and column names must match `^[a-z][a-z0-9_]*$`.
- **`SW-COD-02` — Layer & semantic naming conventions:**
  - Seeds (`raw`): `raw_<pay|shop>__<entity>`
  - Internal folders (`staging`, `snapshots`, `intermediate`): `<prefix>_<wave><seq>_<source>__<entity>` (`stg`, `snp`, `int`); `<wave><seq>` resets to `01` inside each folder.
  - Core storage (`core`): unnumbered `dim_<entity>` / `fct_<entity>` (`dim_pii_*` for PII vault tables).
  - Exposed marts (`sales`, `finance`, `pii`): unnumbered `v_<core_table_name>`.
  - Column suffixes: Keys `*_id` (`dbt_scd_id` on `snp_*`) | Money `*_amount`, `*_price`, `*_cost`, `*_fee` (`*_cents` in `raw_pay__*` only) | Rates `*_rate` | Counts `*_count` / `quantity` | Booleans `is_*`, `has_*` | Time `*_date`, `*_at`.
- **`SW-COD-03` — Deterministic column order:** `1. pk (*_id)` → `2. fk (*_id)` → `3. attributes` → `4. metrics` → `5. booleans` → `6. dates/timestamps`.
- **`SW-COD-04` — SQL layout & anti-pattern bans:** Max line length `100`, 4-space indentation, explicit `as` on table/column aliases, qualified column references in multi-table joins, and **`select *` strictly forbidden** (plus `FIN-09` `[Cross-Cutting]` banning `float`/`double`/`real` and enforcing `cast(...)` in `finance`).

## 3. Documentation Standards (SWEBOK — Maintenance & Configuration Management)
- **`SW-DOC-01` — `1:1` SQL-to-YAML column parity:** Every column projected by a model or snapshot in SQL must be explicitly declared in its layer `_*_models.yml` / `_snapshots.yml` schema file.
- **`SW-DOC-02` — Complete catalog descriptions:** Every seed, snapshot, model, and declared YAML column across all layers (including exposed `marts` `v_*` views) must carry a non-empty `description`.
