with source_data as (
    select
        src.id,
        src.customer_id,
        src.shipping_address_id,
        src.order_status,
        src.ordered_at,
        src.updated_at
    from {{ ref('raw_shop__orders') }} as src
)

select
    cast(sd.id as bigint) as order_id,
    cast(sd.customer_id as bigint) as customer_id,
    cast(sd.shipping_address_id as bigint) as shipping_address_id,
    lower(trim(cast(sd.order_status as varchar))) as order_status,
    cast(sd.ordered_at as timestamp) as ordered_at,
    cast(sd.updated_at as timestamp) as updated_at
from source_data as sd
