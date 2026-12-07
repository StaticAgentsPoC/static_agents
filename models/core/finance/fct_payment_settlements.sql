{{
    config(
        materialized='incremental',
        unique_key='settlement_id'
    )
}}

with order_settlements as (
    select
        {{ dbt_utils.generate_surrogate_key(['ord.order_id']) }} as settlement_id,
        ord.order_id,
        cast(
            coalesce(tot.items_net_amount, 0)
            + coalesce(tot.items_vat_amount, 0)
            + coalesce(shp.shipping_cost, 0)
            as decimal(12, 2)
        ) as expected_gross_amount,
        cast(coalesce(pay.captured_gross_amount, 0) as decimal(12, 2)) as captured_gross_amount,
        cast(coalesce(pay.gateway_fee_amount, 0) as decimal(12, 2)) as gateway_fee_amount,
        ord.order_status,
        cast(coalesce(pay.first_succeeded_at, ord.ordered_at) as date) as settlement_date,
        greatest(
            ord.updated_at,
            coalesce(shp.last_updated_at, ord.updated_at),
            coalesce(pay.last_attempted_at, ord.updated_at)
        ) as updated_at
    from {{ ref('stg_07_shop__orders') }} as ord
    left join {{ ref('int_11_shop__orders_totals') }} as tot
        on ord.order_id = tot.order_id
    left join {{ ref('int_04_shop__orders_shipped') }} as shp
        on ord.order_id = shp.order_id
    left join {{ ref('int_01_pay__orders_paid') }} as pay
        on ord.order_id = pay.order_id
)

select
    os.settlement_id,
    os.order_id,
    case
        when os.order_status = 'cancelled' and os.captured_gross_amount = 0
            then 'cancelled'
        when os.captured_gross_amount >= os.expected_gross_amount and os.captured_gross_amount > 0
            then 'settled'
        when os.captured_gross_amount > 0 and os.captured_gross_amount < os.expected_gross_amount
            then 'underpaid'
        else 'unpaid'
    end as settlement_status,
    os.expected_gross_amount,
    os.captured_gross_amount,
    os.gateway_fee_amount,
    os.settlement_date,
    os.updated_at
from order_settlements as os
{% if is_incremental() %}
    where
        os.updated_at > (
            select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
            from {{ this }} as existing
        )
{% endif %}
