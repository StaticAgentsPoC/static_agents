#!/usr/bin/env python3
"""Deterministic synthetic CSV seed generator for the reference e-commerce dbt warehouse.

Generates all 9 3NF raw CSV files in `seeds/` (default: 50,000 orders) with:
- Referential integrity across `shop` and `pay` source systems
- Valid Polish PESEL (mod-10) and B2B NIP (mod-11) checksums
- Exact cent-level reconciliation (`Decimal` ROUND_HALF_UP) between shop orders and pay gateway
- Monotonic lifecycle timestamps (`created_at <= ordered_at <= attempted_at <= shipped_at <= delivered_at <= refunded_at <= updated_at`)
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import random

TWOPLACES = Decimal("0.01")

CATEGORIES: list[tuple[int, str, str]] = [
    (1, "electronics", "0.23"),
    (2, "home_appliances", "0.23"),
    (3, "apparel", "0.23"),
    (4, "cosmetics", "0.23"),
    (5, "sports_gear", "0.23"),
    (6, "books", "0.05"),
    (7, "food_staples", "0.05"),
    (8, "medical_supplies", "0.08"),
]

PRODUCT_ADJECTIVES = [
    "wireless", "compact", "ergonomic", "classic", "premium", "portable",
    "thermal", "organic", "lightweight", "heavy_duty", "smart", "modular",
]
PRODUCT_NOUNS: dict[str, list[str]] = {
    "electronics": ["headphones", "keyboard", "mouse", "charger", "webcam", "speaker", "monitor_arm"],
    "home_appliances": ["kettle", "blender", "toaster", "humidifier", "coffee_grinder", "vacuum_filter"],
    "apparel": ["jacket", "hoodie", "tshirt", "trousers", "running_socks", "wool_scarf"],
    "cosmetics": ["face_serum", "hand_cream", "shampoo", "sunscreen", "cleanser", "lip_balm"],
    "sports_gear": ["yoga_mat", "kettlebell", "resistance_band", "water_bottle", "jump_rope", "cycling_gloves"],
    "books": ["sql_handbook", "python_guide", "data_modeling_manual", "algorithms_primer", "systems_design"],
    "food_staples": ["arabica_beans", "green_tea", "oat_flakes", "olive_oil", "dark_chocolate"],
    "medical_supplies": ["thermometer", "first_aid_kit", "pulse_oximeter", "compress_pack", "elastic_bandage"],
}

FIRST_NAMES = [
    "jan", "anna", "piotr", "maria", "krzysztof", "katarzyna", "tomasz", "malgorzata",
    "pawel", "agnieszka", "michal", "barbara", "marcin", "ewa", "jakub", "magdalena",
    "lukasz", "joanna", "kamil", "monika", "mateusz", "natalia", "dawid", "karolina",
]
LAST_NAMES = [
    "nowak", "kowalski", "wisniewski", "wojcik", "kowalczyk", "kaminski", "lewandowski",
    "zielinski", "szymanski", "wozniak", "dabrowski", "kozlowski", "jankowski", "mazur",
    "kwiatkowski", "krawczyk", "piotrowski", "grabowski", "pawlowski", "michalski",
]
STREETS = [
    "marszalkowska", "polna", "lesna", "sloneczna", "krotka", "szkolna", "ogrodowa",
    "lipowa", "lakowa", "brzozowa", "kolejowa", "zielona", "parkowa", "spacerowa",
]
COUNTRIES = ["pl", "pl", "pl", "pl", "pl", "pl", "pl", "de", "cz", "sk"]
CARRIERS = ["inpost", "dpd", "dhl", "orlen_paczka"]
PAYMENT_METHODS = ["blik", "card", "transfer", "apple_pay"]
PAYMENT_WEIGHTS = [0.45, 0.35, 0.15, 0.05]
REFUND_REASONS = ["withdrawal", "damaged", "wrong_size", "defective"]


def fmt_ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def money(val: Decimal | float | str) -> Decimal:
    return Decimal(str(val)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def generate_pesel(rng: random.Random) -> str:
    year = rng.randint(1960, 2005)
    month = rng.randint(1, 12)
    day = rng.randint(1, 28)
    mm = month + 20 if year >= 2000 else month
    prefix = f"{year % 100:02d}{mm:02d}{day:02d}{rng.randint(0, 9999):04d}"
    weights = [1, 3, 7, 9, 1, 3, 7, 9, 1, 3]
    checksum = (10 - (sum(int(d) * w for d, w in zip(prefix, weights)) % 10)) % 10
    return f"{prefix}{checksum}"


def generate_nip(rng: random.Random) -> str:
    weights = [6, 5, 7, 2, 3, 4, 5, 6, 7]
    while True:
        digits = [rng.randint(1, 9)] + [rng.randint(0, 9) for _ in range(8)]
        rem = sum(d * w for d, w in zip(digits, weights)) % 11
        if rem < 10:
            return "".join(str(d) for d in digits) + str(rem)


def gateway_fee_cents(amount_cents: int, method: str) -> int:
    if method == "blik":
        return int((Decimal(amount_cents) * Decimal("0.008")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if method == "transfer":
        return int((Decimal(amount_cents) * Decimal("0.011")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return int((Decimal(amount_cents) * Decimal("0.016") + Decimal("50")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def generate_all(output_dir: Path, num_orders: int, seed: int) -> dict[str, int]:
    rng = random.Random(seed)
    output_dir.mkdir(parents=True, exist_ok=True)
    rm = output_dir / ".gitkeep"
    if rm.exists():
        rm.unlink()

    num_customers = max(200, int(num_orders * 0.24))
    num_products = 250
    base_start = datetime(2025, 1, 1, 0, 0, 0)
    year_seconds = 365 * 24 * 3600 - 1

    # 1. Categories
    cat_vat: dict[int, Decimal] = {}
    with (output_dir / "raw_shop__categories.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "category_name", "vat_rate"])
        for cid, cname, vrate in CATEGORIES:
            cat_vat[cid] = Decimal(vrate)
            w.writerow([cid, cname, vrate])

    # 2. Products
    product_price: dict[int, Decimal] = {}
    product_cat: dict[int, int] = {}
    with (output_dir / "raw_shop__products.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "category_id", "sku", "product_name", "unit_cost", "list_price", "is_active", "updated_at"])
        for pid in range(1, num_products + 1):
            cid, cname, _ = CATEGORIES[(pid - 1) % len(CATEGORIES)]
            noun = rng.choice(PRODUCT_NOUNS[cname])
            adj = rng.choice(PRODUCT_ADJECTIVES)
            unit_cost = money(rng.uniform(8.0, 420.0))
            markup = Decimal(str(round(rng.uniform(1.28, 2.35), 2)))
            list_price = money(unit_cost * markup)
            is_active = "true" if rng.random() < 0.92 else "false"
            updated_dt = base_start + timedelta(seconds=rng.randint(0, 90 * 86400))
            product_price[pid] = list_price
            product_cat[pid] = cid
            w.writerow([
                pid,
                cid,
                f"sku_{pid:04d}",
                f"{adj}_{noun}_{pid:03d}",
                f"{unit_cost:.2f}",
                f"{list_price:.2f}",
                is_active,
                fmt_ts(updated_dt),
            ])

    # 3. Customers & 4. Addresses
    customer_created: list[datetime] = [base_start] * (num_customers + 1)
    customer_addresses: list[list[int]] = [[] for _ in range(num_customers + 1)]
    addr_id = 0

    with (
        (output_dir / "raw_shop__customers.csv").open("w", newline="", encoding="utf-8") as fc,
        (output_dir / "raw_shop__addresses.csv").open("w", newline="", encoding="utf-8") as fa,
    ):
        wc = csv.writer(fc, lineterminator="\n")
        wa = csv.writer(fa, lineterminator="\n")
        wc.writerow(["id", "first_name", "last_name", "email", "phone", "pesel", "b2b_nip", "created_at", "updated_at"])
        wa.writerow(["id", "customer_id", "street_address", "postal_code", "country_code", "updated_at"])

        for cust_id in range(1, num_customers + 1):
            fname = rng.choice(FIRST_NAMES)
            lname = rng.choice(LAST_NAMES)
            email = f"{fname}.{lname}.{cust_id}@example.org"
            phone = f"+48{rng.randint(500000000, 899999999)}"
            is_b2b = rng.random() < 0.18
            pesel = "" if is_b2b else generate_pesel(rng)
            nip = generate_nip(rng) if is_b2b else ""

            created_dt = base_start - timedelta(seconds=rng.randint(0, 180 * 86400)) + timedelta(
                seconds=rng.randint(0, 180 * 86400)
            )
            updated_dt = created_dt + (
                timedelta(seconds=rng.randint(60, 30 * 86400)) if rng.random() < 0.25 else timedelta(0)
            )
            customer_created[cust_id] = created_dt
            wc.writerow([cust_id, fname, lname, email, phone, pesel, nip, fmt_ts(created_dt), fmt_ts(updated_dt)])

            n_addr = 2 if rng.random() < 0.22 else 1
            for _ in range(n_addr):
                addr_id += 1
                country = rng.choice(COUNTRIES)
                postal = f"{rng.randint(10, 99)}-{rng.randint(100, 999)}" if country == "pl" else f"{rng.randint(10000, 99999)}"
                street = f"{rng.choice(STREETS)} {rng.randint(1, 140)}"
                addr_upd = created_dt + (
                    timedelta(seconds=rng.randint(300, 60 * 86400)) if rng.random() < 0.20 else timedelta(0)
                )
                customer_addresses[cust_id].append(addr_id)
                wa.writerow([addr_id, cust_id, street, postal, country, fmt_ts(addr_upd)])

    # 5. Orders, 6. Order Items, 7. Shipments, 8. Transactions, 9. Refunds
    order_item_id = 0
    shipment_id = 0
    tx_id = 0
    refund_id = 0

    status_choices = ["completed", "shipped", "paid", "placed", "cancelled", "returned"]
    status_weights = [0.68, 0.10, 0.07, 0.05, 0.06, 0.04]

    with (
        (output_dir / "raw_shop__orders.csv").open("w", newline="", encoding="utf-8") as fo,
        (output_dir / "raw_shop__order_items.csv").open("w", newline="", encoding="utf-8") as fi,
        (output_dir / "raw_shop__shipments.csv").open("w", newline="", encoding="utf-8") as fs,
        (output_dir / "raw_pay__transactions.csv").open("w", newline="", encoding="utf-8") as ft,
        (output_dir / "raw_pay__refunds.csv").open("w", newline="", encoding="utf-8") as fr,
    ):
        wo = csv.writer(fo, lineterminator="\n")
        wi = csv.writer(fi, lineterminator="\n")
        ws = csv.writer(fs, lineterminator="\n")
        wt = csv.writer(ft, lineterminator="\n")
        wr = csv.writer(fr, lineterminator="\n")

        wo.writerow(["id", "customer_id", "shipping_address_id", "order_status", "ordered_at", "updated_at"])
        wi.writerow(["id", "order_id", "product_id", "quantity", "unit_price", "discount_amount"])
        ws.writerow(["id", "order_id", "carrier_code", "shipping_cost", "shipped_at", "delivered_at", "updated_at"])
        wt.writerow(["id", "order_id", "payment_method", "status", "amount_cents", "fee_cents", "attempted_at"])
        wr.writerow(["id", "transaction_id", "order_item_id", "reason", "status", "refund_amount_cents", "refunded_at", "updated_at"])

        for oid in range(1, num_orders + 1):
            # Repeat-buyer skew via beta distribution
            cust_id = min(num_customers, max(1, int(rng.betavariate(1.2, 2.5) * num_customers) + 1))
            ship_addr_id = rng.choice(customer_addresses[cust_id])

            min_order_ts = max(base_start, customer_created[cust_id] + timedelta(minutes=5))
            span = max(3600, int((base_start + timedelta(seconds=year_seconds) - min_order_ts).total_seconds()))
            ordered_dt = min_order_ts + timedelta(seconds=rng.randint(0, span))
            status = rng.choices(status_choices, weights=status_weights, k=1)[0]

            # Order items (1..5 distinct products)
            n_items = rng.choices([1, 2, 3, 4, 5], weights=[0.34, 0.33, 0.19, 0.09, 0.05], k=1)[0]
            chosen_pids = rng.sample(range(1, num_products + 1), k=n_items)

            order_items_gross_cents = 0
            order_item_records: list[tuple[int, int]] = []  # (order_item_id, item_gross_cents)

            for pid in chosen_pids:
                order_item_id += 1
                qty = rng.choices([1, 2, 3, 4], weights=[0.65, 0.22, 0.09, 0.04], k=1)[0]
                u_price = product_price[pid]
                line_sub = money(u_price * qty)
                if rng.random() < 0.24:
                    disc_pct = Decimal(str(rng.choice(["0.05", "0.10", "0.15", "0.20"])))
                    disc_amt = money(line_sub * disc_pct)
                else:
                    disc_amt = Decimal("0.00")

                net_amt = line_sub - disc_amt
                vat_amt = money(net_amt * cat_vat[product_cat[pid]])
                gross_amt = net_amt + vat_amt
                item_gross_cents = int((gross_amt * 100).to_integral_value(rounding=ROUND_HALF_UP))
                order_items_gross_cents += item_gross_cents
                order_item_records.append((order_item_id, item_gross_cents))

                wi.writerow([order_item_id, oid, pid, qty, f"{u_price:.2f}", f"{disc_amt:.2f}"])

            # Shipping cost & shipments (carrier + shipping_cost chosen at checkout)
            shipping_cost = Decimal("0.00") if order_items_gross_cents >= 20000 else rng.choice(
                [Decimal("9.99"), Decimal("14.99"), Decimal("19.99")]
            )
            shipping_cents = int((shipping_cost * 100).to_integral_value(rounding=ROUND_HALF_UP))
            expected_gross_cents = order_items_gross_cents + shipping_cents

            latest_dt = ordered_dt
            succeeded_tx_id: int | None = None
            payment_dt = ordered_dt + timedelta(seconds=rng.randint(20, 1800))

            # Payment transactions
            method = rng.choices(PAYMENT_METHODS, weights=PAYMENT_WEIGHTS, k=1)[0]
            if status in ("paid", "shipped", "completed", "returned"):
                # Optional 1 failed attempt before success (~14%)
                if rng.random() < 0.14:
                    tx_id += 1
                    fail_dt = ordered_dt + timedelta(seconds=rng.randint(15, 300))
                    wt.writerow([tx_id, oid, rng.choice(PAYMENT_METHODS), "failed", expected_gross_cents, 0, fmt_ts(fail_dt)])
                    payment_dt = fail_dt + timedelta(seconds=rng.randint(30, 900))
                tx_id += 1
                succeeded_tx_id = tx_id
                fee_c = gateway_fee_cents(expected_gross_cents, method)
                wt.writerow([tx_id, oid, method, "succeeded", expected_gross_cents, fee_c, fmt_ts(payment_dt)])
                latest_dt = max(latest_dt, payment_dt)
            elif status == "placed":
                tx_id += 1
                wt.writerow([tx_id, oid, method, "pending", expected_gross_cents, 0, fmt_ts(payment_dt)])
                latest_dt = max(latest_dt, payment_dt)
            elif status == "cancelled":
                if rng.random() < 0.70:
                    tx_id += 1
                    wt.writerow([tx_id, oid, method, "failed", expected_gross_cents, 0, fmt_ts(payment_dt)])
                latest_dt = max(latest_dt, payment_dt + timedelta(seconds=rng.randint(300, 7200)))

            # Shipments (created at checkout for non-cancelled orders; timestamps progress with status)
            last_delivered_dt: datetime | None = None
            if status != "cancelled":
                is_dispatched = status in ("shipped", "completed", "returned")
                n_ship = 2 if (is_dispatched and len(order_item_records) >= 2 and rng.random() < 0.05) else 1
                carrier = rng.choice(CARRIERS)
                for s_idx in range(n_ship):
                    shipment_id += 1
                    s_cost = shipping_cost if s_idx == 0 else Decimal("0.00")
                    if is_dispatched:
                        ship_dt = payment_dt + timedelta(seconds=rng.randint(3600, 36 * 3600) + s_idx * 1800)
                        ship_str = fmt_ts(ship_dt)
                        if status in ("completed", "returned"):
                            deliv_dt = ship_dt + timedelta(seconds=rng.randint(18 * 3600, 96 * 3600))
                            deliv_str = fmt_ts(deliv_dt)
                            s_upd = deliv_dt
                            last_delivered_dt = max(last_delivered_dt or deliv_dt, deliv_dt)
                            latest_dt = max(latest_dt, deliv_dt)
                        else:
                            deliv_str = ""
                            s_upd = ship_dt
                            latest_dt = max(latest_dt, ship_dt)
                    else:
                        ship_str = ""
                        deliv_str = ""
                        s_upd = latest_dt
                    ws.writerow([shipment_id, oid, carrier, f"{s_cost:.2f}", ship_str, deliv_str, fmt_ts(s_upd)])

            # Refunds (for all 'returned' orders + ~3% partial item refunds on 'completed' orders)
            if succeeded_tx_id is not None and last_delivered_dt is not None:
                do_full_return = status == "returned"
                do_partial_return = status == "completed" and rng.random() < 0.03
                if do_full_return or do_partial_return:
                    items_to_refund = (
                        order_item_records
                        if do_full_return
                        else [rng.choice(order_item_records)]
                    )
                    for item_id, item_gross_c in items_to_refund:
                        refund_id += 1
                        ref_dt = last_delivered_dt + timedelta(seconds=rng.randint(3600, 14 * 86400))
                        ref_status = "succeeded" if do_full_return or rng.random() < 0.85 else rng.choice(["pending", "rejected"])
                        ref_upd = ref_dt + (timedelta(seconds=rng.randint(60, 7200)) if ref_status != "pending" else timedelta(0))
                        reason = rng.choice(REFUND_REASONS)
                        wr.writerow([
                            refund_id,
                            succeeded_tx_id,
                            item_id,
                            reason,
                            ref_status,
                            item_gross_c,
                            fmt_ts(ref_dt),
                            fmt_ts(ref_upd),
                        ])
                        latest_dt = max(latest_dt, ref_upd)

            wo.writerow([oid, cust_id, ship_addr_id, status, fmt_ts(ordered_dt), fmt_ts(latest_dt)])

    return {
        "categories": len(CATEGORIES),
        "products": num_products,
        "customers": num_customers,
        "addresses": addr_id,
        "orders": num_orders,
        "order_items": order_item_id,
        "shipments": shipment_id,
        "transactions": tx_id,
        "refunds": refund_id,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic 3NF CSV seeds for dbt.")
    parser.add_argument("--orders", type=int, default=50_000, help="Total number of orders (default: 50000)")
    parser.add_argument("--seed", type=int, default=42, help="PRNG seed for deterministic output (default: 42)")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "seeds",
        help="Target seeds directory",
    )
    args = parser.parse_args()

    counts = generate_all(output_dir=args.output_dir, num_orders=args.orders, seed=args.seed)
    print(f"Generated synthetic CSV seeds in {args.output_dir} (seed={args.seed}):")
    for table, count in counts.items():
        print(f"  - {table:<14}: {count:>8,} rows")


if __name__ == "__main__":
    main()
