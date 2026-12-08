"""Privacy-preserving local health profiles for the medical Agent demo.

The module is used by a node agent, never by the control plane.  It accepts
the structured rows that a participant chose to share with its own node and
returns only aggregate statistics.  Raw rows, patient identifiers and input
hashes never appear in the returned object.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable

MIN_CELL = 50
MAX_RECORDS = 1_048_576

_HASH_RE = re.compile(r"^[0-9a-f]{32}$")
_SAFE_TEXT_RE = re.compile(r"^[A-Za-z0-9_.:/+\- ]{1,64}$")

TEMPLATES: dict[int, dict[str, Any]] = {
    0: {
        "template": "med_wearable",
        "numeric": ["sleep_hours", "steps", "resting_hr", "night_wakeups"],
        "categorical": ["sex", "age_band"],
        "correlations": [
            ("sleep_hours", "steps"),
            ("sleep_hours", "resting_hr"),
            ("steps", "resting_hr"),
        ],
    },
    1: {
        "template": "med_emr",
        "numeric": ["hemoglobin", "tsh"],
        "categorical": ["diagnosis_code"],
        "correlations": [],
    },
    2: {
        "template": "med_rules",
        "numeric": ["followup_days"],
        "categorical": ["risk_rule", "risk_level", "recommended_test"],
        "correlations": [],
    },
}


def template_for(role: int) -> dict[str, Any]:
    try:
        return TEMPLATES[int(role)]
    except (KeyError, TypeError, ValueError):
        raise ValueError("医疗画像只支持 P0/P1/P2") from None


def allowed_keys(role: int) -> set[str]:
    template = template_for(role)
    return {"e", "cohort", *template["numeric"], *template["categorical"]}


def field_names(role: int) -> list[str]:
    template = template_for(role)
    return [*template["numeric"], *template["categorical"]]


def _clean_text(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not _SAFE_TEXT_RE.fullmatch(text):
        raise ValueError("分析字段包含不支持的字符或过长文本")
    return text


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return float(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _percent(count: int, total: int) -> float:
    return round(100.0 * count / total, 2) if total else 0.0


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    position = (len(ordered) - 1) * percentile / 100.0
    low = int(math.floor(position))
    high = int(math.ceil(position))
    if low == high:
        return round(ordered[low], 2)
    fraction = position - low
    return round(ordered[low] * (1.0 - fraction) + ordered[high] * fraction, 2)


def _correlation(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 2:
        return None
    xs = [item[0] for item in pairs]
    ys = [item[1] for item in pairs]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    numerator = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return round(numerator / (dx * dy), 3)


def _age_band(value: Any) -> str:
    text = str(value or "").strip()
    if text in {"<30", "30-39", "40-49", "50-59", "60-69", "70+"}:
        return text
    age = _number(value)
    if age is None:
        return ""
    if age < 30:
        return "<30"
    if age < 40:
        return "30-39"
    if age < 50:
        return "40-49"
    if age < 60:
        return "50-59"
    if age < 70:
        return "60-69"
    return "70+"


def normalize_records(records: Any, role: int) -> list[dict[str, Any]]:
    """Validate and reduce rows to the role's allow-listed fields."""
    if records is None:
        return []
    if not isinstance(records, list):
        raise ValueError("分析记录必须是数组")
    if len(records) > MAX_RECORDS:
        raise ValueError(f"分析记录最多 {MAX_RECORDS:,} 条")
    keys = allowed_keys(role)
    cleaned: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for raw in records:
        if not isinstance(raw, dict):
            raise ValueError("分析记录必须是对象数组")
        unknown = set(raw) - keys
        if unknown:
            raise ValueError("分析记录包含未授权字段：" + ", ".join(sorted(unknown)[:5]))
        record: dict[str, Any] = {}
        element = str(raw.get("e") or "").strip().lower()
        if element:
            if not _HASH_RE.fullmatch(element):
                raise ValueError("分析记录的元素引用不是 32 位十六进制哈希")
            if element in seen_hashes:
                continue
            seen_hashes.add(element)
            record["e"] = element
        cohort = str(raw.get("cohort") or "").strip().lower()
        if cohort:
            if cohort not in {"shared", "local", "0", "1", "true", "false"}:
                raise ValueError("cohort 只能是 shared/local")
            record["cohort"] = "shared" if cohort in {"shared", "1", "true"} else "local"
        for name in field_names(role):
            if name not in raw:
                continue
            if name == "sex":
                text = _clean_text(raw.get(name)).upper()
                if text:
                    record[name] = text
            elif name == "age_band":
                text = _age_band(raw.get(name))
                if text:
                    record[name] = text
            elif name in template_for(role)["numeric"]:
                number = _number(raw.get(name))
                if number is not None:
                    record[name] = number
            else:
                text = _clean_text(raw.get(name))
                if text:
                    record[name] = text
        if not any(name in record for name in field_names(role)):
            continue
        cleaned.append(record)
    return cleaned


def _cohort(records: Iterable[dict[str, Any]], scope: str) -> list[dict[str, Any]]:
    rows = list(records)
    if scope != "cohort":
        return rows
    shared = [row for row in rows if row.get("cohort") == "shared"]
    return shared or rows


def _category_counts(
    records: list[dict[str, Any]], name: str, limit: int = 8
) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for row in records:
        value = str(row.get(name) or "").strip()
        if value:
            counts[value] = counts.get(value, 0) + 1
    total = len(records)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    shown = [(key, value) for key, value in ordered if value >= MIN_CELL][:limit]
    suppressed = sum(value for key, value in ordered if value < MIN_CELL)
    payload = {
        "total": total,
        "items": [
            {"value": key, "count": value, "pct": _percent(value, total)}
            for key, value in shown
        ],
        "suppressed_count": suppressed,
        "min_cell": MIN_CELL,
    }
    if suppressed:
        payload["suppressed_value"] = "其他/已抑制"
    return payload


def _cross(
    records: list[dict[str, Any]],
    left: str,
    left_check,
    right: str,
    right_check,
) -> dict[str, Any]:
    valid = [
        row for row in records
        if row.get(left) is not None and row.get(right) is not None
    ]
    count = sum(1 for row in valid if left_check(row[left]) and right_check(row[right]))
    return {
        "fields": [left, right],
        "count": count,
        "pct": _percent(count, len(valid)),
        "n": len(valid),
    }


def _numeric_summary(values: list[float], unit: str = "") -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "p10": None, "p50": None, "p90": None, "unit": unit}
    return {
        "n": len(values),
        "mean": _mean(values),
        "p10": _percentile(values, 10),
        "p50": _percentile(values, 50),
        "p90": _percentile(values, 90),
        "unit": unit,
    }


def _build_wearable(records: list[dict[str, Any]]) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    sleep = [row["sleep_hours"] for row in records if "sleep_hours" in row]
    steps = [row["steps"] for row in records if "steps" in row]
    heart = [row["resting_hr"] for row in records if "resting_hr" in row]
    wakeups = [row["night_wakeups"] for row in records if "night_wakeups" in row]
    if sleep:
        metrics["sleep_hours"] = _numeric_summary(sleep, "h")
        metrics["sleep_lt_6"] = {
            "count": sum(1 for value in sleep if value < 6),
            "pct": _percent(sum(1 for value in sleep if value < 6), len(sleep)),
            "n": len(sleep),
        }
    if steps:
        metrics["steps"] = _numeric_summary(steps, "步/日")
        metrics["steps_lt_4000"] = {
            "count": sum(1 for value in steps if value < 4000),
            "pct": _percent(sum(1 for value in steps if value < 4000), len(steps)),
            "n": len(steps),
        }
    if heart:
        metrics["resting_hr"] = _numeric_summary(heart, "bpm")
        metrics["resting_hr_gt_75"] = {
            "count": sum(1 for value in heart if value > 75),
            "pct": _percent(sum(1 for value in heart if value > 75), len(heart)),
            "n": len(heart),
        }
    if wakeups:
        metrics["night_wakeups"] = _numeric_summary(wakeups, "次/夜")
        metrics["night_wakeups_gt_2"] = {
            "count": sum(1 for value in wakeups if value > 2),
            "pct": _percent(sum(1 for value in wakeups if value > 2), len(wakeups)),
            "n": len(wakeups),
        }
    return metrics


def _build_labs(records: list[dict[str, Any]]) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    hb = [row["hemoglobin"] for row in records if "hemoglobin" in row]
    tsh = [row["tsh"] for row in records if "tsh" in row]
    if hb:
        metrics["hemoglobin"] = _numeric_summary(hb, "g/L")
        metrics["hemoglobin_lt_120"] = {
            "count": sum(1 for value in hb if value < 120),
            "pct": _percent(sum(1 for value in hb if value < 120), len(hb)),
            "n": len(hb),
        }
    if tsh:
        metrics["tsh"] = _numeric_summary(tsh, "mIU/L")
        metrics["tsh_gt_4_2"] = {
            "count": sum(1 for value in tsh if value > 4.2),
            "pct": _percent(sum(1 for value in tsh if value > 4.2), len(tsh)),
            "n": len(tsh),
        }
    return metrics


def _build_rules(records: list[dict[str, Any]]) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    followup = [row["followup_days"] for row in records if "followup_days" in row]
    if followup:
        metrics["followup_days"] = _numeric_summary(followup, "天")
    levels: dict[str, int] = {}
    for row in records:
        value = str(row.get("risk_level") or "").strip()
        if value:
            levels[value] = levels.get(value, 0) + 1
    if levels:
        high = levels.get("high", 0)
        metrics["high_risk"] = {
            "count": high,
            "pct": _percent(high, len(records)),
            "n": len(records),
        }
    return metrics


TREND_UNITS = {
    "sleep_hours": "h",
    "steps": "步/日",
    "resting_hr": "bpm",
    "night_wakeups": "次/夜",
    "hemoglobin": "g/L",
    "tsh": "mIU/L",
    "followup_days": "天",
}
TREND_MAX_ROWS = 400


def _trends(records: list[dict[str, Any]], numeric: list[str]) -> dict[str, Any]:
    """First-half vs second-half change for short, time-ordered uploads.

    Only small uploads (<= 400 rows) are treated as a personal time series;
    large cohort uploads skip this block so row order cannot be misread as time.
    """
    n = len(records)
    if n < 6 or n > TREND_MAX_ROWS:
        return {}
    half = n // 2
    result: dict[str, Any] = {}
    for key in numeric:
        values = [row[key] for row in records if key in row]
        if len(values) < 6 or len(values) != n:
            continue
        first = values[:half]
        second = values[half:]
        xs = list(range(len(values)))
        mx = sum(xs) / len(xs)
        my = sum(values) / len(values)
        denom = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, values)) / denom if denom else 0.0
        first_mean = sum(first) / len(first)
        second_mean = sum(second) / len(second)
        result[key] = {
            "n": n,
            "first": round(first_mean, 2),
            "second": round(second_mean, 2),
            "delta": round(second_mean - first_mean, 2),
            "slope": round(slope, 3),
            "unit": TREND_UNITS.get(key, ""),
        }
    return result


def build_profile(records: Any, role: int, scope: str = "party") -> dict[str, Any]:
    """Build one party-local aggregate profile from validated rows."""
    cleaned = normalize_records(records, role)
    selected = _cohort(cleaned, scope)
    n = len(selected)
    metrics: dict[str, Any] = {}
    if role == 0:
        metrics.update(_build_wearable(selected))
        cross = [
            _cross(selected, "sleep_hours", lambda v: v < 6, "steps", lambda v: v < 4000),
            _cross(selected, "sleep_hours", lambda v: v < 6, "resting_hr", lambda v: v > 75),
            _cross(selected, "steps", lambda v: v < 4000, "resting_hr", lambda v: v > 75),
        ]
    elif role == 1:
        metrics.update(_build_labs(selected))
        cross = [
            _cross(selected, "hemoglobin", lambda v: v < 120, "tsh", lambda v: v > 4.2),
        ]
    else:
        metrics.update(_build_rules(selected))
        cross = []
    categories = {
        name: _category_counts(selected, name)
        for name in template_for(role)["categorical"]
    }
    correlations = {}
    for left, right in template_for(role)["correlations"]:
        pairs = [
            (row[left], row[right])
            for row in selected
            if left in row and right in row
        ]
        value = _correlation(pairs)
        if value is not None:
            correlations[f"{left}__{right}"] = value
    suppressed = sum(int(item.get("suppressed_count") or 0) for item in categories.values())
    return {
        "version": 1,
        "role": role,
        "template": template_for(role)["template"],
        "scope": "cohort" if scope == "cohort" else "party",
        "n": n,
        "fields": field_names(role),
        "metrics": metrics,
        "cross": [item for item in cross if item["n"] > 0],
        "correlations": correlations,
        "trends": _trends(selected, template_for(role)["numeric"]),
        "categories": categories,
        "suppressed_cells": suppressed,
        "min_cell": MIN_CELL,
        "privacy": {
            "aggregate_only": True,
            "raw_records_included": False,
            "identifiers_included": False,
        },
    }
