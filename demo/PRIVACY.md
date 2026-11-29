# 隐私边界与本次补强（对齐 CCS'23 pTPSI）

本文只记录论文/源码已经规定的行为，以及 Demo 为落地这些行为所做的工程处理；
不引入论文之外的“新协议”。

## 论文规定的输出

- 参与方输入集合不泄露；协议只输出与门限有关的结果。
- 交集 `|I| >= k` 时，输出交集（本 Demo 只回传交集哈希，明文映射在浏览器本地完成）。
- 交集 `|I| < k` 时，只输出 `⊥`，不输出交集元素、也不输出精确交集大小。
- 安全模型：半诚实（semi-honest）；官方 `F-count-SPDZ.mpc` 只 `reveal()` 门限比较位。

## Demo 已对齐的部分

| 位置 | 行为 |
|---|---|
| `demo/web/real.js` / `node.js` | 文件在浏览器内读取并做 SHA-256，截取 128 bit；明文不上传 |
| `demo/server/distributed.py` | “各方自传”模式下控制台只保存 `staged_id`，不接收集合 |
| `demo/server/node_agent.py` | 暂存目录 0700、文件 0600，按 TTL 清理；运行目录在结束后 1 小时内清理 |
| `demo/server/orchestrator.py` | 真实文件模式下未达门限时 `reference_intersection` / `actual_intersection` / `intersection_hashes` 均不回传 |
| `demo/thirdparty/ptpsi-ccs23/fcount/F-count-SPDZ.runtime.mpc.in` | 按官方变长桶/index 结构生成；只公开 `COMPARE`，不 `reveal()` 交集计数 |
| `demo/thirdparty/ptpsi-ccs23/fcount/run_fcount.py` | 明文 `expected_count` 仅作本地校验/讲解，标记 `count_revealed=false` |

## 明确未做的部分（汇报时要讲）

- 传输仍是 HTTP；公网演示前应加 TLS 反向代理（Caddy/Nginx）。
- `/api/run` 没有鉴权，只适合实验室网段或临时演示。
- 浏览器层的裸 SHA-256 只是“去标识化”，低熵 ID（手机号、6 位 uid）
  仍可被离线枚举；论文协议内部的隐私来自 PSI/OPRF 本身，不来自这层哈希。
- “单机真实模式”由一个浏览器同时持有三份明文，只能做功能对照，
  不能作为“数据不出域”的证明；现场隐私叙事请用“各方自传”。

## 两方 BlazingFastPSI 的边界

| 位置 | 行为 |
|---|---|
| `/api/psi2p/node/stage` | 输入只发给数据所属节点；暂存目录 0700、文件 0600，带 TTL |
| `/api/psi2p/run` | 控制面只收到 `stage_id`、地址、端口、状态、交集基数，`control_plane_receives_sets=false` |
| `run_psi.py --role alice/bob` | 每个进程只读自己那一方的输入文件，不读取对方集合 |
| `tcp_relay.py` | 盲转发 TCP 字节并计数，`plaintext_inspected=false`、`payload_logged=false` |
| 输出 | 只有 `intersection` 基数；`result_scope = intersection cardinality only`，不支持还原交集元素 |

两方路径的安全模型是半诚实；上游协议假设 TTP 预生成相关随机数，演示版把
triple 生成放在本地进程内，只用于功能演示，不等于生产环境的相关随机数服务。
这条路径没有门限 `k`，门限叙事仍由 Qin-3 负责。
## 一句话口径

> 我们按论文把“未达门限只输出 ⊥”和“F-count 只公开比较位”落实到了接口和电路；
> 真实分布式模式下控制台拿不到三方名单。传输层 TLS 和鉴权是下一步工程化工作，
> 不影响协议本身的隐私结论。
