{{
    config(
        materialized='incremental',
        unique_key='daily_revenue_id'
    )
}}

with settled_orders as (
    select
        ps.settlement_date as revenue_date,
        pay.primary_payment_method as payment_method,
        cast(count(*) as integer) as settled_orders_count,
        cast(coalesce(sum(tot.items_net_amount), 0) as decimal(12, 2)) as recognized_net_amount,
        cast(coalesce(sum(tot.items_vat_amount), 0) as decimal(12, 2)) as recognized_vat_amount,
        cast(coalesce(sum(shp.shipping_cost), 0) as decimal(12, 2)) as shipping_cost_amount,
        cast(coalesce(sum(ps.gateway_fee_amount), 0) as decimal(12, 2)) as gateway_fees_amount,
        max(ps.updated_at) as max_updated_at
    from {{ ref('fct_payment_settlements') }} as ps
    inner join {{ ref('int_01_pay__orders_paid') }} as pay
        on ps.order_id = pay.order_id
    left join {{ ref('int_11_shop__orders_totals') }} as tot
        on ps.order_id = tot.order_id
    left join {{ ref('int_04_shop__orders_shipped') }} as shp
        on ps.order_id = shp.order_id
    where ps.settlement_status = 'settled'
    group by
        ps.settlement_date,
        pay.primary_payment_method
),

daily_refunds as (
    select
        rf.refund_date as revenue_date,
        tx.payment_method,
        cast(coalesce(sum(rf.reversed_net_amount), 0) as decimal(12, 2)) as reversed_net_amount,
        cast(coalesce(sum(rf.reversed_vat_amount), 0) as decimal(12, 2)) as reversed_vat_amount,
        max(rf.updated_at) as max_updated_at
    from {{ ref('fct_refunds') }} as rf
    inner join {{ ref('stg_02_pay__transactions') }} as tx
        on rf.transaction_id = tx.transaction_id
    group by
        rf.refund_date,
        tx.payment_method
),

date_method_spine as (
    select
        so.revenue_date,
        so.payment_method
    from settled_orders as so
    union
    select
        dr.revenue_date,
        dr.payment_method
    from daily_refunds as dr
),

combined_ledger as (
    select
        {{ dbt_utils.generate_surrogate_key(['sp.revenue_date', 'sp.payment_method']) }}
            as daily_revenue_id,
        sp.payment_method,
        cast(coalesce(so.settled_orders_count, 0) as integer) as settled_orders_count,
        cast(coalesce(so.recognized_net_amount, 0) as decimal(12, 2)) as recognized_net_amount,
        cast(coalesce(so.recognized_vat_amount, 0) as decimal(12, 2)) as recognized_vat_amount,
        cast(coalesce(so.shipping_cost_amount, 0) as decimal(12, 2)) as shipping_cost_amount,
        cast(coalesce(so.gateway_fees_amount, 0) as decimal(12, 2)) as gateway_fees_amount,
        cast(coalesce(dr.reversed_net_amount, 0) as decimal(12, 2)) as reversed_net_amount,
        cast(coalesce(dr.reversed_vat_amount, 0) as decimal(12, 2)) as reversed_vat_amount,
        sp.revenue_date,
        greatest(
            coalesce(so.max_updated_at, dr.max_updated_at),
            coalesce(dr.max_updated_at, so.max_updated_at)
        ) as updated_at
    from date_method_spine as sp
    left join settled_orders as so
        on
            sp.revenue_date = so.revenue_date
            and sp.payment_method = so.payment_method
    left join daily_refunds as dr
        on
            sp.revenue_date = dr.revenue_date
            and sp.payment_method = dr.payment_method
)

select
    cl.daily_revenue_id,
    cl.payment_method,
    cl.settled_orders_count,
    cl.recognized_net_amount,
    cl.recognized_vat_amount,
    cl.shipping_cost_amount,
    cl.gateway_fees_amount,
    cl.reversed_net_amount,
    cl.reversed_vat_amount,
    cl.revenue_date,
    cl.updated_at
from combined_ledger as cl
{% if is_incremental() %}
    where
        cl.revenue_date in (
            select changed.revenue_date
            from combined_ledger as changed
            where
                changed.updated_at > (
                    select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
                    from {{ this }} as existing
                )
        )
{% endif %}
