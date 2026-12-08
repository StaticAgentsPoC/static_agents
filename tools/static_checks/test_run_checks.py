"""Unit tests for the custom static repository validator (`run_checks.py`)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from run_checks import extract_sql_select_columns, run_validation

STATIC_CHECKS_DIR = Path(__file__).resolve().parent
REAL_CONFIG_PATH = STATIC_CHECKS_DIR / "rules_config.yml"
REPO_ROOT = STATIC_CHECKS_DIR.parents[1]


def _generic_test(
    uid: str,
    test_name: str,
    attached_uid: str,
    column_name: str,
    kwargs: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    meta_kwargs: dict[str, Any] = {"column_name": column_name}
    if kwargs:
        meta_kwargs.update(kwargs)
    return uid, {
        "resource_type": "test",
        "name": f"{test_name}_{column_name}",
        "column_name": column_name,
        "attached_node": attached_uid,
        "depends_on": {"nodes": [attached_uid]},
        "test_metadata": {"name": test_name, "kwargs": meta_kwargs},
    }


def _compliant_manifest() -> dict[str, Any]:
    """Build a minimal multi-layer dbt manifest satisfying every static rule."""
    nodes: dict[str, Any] = {
        "seed.p.raw_shop__orders": {
            "resource_type": "seed",
            "name": "raw_shop__orders",
            "original_file_path": "seeds/raw_shop__orders.csv",
            "description": "Raw shop orders CSV seed.",
            "columns": {},
        },
        "model.p.stg_01_shop__customers": {
            "resource_type": "model",
            "name": "stg_01_shop__customers",
            "original_file_path": "models/staging/stg_01_shop__customers.sql",
            "description": "Staged shop customers.",
            "config": {"materialized": "view"},
            "raw_code": "select customer_id, email from {{ ref('raw_shop__orders') }}",
            "depends_on": {"nodes": ["seed.p.raw_shop__orders"]},
            "columns": {
                "customer_id": {"description": "Customer primary key."},
                "email": {"description": "Customer email (PII allowed in staging)."},
            },
        },
        "model.p.dim_pii_customers": {
            "resource_type": "model",
            "name": "dim_pii_customers",
            "original_file_path": "models/core/pii/dim_pii_customers.sql",
            "description": "PII vault customer dimension.",
            "config": {"materialized": "incremental", "unique_key": "customer_id"},
            "raw_code": (
                "select customer_id, email from {{ ref('stg_01_shop__customers') }} "
                "{% if is_incremental() %}where updated_at > '2025-01-01'{% endif %}"
            ),
            "depends_on": {"nodes": ["model.p.stg_01_shop__customers"]},
            "columns": {
                "customer_id": {"description": "Customer primary key."},
                "email": {"description": "Customer unique email address."},
            },
        },
        "model.p.stg_02_shop__orders": {
            "resource_type": "model",
            "name": "stg_02_shop__orders",
            "original_file_path": "models/staging/stg_02_shop__orders.sql",
            "description": "Staged shop orders.",
            "config": {"materialized": "view"},
            "raw_code": (
                "select order_id, customer_id, order_status, net_amount, shipped_at "
                "from {{ ref('raw_shop__orders') }}"
            ),
            "depends_on": {"nodes": ["seed.p.raw_shop__orders"]},
            "columns": {
                "order_id": {"description": "Order primary key."},
                "customer_id": {"description": "Customer foreign key."},
                "order_status": {"description": "Order lifecycle status."},
                "net_amount": {"description": "Order net amount."},
                "shipped_at": {"description": "Nullable shipment timestamp."},
            },
        },
        "model.p.int_01_shop__orders_enriched": {
            "resource_type": "model",
            "name": "int_01_shop__orders_enriched",
            "original_file_path": "models/intermediate/int_01_shop__orders_enriched.sql",
            "description": "Intermediate enriched orders.",
            "config": {"materialized": "view"},
            "raw_code": "select order_id, net_amount from {{ ref('stg_02_shop__orders') }}",
            "depends_on": {"nodes": ["model.p.stg_02_shop__orders"]},
            "columns": {
                "order_id": {"description": "Order primary key."},
                "net_amount": {"description": "Order net amount."},
            },
        },
        "model.p.fct_orders": {
            "resource_type": "model",
            "name": "fct_orders",
            "original_file_path": "models/core/sales/fct_orders.sql",
            "description": "Incremental core orders fact table.",
            "config": {"materialized": "incremental", "unique_key": "order_id"},
            "raw_code": (
                "select order_id, customer_id, net_amount "
                "from {{ ref('int_01_shop__orders_enriched') }} "
                "{% if is_incremental() %}where updated_at > '2025-01-01'{% endif %}"
            ),
            "depends_on": {"nodes": ["model.p.int_01_shop__orders_enriched"]},
            "columns": {
                "order_id": {"description": "Order primary key."},
                "customer_id": {"description": "Customer foreign key."},
                "net_amount": {"description": "Order net amount."},
            },
        },
        "model.p.v_fct_orders": {
            "resource_type": "model",
            "name": "v_fct_orders",
            "original_file_path": "models/marts/sales/v_fct_orders.sql",
            "description": "Consumer view over fct_orders.",
            "config": {"materialized": "view"},
            "raw_code": "select order_id, customer_id, net_amount from {{ ref('fct_orders') }}",
            "depends_on": {"nodes": ["model.p.fct_orders"]},
            "columns": {
                "order_id": {"description": "Order primary key."},
                "customer_id": {"description": "Customer foreign key."},
                "net_amount": {"description": "Order net amount."},
            },
        },
        "test.p.assert_fct_orders_chronology": {
            "resource_type": "test",
            "name": "assert_fct_orders_chronology",
            "original_file_path": "tests/assert_fct_orders_chronology.sql",
            "depends_on": {"nodes": ["model.p.fct_orders"]},
        },
    }

    test_entries = [
        _generic_test("test.p.t1", "unique", "model.p.stg_01_shop__customers", "customer_id"),
        _generic_test("test.p.t2", "not_null", "model.p.stg_01_shop__customers", "customer_id"),
        _generic_test("test.p.t3", "not_null", "model.p.stg_01_shop__customers", "email"),
        _generic_test("test.p.t4", "unique", "model.p.dim_pii_customers", "customer_id"),
        _generic_test("test.p.t5", "not_null", "model.p.dim_pii_customers", "customer_id"),
        _generic_test("test.p.t6", "not_null", "model.p.dim_pii_customers", "email"),
        _generic_test("test.p.t7", "unique", "model.p.dim_pii_customers", "email"),
        _generic_test("test.p.t8", "unique", "model.p.stg_02_shop__orders", "order_id"),
        _generic_test("test.p.t9", "not_null", "model.p.stg_02_shop__orders", "order_id"),
        _generic_test("test.p.t10", "not_null", "model.p.stg_02_shop__orders", "customer_id"),
        _generic_test("test.p.t11", "relationships", "model.p.stg_02_shop__orders", "customer_id"),
        _generic_test("test.p.t12", "not_null", "model.p.stg_02_shop__orders", "order_status"),
        _generic_test(
            "test.p.t13",
            "accepted_values",
            "model.p.stg_02_shop__orders",
            "order_status",
            {"values": ["completed", "shipped", "paid", "placed", "cancelled", "returned"]},
        ),
        _generic_test("test.p.t14", "not_null", "model.p.stg_02_shop__orders", "net_amount"),
        _generic_test(
            "test.p.t15",
            "accepted_range",
            "model.p.stg_02_shop__orders",
            "net_amount",
            {"min_value": 0},
        ),
        _generic_test("test.p.t16", "unique", "model.p.int_01_shop__orders_enriched", "order_id"),
        _generic_test("test.p.t17", "not_null", "model.p.int_01_shop__orders_enriched", "order_id"),
        _generic_test("test.p.t18", "not_null", "model.p.int_01_shop__orders_enriched", "net_amount"),
        _generic_test(
            "test.p.t19",
            "accepted_range",
            "model.p.int_01_shop__orders_enriched",
            "net_amount",
            {"min_value": 0},
        ),
        _generic_test("test.p.t20", "unique", "model.p.fct_orders", "order_id"),
        _generic_test("test.p.t21", "not_null", "model.p.fct_orders", "order_id"),
        _generic_test("test.p.t22", "not_null", "model.p.fct_orders", "customer_id"),
        _generic_test("test.p.t23", "relationships", "model.p.fct_orders", "customer_id"),
        _generic_test("test.p.t24", "not_null", "model.p.fct_orders", "net_amount"),
        _generic_test(
            "test.p.t25",
            "accepted_range",
            "model.p.fct_orders",
            "net_amount",
            {"min_value": 0},
        ),
    ]
    nodes.update(dict(test_entries))
    return {"nodes": nodes}


def _write_workspace(tmp_path: Path, manifest: dict[str, Any]) -> Path:
    target_dir = tmp_path / "target"
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path


def test_extract_sql_select_columns_handles_jinja_and_nested_casts() -> None:
    sql = """
    {{ config(materialized='incremental', unique_key='order_id') }}
    with src as (
        select * from {{ ref('stg_01_shop__orders') }}
    )
    select
        src.order_id,
        cast(coalesce(src.raw_total, 0) as decimal(12, 2)) as net_amount, -- inline comment
        {{ cents_to_decimal('src.tax_cents') }} as vat_amount
    from src
    {% if is_incremental() %}
    where src.updated_at > (select max(updated_at) from {{ this }})
    {% endif %}
    """
    assert extract_sql_select_columns(sql) == ["order_id", "net_amount", "vat_amount"]


def test_missing_manifest_reports_actionable_error(tmp_path: Path) -> None:
    errors = run_validation(tmp_path, REAL_CONFIG_PATH)
    assert len(errors) == 1
    assert "Missing dbt manifest" in errors[0]


def test_compliant_manifest_passes_with_zero_violations(tmp_path: Path) -> None:
    ws = _write_workspace(tmp_path, _compliant_manifest())
    assert run_validation(ws, REAL_CONFIG_PATH) == []


def test_detects_architecture_and_incremental_violations(tmp_path: Path) -> None:
    manifest = _compliant_manifest()
    # 1. Forbidden JOIN in staging (SW-ARC-01)
    manifest["nodes"]["model.p.stg_02_shop__orders"]["raw_code"] += " inner join x on 1=1"
    # 2. Core table materialized as full-refresh 'table' without is_incremental() (SW-ARC-02/04)
    manifest["nodes"]["model.p.fct_orders"]["config"] = {"materialized": "table"}
    manifest["nodes"]["model.p.fct_orders"]["raw_code"] = "select order_id, customer_id, net_amount from t"
    # 3. Exposed mart materialized as physical table instead of view (SW-ARC-02)
    manifest["nodes"]["model.p.v_fct_orders"]["config"] = {"materialized": "table"}

    errors = run_validation(_write_workspace(tmp_path, manifest), REAL_CONFIG_PATH)
    joined = "\n".join(errors)
    assert "SW-ARC-01" in joined
    assert "SW-ARC-02" in joined
    assert "SW-ARC-04" in joined


def test_detects_intermediate_wave_ordering_violation(tmp_path: Path) -> None:
    manifest = _compliant_manifest()
    manifest["nodes"]["model.p.int_20_shop__late"] = copy.deepcopy(
        manifest["nodes"]["model.p.int_01_shop__orders_enriched"]
    )
    manifest["nodes"]["model.p.int_20_shop__late"]["name"] = "int_20_shop__late"
    # Copy required generic tests for int_20_shop__late
    manifest["nodes"]["test.p.t_late_u"] = _generic_test(
        "test.p.t_late_u", "unique", "model.p.int_20_shop__late", "order_id"
    )[1]
    manifest["nodes"]["test.p.t_late_nn1"] = _generic_test(
        "test.p.t_late_nn1", "not_null", "model.p.int_20_shop__late", "order_id"
    )[1]
    manifest["nodes"]["test.p.t_late_nn2"] = _generic_test(
        "test.p.t_late_nn2", "not_null", "model.p.int_20_shop__late", "net_amount"
    )[1]
    manifest["nodes"]["test.p.t_late_ar"] = _generic_test(
        "test.p.t_late_ar", "accepted_range", "model.p.int_20_shop__late", "net_amount", {"min_value": 0}
    )[1]
    # Wave 1 referencing Wave 2 -> violation
    manifest["nodes"]["model.p.int_01_shop__orders_enriched"]["depends_on"] = {
        "nodes": ["model.p.int_20_shop__late"]
    }

    errors = run_validation(_write_workspace(tmp_path, manifest), REAL_CONFIG_PATH)
    assert any("Wave ordering violation" in e and "SW-ARC-01" in e for e in errors)


def test_detects_pii_column_leak_and_pii_vault_reference(tmp_path: Path) -> None:
    manifest = _compliant_manifest()
    # Leak classified PII column 'email' into core/sales and reference dim_pii_customers
    fct = manifest["nodes"]["model.p.fct_orders"]
    fct["columns"]["email"] = {"description": "Leaked email in sales."}
    fct["depends_on"]["nodes"].append("model.p.dim_pii_customers")
    manifest["nodes"]["test.p.t_leak_nn"] = _generic_test(
        "test.p.t_leak_nn", "not_null", "model.p.fct_orders", "email"
    )[1]

    errors = run_validation(_write_workspace(tmp_path, manifest), REAL_CONFIG_PATH)
    joined = "\n".join(errors)
    assert "PII-02" in joined
    assert "PII-03" in joined


def test_detects_documentation_and_sql_yaml_parity_violations(tmp_path: Path) -> None:
    manifest = _compliant_manifest()
    # Undocumented SQL column + empty model description
    stg = manifest["nodes"]["model.p.stg_02_shop__orders"]
    stg["description"] = "   "
    stg["raw_code"] = (
        "select order_id, customer_id, order_status, net_amount, shipped_at, undocumented_col "
        "from {{ ref('raw_shop__orders') }}"
    )

    errors = run_validation(_write_workspace(tmp_path, manifest), REAL_CONFIG_PATH)
    joined = "\n".join(errors)
    assert "SW-DOC-01" in joined
    assert "SW-DOC-02" in joined


def test_detects_missing_declarative_and_singular_data_quality_tests(tmp_path: Path) -> None:
    manifest = _compliant_manifest()
    # Remove PK unique (t8), FK relationships (t11), enum accepted_values (t13),
    # numeric accepted_range (t15), natural business key unique (t7), and singular test
    for tid in (
        "test.p.t7",
        "test.p.t8",
        "test.p.t11",
        "test.p.t13",
        "test.p.t15",
        "test.p.assert_fct_orders_chronology",
    ):
        manifest["nodes"].pop(tid)

    errors = run_validation(_write_workspace(tmp_path, manifest), REAL_CONFIG_PATH)
    joined = "\n".join(errors)
    for expected_rule in ("DQ-UNQ-01", "DQ-CON-01", "DQ-VAL-01", "DQ-VAL-02", "SLS-07", "DQ-CON-02"):
        assert expected_rule in joined, f"Expected {expected_rule} in:\n{joined}"


def test_detects_semantic_column_order_violation(tmp_path: Path) -> None:
    manifest = _compliant_manifest()
    stg = manifest["nodes"]["model.p.stg_02_shop__orders"]
    # Place timestamp 'shipped_at' before metric 'net_amount' in both SQL and YAML
    stg["raw_code"] = (
        "select order_id, customer_id, order_status, shipped_at, net_amount "
        "from {{ ref('raw_shop__orders') }}"
    )
    stg["columns"] = {
        "order_id": {"description": "Order primary key."},
        "customer_id": {"description": "Customer foreign key."},
        "order_status": {"description": "Order lifecycle status."},
        "shipped_at": {"description": "Nullable shipment timestamp."},
        "net_amount": {"description": "Order net amount."},
    }

    errors = run_validation(_write_workspace(tmp_path, manifest), REAL_CONFIG_PATH)
    assert any("SW-COD-03" in e and "net_amount" in e for e in errors)


def test_detects_missing_required_sql_predicate(tmp_path: Path) -> None:
    manifest = _compliant_manifest()
    manifest["nodes"]["model.p.fct_refunds"] = {
        "resource_type": "model",
        "name": "fct_refunds",
        "original_file_path": "models/core/finance/fct_refunds.sql",
        "description": "Incremental refunds table omitting succeeded status filter.",
        "config": {"materialized": "incremental", "unique_key": "refund_id"},
        "raw_code": (
            "select refund_id, refund_amount from {{ ref('raw_shop__orders') }} "
            "-- where refund_status = 'succeeded'\n"
            "{% if is_incremental() %}where updated_at > '2025-01-01'{% endif %}"
        ),
        "depends_on": {"nodes": ["model.p.stg_02_shop__orders"]},
        "columns": {
            "refund_id": {"description": "Refund primary key."},
            "refund_amount": {"description": "Refund amount."},
        },
    }
    manifest["nodes"]["test.p.tr1"] = _generic_test(
        "test.p.tr1", "unique", "model.p.fct_refunds", "refund_id"
    )[1]
    manifest["nodes"]["test.p.tr2"] = _generic_test(
        "test.p.tr2", "not_null", "model.p.fct_refunds", "refund_id"
    )[1]
    manifest["nodes"]["test.p.tr3"] = _generic_test(
        "test.p.tr3", "not_null", "model.p.fct_refunds", "refund_amount"
    )[1]
    manifest["nodes"]["test.p.tr4"] = _generic_test(
        "test.p.tr4", "accepted_range", "model.p.fct_refunds", "refund_amount", {"min_value": 0}
    )[1]

    errors = run_validation(_write_workspace(tmp_path, manifest), REAL_CONFIG_PATH)
    assert any("FIN-10" in e and "fct_refunds" in e for e in errors)


@pytest.mark.skipif(
    not (REPO_ROOT / "target" / "manifest.json").exists(),
    reason="target/manifest.json not yet generated by dbt parse",
)
def test_real_repository_manifest_passes_validation() -> None:
    assert run_validation(REPO_ROOT, REAL_CONFIG_PATH) == []
