{{
    config(
        materialized='incremental',
        unique_key='customer_id'
    )
}}

with order_stats as (
    select
        ord.customer_id,
        cast(
            sum(case when ord.order_status = 'completed' then 1 else 0 end) as integer
        ) as completed_orders_count,
        cast(
            coalesce(
                sum(
                    case
                        when ord.order_status = 'completed' then tot.items_net_amount
                        else 0
                    end
                ),
                0
            ) as decimal(12, 2)
        ) as lifetime_net_amount,
        min(
            case when ord.order_status != 'cancelled' then ord.ordered_at end
        ) as first_order_at,
        max(
            case when ord.order_status != 'cancelled' then ord.ordered_at end
        ) as last_order_at,
        max(ord.updated_at) as max_order_updated_at
    from {{ ref('stg_07_shop__orders') }} as ord
    left join {{ ref('int_11_shop__orders_totals') }} as tot
        on ord.order_id = tot.order_id
    group by ord.customer_id
),

return_stats as (
    select
        ord.customer_id,
        cast(count(ri.order_item_id) as integer) as returned_items_count,
        max(ri.last_refunded_at) as max_refunded_at
    from {{ ref('int_10_pay__order_items_refunded') }} as ri
    inner join {{ ref('int_03_shop__order_items_priced') }} as ip
        on ri.order_item_id = ip.order_item_id
    inner join {{ ref('stg_07_shop__orders') }} as ord
        on ip.order_id = ord.order_id
    group by ord.customer_id
),

customer_mart as (
    select
        cp.customer_id,
        cp.current_country_code,
        cast(coalesce(os.completed_orders_count, 0) as integer) as completed_orders_count,
        cast(coalesce(os.lifetime_net_amount, 0) as decimal(12, 2)) as lifetime_net_amount,
        cast(coalesce(rs.returned_items_count, 0) as integer) as returned_items_count,
        cp.is_b2b,
        cp.created_at,
        os.first_order_at,
        os.last_order_at,
        greatest(
            cp.updated_at,
            coalesce(os.max_order_updated_at, cp.updated_at),
            coalesce(rs.max_refunded_at, cp.updated_at)
        ) as updated_at
    from {{ ref('int_02_shop__customer_profiles') }} as cp
    left join order_stats as os
        on cp.customer_id = os.customer_id
    left join return_stats as rs
        on cp.customer_id = rs.customer_id
)

select
    cm.customer_id,
    cm.current_country_code,
    cm.completed_orders_count,
    cm.lifetime_net_amount,
    cm.returned_items_count,
    cm.is_b2b,
    cm.created_at,
    cm.first_order_at,
    cm.last_order_at,
    cm.updated_at
from customer_mart as cm
{% if is_incremental() %}
    where
        cm.updated_at > (
            select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
            from {{ this }} as existing
        )
{% endif %}
