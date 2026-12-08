#!/usr/bin/env python3
"""Generate synthetic A/B/C samples for the /real3 three-party threshold demo."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

GROUPS = [
    {
        "id": "01_quick_ad",
        "scenario": "ad",
        "sizes": (200, 200, 200),
        "common": 80,
        "k_pass": 60,
        "k_fail": 100,
        "capacity_n_log": 8,
        "purpose": "30 秒讲清三方上传与门限判定",
    },
    {
        "id": "02_business_ad",
        "scenario": "ad",
        "sizes": (1200, 1000, 800),
        "common": 300,
        "k_pass": 250,
        "k_fail": 350,
        "capacity_n_log": 11,
        "purpose": "广告归因业务量级，约 15 秒",
    },
    {
        "id": "03_ride_city",
        "scenario": "ride",
        "sizes": (1600, 1600, 1200),
        "common": 480,
        "k_pass": 400,
        "k_fail": 500,
        "capacity_n_log": 11,
        "purpose": "拼车网格匹配，约 15 秒",
    },
    {
        "id": "04_gene_cohort",
        "scenario": "gene",
        "sizes": (800, 800, 600),
        "common": 200,
        "k_pass": 180,
        "k_fail": 260,
        "capacity_n_log": 10,
        "purpose": "基因位点比对，约 5 秒",
    },
    {
        "id": "05_scale_8000",
        "scenario": "ad",
        "sizes": (8000, 8000, 6000),
        "common": 2400,
        "k_pass": 2000,
        "k_fail": 2500,
        "capacity_n_log": 13,
        "purpose": "压测组，约 3-4 分钟，不建议现场演示",
    },
    {
        "id": "06_med_risk",
        "scenario": "med",
        "sizes": (1200, 1000, 800),
        "common": 300,
        "k_pass": 200,
        "k_fail": 400,
        "capacity_n_log": 11,
        "purpose": "医疗 AI 问诊风险标签核对，约 15 秒",
    },
]


def ad_sets(common: int, sa: int, sb: int, sc: int) -> dict[str, list[str]]:
    shared = [f"uid_{index:06x}" for index in range(1, common + 1)]
    return {
        "A": shared + [f"uid_{0xA00000 + index:06x}" for index in range(1, sa - common + 1)],
        "B": shared + [f"uid_{0xB00000 + index:06x}" for index in range(1, sb - common + 1)],
        "C": shared + [f"uid_{0xC00000 + index:06x}" for index in range(1, sc - common + 1)],
    }


def _grid(lat0: float, lon0: float, count: int) -> list[str]:
    return [
        f"geo_{lat0 + (index // 20) * 0.001:.3f}_{lon0 + (index % 20) * 0.001:.3f}"
        for index in range(count)
    ]


def ride_sets(common: int, sa: int, sb: int, sc: int) -> dict[str, list[str]]:
    shared = _grid(31.230, 121.470, common)
    return {
        "A": shared + _grid(31.230, 122.000, sa - common),
        "B": shared + _grid(31.230, 123.000, sb - common),
        "C": shared + _grid(31.230, 124.000, sc - common),
    }


def gene_sets(common: int, sa: int, sb: int, sc: int) -> dict[str, list[str]]:
    shared = [f"locus_rs{100000 + index:06d}" for index in range(1, common + 1)]
    return {
        "A": shared + [f"locus_rs{200000 + index:06d}" for index in range(1, sa - common + 1)],
        "B": shared + [f"locus_rs{300000 + index:06d}" for index in range(1, sb - common + 1)],
        "C": shared + [f"locus_rs{400000 + index:06d}" for index in range(1, sc - common + 1)],
    }


def med_sets(common: int, sa: int, sb: int, sc: int) -> dict[str, list[str]]:
    def make(start: int, count: int, dx: str, med: str, allergy: str) -> list[str]:
        out = []
        for index in range(count):
            number = start + index
            if index % 3 == 0:
                out.append(f"dx_{dx}_{number:04d}")
            elif index % 3 == 1:
                out.append(f"med_{med}_{number:04d}")
            else:
                out.append(f"allergy_{allergy}_{number:04d}")
        return out

    shared = make(1, common, "E11", "A10AB04", "PENICILLIN")
    return {
        "A": shared + make(1001, sa - common, "I10", "C09AA05", "SULFONAMIDE"),
        "B": shared + make(2001, sb - common, "J45", "N02BE01", "LATEX"),
        "C": shared + make(3001, sc - common, "N18", "J01CA04", "PEANUT"),
    }


GENERATORS = {"ad": ad_sets, "ride": ride_sets, "gene": gene_sets, "med": med_sets}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="demo/web/samples/threeparty")
    parser.add_argument("--only", default="", help="comma separated group ids")
    args = parser.parse_args()

    out_root = Path(args.out).resolve()
    only = {part.strip() for part in args.only.split(",") if part.strip()}
    summary = []
    for group in GROUPS:
        if only and group["id"] not in only:
            continue
        sizes = group["sizes"]
        common = group["common"]
        if any(size < common for size in sizes):
            raise SystemExit(f"{group['id']}: size must be >= common")
        if not (group["k_pass"] <= common < group["k_fail"] <= min(sizes)):
            raise SystemExit(f"{group['id']}: require k_pass <= common < k_fail <= min size")
        sets = GENERATORS[group["scenario"]](common, *sizes)
        actual = len(set(sets["A"]) & set(sets["B"]) & set(sets["C"]))
        if actual != common:
            raise SystemExit(f"{group['id']}: intersection {actual} != {common}")
        group_dir = out_root / group["id"]
        group_dir.mkdir(parents=True, exist_ok=True)
        for role in ("A", "B", "C"):
            values = sets[role]
            if len(values) != len(set(values)):
                raise SystemExit(f"{group['id']}_{role}: duplicate elements")
            (group_dir / f"{role}.txt").write_text("\n".join(values) + "\n", encoding="utf-8")
        meta = {
            "id": group["id"],
            "scenario": group["scenario"],
            "files": {role: f"{group['id']}/{role}.txt" for role in ("A", "B", "C")},
            "size_a": sizes[0],
            "size_b": sizes[1],
            "size_c": sizes[2],
            "intersection": common,
            "threshold_pass": group["k_pass"],
            "threshold_reject": group["k_fail"],
            "capacity_n_log": group["capacity_n_log"],
            "capacity_n": 2 ** group["capacity_n_log"],
            "purpose": group["purpose"],
        }
        (group_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary.append(meta)
        print(f"{group['id']}: {sizes[0]}/{sizes[1]}/{sizes[2]} common={common} "
              f"k_pass={group['k_pass']} k_fail={group['k_fail']} 2^{group['capacity_n_log']}")

    (out_root / "expected.json").write_text(
        json.dumps({"groups": summary}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("out:", out_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
