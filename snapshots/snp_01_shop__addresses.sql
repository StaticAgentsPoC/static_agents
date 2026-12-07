{% snapshot snp_01_shop__addresses %}

    {{
        config(
            unique_key='address_id',
            strategy='timestamp',
            updated_at='updated_at'
        )
    }}

    select
        addr.address_id,
        addr.customer_id,
        addr.street_address,
        addr.postal_code,
        addr.country_code,
        addr.updated_at
    from {{ ref('stg_03_shop__addresses') }} as addr

{% endsnapshot %}
