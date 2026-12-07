-- Singular test: order lifecycle timestamps must be chronological
-- (ordered_at <= first_shipped_at <= last_delivered_at). Returns violating rows.
select
    ord.order_id,
    ord.ordered_at,
    ord.first_shipped_at,
    ord.last_delivered_at
from {{ ref('fct_orders') }} as ord
where
    (ord.first_shipped_at is not null and ord.first_shipped_at < ord.ordered_at)
    or (
        ord.last_delivered_at is not null
        and ord.first_shipped_at is not null
        and ord.last_delivered_at < ord.first_shipped_at
    )
