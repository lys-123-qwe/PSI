# 完整 2^20 pTPSI 路径（2-party）落地方案

> 目标：回答老师“百万级到底能不能跑完整协议”。
> 结论先说：**当前 Demo 不能把 2^20 / 7.36s 说成本机完整协议成绩。**
> 现有 Qin-3 是三方多项式 TPSI，2^12 已 183MB 通信；官方 pTPSI 仓库只提供
> GS 和 F-count 原型；F-count 已接官方变长桶/index 适配电路，LYS 上 `semi2k` 真两方小规模实测通过，仍缺 2^20 优化管线和最后的 PSI 阶段。
> 完整 2^20 必须单独做一条 2-party 流水线，预计 1–2 周。

## 1. 论文口径拆解

论文 Table 7.7：2-party、LAN 1000Mbps、32 线程、`n=2^20`、`k=8000`、
半诚实在线阶段 **7.36s**；恶意 **9.74s**。

| 阶段 | 论文在线耗时 | 代码现状 | 本机现状 |
|---|---:|---|---|
| GS 集合大小测试 | 3.52s（Table 7.4） | 官方 `gs.cpp` 可编译 | `gs20` 实测约 2.3s（2.32–2.44s） |
| F∩-count（MP-SPDZ） | 1.62s（Table 7.5） | 官方 `F-count-SPDZ.mpc` + `F-count-SPDZ.runtime.mpc.in` + `run_fcount.py` | 小规模 `semi2k` 两方可实测；2^20 优化管线需外部 runner |
| pSize-Test 小计 | 7.02s（Table 7.6） | GS + F-count + 胶水 | 未打通 |
| 最终 PSI | 约 0.34s（7.36 - 7.02） | 官方仓库没有；已接 BlazingFastPSI 两方精确 PSI | 可实测交集基数 |
| 完整 pTPSI | 7.36s | 缺 2^20 F-count 优化管线与完整胶水 | 不能宣称 |

注意：
- 约 2.3s 只是 GS 阶段，不是 pSize-Test，更不是完整 pTPSI。
- Qin-3 的 2^12 / 2.31s 是三方多项式协议，与论文 2-party 7.36s 不可横比。
- 不要把“GS 2.3s + F-count 1.62s = 3.9s”当完整成绩；中间还有协议开销和 PSI。

## 2. 目标架构

```text
浏览器
  └─ GET  /api/paper-path          # 查三个阶段状态，不跑重任务
  └─ POST /api/paper-path/run      # 跑指定阶段，返回真实耗时
        └─ demo/server/paper_path.py
              ├─ GS stage        : official gs.cpp / gs20
              ├─ F-count stage   : MP-SPDZ official F-count-SPDZ.mpc + variable-bucket adapter
              └─ PSI stage       : 2-party OPRF PSI（论文 [16] 或兼容实现）
```

三个阶段都返回同一种结构，前端只认 `status` 和 `scope`：

```json
{
  "mode": "paper-2party",
  "n_log": 20,
  "n": 1048576,
  "k": 8000,
  "paper_total_s": 7.36,
  "local_total_s": null,
  "comparable": false,
  "stages": [
    {
      "id": "gs",
      "name": "GS 集合大小测试",
      "status": "measured",
      "scope": "仅 GS 阶段",
      "local_s": 2.44,
      "paper_s": 3.52,
      "engine": "~/psi-demo/paper-gs/gs20"
    },
    {
      "id": "fcount",
      "name": "F∩-count（MP-SPDZ）",
      "status": "not_integrated",
      "scope": "未接 GS 输出",
      "paper_s": 1.62,
      "engine": "~/TPSST/MP-SPDZ"
    },
    {
      "id": "psi",
      "name": "OPRF PSI",
      "status": "unavailable",
      "scope": "官方仓库未提供",
      "paper_s": 0.34
    }
  ],
  "verdict": "GS / F-count / PSI 分开标注；完整 7.36s 尚未打通。"
}
```

`status` 只允许：
- `available`：二进制/源码在，但本次没有跑；
- `measured`：本机真实跑过，有 `local_s`；
- `not_integrated`：代码/环境在，但没接上；
- `unavailable`：缺二进制或缺源码；
- `failed`：跑失败，带 `error` 和 `hint`。

**前端永远不把 `paper_s` 和 `local_s` 相加，也不把不同 `scope` 的阶段拼成总数。**

## 3. 分阶段实施

### S1：GS 阶段 + 状态接口（1–2 天）

改动：
- 新增 `demo/server/paper_path.py`；
- `demo/server/app.py` 增加 `GET /api/paper-path`、`POST /api/paper-path/run`；
- `demo/server/remote.py` 增加 `proxy_paper_path()`，Windows 本地服务转发到 Linux；
- 性能页增加“论文完整路径（2 方）”卡片，显示三行阶段状态；
- `demo/thirdparty/ptpsi-ccs23/` 保留官方 `gs.cpp`，不改协议。

验收：
- `GET /api/paper-path` 在 1 秒内返回三阶段状态；
- 点“跑 GS”只跑 GS，返回 `local_s≈2.3s`，`scope` 明确写“仅 GS 阶段”；
- 页面不出现“完整 7.36s 已复现”这类文案；
- 无二进制时返回 `unavailable` 和安装提示，不 500。

### S2：GS → F-count 胶水（已接官方变长桶结构，2^20 待优化管线）

已落地：
- 官方 `F-count-SPDZ.mpc` 原文件保留；`fcount/F-count-SPDZ.runtime.mpc.in` 按它的
  `P1_data / P2_data / P1_indexarr / P2_indexarr / count / compare` 结构生成变长桶电路，
  补上官方原型缺失的 `P2_count` 和每轮 index 长度；
- `run_fcount.py`：把两份元素文件按 GS 桶结构分桶，生成 MP-SPDZ 输入，编译并运行
  `emulate.x` 或 `semi2k-party.x`，输出 `count/target/compare`；
- 电路统一用 `compile.py -R 128` 编译；演示元素映射到 63 位域值，运行适配器
  使用 `program.bit_length = 64`，保证 `emulate.x` 的 128 位环上比较可用；
- `demo/server/paper_fcount.py`：HTTP 层包装、超时、JSON 校验、失败语义；
- `POST /api/paper-path/run {"stage":"fcount"}`：页面“跑 F-count”按钮；
- `PAPER_FCOUNT_RUNNER`：外部优化管线接口，返回同样的 JSON 字段即可接入 2^20。

边界：
- 内置电路按 GS 桶的真实长度做桶内两两比较，适合小规模验证；
  不是论文 2^20 的优化实现；
- `emulate.x` 是单进程明文模拟，只有 P0；运行器会把两方桶合并写入
  `Input-P0-0`，所以它只证明电路/计数正确，不证明隐私或网络性能；
- `PAPER_FCOUNT_PROTOCOL=semi2k` 才跑真实两方进程，分别写 `Input-P0-0` /
  `Input-P1-0`，首次运行需要 `Scripts/setup-ssl.sh 2` 生成证书；LYS 已编译
  `semi2k-party.x`，新机器没有该二进制时会明确退回 `emulate`；
- 页面只在小规模/外部 runner 真正返回 JSON 后标 `已实测`，论文 1.62s 始终是参考值。

验收：
- `run_fcount.py --dry-run` 在样例上 `count=12`，`target=10` 通过、`target=13` 拒绝；
- `POST /api/paper-path/run {"stage":"fcount","rounds":12,"target":10}` 返回
  `count=12`、`compare=true`；
- 同一输入明文 count 与 MPC count 一致；失败停在 `failed`，不回退到假数字。

### S3：2-party PSI 阶段（已接兼容实现）

论文 [16] 是 Raghuraman & Rindal, CCS 2022 的 OPRF PSI；官方 pTPSI 仓库没有它。
当前先接 **BlazingFastPSI**（两方精确 PSI，半诚实，固定提交
`e5eef38457c8df06cadb1988123a2b5976fd5af6`）作为性能与隐私升级的兼容实现，
不冒充论文 [16] 的恶意安全实现，也不冒充 Qin-3 的三方门限协议。

目录与边界：

- `demo/thirdparty/blazingfast-psi/`：补丁说明、样例、运行器；
- `demo/scripts/build_blazingfast_psi.sh`：Linux 一键构建；
- `demo/server/paper_psi.py`：服务端包装、超时、JSON 校验、失败语义；
- `PAPER_PSI_ALICE_BIN`：二进制定位；`PAPER_PSI_RUNNER`：自定义运行器；
- `PAPER_PSI_N`：页面按钮默认集合规模（默认 `2^20`）；
- `PAPER_PSI_TIMEOUT`：单次 PSI 超时秒数（默认 600）。

接口：

```bash
python3 demo/thirdparty/blazingfast-psi/run_psi.py \
  --alice ~/psi-demo/paper-psi/blazingfast/src/alice \
  --input-a a.txt --input-b b.txt --threads 32
```

HTTP：

```http
POST /api/paper-path/run
{"stage":"psi","n":1048576,"threads":32}
```

验收：

- 样例 6 个元素、3 个共同元素返回 `intersection=3`；
- 构造 `A=0..n-1`、`B=n/2..3n/2-1` 返回 `n/2`；
- 页面显示交集基数、耗时、通信量，并注明“只返回交集基数”；
- 若二进制不可用，页面停在 `unavailable`；运行失败停在 `failed`，不回退到假数字。

### S4：工程化（2 天）

- 所有路径走环境变量：`PAPER_GS_BIN`、`PAPER_MP_SPDZ_DIR`、`PAPER_FCOUNT_MPC`、
  `PAPER_PSI_ALICE_BIN`、`PAPER_PSI_RUNNER`、`PAPER_PSI_N`；
- 临时输入跑完即删，不落日志；
- `GET /api/selfcheck` 增加三阶段检查；
- README 增加“如何在一台 32 线程 Linux 上复现”；
- Docker/一键脚本放到 P2，不要阻塞两周演示。

## 4. 现在就能对老师说的话

- “三方 Qin-3 真实协议已经能现场跑，2^12 约 2.3s 协议时间；真实文件走 `/real3`。”
- “2^20 的 GS 阶段已经用官方 `gs.cpp` 跑通，本机约 2.3s；论文 GS 是 3.52s。”
- “F-count 阶段已经用 MP-SPDZ 的官方 `F-count-SPDZ.mpc` 结构跑通，服务器上是真两方 `semi2k`；2^20 的优化 F-count 还需要服务器管线/外部 runner，不能把 1.62s 当成本机成绩。”
- “我们不会把 GS 2.3s 或 Qin-3 2^12 的成绩说成 7.36s；页面上论文口径和本机实测分开。”

## 5. 风险与依赖

- 论文机器是 32 线程、32GB、LAN 1000Mbps；本机 VM 核数/内存不足时，2^20 会更慢。
- MP-SPDZ 需要能编译 `compile.py` / `emulate.x`（真实两方再用 `semi2k-party.x`）；
  当前内置电路是小规模，2^20 必须接外部优化 runner。
- 官方仓库没有 PSI 阶段；当前用 BlazingFastPSI 兼容实现补位，但它是两方、精确、
  半诚实、只返回基数，不能冒充论文 [16] 或 Qin-3。
- 2^20 的集合、哈希表、MP-SPDZ 输入会占数百 MB 到 GB 级内存；演示机要先压测。
