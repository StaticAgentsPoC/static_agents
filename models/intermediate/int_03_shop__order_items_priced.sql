with matched_products as (
    select
        oi.order_item_id,
        oi.order_id,
        prod.dbt_scd_id as product_scd_id,
        prod.category_id,
        oi.quantity,
        oi.quantity * oi.unit_price - oi.discount_amount as raw_net_amount,
        oi.discount_amount,
        prod.unit_cost,
        ord.updated_at,
        row_number() over (
            partition by oi.order_item_id
            order by
                case
                    when
                        ord.ordered_at >= prod.dbt_valid_from
                        and (
                            ord.ordered_at < prod.dbt_valid_to
                            or prod.dbt_valid_to is null
                        )
                        then 0
                    else 1
                end asc,
                prod.dbt_valid_from asc
        ) as scd_rank
    from {{ ref('stg_06_shop__order_items') }} as oi
    inner join {{ ref('stg_07_shop__orders') }} as ord
        on oi.order_id = ord.order_id
    inner join {{ ref('snp_02_shop__products') }} as prod
        on oi.product_id = prod.product_id
)

select
    mp.order_item_id,
    mp.order_id,
    mp.product_scd_id,
    mp.quantity,
    {{ round_money('mp.raw_net_amount') }} as net_amount,
    mp.discount_amount,
    {{ round_money('mp.raw_net_amount * cat.vat_rate') }} as vat_amount,
    {{ round_money('mp.quantity * mp.unit_cost') }} as cost_amount,
    mp.updated_at
from matched_products as mp
inner join {{ ref('stg_04_shop__categories') }} as cat
    on mp.category_id = cat.category_id
where mp.scd_rank = 1
