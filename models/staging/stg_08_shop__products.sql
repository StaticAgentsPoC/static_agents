with source_data as (
    select
        src.id,
        src.category_id,
        src.sku,
        src.product_name,
        src.unit_cost,
        src.list_price,
        src.is_active,
        src.updated_at
    from {{ ref('raw_shop__products') }} as src
)

select
    cast(sd.id as bigint) as product_id,
    cast(sd.category_id as bigint) as category_id,
    lower(trim(cast(sd.sku as varchar))) as sku,
    lower(trim(cast(sd.product_name as varchar))) as product_name,
    cast(sd.unit_cost as decimal(12, 2)) as unit_cost,
    cast(sd.list_price as decimal(12, 2)) as list_price,
    cast(sd.is_active as boolean) as is_active,
    cast(sd.updated_at as timestamp) as updated_at
from source_data as sd
