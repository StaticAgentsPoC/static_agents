# Data Quality Rules (ISO/IEC 25012 & DAMA-DMBOK)

Declarative and domain data-quality rules enforced across `staging`, `snapshots`, `intermediate`, and `core` (exposed `v_*` views in `marts` project validated `core` tables `1:1`). Rules marked **`[Cross-Cutting]`** bridge data quality and software architecture/coding standards.

> **Prefix Legend:** `DQ-CMP` (*Data Quality — Completeness*) · `DQ-UNQ` (*Uniqueness*) · `DQ-CON` (*Consistency*) · `DQ-VAL` (*Validity*) · `SLS` (*Sales domain*) · `FIN` (*Finance domain*) · `PII` (*Personally Identifiable Information*).

## 1. Completeness (ISO/IEC 25012)
- **`DQ-CMP-01` — Mandatory non-nulls:** Every primary key, foreign key, categorical attribute, metric, boolean flag, and audit timestamp in `staging`, `snapshots`, `intermediate`, and `core` must declare `not_null`, except lifecycle-nullable columns: `pesel`, `b2b_nip`, `shipped_at`, `delivered_at`, `first_shipped_at`, `last_delivered_at`, `first_succeeded_at`, `first_order_at`, `last_order_at`, `dbt_valid_to`.

## 2. Uniqueness (DAMA-DMBOK — Entity Integrity)
- **`DQ-UNQ-01` — Primary key uniqueness:** The 1st column (single-column primary key) of every model in `staging`, `snapshots`, `intermediate`, and `core` must declare both `unique` and `not_null`.
- **`SLS-07` — Natural business keys:** `stg_04_shop__categories.category_name`, `stg_05_shop__customers.email`, `dim_pii_customers.email`, `stg_08_shop__products.sku`, and `dim_products.sku` must declare `unique` and `not_null`.

## 3. Consistency (ISO/IEC 25012 — Referential & Temporal Integrity)
- **`DQ-CON-01` — Foreign key relationships:** Every foreign key column (`*_id` after the 1st PK column) in `staging`, `snapshots`, `intermediate`, and `core` must declare a `relationships` test to its target PK (except retained natural keys `address_id` / `product_id` on SCD2 history models).
- **`DQ-CON-02` — Order lifecycle chronology:** In `fct_orders`, populated lifecycle timestamps must satisfy `ordered_at <= first_shipped_at <= last_delivered_at` (enforced via singular SQL test `tests/assert_fct_orders_chronology.sql`).

## 4. Validity & Accuracy (ISO/IEC 25012 & DAMA-DMBOK)
- **`DQ-VAL-01` — Enumerated domains (`accepted_values`):**
  - **`SLS-01` (`order_status`):** `['completed', 'shipped', 'paid', 'placed', 'cancelled', 'returned']`
  - **`SLS-02` (`country_code` / `current_country_code`):** `['pl', 'de', 'cz', 'sk']`
  - **`SLS-03` (`carrier_code`):** `['inpost', 'dpd', 'dhl', 'orlen_paczka', 'pocztex']`
  - **`FIN-01` (`payment_method` / `primary_payment_method`):** `['blik', 'card', 'transfer', 'apple_pay']`
  - **`FIN-02` (`payment_status`):** `['succeeded', 'failed', 'pending']`
  - **`FIN-03` (`refund_reason`):** `['withdrawal', 'damaged', 'wrong_size', 'defective']`
  - **`FIN-04` (`refund_status`):** `['succeeded', 'pending', 'rejected']`
  - **`FIN-05` (`settlement_status`):** `['settled', 'underpaid', 'unpaid', 'cancelled']`
  - **`FIN-06` (`vat_rate`):** `[0.23, 0.08, 0.05, 0.00]` (`quote: false`)
- **`DQ-VAL-02` — Numeric range bounds (`dbt_utils.accepted_range`):**
  - **`SLS-04` (Line-item volume):** `quantity >= 1` (`inclusive: true`).
  - **`SLS-05` (Commercial prices & costs):** `unit_cost`, `list_price`, `unit_price`, `discount_amount`, `shipping_cost`, `net_amount`, `vat_amount`, `cost_amount >= 0`.
  - **`SLS-06` (Sales & customer rollups):** `items_count`, `shipments_count`, `completed_orders_count`, `returned_items_count`, `units_sold`, `units_returned`, `items_net_amount`, `items_discount_amount`, `items_vat_amount`, `lifetime_net_amount`, `net_sales_amount >= 0`.
  - **`FIN-07` (Gateway & settlement amounts):** `transaction_amount`, `fee_amount`, `refund_amount`, `captured_gross_amount`, `gateway_fee_amount`, `expected_gross_amount`, `reversed_net_amount`, `reversed_vat_amount >= 0`.
  - **`FIN-08` (Daily revenue ledger metrics):** `settled_orders_count`, `attempts_count`, `failed_attempts_count`, `refund_count`, `recognized_net_amount`, `recognized_vat_amount`, `shipping_cost_amount`, `gateway_fees_amount >= 0`.
- **`FIN-10` — Approved-only accounting recognition:** `fct_refunds` includes only `refund_status = 'succeeded'` rows; `fct_daily_revenue` recognizes order revenue only for `settlement_status = 'settled'` orders.
- **`FIN-09` `[Cross-Cutting]` — Fixed-point monetary precision:** Approximate floating-point types (`float`, `double`, `real`) are forbidden in `finance` models; monetary columns must use `decimal(12, 2)` via explicit `cast(...)`.

## 5. Confidentiality (ISO/IEC 25012 & ISO/IEC 25010)
- **Classified PII columns (`8`):** `first_name`, `last_name`, `email`, `phone`, `pesel`, `b2b_nip`, `street_address`, `postal_code`. *(Non-PII analytical keys/attributes permitted outside the PII vault: `customer_id`, `address_id`, `address_scd_id`, `shipping_address_scd_id`, `country_code`, `current_country_code`, `is_b2b`.)*
- **`PII-01` `[Cross-Cutting]` — Allowed PII zones:** Classified PII columns may exist **only** in `seeds/` (`raw`), `models/staging/` (`staging`), `snapshots/` (`snapshots`), `models/core/pii/` (`core.dim_pii_*`), and `models/marts/pii/` (`pii.v_dim_pii_*`).
- **`PII-02` `[Cross-Cutting]` — PII-free analytical zones:** Classified PII columns are forbidden in `models/intermediate/`, `models/core/{sales,finance}/`, and `models/marts/{sales,finance}/`.
- **`PII-03` `[Cross-Cutting]` — Cross-domain DAG ban:** Models in `intermediate`, `core/{sales,finance}`, and `marts/{sales,finance}` cannot `ref()` any `*pii*` model (`dim_pii_*`, `v_dim_pii_*`).
