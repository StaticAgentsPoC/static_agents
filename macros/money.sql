{% macro round_money(expr) -%}
    cast(round({{ expr }}, 2) as decimal(12, 2))
{%- endmacro %}

{% macro cents_to_decimal(column_name) -%}
    cast(round(cast({{ column_name }} as decimal(12, 2)) / 100, 2) as decimal(12, 2))
{%- endmacro %}
