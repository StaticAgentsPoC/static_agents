select
    src.settlement_id,
    src.order_id,
    src.settlement_status,
    src.expected_gross_amount,
    src.captured_gross_amount,
    src.gateway_fee_amount,
    src.settlement_date,
    src.updated_at
from {{ ref('fct_payment_settlements') }} as src
