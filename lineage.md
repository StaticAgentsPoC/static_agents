# Warehouse Tables, Columns & Lineage

Per-folder `<wave><seq>` numbering is used in internal transformation folders (`staging`, `snapshots`, `intermediate`), while physical `incremental` storage (`schema: core`) and exposed consumer `view`s (`schemas: sales, finance, pii`) use clean unnumbered names (`dim_*` / `fct_*` → `v_*`).

```mermaid
flowchart LR
    subgraph RAW["schema: raw (seeds)"]
        R01["raw_pay__refunds.csv"]
        R02["raw_pay__transactions.csv"]
        R03["raw_shop__addresses.csv"]
        R04["raw_shop__categories.csv"]
        R05["raw_shop__customers.csv"]
        R06["raw_shop__order_items.csv"]
        R07["raw_shop__orders.csv"]
        R08["raw_shop__products.csv"]
        R09["raw_shop__shipments.csv"]
    end

    subgraph STG["schema: staging (views)"]
        S01["stg_01_pay__refunds [view]
        -------------------
        pk: refund_id
        fk: transaction_id
        fk: order_item_id
        refund_reason
        refund_status
        refund_amount
        refunded_at
        updated_at"]

        S02["stg_02_pay__transactions [view]
        -------------------
        pk: transaction_id
        fk: order_id
        payment_method
        payment_status
        transaction_amount
        fee_amount
        attempted_at"]

        S03["stg_03_shop__addresses [view]
        -------------------
        pk: address_id
        fk: customer_id
        street_address (pii)
        postal_code (pii)
        country_code
        updated_at"]

        S04["stg_04_shop__categories [view]
        -------------------
        pk: category_id
        category_name
        vat_rate"]

        S05["stg_05_shop__customers [view]
        -------------------
        pk: customer_id
        first_name (pii)
        last_name (pii)
        email (pii)
        phone (pii)
        pesel (pii)
        b2b_nip (pii)
        created_at
        updated_at"]

        S06["stg_06_shop__order_items [view]
        -------------------
        pk: order_item_id
        fk: order_id
        fk: product_id
        quantity
        unit_price
        discount_amount"]

        S07["stg_07_shop__orders [view]
        -------------------
        pk: order_id
        fk: customer_id
        fk: shipping_address_id
        order_status
        ordered_at
        updated_at"]

        S08["stg_08_shop__products [view]
        -------------------
        pk: product_id
        fk: category_id
        sku
        product_name
        unit_cost
        list_price
        is_active
        updated_at"]

        S09["stg_09_shop__shipments [view]
        -------------------
        pk: shipment_id
        fk: order_id
        carrier_code
        shipping_cost
        shipped_at
        delivered_at
        updated_at"]
    end

    subgraph SNP["schema: snapshots (scd2)"]
        SNP01["snp_01_shop__addresses [snapshot]
        -------------------
        pk: dbt_scd_id
        fk: address_id
        fk: customer_id
        street_address (pii)
        postal_code (pii)
        country_code
        updated_at
        dbt_valid_from
        dbt_valid_to"]

        SNP02["snp_02_shop__products [snapshot]
        -------------------
        pk: dbt_scd_id
        fk: product_id
        fk: category_id
        sku
        product_name
        unit_cost
        list_price
        is_active
        updated_at
        dbt_valid_from
        dbt_valid_to"]
    end

    subgraph INT0["schema: intermediate (wave 0x)"]
        I01["int_01_pay__orders_paid [view]
        -------------------
        pk,fk: order_id
        primary_payment_method
        attempts_count
        failed_attempts_count
        captured_gross_amount
        gateway_fee_amount
        first_succeeded_at
        last_attempted_at"]

        I02["int_02_shop__customer_profiles [view]
        -------------------
        pk,fk: customer_id
        current_country_code
        is_b2b
        created_at
        updated_at"]

        I03["int_03_shop__order_items_priced [view]
        -------------------
        pk,fk: order_item_id
        fk: order_id
        fk: product_scd_id
        quantity
        net_amount
        discount_amount
        vat_amount
        cost_amount
        updated_at"]

        I04["int_04_shop__orders_shipped [view]
        -------------------
        pk,fk: order_id
        shipments_count
        shipping_cost
        first_shipped_at
        last_delivered_at
        last_updated_at"]
    end

    subgraph INT1["schema: intermediate (wave 1x)"]
        I10["int_10_pay__order_items_refunded [view]
        -------------------
        pk,fk: order_item_id
        refund_count
        reversed_net_amount
        reversed_vat_amount
        last_refunded_at"]

        I11["int_11_shop__orders_totals [view]
        -------------------
        pk,fk: order_id
        items_count
        items_net_amount
        items_discount_amount
        items_vat_amount"]
    end

    subgraph CORE["schema: core (internal incremental tables)"]
        C_SET["fct_payment_settlements [incremental]
        -------------------
        pk: settlement_id
        fk: order_id
        settlement_status
        expected_gross_amount
        captured_gross_amount
        gateway_fee_amount
        settlement_date
        updated_at"]

        C_REF["fct_refunds [incremental]
        -------------------
        pk: refund_id
        fk: transaction_id
        fk: order_item_id
        refund_reason
        reversed_net_amount
        reversed_vat_amount
        refund_date
        updated_at"]

        C_REV["fct_daily_revenue [incremental]
        -------------------
        pk: daily_revenue_id
        payment_method
        settled_orders_count
        recognized_net_amount
        recognized_vat_amount
        shipping_cost_amount
        gateway_fees_amount
        reversed_net_amount
        reversed_vat_amount
        revenue_date
        updated_at"]

        C_PA["dim_pii_addresses [incremental]
        -------------------
        pk: address_scd_id
        fk: address_id
        fk: customer_id
        street_address (pii)
        postal_code (pii)
        country_code
        updated_at
        dbt_valid_from
        dbt_valid_to"]

        C_PC["dim_pii_customers [incremental]
        -------------------
        pk: customer_id
        first_name (pii)
        last_name (pii)
        email (pii)
        phone (pii)
        pesel (pii)
        b2b_nip (pii)
        created_at
        updated_at"]

        C_DC["dim_customers [incremental]
        -------------------
        pk: customer_id
        current_country_code
        completed_orders_count
        lifetime_net_amount
        returned_items_count
        is_b2b
        created_at
        first_order_at
        last_order_at
        updated_at"]

        C_DP["dim_products [incremental]
        -------------------
        pk: product_id
        fk: category_id
        sku
        product_name
        unit_cost
        list_price
        units_sold
        net_sales_amount
        units_returned
        is_active
        updated_at"]

        C_FOI["fct_order_items [incremental]
        -------------------
        pk: order_item_id
        fk: order_id
        fk: product_scd_id
        quantity
        net_amount
        discount_amount
        vat_amount
        cost_amount
        is_returned
        updated_at"]

        C_FO["fct_orders [incremental]
        -------------------
        pk: order_id
        fk: customer_id
        fk: shipping_address_scd_id
        order_status
        items_count
        items_net_amount
        items_discount_amount
        items_vat_amount
        shipping_cost
        is_paid
        ordered_at
        first_shipped_at
        last_delivered_at
        updated_at"]
    end

    subgraph V_FIN["schema: finance (exposed views)"]
        V_SET["v_fct_payment_settlements [view]"]
        V_REF["v_fct_refunds [view]"]
        V_REV["v_fct_daily_revenue [view]"]
    end

    subgraph V_PII["schema: pii (exposed vault views)"]
        V_PA["v_dim_pii_addresses [view]"]
        V_PC["v_dim_pii_customers [view]"]
    end

    subgraph V_SALES["schema: sales (exposed views)"]
        V_DC["v_dim_customers [view]"]
        V_DP["v_dim_products [view]"]
        V_FOI["v_fct_order_items [view]"]
        V_FO["v_fct_orders [view]"]
    end

    R01 --> S01
    R02 --> S02
    R03 --> S03
    R04 --> S04
    R05 --> S05
    R06 --> S06
    R07 --> S07
    R08 --> S08
    R09 --> S09

    S03 --> SNP01
    S08 --> SNP02

    S02 --> I01
    S05 --> I02
    SNP01 --> I02
    S04 --> I03
    S06 --> I03
    S07 --> I03
    SNP02 --> I03
    S09 --> I04

    S01 --> I10
    S02 --> I10
    I03 --> I10
    I03 --> I11

    S07 --> C_SET
    I04 --> C_SET
    I11 --> C_SET
    I01 --> C_SET

    S01 --> C_REF
    I03 --> C_REF

    C_SET --> C_REV
    C_REF --> C_REV
    I01 --> C_REV
    I04 --> C_REV
    I11 --> C_REV
    S02 --> C_REV

    SNP01 --> C_PA
    S05 --> C_PC

    I02 --> C_DC
    S07 --> C_DC
    I03 --> C_DC
    I11 --> C_DC
    I10 --> C_DC

    SNP02 --> C_DP
    S07 --> C_DP
    I03 --> C_DP
    I10 --> C_DP

    I03 --> C_FOI
    I10 --> C_FOI

    S07 --> C_FO
    SNP01 --> C_FO
    I04 --> C_FO
    I11 --> C_FO
    I01 --> C_FO

    C_SET --> V_SET
    C_REF --> V_REF
    C_REV --> V_REV
    C_PA --> V_PA
    C_PC --> V_PC
    C_DC --> V_DC
    C_DP --> V_DP
    C_FOI --> V_FOI
    C_FO --> V_FO
```
