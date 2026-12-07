select
    src.product_id,
    src.category_id,
    src.sku,
    src.product_name,
    src.unit_cost,
    src.list_price,
    src.units_sold,
    src.net_sales_amount,
    src.units_returned,
    src.is_active,
    src.updated_at
from {{ ref('dim_products') }} as src
