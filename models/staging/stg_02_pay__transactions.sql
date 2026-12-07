with source_data as (
    select
        src.id,
        src.order_id,
        src.payment_method,
        src.status,
        src.amount_cents,
        src.fee_cents,
        src.attempted_at
    from {{ ref('raw_pay__transactions') }} as src
)

select
    cast(sd.id as bigint) as transaction_id,
    cast(sd.order_id as bigint) as order_id,
    lower(trim(cast(sd.payment_method as varchar))) as payment_method,
    lower(trim(cast(sd.status as varchar))) as payment_status,
    {{ cents_to_decimal('sd.amount_cents') }} as transaction_amount,
    {{ cents_to_decimal('sd.fee_cents') }} as fee_amount,
    cast(sd.attempted_at as timestamp) as attempted_at
from source_data as sd
