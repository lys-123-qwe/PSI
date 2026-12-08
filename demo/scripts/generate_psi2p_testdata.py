#!/usr/bin/env python3
"""Generate deterministic two-party PSI test files.

    python demo/scripts/generate_psi2p_testdata.py --out "C:/Users/me/Desktop/PSI-testdata"

The folder layout and expected intersections are also written to README.md and
expected.json so a demo run can be checked without trusting the generator.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from typing import Iterable


def write(path: str, lines: Iterable[str], newline: str = "\n") -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = newline.join(lines)
    if data and not data.endswith(newline):
        data += newline
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(data)
    return len(data.encode("utf-8"))


def unique_records(lines: Iterable[str], mode: str) -> set[str]:
    seen: set[str] = set()
    for raw in lines:
        item = raw.strip()
        if not item or item.startswith("#"):
            continue
        if mode == "sha256_u32":
            item = hashlib.sha256(item.encode("utf-8")).digest()[:4].hex()
        seen.add(item)
    return seen


def build(out: str) -> dict:
    groups: list[dict] = []

    # 1. Quick integer set: 100 x 100, intersection 50.
    a = [str(100000 + i) for i in range(100)]
    b = [str(100050 + i) for i in range(100)]
    sizes = {}
    sizes["alice"] = write(os.path.join(out, "01_quick_100", "alice.txt"), a)
    sizes["bob"] = write(os.path.join(out, "01_quick_100", "bob.txt"), b)
    groups.append({
        "folder": "01_quick_100",
        "mode": "raw",
        "alice_unique": len(unique_records(a, "raw")),
        "bob_unique": len(unique_records(b, "raw")),
        "expected_intersection": 50,
        "bytes": sizes,
        "note": "最小演示集：10 秒内跑完，适合第一次核对链路。",
    })

    # 2. Business phone numbers: 5,000 x 5,000, intersection 1,200.
    a = ["138%08d" % i for i in range(5000)]
    b = ["138%08d" % i for i in range(1200)] + ["139%08d" % i for i in range(3800)]
    sizes = {
        "alice": write(os.path.join(out, "02_business_phone_5000", "alice.txt"), a),
        "bob": write(os.path.join(out, "02_business_phone_5000", "bob.txt"), b),
    }
    groups.append({
        "folder": "02_business_phone_5000",
        "mode": "sha256_u32",
        "alice_unique": len(unique_records(a, "sha256_u32")),
        "bob_unique": len(unique_records(b, "sha256_u32")),
        "expected_intersection": 1200,
        "bytes": sizes,
        "note": "手机号不是 32 位整数，上传页应选“自动判断”或“SHA-256 → 32 bit”。",
    })

    # 3. Disjoint sets: 500 x 500, intersection 0.
    a = [str(200000 + i) for i in range(500)]
    b = [str(300000 + i) for i in range(500)]
    sizes = {
        "alice": write(os.path.join(out, "03_zero_intersection", "alice.txt"), a),
        "bob": write(os.path.join(out, "03_zero_intersection", "bob.txt"), b),
    }
    groups.append({
        "folder": "03_zero_intersection",
        "mode": "raw",
        "alice_unique": len(unique_records(a, "raw")),
        "bob_unique": len(unique_records(b, "raw")),
        "expected_intersection": 0,
        "bytes": sizes,
        "note": "验证“交集为 0”时页面显示 0，而不是报错或空白。",
    })

    # 4. Messy input: duplicates, blank lines, comments, spaces, CRLF on Bob.
    a = []
    for i in range(40):
        a.append("  %d  " % (700000 + i))
        if i < 10:
            a.append(str(700000 + i))  # duplicate
        if i % 7 == 0:
            a.append("")
            a.append("# alice comment line")
    b = []
    for i in range(10):
        b.append(str(700010 + i))
    b.append("")
    b.append("# bob comment line")
    for i in range(10, 40):
        b.append("%d" % (700010 + i))
        if i % 9 == 0:
            b.append("%d" % (700010 + i))  # duplicate
    sizes = {
        "alice": write(os.path.join(out, "04_messy_dedupe", "alice.txt"), a),
        "bob": write(os.path.join(out, "04_messy_dedupe", "bob.txt"), b, newline="\r\n"),
    }
    groups.append({
        "folder": "04_messy_dedupe",
        "mode": "raw",
        "alice_unique": len(unique_records(a, "raw")),
        "bob_unique": len(unique_records(b, "raw")),
        "expected_intersection": 30,
        "bytes": sizes,
        "note": "含空行、# 注释、前后空格、重复行；Bob 文件故意用 CRLF。",
    })

    # 5. Scale: 100,000 x 100,000, intersection 25,000.
    a = ["9%08d" % i for i in range(100000)]
    b = ["9%08d" % i for i in range(25000)] + ["9%08d" % i for i in range(100000, 175000)]
    sizes = {
        "alice": write(os.path.join(out, "05_scale_100k", "alice.txt"), a),
        "bob": write(os.path.join(out, "05_scale_100k", "bob.txt"), b),
    }
    groups.append({
        "folder": "05_scale_100k",
        "mode": "raw",
        "alice_unique": len(unique_records(a, "raw")),
        "bob_unique": len(unique_records(b, "raw")),
        "expected_intersection": 25000,
        "bytes": sizes,
        "note": "10 万级联调；协议启动开销占主导，耗时不随 100 条线性增长。",
    })

    # 6. Deliberately broken inputs for the error path.
    sizes = {
        "empty": write(os.path.join(out, "06_error_cases", "empty.txt"), []),
        "bad_int": write(os.path.join(out, "06_error_cases", "bad_int.txt"),
                         ["100001", "not-a-number", "100003"]),
    }
    groups.append({
        "folder": "06_error_cases",
        "mode": "raw",
        "alice_unique": 0,
        "bob_unique": 2,
        "expected_intersection": None,
        "bytes": sizes,
        "note": "empty.txt 应报“集合为空”；bad_int.txt 选“按整数原值”应报第 2 行不是整数。",
    })

    manifest = {
        "schema": "psi2p-testdata/v1",
        "generator": "demo/scripts/generate_psi2p_testdata.py",
        "note": "两方精确 PSI 没有门限 k；这里只核对交集基数。",
        "groups": groups,
    }
    with open(os.path.join(out, "expected.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return manifest


README = """# 两方 PSI 测试数据（Alice / Bob）

配合 Demo 的 `/psi2p` 页面使用：Alice 上传 `alice.txt`，Bob 上传 `bob.txt`，调度台只填两个 `stage_id`。

| 目录 | 规模（去重后） | 元素编码 | 预期交集 | 用途 |
|---|---|---|---|---|
| `01_quick_100` | 100 / 100 | 整数原值 | **50** | 第一次跑通链路 |
| `02_business_phone_5000` | 5,000 / 5,000 | SHA-256 → 32 bit | **1,200** | 手机号业务口径 |
| `03_zero_intersection` | 500 / 500 | 整数原值 | **0** | 完全没有交集 |
| `04_messy_dedupe` | 40 / 40 | 整数原值 | **30** | 空行 / 注释 / 重复 / 空格 / CRLF |
| `05_scale_100k` | 100,000 / 100,000 | 整数原值 | **25,000** | 10 万级联调 |
| `06_error_cases` | — | 整数原值 | 报错 | 空集合、非法整数 |

## 怎么用

1. Alice 打开 `http://<Alice节点>:8787/psi2p/node?role=alice`，上传 `alice.txt`；
2. Bob 打开 `http://<Bob节点>:8788/psi2p/node?role=bob`，上传 `bob.txt`；
3. 两个 `stage_id` 填到 `/psi2p`，点“开始两方求交”。

`02_business_phone_5000` 的手机号是 11 位，超过 32 位整数范围，上传页保持“自动判断”即可；
如果手动选“按整数原值”会报错，这是预期行为。

`06_error_cases/empty.txt` 用来验证“集合为空”的中文提示；`bad_int.txt` 需要手动把编码切成
“按整数原值”，才会触发“第 2 行不是整数”的校验。

## 注意

- 两方 BlazingFastPSI 只返回交集基数，不返回元素，也没有门限 `⊥`；
  需要“交集 ≥ k”的演示请用三方 Qin-3 页面 `/real`。
- `05_scale_100k` 是 10 万级，不是论文的 `2^20`；论文数字只能标“论文口径”。
- 所有号码、uid 都是合成数据，不含真实个人信息。
"""


SCALE_1M_FOLDER = "07_scale_1m"
SCALE_128K_FOLDER = "08_scale_128k"


def build_scale_1m(out: str) -> dict:
    """One Alice/Bob pair at exactly 2**20 = 1,048,576 entries each.

    Matches the 2^20 benchmark in PSI2P_DEPLOY.md 5.1: both sides 1,048,576,
    intersection 524,288. Values stay inside 32-bit so the upload page can use
    raw-integer encoding.
    """
    n = 2 ** 20
    common = 2 ** 19
    alice = ["9%08d" % i for i in range(n)]
    bob = ["9%08d" % i for i in range(common)] + ["8%08d" % i for i in range(n - common)]
    if len(alice) != n or len(bob) != n:
        raise SystemExit("scale_1m: row count mismatch")
    sizes = {
        "alice": write(os.path.join(out, SCALE_1M_FOLDER, "alice.txt"), alice),
        "bob": write(os.path.join(out, SCALE_1M_FOLDER, "bob.txt"), bob),
    }
    actual = len(set(alice) & set(bob))
    if actual != common:
        raise SystemExit("scale_1m: intersection %d != %d" % (actual, common))
    group = {
        "folder": SCALE_1M_FOLDER,
        "mode": "raw",
        "alice_unique": n,
        "bob_unique": n,
        "expected_intersection": common,
        "bytes": sizes,
        "note": "2^20 x 2^20, intersection 2^19 = 524,288; same shape as PSI2P_DEPLOY 5.1.",
    }
    manifest = {
        "schema": "psi2p-testdata/v1",
        "generator": "demo/scripts/generate_psi2p_testdata.py --scale-1m",
        "note": "Single 2^20 two-party PSI group; no threshold k, only intersection cardinality.",
        "groups": [group],
    }
    with open(os.path.join(out, "expected.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return manifest


SCALE_1M_README = """# Two-party PSI test data: 2^20 x 2^20

Alice and Bob each have 1,048,576 rows, intersection 524,288 (2^19).

| File | Rows | Range | Note |
|---|---|---|---|
| alice.txt | 1,048,576 | 900000000-901048575 | full Alice set |
| bob.txt | 1,048,576 | first 524,288 shared with Alice, then 800000000-800524287 | unique half disjoint |

Set PSI_MAX_ITEMS=1048576 on the server before uploading, otherwise the upload
is rejected as over the per-party cap. Expected intersection cardinality: 524288.

All values are synthetic; no real personal data.
"""


def build_scale_128k(out: str) -> dict:
    """One Alice/Bob/Carol triple at exactly 2**17 = 131,072 entries each.

    This is the largest set the three-party Qin-3 demo nodes accept
    (PSI_MAX_ITEMS=131072). Intersection is 2**16 = 65,536, so k=60000
    accepts and k=70000 rejects.
    """
    n = 2 ** 17
    common = 2 ** 16
    alice = ["3%08d" % i for i in range(n)]
    bob = ["3%08d" % i for i in range(common)] + ["2%08d" % i for i in range(n - common)]
    carol = ["3%08d" % i for i in range(common)] + ["1%08d" % i for i in range(n - common)]
    if len(alice) != n or len(bob) != n or len(carol) != n:
        raise SystemExit("scale_128k: row count mismatch")
    sizes = {
        "alice": write(os.path.join(out, SCALE_128K_FOLDER, "alice.txt"), alice),
        "bob": write(os.path.join(out, SCALE_128K_FOLDER, "bob.txt"), bob),
        "carol": write(os.path.join(out, SCALE_128K_FOLDER, "carol.txt"), carol),
    }
    actual = len(set(alice) & set(bob) & set(carol))
    if actual != common:
        raise SystemExit("scale_128k: 3-way intersection %d != %d" % (actual, common))
    group = {
        "folder": SCALE_128K_FOLDER,
        "mode": "raw",
        "alice_unique": n,
        "bob_unique": n,
        "carol_unique": n,
        "expected_intersection": common,
        "threshold_examples": {"accept": 60000, "reject": 70000},
        "bytes": sizes,
        "note": "三方 2^17 x 2^17 x 2^17, intersection 2^16 = 65,536; 节点上限 131,072。",
    }
    manifest = {
        "schema": "psi2p-testdata/v1",
        "generator": "demo/scripts/generate_psi2p_testdata.py --scale-128k",
        "note": "Single 2^17 triple (P0/P1/P2); use capacity_n_log=17 and threshold 60000/70000.",
        "groups": [group],
    }
    with open(os.path.join(out, "expected.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return manifest


SCALE_128K_README = """# Three-party PSI test data: 2^17 x 2^17 x 2^17

Alice, Bob and Carol each have 131,072 rows; the three-way intersection is
65,536 (2^16).

| File | Rows | Range | Note |
|---|---|---|---|
| alice.txt (P0) | 131,072 | 300000000-300131071 | full Alice set |
| bob.txt (P1) | 131,072 | first 65,536 shared, then 200000000-200065535 | unique half disjoint |
| carol.txt (P2) | 131,072 | first 65,536 shared, then 100000000-100065535 | unique half disjoint |

This is exactly the current three-party node cap (PSI_MAX_ITEMS=131072).
Use capacity 2^17 = 131,072. Expected intersection cardinality: 65,536.
Threshold examples: k=60,000 accepts; k=70,000 returns bottom.

All values are synthetic; no real personal data.
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--scale-1m", action="store_true",
                        help="only build the single 2^20 x 2^20 pair (07_scale_1m)")
    parser.add_argument("--scale-128k", action="store_true",
                        help="only build the single 2^17 x 2^17 pair (08_scale_128k)")
    args = parser.parse_args()
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    if args.scale_1m and args.scale_128k:
        raise SystemExit("--scale-1m 与 --scale-128k 只能选一个")
    if args.scale_1m:
        manifest, readme = build_scale_1m(out), SCALE_1M_README
    elif args.scale_128k:
        manifest, readme = build_scale_128k(out), SCALE_128K_README
    else:
        manifest, readme = build(out), README
    with open(os.path.join(out, "README.md"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(readme)
    total = 0
    for group in manifest["groups"]:
        total += sum(group["bytes"].values())
    print("out:", out)
    print("groups:", len(manifest["groups"]), "bytes:", total)
    for group in manifest["groups"]:
        print("%-26s %8d / %-8d expected=%s" % (
            group["folder"], group["alice_unique"], group["bob_unique"], group["expected_intersection"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
