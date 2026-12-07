with succeeded_refunds as (
    select
        rf.order_item_id,
        cast(count(*) as integer) as refund_count,
        cast(coalesce(sum(rf.refund_amount), 0) as decimal(12, 2)) as refunded_gross_amount,
        max(rf.refunded_at) as last_refunded_at
    from {{ ref('stg_01_pay__refunds') }} as rf
    inner join {{ ref('stg_02_pay__transactions') }} as tx
        on rf.transaction_id = tx.transaction_id
    where
        rf.refund_status = 'succeeded'
        and tx.payment_status = 'succeeded'
    group by rf.order_item_id
),

priced_items as (
    select
        ip.order_item_id,
        ip.net_amount,
        ip.net_amount + ip.vat_amount as item_gross_amount
    from {{ ref('int_03_shop__order_items_priced') }} as ip
),

reversals as (
    select
        sr.order_item_id,
        sr.refund_count,
        sr.refunded_gross_amount,
        case
            when sr.refunded_gross_amount >= pi.item_gross_amount
                then pi.net_amount
            else
                cast(
                    round(
                        sr.refunded_gross_amount
                        * pi.net_amount
                        / nullif(pi.item_gross_amount, 0),
                        2
                    ) as decimal(12, 2)
                )
        end as reversed_net_amount,
        sr.last_refunded_at
    from succeeded_refunds as sr
    inner join priced_items as pi
        on sr.order_item_id = pi.order_item_id
)

select
    rv.order_item_id,
    rv.refund_count,
    rv.reversed_net_amount,
    cast(
        rv.refunded_gross_amount - rv.reversed_net_amount as decimal(12, 2)
    ) as reversed_vat_amount,
    rv.last_refunded_at
from reversals as rv
