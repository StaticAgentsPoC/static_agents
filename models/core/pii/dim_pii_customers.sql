{{
    config(
        materialized='incremental',
        unique_key='customer_id'
    )
}}

select
    cust.customer_id,
    cust.first_name,
    cust.last_name,
    cust.email,
    cust.phone,
    cust.pesel,
    cust.b2b_nip,
    cust.created_at,
    cust.updated_at
from {{ ref('stg_05_shop__customers') }} as cust
{% if is_incremental() %}
    where
        cust.updated_at > (
            select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
            from {{ this }} as existing
        )
{% endif %}
