#!/usr/bin/env python3
"""Static architectural & data-quality rule validator (Sections 3.2.1 & 3.3.2).

Validates `target/manifest.json`, SQL sources, and YAML metadata against
`rules_config.yml` without connecting to or querying a database.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

from pydantic import BaseModel
import yaml


class PiiPolicy(BaseModel):
    classified_columns: list[str]
    allowed_path_prefixes: list[str]


class CompletenessPolicy(BaseModel):
    require_descriptions: bool
    nullable_columns: list[str]


class ReferentialPolicy(BaseModel):
    fk_suffix: str
    natural_id_exceptions: list[str]


class NumericRangePolicy(BaseModel):
    min_one_columns: list[str]
    non_negative_suffixes: list[str]
    non_negative_prefixes: list[str]


class ColumnOrderPolicy(BaseModel):
    metric_extra_suffixes: list[str] = ["_rate"]
    boolean_prefixes: list[str] = ["is_", "has_"]
    temporal_suffixes: list[str] = ["_date", "_at"]
    temporal_exact: list[str] = ["dbt_valid_from", "dbt_valid_to"]


class RulesConfig(BaseModel):
    identifier_regex: str
    pii: PiiPolicy
    completeness: CompletenessPolicy
    referential_integrity: ReferentialPolicy
    enum_domains: dict[str, list[str | float]]
    numeric_ranges: NumericRangePolicy
    unique_business_columns: list[str]
    required_singular_tests: list[str] = []
    column_order: ColumnOrderPolicy = ColumnOrderPolicy()
    required_sql_predicates: dict[str, str] = {}


def normalize_path(path_str: str) -> str:
    return path_str.replace("\\", "/").lstrip("./")


def collect_tests_by_node_and_col(
    manifest: dict[str, Any],
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Index generic dbt tests attached to (node_name, column_name)."""
    indexed: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for node in manifest.get("nodes", {}).values():
        if node.get("resource_type") != "test":
            continue
        test_meta = node.get("test_metadata")
        if not test_meta:
            continue
        col_name = node.get("column_name") or (test_meta.get("kwargs") or {}).get("column_name")
        if not col_name:
            continue
        attached = node.get("attached_node")
        target_names: list[str] = []
        if attached and attached in manifest.get("nodes", {}):
            target_names.append(manifest["nodes"][attached]["name"])
        else:
            for dep in node.get("depends_on", {}).get("nodes", []):
                if dep in manifest.get("nodes", {}):
                    target_names.append(manifest["nodes"][dep]["name"])
                    break
        for tname in target_names:
            indexed.setdefault((tname, col_name), []).append(test_meta)
    return indexed


def extract_sql_select_columns(raw_sql: str) -> list[str]:
    """Extract final top-level projection column names from model/snapshot SQL."""
    cleaned = re.sub(r"\{%.*?%\}", " ", raw_sql, flags=re.DOTALL)
    cleaned = re.sub(r"\{\{.*?\}\}", " __jinja_expr__ ", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"--[^\n]*", " ", cleaned)

    depth_at: list[int] = []
    depth = 0
    for ch in cleaned:
        depth_at.append(depth)
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)

    top_selects = [
        m for m in re.finditer(r"\bselect\b", cleaned, flags=re.IGNORECASE) if depth_at[m.start()] == 0
    ]
    if not top_selects:
        return []

    sel_end = top_selects[-1].end()
    from_end = len(cleaned)
    for fm in re.finditer(r"\bfrom\b", cleaned[sel_end:], flags=re.IGNORECASE):
        if depth_at[sel_end + fm.start()] == 0:
            from_end = sel_end + fm.start()
            break
    select_body = cleaned[sel_end:from_end]

    cols: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in select_body:
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            cols.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        cols.append("".join(buf).strip())

    result: list[str] = []
    for item in cols:
        if not item:
            continue
        as_match = re.search(r"\bas\s+([a-zA-Z0-9_]+)\s*$", item, flags=re.IGNORECASE)
        if as_match:
            result.append(as_match.group(1))
        else:
            ident_match = re.search(r"([a-zA-Z0-9_]+)\s*$", item)
            if ident_match:
                result.append(ident_match.group(1))
    return result


def classify_layer(rel_path: str) -> str:
    if rel_path.startswith("seeds/"):
        return "seeds"
    if rel_path.startswith("models/staging/"):
        return "staging"
    if rel_path.startswith("snapshots/"):
        return "snapshots"
    if rel_path.startswith("models/intermediate/"):
        return "intermediate"
    if rel_path.startswith("models/core/"):
        return "core"
    if rel_path.startswith("models/marts/"):
        return "marts"
    return "other"


def classify_column_group(idx: int, col_name: str, cfg: RulesConfig) -> tuple[int, str]:
    """Map column to its SW-COD-03 semantic group (0: pk -> 5: timestamps)."""
    if idx == 0:
        return 0, "pk"
    if col_name.endswith(cfg.referential_integrity.fk_suffix):
        return 1, "fk"
    if any(col_name.startswith(pfx) for pfx in cfg.column_order.boolean_prefixes):
        return 4, "booleans"
    if any(col_name.endswith(sfx) for sfx in cfg.column_order.temporal_suffixes) or (
        col_name in cfg.column_order.temporal_exact
    ):
        return 5, "timestamps"
    metric_suffixes = tuple(cfg.numeric_ranges.non_negative_suffixes + cfg.column_order.metric_extra_suffixes)
    if (
        col_name in cfg.numeric_ranges.min_one_columns
        or col_name.endswith(metric_suffixes)
        or any(col_name.startswith(pfx) for pfx in cfg.numeric_ranges.non_negative_prefixes)
    ):
        return 3, "metrics"
    return 2, "attributes"


def run_validation(repo_root: Path, config_path: Path) -> list[str]:
    errors: list[str] = []
    manifest_path = repo_root / "target" / "manifest.json"
    if not manifest_path.exists():
        return [f"Missing dbt manifest at {manifest_path}; run 'dbt parse' first."]

    cfg = RulesConfig.model_validate(yaml.safe_load(config_path.read_text(encoding="utf-8")))
    ident_re = re.compile(cfg.identifier_regex)
    pii_set = set(cfg.pii.classified_columns)
    nullable_set = set(cfg.completeness.nullable_columns)
    nat_id_exceptions = set(cfg.referential_integrity.natural_id_exceptions)
    unique_biz_set = set(cfg.unique_business_columns)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    nodes: dict[str, dict[str, Any]] = manifest.get("nodes", {})
    tests_idx = collect_tests_by_node_and_col(manifest)

    core_names = {
        n["name"]
        for n in nodes.values()
        if n.get("resource_type") == "model"
        and normalize_path(n.get("original_file_path", "")).startswith("models/core/")
    }

    for uid, node in sorted(nodes.items()):
        rtype = node.get("resource_type")
        if rtype not in {"seed", "model", "snapshot"}:
            continue

        name: str = node["name"]
        rel_path = normalize_path(node.get("original_file_path", ""))
        layer = classify_layer(rel_path)

        # 1. Identifier lowercase regex (SW-COD-01)
        if not ident_re.match(name):
            errors.append(f"[{name}] Identifier violates lowercase pattern {cfg.identifier_regex} (SW-COD-01).")

        # 2. Resource description completeness (SW-DOC-02)
        if cfg.completeness.require_descriptions and not (node.get("description") or "").strip():
            errors.append(f"[{name}] Missing resource description in YAML (SW-DOC-02).")

        if rtype == "seed":
            if not re.match(r"^raw_(pay|shop)__[a-z0-9_]+$", name):
                errors.append(f"[{name}] Seed name must match raw_<pay|shop>__<entity> (SW-COD-02).")
            continue

        mat = (node.get("config") or {}).get("materialized")
        raw_code: str = node.get("raw_code") or ""
        dep_uids: list[str] = (node.get("depends_on") or {}).get("nodes") or []
        dep_nodes = [nodes[d] for d in dep_uids if d in nodes]

        # 3. Layer naming, materialization, and DAG isolation (SW-ARC-01..04, SW-COD-02)
        if layer == "staging":
            if not re.match(r"^stg_\d{2}_(pay|shop)__[a-z0-9_]+$", name):
                errors.append(f"[{name}] Staging name must match stg_<dd>_<pay|shop>__<entity> (SW-COD-02).")
            if mat != "view":
                errors.append(f"[{name}] Staging model must be materialized='view', got '{mat}' (SW-ARC-01).")
            if len(dep_nodes) != 1 or dep_nodes[0].get("resource_type") != "seed":
                errors.append(f"[{name}] Staging model must reference exactly 1 raw seed (1:1) (SW-ARC-01).")
            if re.search(r"\b(join|group\s+by)\b", raw_code, flags=re.IGNORECASE):
                errors.append(f"[{name}] JOIN and GROUP BY are forbidden in staging SQL (SW-ARC-01).")

        elif layer == "snapshots":
            if not re.match(r"^snp_\d{2}_shop__[a-z0-9_]+$", name):
                errors.append(f"[{name}] Snapshot name must match snp_<dd>_shop__<entity> (SW-COD-02).")
            scfg = node.get("config") or {}
            if scfg.get("strategy") != "timestamp" or scfg.get("updated_at") != "updated_at":
                errors.append(f"[{name}] Snapshot must use strategy='timestamp' and updated_at='updated_at' (SW-ARC-01).")
            if not scfg.get("unique_key"):
                errors.append(f"[{name}] Snapshot must define unique_key (SW-ARC-01).")
            if any(classify_layer(normalize_path(d.get("original_file_path", ""))) != "staging" for d in dep_nodes):
                errors.append(f"[{name}] Snapshots may only reference staging models (SW-ARC-01).")

        elif layer == "intermediate":
            m = re.match(r"^int_(\d)\d_(pay|shop)__[a-z0-9_]+$", name)
            if not m:
                errors.append(f"[{name}] Intermediate name must match int_<wave><seq>_<pay|shop>__<entity> (SW-COD-02).")
            if mat != "view":
                errors.append(f"[{name}] Intermediate model must be materialized='view', got '{mat}' (SW-ARC-01).")
            cur_wave = int(m.group(1)) if m else 0
            for d in dep_nodes:
                d_layer = classify_layer(normalize_path(d.get("original_file_path", "")))
                if d_layer not in {"staging", "snapshots", "intermediate"}:
                    errors.append(f"[{name}] Intermediate cannot reference layer '{d_layer}' ({d['name']}) (SW-ARC-01).")
                if d_layer == "intermediate":
                    dm = re.match(r"^int_(\d)\d_", d["name"])
                    if dm and int(dm.group(1)) >= cur_wave:
                        errors.append(
                            f"[{name}] Wave ordering violation: wave {cur_wave} references {d['name']} (SW-ARC-01)."
                        )

        elif layer == "core":
            if not re.match(r"^(dim|fct)_[a-z0-9_]+$", name) or re.search(r"_\d{2}_", name):
                errors.append(f"[{name}] Core table must use unnumbered dim_*/fct_* naming (SW-COD-02).")
            if mat != "incremental":
                errors.append(
                    f"[{name}] Core model must be materialized='incremental' (no full-refresh), got '{mat}' (SW-ARC-02/04)."
                )
            uk = (node.get("config") or {}).get("unique_key")
            if not uk:
                errors.append(f"[{name}] Incremental core model must define unique_key (SW-ARC-04).")
            if "is_incremental()" not in raw_code:
                errors.append(f"[{name}] Incremental core model must include an is_incremental() filter (SW-ARC-04).")
            for d in dep_nodes:
                d_layer = classify_layer(normalize_path(d.get("original_file_path", "")))
                if d_layer in {"seeds", "marts"}:
                    errors.append(f"[{name}] Core model cannot reference '{d_layer}' ({d['name']}) (SW-ARC-01).")

        # Required domain filter predicates in model SQL (FIN-10)
        if name in cfg.required_sql_predicates:
            pat = cfg.required_sql_predicates[name]
            uncommented_sql = re.sub(r"--[^\n]*", " ", raw_code)
            if not re.search(pat, uncommented_sql, flags=re.IGNORECASE):
                errors.append(
                    f"[{name}] Missing required domain filter pattern /{pat}/ in model SQL (FIN-10)."
                )

        elif layer == "marts":
            if mat != "view":
                errors.append(
                    f"[{name}] Exposed marts model must be materialized='view' (never expose '{mat}') (SW-ARC-02)."
                )
            if not name.startswith("v_") or name[2:] not in core_names:
                errors.append(f"[{name}] Mart view must be named v_<core_table_name> matching a core model (SW-COD-02).")
            if len(dep_nodes) != 1 or dep_nodes[0]["name"] != name[2:]:
                errors.append(f"[{name}] Mart view must project its 1:1 backing core model '{name[2:]}' (SW-ARC-01).")

        # 4. PII isolation & cross-domain reference ban (PII-01..03)
        pii_allowed = any(rel_path.startswith(pfx) for pfx in cfg.pii.allowed_path_prefixes)
        if not pii_allowed:
            for d in dep_nodes:
                d_path = normalize_path(d.get("original_file_path", ""))
                if d_path.startswith("models/core/pii/") or d_path.startswith("models/marts/pii/"):
                    errors.append(f"[{name}] Non-PII model cannot reference PII vault model {d['name']} (PII-03).")

        # 5. Column metadata, PII checks, and declarative data-quality tests
        yaml_cols: dict[str, dict[str, Any]] = node.get("columns") or {}
        sql_cols = extract_sql_select_columns(raw_code)
        if layer == "snapshots":
            if "dbt_scd_id" not in sql_cols:
                sql_cols.insert(0, "dbt_scd_id")
            for scd_col in ("dbt_valid_from", "dbt_valid_to"):
                if scd_col not in sql_cols:
                    sql_cols.append(scd_col)

        for sc in sql_cols:
            if sc != "__jinja_expr__" and sc not in yaml_cols:
                errors.append(f"[{name}.{sc}] SQL column missing from YAML schema declaration (SW-DOC-01).")

        ordered_cols = list(yaml_cols.keys())
        if not ordered_cols:
            errors.append(f"[{name}] No columns declared in YAML (SW-DOC-01).")
            continue

        # Enforce deterministic semantic column ordering & SQL-to-YAML order alignment (SW-COD-03)
        prev_rank = -1
        prev_group = "pk"
        for c_idx, c_name in enumerate(ordered_cols):
            c_rank, c_group = classify_column_group(c_idx, c_name, cfg)
            if c_rank < prev_rank:
                errors.append(
                    f"[{name}.{c_name}] Column group '{c_group}' appears after '{prev_group}'; "
                    "expected pk -> fk -> attributes -> metrics -> booleans -> timestamps (SW-COD-03)."
                )
            else:
                prev_rank = c_rank
                prev_group = c_group

        comparable_sql = [sc for sc in sql_cols if sc != "__jinja_expr__" and sc in yaml_cols]
        comparable_yaml = [yc for yc in ordered_cols if yc in comparable_sql]
        if comparable_sql != comparable_yaml:
            errors.append(
                f"[{name}] SQL SELECT column order {comparable_sql} does not match YAML order {comparable_yaml} (SW-COD-03)."
            )

        pk_col = ordered_cols[0]
        if layer == "core":
            uk = (node.get("config") or {}).get("unique_key")
            if uk and uk != pk_col:
                errors.append(f"[{name}] unique_key '{uk}' does not match 1st PK column '{pk_col}' (SW-ARC-04).")

        for idx, (col_name, col_meta) in enumerate(yaml_cols.items()):
            if not ident_re.match(col_name):
                errors.append(f"[{name}.{col_name}] Column name violates lowercase pattern (SW-COD-01).")
            if cfg.completeness.require_descriptions and not (col_meta.get("description") or "").strip():
                errors.append(f"[{name}.{col_name}] Missing column description in YAML (SW-DOC-02).")
            if not pii_allowed and col_name in pii_set:
                errors.append(f"[{name}.{col_name}] Classified PII column leaked into '{rel_path}' (PII-02).")

            # Exposed v_* views only project tested core tables; tests are enforced on staging/snapshots/int/core
            if layer == "marts":
                continue

            col_tests = tests_idx.get((name, col_name), [])
            test_names = {t.get("name") for t in col_tests}

            # PK rules (1st column)
            if idx == 0:
                if not col_name.endswith(cfg.referential_integrity.fk_suffix):
                    errors.append(f"[{name}.{col_name}] 1st column (PK) must end with '{cfg.referential_integrity.fk_suffix}'.")
                if "unique" not in test_names or "not_null" not in test_names:
                    errors.append(f"[{name}.{col_name}] Primary key must declare unique and not_null (DQ-UNQ-01).")

            # Mandatory not_null (DQ-CMP-01)
            if col_name not in nullable_set and "not_null" not in test_names:
                errors.append(f"[{name}.{col_name}] Non-nullable column missing not_null test (DQ-CMP-01).")

            # FK relationships (DQ-CON-01)
            if (
                idx > 0
                and col_name.endswith(cfg.referential_integrity.fk_suffix)
                and f"{name}.{col_name}" not in nat_id_exceptions
                and "relationships" not in test_names
            ):
                errors.append(f"[{name}.{col_name}] Foreign key missing relationships test (DQ-CON-01).")

            # Enumerated domains (DQ-VAL-01)
            if col_name in cfg.enum_domains:
                expected_vals = [str(v) for v in cfg.enum_domains[col_name]]
                av_tests = [t for t in col_tests if t.get("name") == "accepted_values"]
                if not av_tests:
                    errors.append(f"[{name}.{col_name}] Enum column missing accepted_values test (DQ-VAL-01).")
                else:
                    actual_vals = [str(v) for v in (av_tests[0].get("kwargs") or {}).get("values", [])]
                    if sorted(actual_vals) != sorted(expected_vals):
                        errors.append(
                            f"[{name}.{col_name}] accepted_values {actual_vals} != expected {expected_vals}."
                        )

            # Numeric bounds (DQ-VAL-02)
            needs_min_one = col_name in cfg.numeric_ranges.min_one_columns
            needs_non_neg = any(
                col_name.endswith(sfx) for sfx in cfg.numeric_ranges.non_negative_suffixes
            ) or any(col_name.startswith(pfx) for pfx in cfg.numeric_ranges.non_negative_prefixes)

            if needs_min_one or needs_non_neg:
                expected_min = 1 if needs_min_one else 0
                ar_tests = [t for t in col_tests if t.get("name") == "accepted_range"]
                if not ar_tests:
                    errors.append(
                        f"[{name}.{col_name}] Numeric column missing dbt_utils.accepted_range >= {expected_min} (DQ-VAL-02)."
                    )
                else:
                    actual_min = (ar_tests[0].get("kwargs") or {}).get("min_value")
                    if actual_min != expected_min:
                        errors.append(
                            f"[{name}.{col_name}] accepted_range min_value={actual_min}, expected {expected_min}."
                        )

            # Unique natural business keys (SLS-07)
            if f"{name}.{col_name}" in unique_biz_set and "unique" not in test_names:
                errors.append(f"[{name}.{col_name}] Business key missing unique test (SLS-07).")

    # 6. Required multi-column singular SQL tests in tests/*.sql (DQ-CON-02)
    singular_test_names = {
        n["name"]
        for n in nodes.values()
        if n.get("resource_type") == "test"
        and not n.get("test_metadata")
        and normalize_path(n.get("original_file_path", "")).startswith("tests/")
    }
    for req_test in cfg.required_singular_tests:
        if req_test not in singular_test_names:
            errors.append(
                f"[tests/{req_test}.sql] Missing required singular SQL test in manifest (DQ-CON-02)."
            )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Run static repository & data-quality checks.")
    parser.add_argument("repo_root", nargs="?", default=".", help="Path to dbt repository root")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parent / "rules_config.yml",
        help="Path to declarative rules_config.yml",
    )
    args = parser.parse_args()

    violations = run_validation(Path(args.repo_root).resolve(), args.config.resolve())
    if violations:
        print(f"[FAIL] Static verification found {len(violations)} violation(s):")
        for v in violations:
            print(f"  - {v}")
        return 1

    print("[OK] Static verification passed: 0 violations across all layers, PII boundaries, and YAML schemas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
