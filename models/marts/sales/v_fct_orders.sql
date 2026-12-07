select
    src.order_id,
    src.customer_id,
    src.shipping_address_scd_id,
    src.order_status,
    src.items_count,
    src.items_net_amount,
    src.items_discount_amount,
    src.items_vat_amount,
    src.shipping_cost,
    src.is_paid,
    src.ordered_at,
    src.first_shipped_at,
    src.last_delivered_at,
    src.updated_at
from {{ ref('fct_orders') }} as src
