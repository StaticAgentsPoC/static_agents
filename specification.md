# Repository Technical Specification (Sections 3.1, 3.2.1 & 3.2.2)

Concise engineering reference mapped `1:1` to Section **3.1** (`3.1.1` Functional Assumptions; `3.1.2` Solution Architecture; `3.1.3` `dbt` Model Layers & Repository Organization) and Section **3.2** (`3.2.1` Data Quality & Software Standards; `3.2.2` Formalization & Representation in the Repository). Full column-level schema and DAG: [lineage.md](lineage.md). Requirements: [data_quality_standards.md](.github/business_requirements/data_quality_standards.md) & [software_standards.md](.github/business_requirements/software_standards.md).

---

## 1. Functional Assumptions (`3.1.1`)

- **Why a custom reference repo:** Minimal operational overhead (no Airflow, BI tools, cloud accounts, or DB daemons); deterministic control over requirement evolution (Ch. 3.2 & 5.2); full structural realism (multi-source, 3NF, SCD2, incremental `core`, view-only consumer `marts`, PII vault).
- **Schema inspirations:**
  - *`dbt-labs/jaffle-shop` (`jaffle_shop_duckdb`) & `dbt Labs` Style Guide:* CSV seeds on `DuckDB`, `<source>__<entity>` double-underscore namespaces, `cents → decimal` macro, domain-split marts. Extended with `intermediate`, SCD2 snapshots, `core` storage vs. `v_*` exposure views, PII vault, and VAT/refunds.
  - *Olist E-Commerce:* `1:N` payment retries/methods + gateway fees (`pay`), multi-shipment fulfillment lifecycle.
  - *Looker `theLook eCommerce`:* `unit_cost` vs. `list_price` margins, item-level refunds, customer PII separation.
- **Domain & synthetic data:** Single-currency e-commerce (`shop` transactional DB + `pay` payment gateway exporting integer cents). Deterministic generator `tools/generate_seeds.py` (`--orders 50000 --seed 42`, ~16 MB across 9 CSVs).
- **GitHub-native boundary:** Repo code + `.github/business_requirements/*.md` (updated via dedicated requirement-only PRs) + GitHub Rulesets / `CODEOWNERS` + GitHub Actions.

---

## 2. Solution Architecture & Stack (`3.1.2`)

- **Strict static vs. dynamic boundary:**
  - *CI/CD (Ch. 3 & 4):* **100% static** (`dbt parse`, `sqlfluff lint`, containerized `tools/static_checks`). Zero DB materialization or row queries.
  - *Evaluation (Ch. 5 only):* Dynamic `dbt build` (`seed` → `snapshot` → `run` → `test`) on `DuckDB` used strictly as the mutation-testing oracle.
- **Why `DuckDB`:** Cloud warehouses add secrets/cost/latency; client–server RDBMS (`MySQL`/`PostgreSQL`) require service containers and `dbt-mysql` lacks modern `dbt-core` support; `DuckDB` runs in-process (`:memory:` for static `lint` target; `target/warehouse.duckdb` for Ch. 5).
- **Offline compilation & clean schemas:** No compile-time DB introspection (`run_query()`); custom `generate_schema_name` macro strips `dbt`'s default `main_` prefix so DB schemas match exact layer names.

| Layer | Component | Version | Role |
| :--- | :--- | :--- | :--- |
| Runtime | `Python` | `3.12.11` | Unified interpreter (`.python-version` + Docker; avoids `3.14` incompatibility in `dbt-core`). |
| Transformation | `dbt-core` | `~=1.10.0` | Static parsing (`dbt parse` → `target/manifest.json`) in CI; dynamic execution (`dbt build`) in Ch. 5 only. |
| Adapter / DB | `dbt-duckdb` + `duckdb` | `~=1.10.0` / `>=1.1.0` | Target SQL dialect for static compilation (`:memory:` `lint` target); `target/warehouse.duckdb` in Ch. 5. |
| `dbt` Packages | `dbt-labs/dbt_utils` | `1.3.0` | Surrogate keys (`generate_surrogate_key`) and generic YAML range tests. |
| SQL Linter | `sqlfluff` + `sqlfluff-templater-dbt` | `4.5.0` | CST-level static SQL checks (`LT`, `CP`, `AL`, `RF`, `AM`, `CV`) with finance directory overrides. |
| Custom Checks | `Docker` (`python:3.12.11-slim`), `PyYAML`, `Pydantic` | `~=6.0.2` / `~=2.11.0` | Containerized static validator inspecting `.yml`, `.sql`, and `manifest.json` against `rules_config.yml`. |
| Evaluation | `pytest` | `~=6.0` / `~=8.4.0` | Unit tests for static checks + Ch. 5 mutation-testing harness. |
| VCS & CI/CD | `Git` + `GitHub Actions` | `ubuntu-24.04` | PR quality gates (`actions/checkout@v4`, `actions/setup-python@v5`). |

```mermaid
flowchart LR
    subgraph GH["GitHub Repository & Isolated PR Streams"]
        REPO["Git Repo\n(models, snapshots, macros,\nYAML, .sqlfluff, requirements)"]
        REQ_PR["Requirement PRs\n(only .github/business_requirements/*.md\nprotected by Rulesets + CODEOWNERS)"]
        CODE_PR["Code PRs\n(SQL models, snapshots, YAML)"]
        CI["GitHub Actions (Static Only — Ch. 3 & 4)\n1. PR path-scope check\n2. dbt parse (manifest.json)\n3. sqlfluff lint\n4. docker static_checks"]
    end
    EVAL["DuckDB + dbt build + pytest\n(Dynamic Mutation Oracle — Ch. 5 Only)"]

    REQ_PR -->|"Triggers rule adaptation (Ch. 4)"| REPO
    CODE_PR --> REPO
    REPO --> CI
    REPO -.->|"seeds/*.csv + models (Ch. 5)"| EVAL
```

---

## 3. `dbt` Model Layers & Repository Organization (`3.1.3`)

- **3NF, per-folder waves & view-only exposure:** All tables obey 3NF, lowercase `snake_case`, and `pk → fk → attributes → metrics → booleans → dates/timestamps`. `<wave><seq>` resets per internal folder; `core` and exposed `marts` (`v_*`) carry clean business names without numbers.

| Layer | Path & DB Schema | Materialization | Models & Static Contract |
| :--- | :--- | :--- | :--- |
| **Raw Seeds** (`9`) | `seeds/` → `raw` | CSV (`seed`, Ch. 5 only) | `raw_pay__{refunds,transactions}`, `raw_shop__{addresses,categories,customers,order_items,orders,products,shipments}`. |
| **Staging** (`9`) | `models/staging/` → `staging` | `view` | `stg_01_pay__refunds` … `stg_09_shop__shipments`. Strict `1:1` with `raw_*` (sole layer allowed to `ref('raw_*')`). **No `JOIN` or `GROUP BY`.** |
| **Snapshots** (`2`) | `snapshots/` → `snapshots` | `snapshot` (SCD2) | `snp_01_shop__addresses`, `snp_02_shop__products` (`strategy='timestamp'`, `updated_at`). |
| **Intermediate** (`6`) | `models/intermediate/` → `intermediate` | `view` | **100% PII-free.** Wave `0x`: `int_01_pay__orders_paid`, `int_02_shop__customer_profiles`, `int_03_shop__order_items_priced`, `int_04_shop__orders_shipped`. Wave `1x`: `int_10_pay__order_items_refunded`, `int_11_shop__orders_totals`. |
| **Core Storage** (`9`) | `models/core/{sales,finance,pii}/` → `core` | `incremental` (`delete+insert`) | Internal physical tables (`unique_key` + `is_incremental()` on `updated_at`): `dim_customers`, `dim_products`, `fct_order_items`, `fct_orders`, `fct_payment_settlements`, `fct_refunds`, `fct_daily_revenue`, `dim_pii_addresses`, `dim_pii_customers`. |
| **Exposed Marts** (`9`) | `models/marts/{sales,finance,pii}/` → `sales`, `finance`, `pii` | `view` (**mandatory**) | Consumer views (`v_<core_name>`): `sales.{v_dim_customers,v_dim_products,v_fct_order_items,v_fct_orders}`, `finance.{v_fct_payment_settlements,v_fct_refunds,v_fct_daily_revenue}`, `pii.{v_dim_pii_addresses,v_dim_pii_customers}`. **No physical tables allowed; zero PII in `sales`/`finance`.** |

```text
repo/
├── .github/
│   ├── business_requirements/        # data_quality_standards.md & software_standards.md
│   ├── CODEOWNERS                    # Mandatory owner review of requirement/CI/check changes
│   └── workflows/ci.yml              # Static PR pipeline (+ requirement-PR scope isolation job)
├── macros/                           # generate_schema_name, round_money, cents_to_decimal
├── models/
│   ├── staging/                      # stg_01..stg_09 + _stg_models.yml
│   ├── intermediate/                 # int_01..int_04, int_10..int_11 + _int_models.yml
│   ├── core/{sales,finance,pii}/     # Incremental dim_*/fct_* tables + _core_*_models.yml
│   └── marts/{sales,finance,pii}/    # Exposed v_* consumer views + _*_models.yml
├── seeds/                            # _seeds.yml + 9 synthetic raw_*.csv
├── snapshots/                        # snp_01..snp_02 + _snapshots.yml
├── tests/                            # Singular SQL assertions (assert_fct_orders_chronology.sql)
├── tools/
│   ├── generate_seeds.py             # Deterministic 50k-order CSV generator
│   └── static_checks/                # Dockerfile, rules_config.yml, run_checks.py
└── {dbt_project.yml, packages.yml, profiles.yml, .sqlfluff, requirements.txt}
```

- **Static CI mode (Ch. 3–4):** `dbt deps --profiles-dir . && dbt parse --profiles-dir . --target lint && sqlfluff lint models/ snapshots/ tests/ && docker run ... pmag-static-checks`
- **Dynamic evaluation mode (Ch. 5):** `python tools/generate_seeds.py && dbt build --profiles-dir . && pytest`

---

## 4. Data Quality Rules & Software Standards (`3.2.1`)

Split into **two** concise specification files under `.github/business_requirements/` (`100%` satisfied on the `main` baseline; enforced statically via `SQLFluff` + `tools/static_checks/run_checks.py` and dynamically in Ch. 5 via `dbt test`):

### 4.1 Pure Data Quality Rules — [data_quality_standards.md](.github/business_requirements/data_quality_standards.md)
Anchored in **ISO/IEC 25012** (*Completeness, Consistency, Accuracy*) and **DAMA-DMBOK** (*Uniqueness, Validity*):
- **Completeness (`DQ-CMP-01`):** Mandatory `not_null` on PKs, FKs, attributes, metrics, booleans, and audit watermarks (with 10 lifecycle-nullable exceptions).
- **Uniqueness (`DQ-UNQ-01`, `SLS-07`):** PK (1st column) declares `unique` + `not_null`; natural business keys (`category_name`, `email`, `sku`) declare `unique` + `not_null`.
- **Consistency (`DQ-CON-01..02`):** Every FK (`*_id` after PK) declares `relationships` to its target PK; order lifecycle timestamps satisfy `ordered_at <= first_shipped_at <= last_delivered_at` via singular SQL test `tests/assert_fct_orders_chronology.sql`.
- **Validity & Accuracy (`DQ-VAL-01..02`, `SLS-01..06`, `FIN-01..08`, `FIN-10`):** `accepted_values` whitelists for all sales/finance enums & statutory `vat_rate` (`0.23, 0.08, 0.05, 0.00`); `dbt_utils.accepted_range >= 0` (`quantity >= 1`); approved-only recognition (`refund_status = 'succeeded'`, `settlement_status = 'settled'`).

### 4.2 Pure Software Engineering Standards — [software_standards.md](.github/business_requirements/software_standards.md)
Anchored in **IEEE SWEBOK (`ISO/IEC TR 19759`)**, **Sacha (`sacha2010`)**, and **ISO/IEC 25010** (*Maintainability: Modularity, Analyzability, Modifiability*):
- **Architectural & Design (`SW-ARC-01..02`):** Strict DAG layer flow (`raw → staging → snapshots/intermediate → core → marts`), no `JOIN`/`GROUP BY` in `staging`, **view-only exposure** in `marts` (`v_<core_name>`, physical tables forbidden), and zero full-refresh `table` models in `core`.
- **Coding (`SW-COD-01..04`):** Lowercase `snake_case` (`^[a-z][a-z0-9_]*$`), per-folder `<prefix>_<wave><seq>_<source>__<entity>` internally vs. unnumbered `dim_*`/`fct_*`/`v_*` externally, semantic suffixes, deterministic column order (`pk → fk → attributes → metrics → booleans → dates/timestamps`), max `100` chars, 4-space indent, explicit `AS`, qualified join columns, **`SELECT *` forbidden**.
- **Documentation (`SW-DOC-01..02`):** `1:1` SQL-to-YAML column parity and mandatory non-empty `description` on every seed, snapshot, model, and column.

### 4.3 Cross-Cutting Rules (*Na styku obu kategorii* — Describe Last in `3.2.1`)
Rules where a software design/coding pattern directly enforces a data-quality characteristic:

| Rule ID & File | Software Standard Anchor | Data Quality Anchor | Dual Enforcement Mechanism |
| :--- | :--- | :--- | :--- |
| **`SW-ARC-03` — 3NF Grain**<br>([software_standards.md](.github/business_requirements/software_standards.md)) | *SWEBOK Design* (relational normalization, Kent 1983) | *ISO 25012 Consistency* (prevents transitive/derived value drift) | Single-entity grain per model; no foreign attributes or intra-row derived totals. |
| **`SW-ARC-04` — Incremental Merge**<br>([software_standards.md](.github/business_requirements/software_standards.md)) | *SWEBOK Design & Construction* (`dbt` `incremental` macro/config contract) | *DAMA Uniqueness & ISO 25012 Completeness* (no duplicate PKs or dropped batches) | `run_checks.py` enforces `unique_key == 1st PK` + `is_incremental()` watermark in `core`. |
| **`FIN-09` — Fixed-Point SQL**<br>([data_quality_standards.md](.github/business_requirements/data_quality_standards.md)) | *SWEBOK Construction* (banned SQL types & explicit `CAST` convention) | *ISO 25012 Accuracy* (eliminates IEEE-754 floating-point rounding drift) | `SQLFluff` (`CV11` + `blocked_words: float, double, real`) in `core/finance` & `marts/finance`. |
| **`PII-01..03` — PII Vault Isolation**<br>([data_quality_standards.md](.github/business_requirements/data_quality_standards.md)) | *SWEBOK Design & ISO 25010 Security* (schema boundary & DAG `ref()` ban) | *ISO 25012 Confidentiality* (restricted access to 8 classified PII fields) | `run_checks.py` blocks PII column names and `*pii*` `ref()`s in `intermediate`, `sales`, `finance`. |

---

## 5. Formalization & Representation of Requirements in the Repository (`3.2.2`)

- **Semi-formal in-repository notation (*Docs-as-Code*):**
  - Stored in `.github/business_requirements/{data_quality_standards,software_standards}.md` under version control.
  - Each requirement combines a standard-aligned section heading, a stable rule ID, an optional `[Cross-Cutting]` marker (avoiding duplicate entries across the two files), and explicit machine-extractable literals (enum lists, numeric thresholds, regexes, layer paths).
  - **Rule-ID prefix dictionary (`<PREFIX>-<NN>`):**
    - `DQ-{CMP,UNQ,CON,VAL}`: general *Data Quality* (*Completeness*, *Uniqueness*, *Consistency*, *Validity*)
    - `SLS`, `FIN`, `PII`: domain rules (*Sales*, *Finance*, *Personally Identifiable Information*)
    - `SW-{ARC,COD,DOC}`: *Software* standards (*Architecture*, *Coding*, *Documentation*)
- **Dedicated Requirement-Change PRs & GitHub Validation:**
  - Requirement updates arrive exclusively as **separate Pull Requests modifying only `.github/business_requirements/*.md`**, strictly decoupled from developer PRs that modify `dbt` SQL models.
  - **Validation via GitHub rules (`3.2.2` & `3.3.4`):**
    1. **GitHub Rulesets / Branch Protection + `CODEOWNERS`:** require explicit review/approval on `.github/business_requirements/**` and passing status checks before merging to `main`.
    2. **CI Path-Scope Isolation Gate:** verifies that any PR touching `.github/business_requirements/*.md` modifies **only** requirement specification files (preventing mixed requirement + ad-hoc SQL diffs; in Ch. 4, opening/merging a Requirement PR triggers automated adaptation of static-verification configs).
- **Bidirectional traceability to formal executable configs (`ISO/IEC/IEEE 29148`, `sacha2010`):**

| Rule Class | Semi-Formal Source (`.md`) | Formal Executable Target(s) | Static Verifier |
| :--- | :--- | :--- | :--- |
| SQL syntax, layout, aliasing, `SELECT *`, `finance` `float` ban (`SW-COD-01/04`, `FIN-09`) | `software_standards.md`, `data_quality_standards.md` | `.sqlfluff`, `models/{core,marts}/finance/.sqlfluff` | `sqlfluff lint` (`templater = dbt`, `:memory:` target) |
| Column-level `not_null`, `unique`, `relationships`, `accepted_values`, `accepted_range` (`DQ-*`, `SLS-*`, `FIN-01..08`) | `data_quality_standards.md` | `seeds/_seeds.yml`, `snapshots/_snapshots.yml`, `models/**/_*_models.yml` | `dbt parse` (`manifest.json`) + `run_checks.py` checking test presence/kwargs against `rules_config.yml` |
| DAG layer isolation, wave order, `incremental` contract, `v_*` views, `1:1` YAML/descriptions, PII vault (`SW-ARC-*`, `SW-DOC-*`, `PII-*`) | `software_standards.md`, `data_quality_standards.md` | `dbt_project.yml`, SQL `config()`/`ref()`, `tools/static_checks/rules_config.yml` | `run_checks.py` (`Pydantic` schema + AST/manifest inspection, reporting exact rule IDs) |
| Multi-column / cross-table domain invariants (Ch. 4 & 5 scenarios) | `data_quality_standards.md` | Singular SQL tests (`tests/*.sql`) or custom `rules_config.yml` / `run_checks.py` checks | `dbt parse` (compiles singular test SQL & refs statically) + `run_checks.py` |

---

## 6. Citable References for Sections `3.1`, `3.2.1` & `3.2.2`

- **Requirements Engineering & Traceability (`3.2.2`):** ISO/IEC/IEEE, *"ISO/IEC/IEEE 29148:2018 Systems and software engineering — Life cycle processes — Requirements engineering"*, `<https://www.iso.org/standard/72089.html>` (plus `sacha2010` and `microsoft_iac_docs` already in `EE-dyplom.bib`).

- **Data Quality Model (`3.2.1`):** ISO/IEC, *"ISO/IEC 25012:2008 Software engineering — Software product Quality Requirements and Evaluation (SQuaRE) — Data quality model"*, `<https://www.iso.org/standard/35736.html>`.
- **Data Quality Dimensions (`Uniqueness`, `Validity` — `3.2.1`):** DAMA International, *"DAMA-DMBOK: Data Management Body of Knowledge"*, 2nd ed., Technics Publications, 2017, ISBN `978-1634622349`.
- **Software Engineering Standards Taxonomy (`Design, Construction, Documentation` — `3.2.1`):** IEEE Computer Society (eds. P. Bourque, R. E. Fairley), *"Guide to the Software Engineering Body of Knowledge (SWEBOK), Version 3.0"* / *"ISO/IEC TR 19759:2015"*, 2014, ISBN `978-0769551661` (plus `sacha2010` already in `EE-dyplom.bib`).
- **Software Product Quality Model (`Maintainability`, `Security` — `3.2.1`):** ISO/IEC, *"ISO/IEC 25010:2023 Systems and software engineering — Systems and software Quality Requirements and Evaluation (SQuaRE) — Product quality model"*, `<https://www.iso.org/standard/78176.html>`.
- **Embedded OLAP (`DuckDB` — `3.1.2`):** M. Raasveldt, H. Mühleisen, *"DuckDB: an Embeddable Analytical Database"*, Proc. ACM SIGMOD, 2019, pp. 1981–1984, DOI: `10.1145/3299869.3320212`.
- **3NF Relational Normalization (`3.1.3`, `3.2.1`):** W. Kent, *"A Simple Guide to Five Normal Forms in Relational Database Theory"*, Communications of the ACM, 26(2), 1983, pp. 120–125, DOI: `10.1145/358024.358054`.
- **Dimensional Modeling (`dim_`/`fct_`, SCD Type 2 — `3.1.3`):** R. Kimball, M. Ross, *"The Data Warehouse Toolkit: The Definitive Guide to Dimensional Modeling"*, 3rd ed., Wiley, 2013, ISBN `978-1118530801`.
- **`dbt` Layered Architecture & Best Practices (`3.1.3`, `3.2.1`):** dbt Labs, *"How we structure our dbt projects"*, `<https://docs.getdbt.com/best-practices/how-we-structure/1-guide-overview>`.
- **`dbt` Snapshots (SCD2) & Incremental Models (`3.1.3`):** dbt Labs, *"Add snapshots to your DAG"* (`<https://docs.getdbt.com/docs/build/snapshots>`) & *"Configure incremental models"* (`<https://docs.getdbt.com/docs/build/incremental-models>`).
- **Reference E-Commerce Schemas & Synthetic Seed Pattern (`3.1.1`):**
  - dbt Labs, *`jaffle_shop_duckdb`*, `<https://github.com/dbt-labs/jaffle_shop_duckdb>`.
  - Olist & A. Sionek, *"Brazilian E-Commerce Public Dataset by Olist"*, 2018, DOI: `10.34740/KAGGLE/DSV/195341`.
  - Google Cloud / Looker, *"theLook eCommerce Public Dataset"*, BigQuery Public Data.
- **Reused from Chapter 2 (`EE-dyplom.bib`):** `dbt_jinja_docs`, `dbt_tests_docs`, `dbt_manifest_docs`, `sqlfluff_docs`, `sqlfluff_dbt_docs`, `sqlfluff_rules_docs`, `github_actions_docs`, `microsoft_iac_docs`.
- **GitHub Rulesets & `CODEOWNERS` (`3.2.2`, `3.3.4`):** GitHub Docs, *"About rulesets"* (`<https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets>`) & *"About code owners"* (`<https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners>`).

---

## 7. Backlog Notes for Chapter 6 (`6.4 Proponowane dalsze kierunki prac`)

- **External requirements & issue-tracker integration:** Extend requirement ingestion beyond dedicated `.github/business_requirements/*.md` PRs to external enterprise platforms (e.g., **Jira**, **Confluence**, **Linear**) via webhooks / REST APIs so approved specification tickets automatically open or trigger rule-adaptation PRs in the repository.
