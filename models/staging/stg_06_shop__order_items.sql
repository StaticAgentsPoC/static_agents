with source_data as (
    select
        src.id,
        src.order_id,
        src.product_id,
        src.quantity,
        src.unit_price,
        src.discount_amount
    from {{ ref('raw_shop__order_items') }} as src
)

select
    cast(sd.id as bigint) as order_item_id,
    cast(sd.order_id as bigint) as order_id,
    cast(sd.product_id as bigint) as product_id,
    cast(sd.quantity as integer) as quantity,
    cast(sd.unit_price as decimal(12, 2)) as unit_price,
    cast(sd.discount_amount as decimal(12, 2)) as discount_amount,
    cast(sd.quantity * sd.unit_price as decimal(12, 2)) as gross_line_amount
from source_data as sd
