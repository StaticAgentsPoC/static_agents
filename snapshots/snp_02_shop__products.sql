{% snapshot snp_02_shop__products %}

    {{
        config(
            unique_key='product_id',
            strategy='timestamp',
            updated_at='updated_at'
        )
    }}

    select
        prod.product_id,
        prod.category_id,
        prod.sku,
        prod.product_name,
        prod.unit_cost,
        prod.list_price,
        prod.is_active,
        prod.updated_at
    from {{ ref('stg_08_shop__products') }} as prod

{% endsnapshot %}
