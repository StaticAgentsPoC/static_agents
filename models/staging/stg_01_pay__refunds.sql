with source_data as (
    select
        src.id,
        src.transaction_id,
        src.order_item_id,
        src.reason,
        src.status,
        src.refund_amount_cents,
        src.refunded_at,
        src.updated_at
    from {{ ref('raw_pay__refunds') }} as src
)

select
    cast(sd.id as bigint) as refund_id,
    cast(sd.transaction_id as bigint) as transaction_id,
    cast(sd.order_item_id as bigint) as order_item_id,
    lower(trim(cast(sd.reason as varchar))) as refund_reason,
    lower(trim(cast(sd.status as varchar))) as refund_status,
    {{ cents_to_decimal('sd.refund_amount_cents') }} as refund_amount,
    cast(sd.refunded_at as timestamp) as refunded_at,
    cast(sd.updated_at as timestamp) as updated_at
from source_data as sd
