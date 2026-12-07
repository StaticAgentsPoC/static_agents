{{
    config(
        materialized='incremental',
        unique_key='refund_id'
    )
}}

with priced_refunds as (
    select
        rf.refund_id,
        rf.transaction_id,
        rf.order_item_id,
        rf.refund_reason,
        rf.refund_amount,
        case
            when rf.refund_amount >= (ip.net_amount + ip.vat_amount)
                then ip.net_amount
            else
                cast(
                    round(
                        rf.refund_amount
                        * ip.net_amount
                        / nullif(ip.net_amount + ip.vat_amount, 0),
                        2
                    ) as decimal(12, 2)
                )
        end as reversed_net_amount,
        cast(rf.refunded_at as date) as refund_date,
        greatest(rf.updated_at, ip.updated_at) as updated_at
    from {{ ref('stg_01_pay__refunds') }} as rf
    inner join {{ ref('int_03_shop__order_items_priced') }} as ip
        on rf.order_item_id = ip.order_item_id
    where rf.refund_status = 'succeeded'
)

select
    pr.refund_id,
    pr.transaction_id,
    pr.order_item_id,
    pr.refund_reason,
    pr.reversed_net_amount,
    cast(pr.refund_amount - pr.reversed_net_amount as decimal(12, 2)) as reversed_vat_amount,
    pr.refund_date,
    pr.updated_at
from priced_refunds as pr
{% if is_incremental() %}
    where
        pr.updated_at > (
            select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
            from {{ this }} as existing
        )
{% endif %}
