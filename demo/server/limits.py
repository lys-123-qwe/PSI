"""Capacity and format limits exposed to the browser."""

from __future__ import annotations

import os
import platform
from typing import Any

import orchestrator


def limits() -> dict[str, Any]:
    return {
        "protocol": "myPSI-Qin-3 / 3-party probabilistic threshold PSI",
        "max_items_per_party": orchestrator.MAX_FILE_ITEMS,
        "capacity_n_log": orchestrator.MAX_N_LOG,
        "binary_supported_n_log": 20,
        "hard_max_items_per_party": 1048576,
        "hash_bits": 128,
        "hash_hex_chars": 32,
        "max_body_mb": 48,
        "max_parties": 3,
        "max_threshold": "min(size_a, size_b, size_c)",
        "ntl": {
            "used": True,
            "purpose": "有限域/大整数运算（门限多项式与份额）",
            "source": "sources/myPSI-Qin-3/thirdparty/linux/ntl",
        },
        "platform": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpus": os.cpu_count(),
        },
        "paper_benchmark": {
            "scope": "论文口径，不是本机实测",
            "n_log": 20,
            "gs_s": 7.36,
            "note": "2^20 的 7.36s 来自论文 pTPSI 完整路径口径；Qin-3 真实文件演示默认运营上限为 2^17，可用 PSI_MAX_ITEMS 配置到 2^20。",
        },
        "error_policy": [
            "单方超过 max_items_per_party 时拒绝启动，并提示先抽样",
            "n_log 小于实际集合所需容量时拒绝启动",
            "门限大于三方最小集合时拒绝启动",
            "节点不可达、二进制缺失或端口被占用时在启动阶段失败",
        ],
    }
