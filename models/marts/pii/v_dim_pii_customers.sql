select
    src.customer_id,
    src.first_name,
    src.last_name,
    src.email,
    src.phone,
    src.pesel,
    src.b2b_nip,
    src.created_at,
    src.updated_at
from {{ ref('dim_pii_customers') }} as src
