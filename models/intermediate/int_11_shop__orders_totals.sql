select
    ip.order_id,
    cast(sum(ip.quantity) as integer) as items_count,
    cast(coalesce(sum(ip.net_amount), 0) as decimal(12, 2)) as items_net_amount,
    cast(coalesce(sum(ip.discount_amount), 0) as decimal(12, 2)) as items_discount_amount,
    cast(coalesce(sum(ip.vat_amount), 0) as decimal(12, 2)) as items_vat_amount
from {{ ref('int_03_shop__order_items_priced') }} as ip
group by ip.order_id
