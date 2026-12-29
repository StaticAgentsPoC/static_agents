{{
    config(
        materialized='incremental',
        unique_key='order_id'
    )
}}

with fulfillment as (
    select
        ord.order_id,
        ord.customer_id,
        ord.order_status,
        cast(coalesce(shp.shipments_count, 0) as integer) as shipments_count,
        cast(coalesce(shp.shipping_cost, 0) as decimal(12, 2)) as shipping_cost,
        coalesce(shp.has_delivered_shipment, false) as has_delivered_shipment,
        shp.first_shipped_at,
        shp.last_delivered_at,
        greatest(
            ord.updated_at,
            coalesce(shp.last_updated_at, ord.updated_at)
        ) as updated_at
    from {{ ref('stg_07_shop__orders') }} as ord
    left join {{ ref('int_04_shop__orders_shipped') }} as shp
        on ord.order_id = shp.order_id
)

select
    ful.order_id,
    ful.customer_id,
    ful.order_status,
    ful.shipments_count,
    ful.shipping_cost,
    ful.has_delivered_shipment,
    ful.first_shipped_at,
    ful.last_delivered_at,
    ful.updated_at
from fulfillment as ful
{% if is_incremental() %}
    where
        ful.updated_at > (
            select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
            from {{ this }} as existing
        )
{% endif %}
