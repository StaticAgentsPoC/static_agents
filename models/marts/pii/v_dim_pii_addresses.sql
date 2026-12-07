select
    src.address_scd_id,
    src.address_id,
    src.customer_id,
    src.street_address,
    src.postal_code,
    src.country_code,
    src.updated_at,
    src.dbt_valid_from,
    src.dbt_valid_to
from {{ ref('dim_pii_addresses') }} as src
