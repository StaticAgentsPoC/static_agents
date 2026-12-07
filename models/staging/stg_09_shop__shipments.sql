with source_data as (
    select
        src.id,
        src.order_id,
        src.carrier_code,
        src.shipping_cost,
        src.shipped_at,
        src.delivered_at,
        src.updated_at
    from {{ ref('raw_shop__shipments') }} as src
)

select
    cast(sd.id as bigint) as shipment_id,
    cast(sd.order_id as bigint) as order_id,
    lower(trim(cast(sd.carrier_code as varchar))) as carrier_code,
    cast(sd.shipping_cost as decimal(12, 2)) as shipping_cost,
    cast(nullif(trim(cast(sd.shipped_at as varchar)), '') as timestamp) as shipped_at,
    cast(nullif(trim(cast(sd.delivered_at as varchar)), '') as timestamp) as delivered_at,
    cast(sd.updated_at as timestamp) as updated_at
from source_data as sd
