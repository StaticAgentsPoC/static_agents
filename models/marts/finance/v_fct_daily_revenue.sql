select
    src.daily_revenue_id,
    src.payment_method,
    src.settled_orders_count,
    src.recognized_net_amount,
    src.recognized_vat_amount,
    src.shipping_cost_amount,
    src.gateway_fees_amount,
    src.reversed_net_amount,
    src.reversed_vat_amount,
    src.revenue_date,
    src.updated_at
from {{ ref('fct_daily_revenue') }} as src
