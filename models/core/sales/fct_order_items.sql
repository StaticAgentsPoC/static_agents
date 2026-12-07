{{
    config(
        materialized='incremental',
        unique_key='order_item_id'
    )
}}

with item_facts as (
    select
        ip.order_item_id,
        ip.order_id,
        ip.product_scd_id,
        ip.quantity,
        ip.net_amount,
        ip.discount_amount,
        ip.vat_amount,
        ip.cost_amount,
        ri.order_item_id is not null as is_returned,
        greatest(
            ip.updated_at,
            coalesce(ri.last_refunded_at, ip.updated_at)
        ) as updated_at
    from {{ ref('int_03_shop__order_items_priced') }} as ip
    left join {{ ref('int_10_pay__order_items_refunded') }} as ri
        on ip.order_item_id = ri.order_item_id
)

select
    itf.order_item_id,
    itf.order_id,
    itf.product_scd_id,
    itf.quantity,
    itf.net_amount,
    itf.discount_amount,
    itf.vat_amount,
    itf.cost_amount,
    itf.is_returned,
    itf.updated_at
from item_facts as itf
{% if is_incremental() %}
    where
        itf.updated_at > (
            select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
            from {{ this }} as existing
        )
{% endif %}
