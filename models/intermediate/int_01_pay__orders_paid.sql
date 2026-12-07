with ranked_methods as (
    select
        tx.order_id,
        tx.payment_method,
        row_number() over (
            partition by tx.order_id
            order by
                case when tx.payment_status = 'succeeded' then 0 else 1 end asc,
                tx.attempted_at asc,
                tx.transaction_id asc
        ) as method_rank
    from {{ ref('stg_02_pay__transactions') }} as tx
),

aggregated_orders as (
    select
        tx.order_id,
        cast(count(*) as integer) as attempts_count,
        cast(
            sum(case when tx.payment_status = 'failed' then 1 else 0 end) as integer
        ) as failed_attempts_count,
        cast(
            coalesce(
                sum(
                    case
                        when tx.payment_status = 'succeeded' then tx.transaction_amount
                        else 0
                    end
                ),
                0
            ) as decimal(12, 2)
        ) as captured_gross_amount,
        cast(
            coalesce(
                sum(
                    case
                        when tx.payment_status = 'succeeded' then tx.fee_amount
                        else 0
                    end
                ),
                0
            ) as decimal(12, 2)
        ) as gateway_fee_amount,
        min(
            case when tx.payment_status = 'succeeded' then tx.attempted_at end
        ) as first_succeeded_at,
        max(tx.attempted_at) as last_attempted_at
    from {{ ref('stg_02_pay__transactions') }} as tx
    group by tx.order_id
)

select
    agg.order_id,
    rm.payment_method as primary_payment_method,
    agg.attempts_count,
    agg.failed_attempts_count,
    agg.captured_gross_amount,
    agg.gateway_fee_amount,
    agg.first_succeeded_at,
    agg.last_attempted_at
from aggregated_orders as agg
inner join ranked_methods as rm
    on
        agg.order_id = rm.order_id
        and rm.method_rank = 1
