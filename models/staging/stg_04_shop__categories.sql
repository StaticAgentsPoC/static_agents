with source_data as (
    select
        src.id,
        src.category_name,
        src.vat_rate
    from {{ ref('raw_shop__categories') }} as src
)

select
    cast(sd.id as bigint) as category_id,
    lower(trim(cast(sd.category_name as varchar))) as category_name,
    cast(sd.vat_rate as decimal(5, 4)) as vat_rate
from source_data as sd
