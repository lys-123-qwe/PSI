#!/usr/bin/env python3
"""Build a semantic three-party 2^17 ad-attribution dataset.

Every row is a business record, not a random filler value:

* A (P0) advertising platform: which users were exposed to the campaign.
* B (P1) merchant: which users placed an order and how much they paid.
* C (P2) payment provider: which users actually paid and the amount.

The first 65,536 users appear in all three files. Their order amount equals
their payment amount, and the timestamps follow exposure -> order -> payment,
so the three-way intersection is exactly the attributed conversion cohort.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import datetime, timedelta

N = 2 ** 17
COMMON = 2 ** 16


def uid(value: int) -> str:
    return "U%08d" % value


def stamp(base: datetime, minutes: int) -> str:
    return (base + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")


def amount(index: int) -> int:
    return 100 + (index * 37) % 900


def write_csv(path: str, header: list[str], rows: list[list[object]]) -> int:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    return len(rows)


def build(out: str) -> dict:
    common = [uid(i) for i in range(1, COMMON + 1)]
    a_only = [uid(1_000_000 + i) for i in range(1, N - COMMON + 1)]
    b_only = [uid(2_000_000 + i) for i in range(1, N - COMMON + 1)]
    c_only = [uid(3_000_000 + i) for i in range(1, N - COMMON + 1)]

    exposure_base = datetime(2026, 10, 1, 0, 0, 0)
    a_only_base = datetime(2026, 10, 15, 0, 0, 0)
    organic_base = datetime(2026, 10, 20, 0, 0, 0)
    other_pay_base = datetime(2026, 10, 25, 0, 0, 0)
    slots = ("feed", "search", "video")
    categories = ("electronics", "apparel", "grocery", "beauty")
    channels = ("alipay", "wechat", "bank_card")

    exposure_rows = []
    for index, value in enumerate(common):
        exposure_rows.append([value, stamp(exposure_base, index), "autumn_sale", slots[index % 3]])
    for index, value in enumerate(a_only):
        exposure_rows.append([value, stamp(a_only_base, index), "brand_awareness", slots[index % 3]])

    order_rows = []
    order_time_by_uid = {}
    amount_by_uid = {}
    for index, value in enumerate(common):
        order_time = exposure_base + timedelta(days=1, minutes=index + index % 60)
        value_amount = amount(index)
        order_time_by_uid[value] = order_time
        amount_by_uid[value] = value_amount
        order_rows.append([
            value,
            "ORD%08d" % (index + 1),
            order_time.strftime("%Y-%m-%d %H:%M:%S"),
            value_amount,
            categories[index % 4],
        ])
    for index, value in enumerate(b_only):
        order_rows.append([
            value,
            "ORD%08d" % (COMMON + index + 1),
            stamp(organic_base, index),
            amount(COMMON + index),
            categories[index % 4],
        ])

    payment_rows = []
    for index, value in enumerate(common):
        pay_time = order_time_by_uid[value] + timedelta(minutes=5)
        payment_rows.append([
            value,
            "PAY%08d" % (index + 1),
            pay_time.strftime("%Y-%m-%d %H:%M:%S"),
            amount_by_uid[value],
            channels[index % 3],
        ])
    for index, value in enumerate(c_only):
        payment_rows.append([
            value,
            "PAY%08d" % (COMMON + index + 1),
            stamp(other_pay_base, index),
            amount(COMMON + index),
            channels[index % 3],
        ])

    folder = "08_ad_128k"
    base = os.path.join(out, folder)
    os.makedirs(base, exist_ok=True)
    paths = {
        "A": os.path.join(base, "ad_A_exposure.csv"),
        "B": os.path.join(base, "ad_B_order.csv"),
        "C": os.path.join(base, "ad_C_payment.csv"),
    }
    write_csv(paths["A"], ["uid", "exposure_time", "campaign", "ad_slot"], exposure_rows)
    write_csv(paths["B"], ["uid", "order_id", "order_time", "order_amount", "category"], order_rows)
    write_csv(paths["C"], ["uid", "payment_id", "pay_time", "pay_amount", "channel"], payment_rows)

    common_set = set(common)
    a_set = common_set | set(a_only)
    b_set = common_set | set(b_only)
    c_set = common_set | set(c_only)
    gmv = sum(amount_by_uid[value] for value in common)
    expected = {
        "schema": "psi-ad17/v1",
        "generator": "demo/scripts/generate_ad17_testdata.py --out <dir>",
        "folder": folder,
        "rows": {"A": len(exposure_rows), "B": len(order_rows), "C": len(payment_rows)},
        "unique": {"A": len(a_set), "B": len(b_set), "C": len(c_set)},
        "intersection": {
            "A_B": len(a_set & b_set),
            "A_C": len(a_set & c_set),
            "B_C": len(b_set & c_set),
            "A_B_C": len(a_set & b_set & c_set),
        },
        "funnel": {
            "exposed": len(a_set),
            "attributed_converters": len(common_set),
            "conversion_rate": round(len(common_set) / len(a_set), 4),
            "attributed_gmv": gmv,
            "organic_orders": len(b_only),
            "other_payments": len(c_only),
        },
        "thresholds": {"accept": 60000, "reject": 70000},
        "join_column": "uid",
        "capacity_n_log": 17,
    }
    with open(os.path.join(out, "expected.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(expected, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return expected


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate semantic 3-party 2^17 ad data")
    parser.add_argument("--out", required=True, help="output directory")
    args = parser.parse_args()
    result = build(os.path.abspath(args.out))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
