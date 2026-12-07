{{
    config(
        materialized='incremental',
        unique_key='product_id'
    )
}}

with current_products as (
    select
        snp.product_id,
        snp.category_id,
        snp.sku,
        snp.product_name,
        snp.unit_cost,
        snp.list_price,
        snp.is_active,
        snp.updated_at
    from {{ ref('snp_02_shop__products') }} as snp
    where snp.dbt_valid_to is null
),

product_sales as (
    select
        snp.product_id,
        cast(
            coalesce(
                sum(case when ord.order_status != 'cancelled' then ip.quantity else 0 end),
                0
            ) as integer
        ) as units_sold,
        cast(
            coalesce(
                sum(
                    case
                        when ord.order_status != 'cancelled' then ip.net_amount
                        else 0
                    end
                ),
                0
            ) as decimal(12, 2)
        ) as net_sales_amount,
        cast(
            coalesce(
                sum(case when ri.order_item_id is not null then ip.quantity else 0 end),
                0
            ) as integer
        ) as units_returned,
        greatest(
            max(ip.updated_at),
            coalesce(max(ri.last_refunded_at), max(ip.updated_at))
        ) as max_sales_updated_at
    from {{ ref('int_03_shop__order_items_priced') }} as ip
    inner join {{ ref('snp_02_shop__products') }} as snp
        on ip.product_scd_id = snp.dbt_scd_id
    inner join {{ ref('stg_07_shop__orders') }} as ord
        on ip.order_id = ord.order_id
    left join {{ ref('int_10_pay__order_items_refunded') }} as ri
        on ip.order_item_id = ri.order_item_id
    group by snp.product_id
),

product_mart as (
    select
        cp.product_id,
        cp.category_id,
        cp.sku,
        cp.product_name,
        cp.unit_cost,
        cp.list_price,
        cast(coalesce(ps.units_sold, 0) as integer) as units_sold,
        cast(coalesce(ps.net_sales_amount, 0) as decimal(12, 2)) as net_sales_amount,
        cast(coalesce(ps.units_returned, 0) as integer) as units_returned,
        cp.is_active,
        greatest(
            cp.updated_at,
            coalesce(ps.max_sales_updated_at, cp.updated_at)
        ) as updated_at
    from current_products as cp
    left join product_sales as ps
        on cp.product_id = ps.product_id
)

select
    pm.product_id,
    pm.category_id,
    pm.sku,
    pm.product_name,
    pm.unit_cost,
    pm.list_price,
    pm.units_sold,
    pm.net_sales_amount,
    pm.units_returned,
    pm.is_active,
    pm.updated_at
from product_mart as pm
{% if is_incremental() %}
    where
        pm.updated_at > (
            select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
            from {{ this }} as existing
        )
{% endif %}
