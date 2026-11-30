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
| `demo/server/node_agent.py` | 暂存目录 0700、文件 0600；运行进入终态后立即删除本角色 staged 文件，未运行按 TTL 清理；运行目录结束后 1 小时内清理 |
| `demo/server/orchestrator.py` | 真实文件模式下未达门限时 `reference_intersection` / `actual_intersection` / `intersection_hashes` 均不回传 |
| `demo/thirdparty/ptpsi-ccs23/fcount/F-count-SPDZ.runtime.mpc.in` | 按官方变长桶/index 结构生成；只公开 `COMPARE`，不 `reveal()` 交集计数 |
| `demo/thirdparty/ptpsi-ccs23/fcount/run_fcount.py` | 明文 `expected_count` 仅作本地校验/讲解，标记 `count_revealed=false` |

## 明确未做的部分（汇报时要讲）

- 控制台 Web/API 仍是 HTTP；公网演示前应加 TLS 反向代理（Caddy/Nginx）。
  两方上传页已单独走 HTTPS，节点间数据通道也已加 TLS（见下一节），
  但控制台页面本身不靠 HTTPS 保护，仍只建议在实验室网段使用。
- `/api/run` 没有鉴权，只适合实验室网段或临时演示。
- 浏览器层的裸 SHA-256 只是“去标识化”，低熵 ID（手机号、6 位 uid）
  仍可被离线枚举；论文协议内部的隐私来自 PSI/OPRF 本身，不来自这层哈希。
- “单机真实模式”由一个浏览器同时持有三份明文，只能做功能对照，
  不能作为“数据不出域”的证明；现场隐私叙事请用“各方自传”。

## 两方 BlazingFastPSI 的边界

| 位置 | 行为 |
|---|---|
| `/api/psi2p/node/stage` | 只收信封密文（RSA-OAEP 封装密钥 + AES-256-CTR/HMAC-SHA256 正文）；暂存目录 0700、文件 0600、带 TTL；默认拒绝明文 `text` |
| `https://<node>:8443/8444/psi2p/node` | 浏览器到数据所属节点走 HTTPS，并在浏览器内先做信封加密；公钥来自 `/api/psi2p/node/pubkey`，私钥只在节点本地 |
| `/api/psi2p/probe` / `staged` / `sample` | 控制面代理只取状态、`stage_id` 或触发节点本地生成样例，不接收集合 |
| `/api/psi2p/run` | 控制面只收到 `stage_id`、地址、端口、状态、交集基数，`control_plane_receives_sets=false` |
| `run_psi.py --role alice/bob` | 每个进程只读自己那一方的输入文件，不读取对方集合 |
| `tcp_relay.py` | 盲转发 TCP 字节并计数，`plaintext_inspected=false`、`payload_logged=false` |
| `tls_bridge.py` | 在 PSI 二进制前终止 TLS 1.2+；Alice/Bob 互相固定对端证书 SHA-256，不解析协议内容 |
| 输出 | 只有 `intersection` 基数；`result_scope = intersection cardinality only`，不支持还原交集元素 |

两方路径的安全模型是半诚实；上游协议假设 TTP 预生成相关随机数，演示版把
triple 生成放在本地进程内，只用于功能演示，不等于生产环境的相关随机数服务。
这条路径没有门限 `k`，门限叙事仍由 Qin-3 负责。

### 两方 PSI 的传输层加密（本次补齐）

之前节点间是裸 TCP：PSI 消息本身是密码学消息，但链路上没有 TLS，中继/抓包
能看到并篡改协议字节，本机也没有把明文监听口限制在回环。现在补成：

0. 浏览器到节点上传页走 HTTPS（LYS 8443、new1 8444），使用两台节点的
   `web.pem`；控制面服务端用 `state/tls/trusted.pem` 校验节点 HTTPS。
   上传正文再做一层信封加密：浏览器用节点公钥 `state/upload/upload.pem` 封装
   一次性 AES/HMAC 密钥，节点用本地 `upload.key` 解封；调度台既没有密文也没有密钥。
   浏览器首次访问自签证书需手动“继续访问”，这只影响浏览器提示，
   不改变服务端握手和双向证书固定。控制台只通过同源代理取 `stage_id` 元数据。

1. 每个节点首次启动时用 `openssl` 生成自签 RSA-2048 证书，放在
   `demo/state/tls/`（目录 0700、私钥 0600，分发包与 Git 都排除）。
2. 执行时 Bob 先取 Alice 的证书和 SHA-256 指纹，TLS 1.2+ 握手时
   `CERT_REQUIRED` 并用指纹固定；Alice 同时用 Bob 的证书做客户端认证，
   两边都校验对端，不是只给 Bob 看一张证书。
3. TLS 桥只做字节转发，不解 PSI 消息；PSI 二进制原样不动。中继模式下
   中继看到的也只有 TLS 记录，`relay_sees = "TLS bytes only"`。
4. Alice 的 PSI 二进制原本监听 `0.0.0.0`；TLS 开启时用
   `loopback_bind.c` 编译出的 `LD_PRELOAD` 适配层把它的监听改成
   `127.0.0.1:<临时端口>`，公网只暴露 TLS 桥端口，避免绕过 TLS 直连明文口。
5. 结果页/复制结论会显示实际协商的 `tls_version`、`cipher`、是否双向固定；
   任何一个节点没有证书时默认**失败关闭**，不会静默降级成明文。
   只在完全可信的本机调试可设 `PSI2P_TLS=0` 显式关闭。
6. 实验虚拟机可能有时钟漂移，因此握手身份以 SHA-256 指纹为准，证书时间校验
   显式关闭（`cert_time_checked=false`）；签名/证书链校验仍开启。生产环境应
   同时启用 NTP，并把控制面换成 HTTPS/鉴权。

一句话：协议层隐私仍由 PSI/GS/F-count 提供；TLS 只解决“链路上不被看、
不被改、对端身份可确认”，两者是叠加关系，不互相替代。

三方 Qin-3 节点间当前传的是 128-bit 哈希份额/协议消息，演示环境未额外套
TLS；生产部署建议在节点间加 mTLS 或 VPN 隧道。两方 BlazingFastPSI 路径
已启用 TLS 1.2+ 双向证书固定。

## 一句话口径

> 我们按论文把“未达门限只输出 ⊥”和“F-count 只公开比较位”落实到了接口和电路；
> 真实分布式模式下控制台拿不到三方名单；运行进入终态后节点删除暂存；两方节点间
> 已补 TLS 1.2+ 双向证书固定，上传页走 HTTPS + 浏览器端信封加密，中继只能看到 TLS 字节。控制台自身鉴权/HTTPS
> 仍是下一步工程化工作。
