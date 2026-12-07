with source_data as (
    select
        src.id,
        src.customer_id,
        src.street_address,
        src.postal_code,
        src.country_code,
        src.updated_at
    from {{ ref('raw_shop__addresses') }} as src
)

select
    cast(sd.id as bigint) as address_id,
    cast(sd.customer_id as bigint) as customer_id,
    trim(cast(sd.street_address as varchar)) as street_address,
    trim(cast(sd.postal_code as varchar)) as postal_code,
    lower(trim(cast(sd.country_code as varchar))) as country_code,
    cast(sd.updated_at as timestamp) as updated_at
from source_data as sd
