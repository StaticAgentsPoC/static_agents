{{
    config(
        materialized='incremental',
        unique_key='order_id'
    )
}}

with matched_addresses as (
    select
        ord.order_id,
        addr.dbt_scd_id as shipping_address_scd_id,
        row_number() over (
            partition by ord.order_id
            order by
                case
                    when
                        ord.ordered_at >= addr.dbt_valid_from
                        and (
                            ord.ordered_at < addr.dbt_valid_to
                            or addr.dbt_valid_to is null
                        )
                        then 0
                    else 1
                end asc,
                addr.dbt_valid_from asc
        ) as scd_rank
    from {{ ref('stg_07_shop__orders') }} as ord
    inner join {{ ref('snp_01_shop__addresses') }} as addr
        on ord.shipping_address_id = addr.address_id
),

order_facts as (
    select
        ord.order_id,
        ord.customer_id,
        ma.shipping_address_scd_id,
        ord.order_status,
        cast(coalesce(tot.items_count, 0) as integer) as items_count,
        cast(coalesce(tot.items_net_amount, 0) as decimal(12, 2)) as items_net_amount,
        cast(coalesce(tot.items_discount_amount, 0) as decimal(12, 2)) as items_discount_amount,
        cast(coalesce(tot.items_vat_amount, 0) as decimal(12, 2)) as items_vat_amount,
        cast(coalesce(shp.shipping_cost, 0) as decimal(12, 2)) as shipping_cost,
        coalesce(pay.first_succeeded_at is not null, false) as is_paid,
        ord.ordered_at,
        shp.first_shipped_at,
        shp.last_delivered_at,
        greatest(
            ord.updated_at,
            coalesce(shp.last_updated_at, ord.updated_at),
            coalesce(pay.last_attempted_at, ord.updated_at)
        ) as updated_at
    from {{ ref('stg_07_shop__orders') }} as ord
    inner join matched_addresses as ma
        on
            ord.order_id = ma.order_id
            and ma.scd_rank = 1
    left join {{ ref('int_11_shop__orders_totals') }} as tot
        on ord.order_id = tot.order_id
    left join {{ ref('int_04_shop__orders_shipped') }} as shp
        on ord.order_id = shp.order_id
    left join {{ ref('int_01_pay__orders_paid') }} as pay
        on ord.order_id = pay.order_id
)

select
    orf.order_id,
    orf.customer_id,
    orf.shipping_address_scd_id,
    orf.order_status,
    orf.items_count,
    orf.items_net_amount,
    orf.items_discount_amount,
    orf.items_vat_amount,
    orf.shipping_cost,
    orf.is_paid,
    orf.ordered_at,
    orf.first_shipped_at,
    orf.last_delivered_at,
    orf.updated_at
from order_facts as orf
{% if is_incremental() %}
    where
        orf.updated_at > (
            select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
            from {{ this }} as existing
        )
{% endif %}
