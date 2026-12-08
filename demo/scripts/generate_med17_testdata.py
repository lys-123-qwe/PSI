#!/usr/bin/env python3
"""Semantic three-party 2^17 medical cohort test data.

Design goals
------------
* Each party has exactly 2^17 = 131,072 rows, so the 2^17 protocol capacity is
  exercised without changing the backend limit.
* The same 65,536 de-identified patients (P00000001..P00065536) appear in all
  three files.  Their wearable signals, diagnoses, lab values and rules are
  mutually consistent, so the cohort can be checked and explained offline.
* Non-shared rows use institution-specific prefixes (WA/HB/RC), so they never
  collide across parties.

Privacy boundary
----------------
The PSI protocol only reveals |A intersect B intersect C| or bottom.  The
cohort profile produced here is synthetic ground truth for offline checking
and demo narration; it is not a protocol output and must not be presented as
one.  The Agent console only receives the count (or bottom).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from datetime import datetime

N = 2 ** 17
COMMON = 2 ** 16
FOLDER = "08_med_128k"

GROUP_ORDER = ("insomnia", "anemia", "thyroid", "fatigue")
GROUP_LABELS = {
    "insomnia": "失眠障碍",
    "anemia": "缺铁性贫血",
    "thyroid": "甲状腺功能减退",
    "fatigue": "疲劳待查",
}


def pid(value: int) -> str:
    return "P%08d" % value


def wid(value: int) -> str:
    return "WA%08d" % value


def hid(value: int) -> str:
    return "HB%08d" % value


def rid(value: int) -> str:
    return "RC%08d" % value


def group_for(index: int) -> dict:
    if index < 32768:
        return {
            "group": "insomnia",
            "diagnosis_code": "G47.00",
            "diagnosis_name": "失眠障碍",
            "medication": "褪黑素按需",
            "risk_rule": "FATIGUE_SLEEP_HR",
            "risk_level": "high",
            "recommended_test": "sleep_study",
            "followup_days": 14,
            "sleep_hours": 5.0,
            "steps": 3000,
            "resting_hr": 82,
            "night_wakeups": 3,
            "hemoglobin": 135,
            "tsh": 2.0,
        }
    if index < 49152:
        return {
            "group": "anemia",
            "diagnosis_code": "D50.9",
            "diagnosis_name": "缺铁性贫血",
            "medication": "硫酸亚铁",
            "risk_rule": "ANEMIA_PANEL",
            "risk_level": "high",
            "recommended_test": "iron_panel",
            "followup_days": 30,
            "sleep_hours": 7.5,
            "steps": 8000,
            "resting_hr": 68,
            "night_wakeups": 0,
            "hemoglobin": 110,
            "tsh": 2.0,
        }
    if index < 57344:
        return {
            "group": "thyroid",
            "diagnosis_code": "E03.9",
            "diagnosis_name": "甲状腺功能减退",
            "medication": "左甲状腺素",
            "risk_rule": "THYROID_RECHECK",
            "risk_level": "medium",
            "recommended_test": "tsh_recheck",
            "followup_days": 30,
            "sleep_hours": 7.5,
            "steps": 8000,
            "resting_hr": 68,
            "night_wakeups": 0,
            "hemoglobin": 135,
            "tsh": 5.5,
        }
    return {
        "group": "fatigue",
        "diagnosis_code": "R53.83",
        "diagnosis_name": "疲劳待查",
        "medication": "无",
        "risk_rule": "FATIGUE_LIFESTYLE",
        "risk_level": "medium",
        "recommended_test": "lifestyle",
        "followup_days": 14,
        "sleep_hours": 7.5,
        "steps": 8000,
        "resting_hr": 68,
        "night_wakeups": 0,
        "hemoglobin": 135,
        "tsh": 2.0,
    }


def write_csv(path: str, header: list, rows: list) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def write_ids(path: str, rows: list) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(str(row[0]) + "\n")


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cohort_rows():
    a_rows, b_rows, c_rows, cohort = [], [], [], []
    for index in range(COMMON):
        group = group_for(index)
        row = {
            "id": pid(index + 1),
            "tag": "dx_%s_%s" % (group["diagnosis_code"], pid(index + 1)),
            "age": 45 + index % 30,
            "sex": "F" if index % 2 == 0 else "M",
            "sleep": group["sleep_hours"],
            "steps": group["steps"],
            "hr": group["resting_hr"],
            "wakeups": group["night_wakeups"],
            "code": group["diagnosis_code"],
            "name": group["diagnosis_name"],
            "med": group["medication"],
            "hb": group["hemoglobin"],
            "tsh": group["tsh"],
            "rule": group["risk_rule"],
            "level": group["risk_level"],
            "test": group["recommended_test"],
            "followup": group["followup_days"],
            "group": group["group"],
        }
        cohort.append(row)
        a_rows.append([row["tag"], row["id"], row["age"], row["sex"], row["sleep"], row["steps"], row["hr"], row["wakeups"], "shared"])
        b_rows.append([row["tag"], row["id"], row["code"], row["name"], row["hb"], row["tsh"], row["med"], "shared"])
        c_rows.append([row["tag"], row["id"], row["rule"], row["level"], row["test"], row["followup"], "shared"])
    return a_rows, b_rows, c_rows, cohort


def profile(cohort: list) -> dict:
    n = len(cohort)

    def count(predicate) -> int:
        return sum(1 for row in cohort if predicate(row))

    def pct(predicate) -> float:
        return round(100.0 * count(predicate) / n, 2)

    def mean(key: str) -> float:
        return round(sum(float(row[key]) for row in cohort) / n, 2)

    groups = {}
    for key in GROUP_ORDER:
        subset = [row for row in cohort if row["group"] == key]
        groups[key] = {
            "label": GROUP_LABELS[key],
            "count": len(subset),
            "pct": round(100.0 * len(subset) / n, 2),
            "diagnosis_code": subset[0]["code"],
            "diagnosis_name": subset[0]["name"],
            "medication": subset[0]["med"],
            "sleep_hours": subset[0]["sleep"],
            "steps": subset[0]["steps"],
            "resting_hr": subset[0]["hr"],
            "night_wakeups": subset[0]["wakeups"],
            "hemoglobin": subset[0]["hb"],
            "tsh": subset[0]["tsh"],
            "risk_rule": subset[0]["rule"],
            "risk_level": subset[0]["level"],
            "recommended_test": subset[0]["test"],
            "followup_days": subset[0]["followup"],
        }

    high_risk = groups["insomnia"]["count"] + groups["anemia"]["count"]
    return {
        "n": n,
        "mean_age": mean("age"),
        "female_count": count(lambda row: row["sex"] == "F"),
        "female_pct": pct(lambda row: row["sex"] == "F"),
        "mean_sleep_hours": mean("sleep"),
        "sleep_lt_6_count": count(lambda row: float(row["sleep"]) < 6),
        "sleep_lt_6_pct": pct(lambda row: float(row["sleep"]) < 6),
        "mean_steps": mean("steps"),
        "mean_resting_hr": mean("hr"),
        "resting_hr_gt_75_count": count(lambda row: float(row["hr"]) > 75),
        "resting_hr_gt_75_pct": pct(lambda row: float(row["hr"]) > 75),
        "mean_hemoglobin": mean("hb"),
        "hemoglobin_lt_120_count": count(lambda row: float(row["hb"]) < 120),
        "hemoglobin_lt_120_pct": pct(lambda row: float(row["hb"]) < 120),
        "mean_tsh": mean("tsh"),
        "tsh_gt_4_2_count": count(lambda row: float(row["tsh"]) > 4.2),
        "tsh_gt_4_2_pct": pct(lambda row: float(row["tsh"]) > 4.2),
        "high_risk_count": high_risk,
        "high_risk_pct": round(100.0 * high_risk / n, 2),
        "groups": groups,
    }


def write_preview(path: str, cohort: list) -> None:
    indexes = [0, 1, 32768, 32769, 49152, 49153, 57344, 57345]
    header = [
        "tag", "patient_id", "age", "sex", "sleep_hours", "steps", "resting_hr", "night_wakeups",
        "diagnosis_code", "diagnosis_name", "hemoglobin", "tsh", "medication",
        "risk_rule", "risk_level", "recommended_test", "followup_days", "cohort",
    ]
    rows = []
    for index in indexes:
        row = cohort[index]
        rows.append([
            row["tag"], row["id"], row["age"], row["sex"], row["sleep"], row["steps"], row["hr"], row["wakeups"],
            row["code"], row["name"], row["hb"], row["tsh"], row["med"],
            row["rule"], row["level"], row["test"], row["followup"], "shared",
        ])
    write_csv(path, header, rows)


def render_readme(profile_data: dict, expected: dict, folder: str) -> str:
    groups = profile_data["groups"]
    lines = []
    lines.append("# 医疗三方 2^17 测试数据（可核对、可讲解）")
    lines.append("")
    lines.append("这组数据不是随机凑 ID，而是让同一位脱敏患者在三份文件里的可穿戴、诊断、化验和规则互相印证。")
    lines.append("")
    lines.append("## 1. 角色与文件")
    lines.append("")
    lines.append("| 文件 | 角色 | 行数 | 内容 |")
    lines.append("|---|---|---:|---|")
    lines.append("| `med_A_wearable.csv` | P0 患者 / 可穿戴 | 131,072 | `tag` + `patient_id` + 睡眠、步数、静息心率、夜醒 |")
    lines.append("| `med_B_emr.csv` | P1 医院 / 电子病历 | 131,072 | `tag` + `patient_id` + 诊断、血红蛋白、TSH、用药 |")
    lines.append("| `med_C_rules.csv` | P2 AI 问诊 / 风险规则 | 131,072 | `tag` + `patient_id` + 规则、级别、建议检查、随访天数 |")
    lines.append("| `med_*.ids.txt` | 单机真实数据页 | 131,072 | 每行一个 `tag`，给 `/real` 直接上传 |")
    lines.append("| `cohort_preview.csv` | 抽查 | 8 | 每个分层 2 行，三份属性合并在一起，方便肉眼核对 |")
    lines.append("| `cohort_profile.json` | 画像 | - | 合成 ground truth，用于离线核对和讲解 |")
    lines.append("| `expected.json` | 预期结果 | - | 行数、交集、门限、SHA-256 |")
    lines.append("")
    lines.append("共同患者编号是 `P00000001`–`P00065536`，共 65,536 人；三份文件各有 131,072 行。")
    lines.append("非共同行使用机构前缀：A 为 `WA...`、B 为 `HB...`、C 为 `RC...`，三方不会误撞。")
    lines.append("")
    lines.append("PSI 元素列请选 `tag`（默认第 1 列），格式为 `dx_<ICD-10>_P<8位患者号>`，例如 `dx_G47.00_P00000001`。")
    lines.append("三方出现同一个 `tag`，表示同一患者被三方共同确认；`patient_id` 只用于人工核对，不参与 PSI。")
    lines.append("")
    lines.append("每份 CSV 最后一列是 `cohort`：共同 65,536 人标为 `shared`，其余 65,536 行标为 `local`。参与方页勾选“只分析共同队列”或 CLI 使用 `--scope cohort` 时，节点只聚合 `shared` 行；该标记不会离开节点。")
    lines.append("")
    lines.append("## 2. 共同队列的四个分层")
    lines.append("")
    lines.append("| 分层 | 人数 | 占比 | 可穿戴 | 诊断 | 化验 | 规则 | 建议 |")
    lines.append("|---|---:|---:|---|---|---|---|---|")
    for key in GROUP_ORDER:
        item = groups[key]
        lines.append(
            "| {label} | {count:,} | {pct:.1f}% | 睡眠 {sleep}h / 步数 {steps:,} / 心率 {hr} / 夜醒 {wakeups} | "
            "{code} {dx} | Hb {hb} / TSH {tsh} | {rule} ({level}) | {test} / {days} 天 |".format(
                label=item["label"], count=item["count"], pct=item["pct"],
                sleep=item["sleep_hours"], steps=item["steps"], hr=item["resting_hr"],
                wakeups=item["night_wakeups"], code=item["diagnosis_code"],
                dx=item["diagnosis_name"], hb=item["hemoglobin"], tsh=item["tsh"],
                rule=item["risk_rule"], level=item["risk_level"],
                test=item["recommended_test"], days=item["followup_days"],
            )
        )
    lines.append("")
    lines.append("关键均值：年龄 {age} 岁，女性 {female}%，平均睡眠 {sleep}h，睡眠 <6h 占 {sleep_pct}%，".format(
        age=profile_data["mean_age"], female=profile_data["female_pct"],
        sleep=profile_data["mean_sleep_hours"], sleep_pct=profile_data["sleep_lt_6_pct"],
    ))
    lines.append("平均步数 {steps:,}，平均静息心率 {hr}，心率 >75 占 {hr_pct}%，平均 Hb {hb}，Hb <120 占 {hb_pct}%，".format(
        steps=int(profile_data["mean_steps"]), hr=profile_data["mean_resting_hr"],
        hr_pct=profile_data["resting_hr_gt_75_pct"], hb=profile_data["mean_hemoglobin"],
        hb_pct=profile_data["hemoglobin_lt_120_pct"],
    ))
    lines.append("平均 TSH {tsh}，TSH >4.2 占 {tsh_pct}%，高风险管理 {high:,} 人（{high_pct}%）。".format(
        tsh=profile_data["mean_tsh"], tsh_pct=profile_data["tsh_gt_4_2_pct"],
        high=profile_data["high_risk_count"], high_pct=profile_data["high_risk_pct"],
    ))
    lines.append("")
    lines.append("## 3. 能推断出什么")
    lines.append("")
    lines.append("- 三方共同登记 **65,536 人**；k=60,000 时通过，说明联合疲劳管理队列成立。")
    lines.append("- 高风险管理 **49,152 人（75%）**：失眠 32,768 + 贫血 16,384；其余 16,384 人为甲减/待查。")
    lines.append("- 资源测算：睡眠专科 32,768 人、铁代谢检查 16,384 人、甲状腺复查 8,192 人、生活方式干预 8,192 人。")
    lines.append("- 单方会漏：A 只看睡眠/心率，贫血和甲减患者睡眠正常；B 只有诊断，失眠患者可能未就诊；C 只有规则。三方交集才能把四类人分开。")
    lines.append("- 门限演示：k=60,000 → accept；k=70,000 → ⊥（因为实际交集是 65,536）。")
    lines.append("")
    lines.append("## 4. 上传步骤")
    lines.append("")
    lines.append("### 4.1 分布式三方（推荐）")
    lines.append("")
    lines.append("1. 打开各节点参与方专属页（P0/P1/P2 各一台机器或各开一个节点页）。")
    lines.append("2. 上传对应 CSV，勾选“首行是表头”，元素列选择 `tag`（默认第 1 列）。")
    lines.append("3. `capacity_n_log` 填 `17`（2^17 = 131,072）。")
    lines.append("4. 门限填 `60000` 演示通过，填 `70000` 演示 ⊥。")
    lines.append("5. 如需让 Agent 做群体分析，确认页面列出的“医疗 Agent 分析字段”，并勾选“只分析 cohort=shared 的共同队列行”。")
    lines.append("6. P0/P1/P2 分别拿到 `staged_id`，到控制台填入并执行。")
    lines.append("")
    lines.append("### 4.2 单机真实数据页")
    lines.append("")
    lines.append("1. 打开 `/real?scenario=med`。")
    lines.append("2. A/B/C 三格分别上传 `med_A_wearable.ids.txt`、`med_B_emr.ids.txt`、`med_C_rules.ids.txt`。")
    lines.append("3. `capacity_n_log` 填 `17`，门限填 `60000` 或 `70000`。")
    lines.append("")
    lines.append("## 5. 抽查")
    lines.append("")
    lines.append("- `dx_G47.00_P00000001`：失眠组，睡眠 5.0h、步数 3,000、心率 82、夜醒 3，诊断 G47.00，规则 FATIGUE_SLEEP_HR。")
    lines.append("- `dx_D50.9_P00032769`：贫血组，睡眠 7.5h、Hb 110，诊断 D50.9，规则 ANEMIA_PANEL。")
    lines.append("- `dx_E03.9_P00049153`：甲减组，睡眠 7.5h、TSH 5.5，诊断 E03.9，规则 THYROID_RECHECK。")
    lines.append("- `dx_R53.83_P00057345`：待查组，睡眠 7.5h、Hb 135、TSH 2.0，诊断 R53.83，规则 FATIGUE_LIFESTYLE。")
    lines.append("")
    lines.append("打开 `cohort_preview.csv` 可以一次看到上述四组的合并属性。")
    lines.append("")
    lines.append("## 6. 隐私边界（汇报时必须说）")
    lines.append("")
    lines.append("- PSI 只输出 `|A∩B∩C|` 或 `⊥`，不输出患者名单、诊断、化验、用药。")
    lines.append("- `cohort_profile.json` 是合成数据的 ground truth，用于讲解和离线核对，**不是 PSI 输出**。")
    lines.append("- PSI 控制台只收到 count/⊥；参与方额外选择白名单分析字段并结构化上传时，节点只在本机聚合，Agent 收到均值、分位、比例、相关系数和类别计数，仍看不到原始行、患者 ID、哈希或信封。")
    lines.append("- 门限未通过时聚合画像不会释放，`profiles` 为空并返回 `⊥`。")
    lines.append("- 本 demo 使用节点本地聚合与最小单元抑制，不等同于正式差分隐私或通用 MPC；真实业务仍需患者授权和合规评估，且不输出个体诊断。")
    lines.append("")
    lines.append("## 7. 复现")
    lines.append("")
    lines.append("```bash")
    lines.append("python demo/scripts/generate_med17_testdata.py --out <目录>")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def build(out: str) -> dict:
    a_rows, b_rows, c_rows, cohort = cohort_rows()
    for index in range(N - COMMON):
        value = wid(index + 1)
        a_rows.append(["wearable_NORMAL_" + value, value, 45 + index % 30, "F" if index % 2 == 0 else "M", 7.5, 9000, 65, 0, "local"])
    for index in range(N - COMMON):
        value = hid(index + 1)
        if index % 2 == 0:
            b_rows.append(["dx_I10_" + value, value, "I10", "原发性高血压", 135, 2.0, "氨氯地平", "local"])
        else:
            b_rows.append(["dx_E11.9_" + value, value, "E11.9", "2 型糖尿病", 135, 2.0, "二甲双胍", "local"])
    for index in range(N - COMMON):
        value = rid(index + 1)
        if index % 2 == 0:
            c_rows.append(["rule_HTN_FOLLOWUP_" + value, value, "HTN_FOLLOWUP", "medium", "bp_monitor", 30, "local"])
        else:
            c_rows.append(["rule_T2D_FOLLOWUP_" + value, value, "T2D_FOLLOWUP", "medium", "glucose_recheck", 30, "local"])

    base = os.path.join(out, FOLDER)
    os.makedirs(base, exist_ok=True)
    paths = {
        "A": os.path.join(base, "med_A_wearable.csv"),
        "B": os.path.join(base, "med_B_emr.csv"),
        "C": os.path.join(base, "med_C_rules.csv"),
    }
    write_csv(paths["A"], ["tag", "patient_id", "age", "sex", "sleep_hours", "steps", "resting_hr", "night_wakeups", "cohort"], a_rows)
    write_csv(paths["B"], ["tag", "patient_id", "diagnosis_code", "diagnosis_name", "hemoglobin", "tsh", "medication", "cohort"], b_rows)
    write_csv(paths["C"], ["tag", "patient_id", "risk_rule", "risk_level", "recommended_test", "followup_days", "cohort"], c_rows)
    id_paths = {
        "A": os.path.join(base, "med_A_wearable.ids.txt"),
        "B": os.path.join(base, "med_B_emr.ids.txt"),
        "C": os.path.join(base, "med_C_rules.ids.txt"),
    }
    write_ids(id_paths["A"], a_rows)
    write_ids(id_paths["B"], b_rows)
    write_ids(id_paths["C"], c_rows)
    write_preview(os.path.join(base, "cohort_preview.csv"), cohort)

    a_set = {row[0] for row in a_rows}
    b_set = {row[0] for row in b_rows}
    c_set = {row[0] for row in c_rows}
    profile_data = profile(cohort)
    with open(os.path.join(base, "cohort_profile.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(profile_data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    expected = {
        "schema": "psi-med17/v1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "generator": "demo/scripts/generate_med17_testdata.py --out <dir>",
        "folder": FOLDER,
        "rows": {"A": len(a_rows), "B": len(b_rows), "C": len(c_rows)},
        "unique": {"A": len(a_set), "B": len(b_set), "C": len(c_set)},
        "intersection": {
            "A_B": len(a_set & b_set),
            "A_C": len(a_set & c_set),
            "B_C": len(b_set & c_set),
            "A_B_C": len(a_set & b_set & c_set),
        },
        "thresholds": {"accept": 60000, "reject": 70000},
        "join_column": "tag",
        "capacity_n_log": 17,
        "cohort_profile": profile_data,
        "files": {
            "A_csv": {"path": os.path.basename(paths["A"]), "rows": len(a_rows), "sha256": sha256(paths["A"])},
            "B_csv": {"path": os.path.basename(paths["B"]), "rows": len(b_rows), "sha256": sha256(paths["B"])},
            "C_csv": {"path": os.path.basename(paths["C"]), "rows": len(c_rows), "sha256": sha256(paths["C"])},
            "A_ids": {"path": os.path.basename(id_paths["A"]), "rows": len(a_rows), "sha256": sha256(id_paths["A"])},
            "B_ids": {"path": os.path.basename(id_paths["B"]), "rows": len(b_rows), "sha256": sha256(id_paths["B"])},
            "C_ids": {"path": os.path.basename(id_paths["C"]), "rows": len(c_rows), "sha256": sha256(id_paths["C"])},
        },
    }
    with open(os.path.join(base, "expected.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(expected, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    with open(os.path.join(base, "README.md"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(render_readme(profile_data, expected, FOLDER))
    return expected


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate semantic 3-party 2^17 medical data")
    parser.add_argument("--out", required=True, help="output directory")
    args = parser.parse_args()
    result = build(os.path.abspath(args.out))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
