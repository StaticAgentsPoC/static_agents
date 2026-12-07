select
    src.refund_id,
    src.transaction_id,
    src.order_item_id,
    src.refund_reason,
    src.reversed_net_amount,
    src.reversed_vat_amount,
    src.refund_date,
    src.updated_at
from {{ ref('fct_refunds') }} as src
