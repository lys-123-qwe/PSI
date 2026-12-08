#!/usr/bin/env python3
"""Generate small, explainable three-party medical samples for the Agent demo.

The samples use only synthetic data.  A/B/C each contain 400 shared patients
plus 100 party-local rows.  Shared rows are mutually consistent, so the node
aggregate profile has exact, easy-to-explain values:

* sleep mean 6.25 h; sleep < 6 h = 50%
* Hb mean 128.75 g/L; Hb < 120 = 25%
* TSH > 4.2 = 12.5%; high-risk rules = 75%

Rows carry ``cohort=shared|local`` so a participant can upload with
``--scope cohort`` and let the node aggregate only the common cohort.
"""

from __future__ import annotations

import argparse
import csv
import os

SHARED = 400
LOCAL = 100
GROUPS = (
    (200, "insomnia", "G47.00", "失眠障碍", "褪黑素按需", "FATIGUE_SLEEP_HR", "high", "sleep_study", 14),
    (100, "anemia", "D50.9", "缺铁性贫血", "硫酸亚铁", "ANEMIA_PANEL", "high", "iron_panel", 30),
    (50, "thyroid", "E03.9", "甲状腺功能减退", "左甲状腺素", "THYROID_RECHECK", "medium", "tsh_recheck", 30),
    (50, "fatigue", "R53.83", "疲劳待查", "无", "FATIGUE_LIFESTYLE", "medium", "lifestyle", 14),
)


def group_for(index: int) -> tuple:
    cursor = 0
    for size, *rest in GROUPS:
        if index < cursor + size:
            return tuple(rest[1:])  # drop the human-readable group name
        cursor += size
    raise ValueError(index)


def jitter(index: int, low: float, high: float) -> float:
    return low if index % 2 == 0 else high


def write_csv(path: str, header: list[str], rows: list[list]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def build(out: str) -> None:
    a_rows: list[list] = []
    b_rows: list[list] = []
    c_rows: list[list] = []
    for index in range(SHARED):
        code, _name, medication, rule, level, test, followup = group_for(index)
        pid = "P%08d" % (index + 1)
        tag = "dx_%s_%s" % (code, pid)
        sex = "F" if index % 2 == 0 else "M"
        age = 45 + index % 30
        insomnia = index < 200
        anemia = 200 <= index < 300
        thyroid = 300 <= index < 350
        sleep = jitter(index, 4.9, 5.1) if insomnia else jitter(index, 7.4, 7.6)
        steps = jitter(index, 2900, 3100) if insomnia else jitter(index, 7900, 8100)
        heart = jitter(index, 81, 83) if insomnia else jitter(index, 67, 69)
        wakeups = 3 if insomnia else 0
        hemoglobin = jitter(index, 105, 115) if anemia else jitter(index, 130, 140)
        tsh = jitter(index, 5.0, 6.0) if thyroid else jitter(index, 1.8, 2.2)
        a_rows.append([tag, pid, age, sex, sleep, steps, heart, wakeups, "shared"])
        b_rows.append([tag, pid, code, _name, hemoglobin, tsh, medication, "shared"])
        c_rows.append([tag, pid, rule, level, test, followup, "shared"])

    for index in range(LOCAL):
        sex = "F" if index % 2 == 0 else "M"
        age = 45 + index % 30
        wa = "WA%08d" % (index + 1)
        hb = "HB%08d" % (index + 1)
        rc = "RC%08d" % (index + 1)
        a_rows.append(["wearable_local_" + wa, wa, age, sex, 7.5, 9000, 65, 0, "local"])
        if index % 2 == 0:
            b_rows.append(["dx_I10_" + hb, hb, "I10", "原发性高血压", 135, 2.0, "氨氯地平", "local"])
            c_rows.append(["rule_HTN_FOLLOWUP_" + rc, rc, "HTN_FOLLOWUP", "medium", "bp_monitor", 30, "local"])
        else:
            b_rows.append(["dx_E11.9_" + hb, hb, "E11.9", "2 型糖尿病", 135, 2.0, "二甲双胍", "local"])
            c_rows.append(["rule_T2D_FOLLOWUP_" + rc, rc, "T2D_FOLLOWUP", "medium", "glucose_recheck", 30, "local"])

    write_csv(
        os.path.join(out, "med_A.csv"),
        ["tag", "patient_id", "age", "sex", "sleep_hours", "steps", "resting_hr", "night_wakeups", "cohort"],
        a_rows,
    )
    write_csv(
        os.path.join(out, "med_B.csv"),
        ["tag", "patient_id", "diagnosis_code", "diagnosis_name", "hemoglobin", "tsh", "medication", "cohort"],
        b_rows,
    )
    write_csv(
        os.path.join(out, "med_C.csv"),
        ["tag", "patient_id", "risk_rule", "risk_level", "recommended_test", "followup_days", "cohort"],
        c_rows,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate explainable Agent demo samples")
    parser.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "web", "samples", "agent"))
    args = parser.parse_args()
    build(os.path.abspath(args.out))
    print("generated med_A.csv med_B.csv med_C.csv in", os.path.abspath(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
