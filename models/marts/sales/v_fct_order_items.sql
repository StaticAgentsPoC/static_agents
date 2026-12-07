select
    src.order_item_id,
    src.order_id,
    src.product_scd_id,
    src.quantity,
    src.net_amount,
    src.discount_amount,
    src.vat_amount,
    src.cost_amount,
    src.is_returned,
    src.updated_at
from {{ ref('fct_order_items') }} as src
