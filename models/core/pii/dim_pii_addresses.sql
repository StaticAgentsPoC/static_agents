{{
    config(
        materialized='incremental',
        unique_key='address_scd_id'
    )
}}

select
    snp.dbt_scd_id as address_scd_id,
    snp.address_id,
    snp.customer_id,
    snp.street_address,
    snp.postal_code,
    snp.country_code,
    snp.updated_at,
    snp.dbt_valid_from,
    snp.dbt_valid_to
from {{ ref('snp_01_shop__addresses') }} as snp
{% if is_incremental() %}
    where
        greatest(snp.updated_at, coalesce(snp.dbt_valid_to, snp.updated_at)) > (
            select
                coalesce(
                    max(
                        greatest(
                            existing.updated_at,
                            coalesce(existing.dbt_valid_to, existing.updated_at)
                        )
                    ),
                    cast('1970-01-01' as timestamp)
                )
            from {{ this }} as existing
        )
{% endif %}
