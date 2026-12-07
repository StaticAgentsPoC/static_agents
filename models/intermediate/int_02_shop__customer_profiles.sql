with current_addresses as (
    select
        addr.customer_id,
        addr.country_code,
        max(addr.updated_at) over (
            partition by addr.customer_id
        ) as max_address_updated_at,
        row_number() over (
            partition by addr.customer_id
            order by
                addr.updated_at desc,
                addr.address_id desc
        ) as addr_rank
    from {{ ref('snp_01_shop__addresses') }} as addr
    where addr.dbt_valid_to is null
)

select
    cust.customer_id,
    ca.country_code as current_country_code,
    cust.b2b_nip is not null as is_b2b,
    cust.created_at,
    greatest(
        cust.updated_at,
        coalesce(ca.max_address_updated_at, cust.updated_at)
    ) as updated_at
from {{ ref('stg_05_shop__customers') }} as cust
left join current_addresses as ca
    on
        cust.customer_id = ca.customer_id
        and ca.addr_rank = 1
