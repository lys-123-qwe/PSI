# 真实分布式三方 PSI：部署与演示

这份文档对应老师 2026-11-25 会议里最核心的一条要求：

> “现在是你自己把三方数据全拿到了，没有通信过程。要让每一方只持有自己的数据，各自加密，通过网络交换密文。”

本项目的做法不是把三个进程伪装成三方，而是：

1. 直传模式下浏览器按角色把 A/B/C 三份哈希分别上传到三个节点；各方自传模式下每位参与方只把自己的哈希上传到本节点；
2. 每个节点只落自己角色的哈希文件；
3. 节点代理启动本角色的 Qin-3 进程；
4. P0/P1/P2 通过 TCP 直接交换协议消息；
5. 控制面只下发任务、收集状态，**直传/各方自传模式下不接收三方哈希**。

## 1. 运行模式

| 模式 | 入口 | 数据在哪里 | 适合场景 |
|---|---|---|---|
| 演示模式 | `/` | 浏览器生成/输入 | 讲业务、讲门限翻转，不需要 Linux |
| 单机真实 | `/real3` 里选“单机真实” | 三份哈希都进同一个 Python 服务 | 兼容旧部署、排障 |
| 分布式真实 · 直传 | `/real3` 里选“真实分布式·直传（推荐）” | A/B/C 各自进 P0/P1/P2 节点 | 单人演示，一个浏览器按角色分别上传 |
| 分布式真实 · 各方自传 | 每位参与方打开自己节点的 `/node` | 每一方只上传自己的集合到本节点 | 最贴近现场：参与方互不可见 |
| 分布式真实 · 转发 | `/real3` 里选“真实分布式·转发” | 控制面临时接哈希再转发 | 浏览器无法直连节点时的兜底 |

页面会明确标注当前模式和隐私边界。直传/各方自传模式不会把三份集合交给控制台。

## 2. 拓扑与端口

```text
             浏览器（A/B/C 三份文件）
              │        │        │
              │直传A   │直传B   │直传C
              ▼        ▼        ▼
          ┌────────┐ ┌────────┐ ┌────────┐
          │  P0    │ │  P1    │ │  P2    │
          │ 节点代理│ │ 节点代理│ │ 节点代理│
          └────┬───┘ └───┬────┘ └───┬────┘
               │  base+12│          │
               └────────►│          │
               │  base+13└─────────►│
               │      base+112/113  │
               │◄──────────────────►│
               ▼
        控制面 /api/distributed/*
        （只下发任务与状态，直传模式不接收集合）
```

各方自传模式下，把最上方的一个浏览器换成三个参与方浏览器：A 打开 P0 的 `/node`，B 打开 P1，C 打开 P2；控制面只收到三个 `staged_id`。

端口都以 `port_base` 为基准，默认 `1320`：

| 端口 | 方向 | 用途 |
|---|---|---|
| `base+12` = 1332 | P0 → P1 | P0 连接 P1 |
| `base+13` = 1333 | P0 → P2 | P0 连接 P2 |
| `base+112` = 1432 | P2 → P1 | P1 监听，P2 连接，交换份额 |
| `base+113` = 1433 | P1 → P2 | P2 监听，P1 连接，交换份额 |

两台机器部署时，协议端口只需要在**两台 Linux 之间**互通，不建议直接暴露公网；Web 端口（如 8788）只需要让控制面和浏览器访问。

## 3. 准备节点

每台 Linux 节点都需要：

- 同一份包含 `libPSI/PsiNet.h` 的源码；
- 重新编译出的 `myPSI-frontend-patched`；
- Python 3.8+；
- 本项目的 `demo/` 目录。

编译参考：

```bash
bash demo/scripts/build_patched_linux.sh \
  --src ~/psi-demo/mypsi-src \
  --libote-src ~/TPSST/MP-SPDZ/deps/libOTe
```

如果之前已经编译过，确认二进制里包含新的 `PSI_LISTEN` / `PSI_CONNECT` 日志；旧二进制没有这些日志，节点代理会走兼容兜底，但看不到监听状态。

> 仓库里的 `sources/libOTe` 只是随源码保存的头文件子集，**不能直接用来编译**。完整编译请用一份完整的 libOTe 1.5 源码树（本机验证用的是 `~/MP-SPDZ/deps/libOTe`），并确认 `libOTe/TwoChooseOne/IknpOtExtSender.h`、`cryptoTools/Crypto/RandomOracle.h` 都存在。编译命令见 `demo/scripts/build_patched_linux.sh` 顶部的注释；Boost 需要 1.75+（本机用的是 MP-SPDZ 自带的 1.83）。
>
> 如果系统的 libsodium 没有 `crypto_scalarmult_noclamp`（标准 libsodium 都没有），构建脚本会把 `SodiumCurve.cpp` 的两处调用换成标准的 `crypto_scalarmult_curve25519` / `_base`；双方都做同样的 clamp，DH 结果仍然一致。

## 4. 启动每个节点

在每个 Linux 节点上：

```bash
cd ~/psi-demo/demo

export PSI_NODE_NAME="p0"                 # 每台不同：p0 / p1 / p2
export PSI_ADVERTISE_HOST="<这台机器的可达IP>"
export PSI_BIND_HOST="0.0.0.0"            # 监听所有网卡，避免公网 IP 不在本机网卡上
export PSI_NODE_ROLES="0"                 # 可选：限制本节点可接受的角色；P0/P1 同机时写 "0,1"
export PSI_NODE_TOKEN=""                  # 内网演示可空；生产必须三端一致
export PSI_NODE_RESULT_EXPORT=1           # P0 的 /node 是否允许查看本地交集；设 0 可关闭

export MYPSI_BIN=/home/lys/psi-demo/myPSI-frontend-patched
export MYPSI_PATCHED=1
export MYPSI_LD_LIBRARY_PATH=/home/lys/psi-demo/relic/build-linux/lib

HOST=0.0.0.0 PORT=8788 bash start-backend.sh
```

> 浏览器直连节点（直传/各方自传）时，节点页不会自动带 `X-PSI-Node-Token`。内网演示请保持 `PSI_NODE_TOKEN` 为空；生产环境建议在节点前加反向代理，由代理注入令牌并限制来源 IP，不要把带令牌的节点端口直接暴露给浏览器。

启动后检查：

```bash
curl http://127.0.0.1:8788/api/health
curl http://127.0.0.1:8788/api/node/status
```

`/api/node/status` 里应看到：

- `binary_exists: true`
- `binary` 指向 patched 二进制
- `port_base` 与配置一致

> 同一台 Linux 同时承担 P0 和 P1 时，节点代理会自动把“本机公网地址”改写为 `127.0.0.1`，避免校园网 NAT 不回环导致 P0 连不上本机 P1。严格的三方物理隔离请用三台机器。

### 4.1 用 systemd 常驻（推荐）

`8787` 是控制面，`8788` 是每台机器上的角色代理，二者不是同一个服务。演示前先把两个 8788 代理做成开机自启：

**LYS（Ubuntu 18.04，同时跑 P0/P1）**

```bash
sudo cp demo/deploy/psi-node-8788.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now psi-node-8788
systemctl status psi-node-8788 --no-pager
journalctl -u psi-node-8788 -n 50 --no-pager
```

unit 里已经写好 `MYPSI_BIN=/home/ubuntu/psi-demo/demo/bin/myPSI-frontend-2204`、`MYPSI_PORT_BASE=1320`、`PSI_NODE_ROLES=0,1`。LYS 的系统是 18.04（glibc 2.27），而二进制在 22.04 上编译，所以 `myPSI-frontend-2204` 不是二进制本身，而是一个 wrapper：

```bash
exec /home/ubuntu/psi-demo/runtime-2204/ld-linux-x86-64.so.2 \
  --library-path /home/ubuntu/psi-demo/runtime-2204 \
  /home/ubuntu/psi-demo/runtime-2204/myPSI-frontend-patched "$@"
```

`runtime-2204/` 里必须同时有 `libc.so.6`、`libstdc++.so.6`、`libntl.so.44`、`libgmp.so.10`、`libgf2x.so.3`。新二进制链接的是 NTL 11（`libntl.so.44`），不是 18.04 自带的 `libntl.so.35`；缺这个库会报 `libntl.so.44: cannot open shared object file`。

**new1（Ubuntu 22.04，跑 P2）**

```bash
sudo cp demo/deploy/psi-node-new1.service /etc/systemd/system/psi-node-8788.service
sudo systemctl daemon-reload
sudo systemctl enable --now psi-node-8788
```

new1 的 `MYPSI_BIN` 指向 `/home/new1/psi-demo/PSI-Backend/bin/myPSI-frontend-patched`，`PSI_NODE_ROLES=2`。

两台都执行一次 `systemctl is-enabled psi-node-8788`，输出 `enabled` 才算真正开机自启（只 `start` 不 `enable` 的话，虚拟机关机重开后会掉）。两个 unit 都写死了 `PSI_NODE_ROLES`（LYS=`0,1`，new1=`2`），节点只会接受自己负责的角色；把角色发错机器会直接返回中文错误，不会再出现“看起来在跑、其实算错节点”的情况。

两台都起来后，从控制面检查：

```bash
curl http://59.70.82.96:8788/api/node/status
curl http://59.70.82.129:8788/api/node/status
curl 'http://59.70.82.96:8787/api/distributed/status?refresh=1'
```

最后一条应返回 `ready: true`，且三个角色都 `reachable: true`。重启任一节点后重复这条检查即可验证自恢复。

> **2026-11-29 已修复的一个坑**：控制面给 P0/P1/P2 发的是同一个 `run_id`，而 LYS 同时跑 P0 和 P1。旧版节点代理只用 `run_id` 做键，P1 的记录会覆盖 P0 的记录，P0 明明算出了交集却被标成 `failed`。现在每个角色返回自己的 `run_id`（如 `<base>-p0` / `<base>-p1`），并且对已经结束的任务调用 cancel 不会再改写结果。

## 5. 配置控制面

在**运行前端和 `/api/distributed/run` 的那台机器**（通常是你 Windows 上的 IDEA 项目）：

```powershell
cd demo
Copy-Item distributed-nodes.example.json distributed-nodes.json
notepad distributed-nodes.json
```

三节点示例：

```json
{
  "enabled": true,
  "port_base": 1320,
  "token": "",
  "nodes": [
    {
      "name": "p0",
      "url": "http://<P0-IP>:8788",
      "advertise_host": "<P0-IP>",
      "roles": [0]
    },
    {
      "name": "p1",
      "url": "http://<P1-IP>:8788",
      "advertise_host": "<P1-IP>",
      "roles": [1]
    },
    {
      "name": "p2",
      "url": "http://<P2-IP>:8788",
      "advertise_host": "<P2-IP>",
      "roles": [2]
    }
  ]
}
```

如果只有两台 Linux，可以让一台同时承担 P0/P1：

```json
"roles": [0, 1]
```

这样仍然是“每个角色一个独立 C++ 进程、各自只读自己的哈希文件”，但 P0/P1 在同一台物理机上；页面的节点拓扑会如实显示两台机器的地址。

`distributed-nodes.json` 已加入 `.gitignore`，不要把实验室真实 IP 提交到公开仓库。

> 各方自传模式会在控制台生成 `http://<url>/node?role=<0|1|2>` 的链接，所以 `url` 要同时满足两件事：控制面能访问它，参与方的浏览器也能访问它。若控制面走内网地址而浏览器走公网映射，请在 `url` 里写浏览器可达的那个地址，或让参与方手动打开对应的 `/node`。

## 6. 启动控制面并验证

```powershell
cd demo
.\start.ps1
```

浏览器打开：

```text
http://127.0.0.1:8787/real3
```

页面顶部应出现：

```text
分布式真实后端已就绪
P0@p0(...) · P1@p1(...) · P2@p2(...)
```

“STEP 00 · 运行模式”里选：

- **真实分布式 · 各方自传（默认推荐）**：三位参与方各自打开 `http://<自己的节点>:8788/node?role=<0|1|2>`，上传自己的文件，把页面返回的 `staged_id` 填到控制台；控制台不接触任何一方的明文或哈希；
- **真实分布式 · 单人直传**：一个浏览器分别请求三个节点的 `/api/node/stage`，控制面只收到 `staged_id`；当前浏览器会同时接触三份明文，只用于单人联调；
- **真实分布式 · 转发**：控制面临时接收哈希后转发，页面会明确标注。

节点上传页也可以直接访问：

```text
http://<节点IP>:8788/node
```

页面会读取节点状态、角色列表和单方上限；文件只在浏览器内存中读取并哈希，提交后只留下 `staged_id`。

运行结束后，交集元素只留在 P0 节点。P0 打开自己的 `/node`，输入控制台返回的 `run_id`，即可看到条数、摘要和本地明细；控制台只得到条数和摘要。

切到“单人直传”后点“载入样例并演示通过（k=200）”，应看到：

- 进度页出现三张节点卡；
- 每张卡显示自己的数据量、阶段耗时、通信量；
- 结果页显示“达到门限”和交集条数；
- “复制结论”里包含“分布式 · 浏览器直传各节点”和三个节点地址。

再点“载入样例并演示拒绝（k=400）”，应看到 `⊥`，且页面不再显示“参考交集”。各方自传模式不提供一键样例，避免把三份明文载入同一个浏览器。

## 7. 防火墙与网络排查

在两台 Linux 之间检查：

```bash
# 在 P1 上监听
nc -l -p 1332

# 在 P0 上连接
nc -vz <P1-IP> 1332
```

需要放行的端口（以 `port_base=1320` 为例）：

```text
1332, 1333, 1432, 1433
```

常见问题：

| 现象 | 原因 | 处理 |
|---|---|---|
| 页面显示节点不可达 | Web 8788 不通 | 检查 `HOST=0.0.0.0`、防火墙、安全组 |
| 节点在线但 `binary_exists=false` | `MYPSI_BIN` 未设置/不可执行 | `export MYPSI_BIN=...` 后重启 |
| P0/P1 启动后卡住 | 1332/1333 不通，或 P1 未监听 | 看节点日志里的 `PSI_LISTEN role=1 offset=12` |
| P1/P2 份额交换卡住 | 1432/1433 不通 | 两台机器互 `nc -vz` 检查 |
| 直传失败但转发可用 | 浏览器无法直连节点 | 选“转发”，或把节点 Web 端口开放给浏览器 |
| 提示 token 无效 | 控制面与节点 token 不一致 | 三端设置同一个 `PSI_NODE_TOKEN` |

## 8. 组件化：老师说的“封装成平台组件”

组件清单在：

```text
demo/component/component.json
```

页面入口：

```text
http://127.0.0.1:8787/component
```

API：

```text
GET  /api/component
GET  /api/component/versions
POST /api/component/register
GET  /api/limits
```

清单包含：

- 组件名 `ptpsi-qin3`、版本 `1.2.0`；
- 协议与论文来源（CCS '23 pTPSI）；
- 三角色、输入输出、参数；
- 网络端口与环境变量；
- 单方容量、哈希位长、NTL 说明；
- 部署模式（单机 / 分布式直传 / 分布式转发）。

接隐语/K8S 的方式：先把算法封装成带版本、输入输出、角色和资源的组件清单；平台侧按清单拉起三个 Pod/容器，把 `MYPSI_HOST_P0/P1/P2` 和端口注入即可。当前 Demo 的节点代理就是最小可运行的“运行时适配层”。

## 9. 容量、位长与 NTL

当前运营上限由 `PSI_MAX_ITEMS` 控制，默认：

```text
1048576 条/方（2^20）
```

配置范围：

```text
1024 .. 1048576（2^20）
```

对应 `PSI_MAX_ITEMS=1048576` 时，`capacity_n_log` 最大到 20。超过上限会直接返回中文错误，不会先起进程再崩。

哈希位长：

- 浏览器 SHA-256 截断到 128 bit；
- 协议内部按 128-bit 十六进制传输；
- 低熵数据（手机号、身份证号）裸 SHA-256 可被字典攻击，生产必须换盐化哈希或 OPRF。

NTL：

- 用于大整数、模运算、多项式插值/多点求值；
- 页面和组件清单里标注 `NTL: 启用`；
- 它解决的是大数运算，不改变“半诚实模型”的安全边界。

## 10. 测试与验收

不依赖 Linux 的自动化测试：

```powershell
python work\test_distributed_control.py
python work\test_app_distributed_http.py
node work\test_distributed_ui.js
python work\test_batch_data.py
python demo\scripts\batch_test.py --self-check
```

分别验证：

- 直传模式节点只收到 `staged_id`，不收到集合；
- 转发模式节点收到各自集合；
- `/api/config`、`/api/distributed/status`、`/api/distributed/run` 的 HTTP 链路；
- 浏览器里三节点拓扑、通过/拒绝、导出结论。

真实 Linux 验收：

1. 两台/三台 Linux 启动节点代理；
2. 控制面 `/api/distributed/status` 显示 `ready: true`；
3. `/real3` 用样例跑 `k=200` 通过、`k=400` 拒绝；
4. 8 组 × 100 条业务数据逐组跑，记录交集条数、门限、耗时、通信量；
5. 把每次结果导出 JSON 留档，便于复现。

## 11. 8 组 × 100 条回归测试

`demo/scripts/batch_test.py` 会生成 8 组确定性的合成数据（每组三方各 100 条，前 4 组应通过、后 4 组应拒绝），自动完成浏览器同款 SHA-256 截断、按角色暂存、控制面运行和结果校验：

```bash
# 只检查 8 组数据和哈希，不访问后端
python demo/scripts/batch_test.py --self-check

# 自动选择：分布式就绪走 direct，否则单机真实
python demo/scripts/batch_test.py --mode auto --control http://127.0.0.1:8787

# 指定模式
python demo/scripts/batch_test.py --mode direct --control http://127.0.0.1:8787
python demo/scripts/batch_test.py --mode relay  --control http://127.0.0.1:8787
python demo/scripts/batch_test.py --mode single --control http://127.0.0.1:8787
```

报告默认写到 `demo/data/batch-report.json`，包含每组场景、规模、交集、门限、决策、耗时、通信量和失败原因；任何一组不符合预期时进程返回非零。

2026-11-29 在两台虚拟机（LYS 18.04 + new1 22.04，端口基址 1320）上实测：

```text
group 1 ad    common= 60 k= 60 expect=accept actual=accept size=  60 wall=  1.04s PASS
group 2 ride  common= 60 k= 60 expect=accept actual=accept size=  60 wall=  1.04s PASS
group 3 gene  common= 60 k= 60 expect=accept actual=accept size=  60 wall=  1.04s PASS
group 4 ad    common= 60 k= 60 expect=accept actual=accept size=  60 wall=  1.04s PASS
group 5 ride  common= 40 k= 50 expect=reject actual=reject size=   0 wall=  1.04s PASS
group 6 gene  common= 40 k= 50 expect=reject actual=reject size=   0 wall=  1.04s PASS
group 7 ad    common= 40 k= 50 expect=reject actual=reject size=   0 wall=  1.04s PASS
group 8 ride  common= 40 k= 50 expect=reject actual=reject size=   0 wall=  1.05s PASS
report=/tmp/batch-3p.json passed=8/8
```

协议内部（P0 日志）约 `0.18–0.20s`，`wall` 的 1.04s 包含控制面轮询和进程启动开销。这里的 100 条是演示/回归规模，**不要**把它和论文的 `2^20 / 7.36s` 混为一谈；论文数字仍然只标“论文口径”。

2026-11-29 又补做了一次“重启后自恢复”验证：两台节点 `systemctl restart psi-node-8788` 之后，`/api/distributed/status?refresh=1` 立即回到 `ready: true`（三个角色 `reachable: true`），随后 8/8 复跑仍全部通过（报告 `/tmp/batch-3p-final.json`）。

