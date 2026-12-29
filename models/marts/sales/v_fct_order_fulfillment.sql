select
    src.order_id,
    src.customer_id,
    src.order_status,
    src.shipments_count,
    src.shipping_cost,
    src.has_delivered_shipment,
    src.first_shipped_at,
    src.last_delivered_at,
    src.updated_at
from {{ ref('fct_order_fulfillment') }} as src
