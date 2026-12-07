select
    src.customer_id,
    src.current_country_code,
    src.completed_orders_count,
    src.lifetime_net_amount,
    src.returned_items_count,
    src.is_b2b,
    src.created_at,
    src.first_order_at,
    src.last_order_at,
    src.updated_at
from {{ ref('dim_customers') }} as src
