#!/usr/bin/env python3
"""Participant-side uploader for the PSI demo.

The participant runs this on their own machine.  It reads a TXT/CSV/TSV file,
hashes each element locally, seals the hashes with the node's RSA public key,
and either posts the envelope to the node or writes it to a JSON file.

No browser, no demo console and no plaintext upload are required.  The node
only receives an encrypted envelope; the console can auto-discover the
resulting staged_id and never receives the set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
from typing import Any
from urllib import error, request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, os.path.join(SERVER_DIR, "server"))

import upload_crypto  # noqa: E402

MAX_ITEMS = 1048576

MED_TEMPLATES = {
    0: {
        "template": "med_wearable",
        "fields": [
            {"key": "sleep_hours"},
            {"key": "steps"},
            {"key": "resting_hr"},
            {"key": "night_wakeups"},
            {"key": "sex"},
            {"key": "age_band", "source": "age", "transform": "age_band"},
        ],
    },
    1: {
        "template": "med_emr",
        "fields": [
            {"key": "hemoglobin"},
            {"key": "tsh"},
            {"key": "diagnosis_code"},
        ],
    },
    2: {
        "template": "med_rules",
        "fields": [
            {"key": "risk_rule"},
            {"key": "risk_level"},
            {"key": "recommended_test"},
            {"key": "followup_days"},
        ],
    },
}
NUMERIC_FIELDS = {
    "sleep_hours", "steps", "resting_hr", "night_wakeups",
    "hemoglobin", "tsh", "followup_days",
}


def split_delimited(line: str, delimiter: str) -> list[str]:
    cells: list[str] = []
    current: list[str] = []
    quoted = False
    index = 0
    while index < len(line):
        char = line[index]
        if char == '"':
            if quoted and index + 1 < len(line) and line[index + 1] == '"':
                current.append('"')
                index += 1
            else:
                quoted = not quoted
        elif char == delimiter and not quoted:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    cells.append("".join(current).strip())
    return cells


def consistent_delimiter(lines: list[str], delimiter: str) -> bool:
    widths = [len(split_delimited(line, delimiter)) for line in lines[:6]]
    return len(widths) > 1 and widths[0] > 1 and all(width == widths[0] for width in widths)


def detect_delimiter(path: str, lines: list[str], forced: str) -> str:
    if forced == "comma":
        return ","
    if forced == "tab":
        return "\t"
    suffix = os.path.splitext(path)[1].lower()
    if suffix == ".tsv" or consistent_delimiter(lines, "\t"):
        return "\t"
    if suffix == ".csv" or consistent_delimiter(lines, ","):
        return ","
    return ""


def header_likely(row: list[str]) -> bool:
    joined = " ".join(row).lower()
    if not re.search(r"(uid|user|phone|email|name|key|item|element|id|用户|编号|手机|身份|元素)", joined):
        return False
    return any(re.search(r"[A-Za-z\u4e00-\u9fa5]", cell) and not re.search(r"\d", cell) for cell in row)


def normalize_header(value: Any) -> str:
    return re.sub(r"[^a-z0-9_]", "", str(value or "").strip().lower())


def age_band(value: Any) -> str:
    try:
        age = float(str(value or "").strip())
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(age):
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


def parse_number(value: Any) -> float | None:
    text = str(value or "").replace(",", "").strip()
    if not text:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def read_rows(path: str, delimiter: str, header: bool) -> tuple[list[list[str]], str, bool]:
    with open(path, "r", encoding="utf-8-sig") as handle:
        lines = [line.rstrip("\r\n") for line in handle if line.strip()]
    if not lines:
        raise ValueError("文件为空")
    delim = detect_delimiter(path, lines, delimiter)
    rows = [split_delimited(line, delim) if delim else [line.strip()] for line in lines]
    has_header = header or (bool(delim) and header_likely(rows[0]))
    return rows, delim, has_header


def load_structured(
    path: str,
    column: str,
    header: bool,
    delimiter: str,
    role: int,
    template_name: str,
    columns: str,
    scope: str,
) -> tuple[list[str], list[dict[str, Any]], dict[str, Any], str]:
    if template_name not in {"med-auto", "med"}:
        raise ValueError(f"不支持的分析模板 {template_name!r}")
    rows, delim, has_header = read_rows(path, delimiter, header)
    if not delim:
        raise ValueError("带分析字段的上传需要 CSV/TSV 表头；TXT 请使用 --analysis-template none")
    if not has_header:
        raise ValueError("结构化上传必须让首行作为表头")
    first = rows[0]
    header_cells = [normalize_header(cell) for cell in first]

    def find(name: str) -> int:
        key = normalize_header(name)
        try:
            return header_cells.index(key)
        except ValueError:
            return -1

    if column.isdigit():
        element_index = int(column)
    else:
        element_index = find(column)
        if element_index < 0:
            raise ValueError(f"找不到元素列 {column!r}；表头是 {first}")
    if element_index < 0 or element_index >= max(len(row) for row in rows):
        raise ValueError(f"元素列序号 {element_index} 超出文件列数")

    template = MED_TEMPLATES[role]
    wanted = {item.strip() for item in str(columns or "").split(",") if item.strip()}
    known = {field["key"] for field in template["fields"]}
    unknown = wanted - known
    if unknown:
        raise ValueError("未知分析字段：" + ", ".join(sorted(unknown)))
    selected = wanted or known
    defs: list[dict[str, Any]] = []
    missing: list[str] = []
    for field in template["fields"]:
        if field["key"] not in selected:
            continue
        index = find(field.get("source") or field["key"])
        if index < 0:
            missing.append(field["key"])
            continue
        defs.append({**field, "index": index})
    if not defs:
        raise ValueError("没有识别到任何白名单分析列；请检查表头或 --analysis-columns")
    if wanted and missing:
        raise ValueError("表头缺少分析字段：" + ", ".join(missing))

    cohort_index = find("cohort")
    if scope == "cohort" and cohort_index < 0:
        raise ValueError("--scope cohort 需要 cohort 列，取值为 shared/local")

    hashes: list[str] = []
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows[1:]:
        raw_element = (row[element_index] if element_index < len(row) else "").strip()
        if not raw_element or raw_element in seen:
            continue
        seen.add(raw_element)
        element_hash = hashlib.sha256(raw_element.encode("utf-8")).hexdigest()[:32]
        record: dict[str, Any] = {}
        for field in defs:
            raw = row[field["index"]] if field["index"] < len(row) else ""
            key = field["key"]
            if field.get("transform") == "age_band":
                value = age_band(raw)
                if value:
                    record[key] = value
            elif key == "sex":
                value = str(raw or "").strip().upper()
                if value:
                    record[key] = value
            elif key in NUMERIC_FIELDS:
                value = parse_number(raw)
                if value is not None:
                    record[key] = value
            else:
                value = str(raw or "").strip()
                if value:
                    record[key] = value
        if scope == "cohort" and cohort_index >= 0:
            marker = normalize_header(row[cohort_index] if cohort_index < len(row) else "")
            if marker:
                record["cohort"] = "shared" if marker in {"shared", "1", "true"} else "local"
        hashes.append(element_hash)
        if any(key in record for key in known):
            records.append({"e": element_hash, **record})
        if len(hashes) > MAX_ITEMS:
            raise ValueError(f"去重后超过 {MAX_ITEMS} 条，请先抽样")
    if not hashes:
        raise ValueError("没有识别到有效元素")
    fields = [field["key"] for field in defs]
    label = f"{os.path.basename(path)} · 第 {element_index + 1} 列 · 分析字段 {len(fields)} 个"
    schema = {
        "element": label,
        "template": template["template"],
        "fields": fields,
        "scope": scope,
    }
    return hashes, records, schema, label


def load_items(path: str, column: str, header: bool, delimiter: str) -> tuple[list[str], str, int]:
    with open(path, "r", encoding="utf-8-sig") as handle:
        lines = [line.rstrip("\r\n") for line in handle]
    lines = [line for line in lines if line.strip()]
    if not lines:
        raise ValueError("文件为空")
    delim = detect_delimiter(path, lines, delimiter)
    rows = [split_delimited(line, delim) if delim else [line.strip()] for line in lines]
    first = rows[0]
    header = header or (bool(delim) and header_likely(first))
    if column.isdigit():
        index = int(column)
    elif header:
        try:
            index = first.index(column)
        except ValueError:
            raise ValueError(f"找不到列名 {column!r}；表头是 {first}") from None
    else:
        raise ValueError("--column 不是数字时，请同时加 --header 或使用表头列名")
    if index < 0 or (delim and index >= max(len(row) for row in rows)):
        raise ValueError(f"列序号 {index} 超出文件列数")
    start = 1 if header else 0
    values = []
    seen = set()
    for row in rows[start:]:
        value = (row[index] if delim and index < len(row) else (row[0] if not delim else "")).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        values.append(value)
        if len(values) > MAX_ITEMS:
            raise ValueError(f"去重后超过 {MAX_ITEMS} 条，请先抽样")
    if not values:
        raise ValueError("没有识别到有效元素")
    label = f"{os.path.basename(path)} · 第 {index + 1} 列" + (" · 已跳过表头" if header else "")
    return values, label, index


def pem_fingerprint(public_pem: str) -> str:
    """SHA-256 of the DER public key, matching the node's fingerprint."""
    if not getattr(upload_crypto, "_OPENSSL", ""):
        return ""
    path = ""
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False, encoding="ascii") as handle:
            handle.write(public_pem)
            path = handle.name
        der = upload_crypto._run([upload_crypto._OPENSSL, "pkey", "-pubin", "-in", path, "-outform", "DER"])
        return hashlib.sha256(der).hexdigest()
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass


def get_public_key(node: str, public_key_file: str, timeout: float) -> tuple[str, str]:
    if public_key_file:
        with open(public_key_file, "r", encoding="ascii") as handle:
            pem = handle.read()
        return pem, pem_fingerprint(pem)
    if not node:
        raise ValueError("需要 --node 或 --pubkey-file")
    url = node.rstrip("/") + "/api/node/pubkey"
    with request.urlopen(url, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    pem = str(data.get("key") or "")
    if not pem:
        raise ValueError("节点返回的公钥为空")
    return pem, str(data.get("fingerprint") or "")


def post_json(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        try:
            message = json.loads(detail).get("error") or detail
        except json.JSONDecodeError:
            message = detail or str(exc)
        raise ValueError(f"节点返回 HTTP {exc.code}：{message}") from None
    except (error.URLError, TimeoutError, OSError) as exc:
        raise ValueError(f"节点不可达：{exc}") from None


def main() -> int:
    parser = argparse.ArgumentParser(description="PSI participant uploader: local hash + RSA envelope")
    parser.add_argument("--node", default="", help="节点地址，例如 http://59.70.82.96:8788")
    parser.add_argument("--role", type=int, choices=(0, 1, 2), required=True, help="本角色 P0/P1/P2")
    parser.add_argument("--file", required=True, help="TXT/CSV/TSV 文件")
    parser.add_argument("--column", default="0", help="列序号（从 0 开始）或表头列名")
    parser.add_argument("--header", action="store_true", help="首行是表头，跳过")
    parser.add_argument("--delimiter", choices=("auto", "comma", "tab"), default="auto")
    parser.add_argument("--scenario", default="med", help="场景 ID，默认 med")
    parser.add_argument(
        "--analysis-template", choices=("none", "med-auto"), default=None,
        help="none=只上传元素哈希；med-auto=按角色读取白名单医疗分析字段；med 场景 CSV 默认自动启用",
    )
    parser.add_argument(
        "--analysis-columns", default="",
        help="逗号分隔的分析字段子集，例如 sleep_hours,steps,sex；默认全部识别到的字段",
    )
    parser.add_argument(
        "--scope", choices=("party", "cohort"), default="party",
        help="party=本方全量记录；cohort=仅节点本地统计 cohort=shared 的行",
    )
    parser.add_argument("--ttl", type=int, default=1800, help="暂存有效期秒数")
    parser.add_argument("--pubkey-file", default="", help="离线模式：节点公钥 PEM 文件")
    parser.add_argument("--fingerprint", default="", help="可选：核对节点公钥 SHA-256 指纹")
    parser.add_argument("--offline-output", default="", help="只生成密文 JSON，不联网提交")
    parser.add_argument("--receipt", default="", help="把 staged_id 和元数据写入 JSON 回执")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    suffix = os.path.splitext(args.file)[1].lower()
    if args.analysis_template is None:
        args.analysis_template = "med-auto" if args.scenario == "med" and suffix in {".csv", ".tsv"} else "none"
    elif (args.analysis_template == "none" and args.scenario == "med"
          and suffix in {".csv", ".tsv"}):
        print(
            "提示：本次未启用分析字段，节点只会收到哈希，Agent 不会生成健康分析；"
            "如需分析，请加 --analysis-template med-auto --column tag --scope cohort",
            file=sys.stderr,
        )

    if not args.node and not args.pubkey_file:
        parser.error("必须提供 --node，或在离线模式提供 --pubkey-file")
    records: list[dict[str, Any]] = []
    schema: dict[str, Any] = {}
    if args.analysis_template == "none":
        items, label, _ = load_items(args.file, args.column, args.header, args.delimiter)
        hashes = [hashlib.sha256(item.encode("utf-8")).hexdigest()[:32] for item in items]
        plaintext = "\n".join(hashes)
    else:
        hashes, records, schema, label = load_structured(
            args.file,
            args.column,
            args.header,
            args.delimiter,
            args.role,
            args.analysis_template,
            args.analysis_columns,
            args.scope,
        )
        if not records:
            raise ValueError("没有生成任何分析记录；请检查 --analysis-columns 和表头")
        bundle = {
            "v": 3,
            "mode": "elements+profile",
            "elements": hashes,
            "records": records,
            "schema": schema,
        }
        plaintext = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()[:16]
    public_pem, fingerprint = get_public_key(args.node, args.pubkey_file, args.timeout)
    if args.fingerprint and fingerprint.lower() != args.fingerprint.lower():
        raise ValueError("节点公钥指纹不匹配，拒绝加密上传")
    if args.fingerprint and not fingerprint:
        raise ValueError("当前环境无法计算公钥指纹，不能完成核对")
    envelope = upload_crypto.seal_v2(public_pem, plaintext, f"node-p{args.role}")
    profile_fields = list(schema.get("fields") or []) if records else []
    profile_scope = str(schema.get("scope") or "party") if records else "none"
    base = {
        "role": args.role,
        "scenario": args.scenario,
        "ttl": max(60, min(21600, args.ttl)),
        "count": len(hashes),
        "digest": digest,
        "profile_records": len(records) if records else 0,
        "profile_scope": profile_scope,
        "profile_fields": profile_fields,
        "source": label,
        "public_key_fingerprint": fingerprint,
        "created_at": int(time.time()),
    }
    if args.offline_output:
        payload = {**base, "envelope": envelope, "node": args.node}
        with open(args.offline_output, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        print(f"已生成密文信封：{args.offline_output}")
        print(f"角色=P{args.role} 条数={len(hashes)} 摘要={digest}")
        if records:
            print(f"聚合画像={len(records)} 行 / {profile_scope} / 字段={','.join(profile_fields)}")
        print("把该 JSON 交给控制台导入，或由参与方在有网时改用 --node 直接上传。")
        return 0

    payload = {**base, "envelope": envelope}
    result = post_json(args.node.rstrip("/") + "/api/node/stage", payload, args.timeout)
    staged_id = str(result.get("staged_id") or "")
    if not staged_id:
        raise ValueError("节点没有返回 staged_id")
    receipt = {
        **base,
        "staged_id": staged_id,
        "node": result.get("node") or "",
        "advertise_host": result.get("advertise_host") or "",
        "expires_in": result.get("expires_in"),
    }
    if args.receipt:
        with open(args.receipt, "w", encoding="utf-8") as handle:
            json.dump(receipt, handle, ensure_ascii=False, indent=2)
    print(f"上传成功：staged_id={staged_id}")
    if not records:
        print("本次为仅哈希上传：Agent 只能得到门限结论，不会生成健康分析。", file=sys.stderr)
    print(f"角色=P{args.role} 节点={receipt['node']} 条数={len(hashes)} 摘要={digest}")
    if records:
        print(f"聚合画像={len(records)} 行 / {profile_scope} / 字段={','.join(profile_fields)}")
    print("控制台已开启自动发现；如果页面没有自动填入，再把 staged_id 填到 /agent 对应角色。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2)
