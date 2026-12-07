with source_data as (
    select
        src.id,
        src.first_name,
        src.last_name,
        src.email,
        src.phone,
        src.pesel,
        src.b2b_nip,
        src.created_at,
        src.updated_at
    from {{ ref('raw_shop__customers') }} as src
)

select
    cast(sd.id as bigint) as customer_id,
    lower(trim(cast(sd.first_name as varchar))) as first_name,
    lower(trim(cast(sd.last_name as varchar))) as last_name,
    lower(trim(cast(sd.email as varchar))) as email,
    trim(cast(sd.phone as varchar)) as phone,
    nullif(trim(cast(sd.pesel as varchar)), '') as pesel,
    nullif(trim(cast(sd.b2b_nip as varchar)), '') as b2b_nip,
    cast(sd.created_at as timestamp) as created_at,
    cast(sd.updated_at as timestamp) as updated_at
from source_data as sd
