select
    sh.order_id,
    cast(count(*) as integer) as shipments_count,
    cast(coalesce(sum(sh.shipping_cost), 0) as decimal(12, 2)) as shipping_cost,
    coalesce(max(case when sh.delivered_at is not null then 1 else 0 end), 0) = 1
        as has_delivered_shipment,
    min(sh.shipped_at) as first_shipped_at,
    max(sh.delivered_at) as last_delivered_at,
    max(sh.updated_at) as last_updated_at
from {{ ref('stg_09_shop__shipments') }} as sh
group by sh.order_id
