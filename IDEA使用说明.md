# IDEA 使用说明

这个项目可以直接用 IntelliJ IDEA 打开，也可以用普通终端启动。下面的路径都以“项目根目录”为基准。

## 1. 打开项目

在 IDEA 中选择：

```text
File -> Open -> <项目根目录>
```

打开后如果看不到运行配置，执行 `File -> Reload from Disk`；仍然看不到时重启 IDEA。

## 2. 项目结构

```text
demo/server       Python 服务端：HTTP、参数校验、三方进程编排、远程桥接、节点代理、分布式控制面、组件清单
demo/web          HTML/CSS/JS 前端：首页、参数、运行、结果、性能、/real3、/node、/component
demo/patches      C++ 工程补丁：门限与共同元素解耦、真实文件输入输出
demo/scripts      Linux 编译、依赖安装、benchmark、验证脚本
demo/data         bench.json 和样例生成脚本
sources/          myPSI-Qin-3 与 libOTe 源码/依赖副本
```

## 2.1 主要文件索引（已在 IDEA 工程内）

下面这些文件都在当前 IDEA 工程根目录下，`PSI-Demo.iml` 已把 `demo/web` 和 `demo/server` 设为源码目录，不需要再复制：

| 文件 | 作用 |
|---|---|
| `demo/web/index.html` | 页面入口，五个步骤和性能页 |
| `demo/web/app.js` | 前端逻辑：模式切换、参数、运行、结果、性能 |
| `demo/server/app.py` | Python HTTP 路由：`/api/run`、`/api/paper-bench`、`/api/paper-path` |
| `demo/server/orchestrator.py` | 真实后端编排：三方进程、stdout 解析、mock/live 分流 |
| `demo/server/paper.py` | 官方 CCS'23 `gs.cpp` 的 2^20 GS 基准 |
| `demo/server/paper_path.py` | GS / F-count / PSI 完整路径状态 |
| `demo/server/paper_fcount.py` | MP-SPDZ F-count 阶段：状态、超时、JSON 校验 |
| `demo/server/ptpsi.py` | 两方 pTPSI 的 GS 概率大小测试（hash 引擎） |
| `demo/server/ptpsi_fcount.py` | MPC 引擎：调用官方 `F-count-SPDZ.mpc` 的变长桶适配电路，支持 `emulate/semi2k` |
| `demo/thirdparty/ptpsi-ccs23/F-count-SPDZ.mpc` | CCS'23 官方 F-count 原型，保持原文件不变 |
| `demo/thirdparty/ptpsi-ccs23/fcount/F-count-SPDZ.runtime.mpc.in` | 官方 F-count 的运行时代码生成模板：补 `P2_count` 和每轮桶长度 |
| `demo/thirdparty/ptpsi-ccs23/fcount/run_fcount.py` | 生成 GS 风格桶、编译并运行官方 F-count 结构 |
| `demo/web/psi2p.html` / `demo/web/psi2p.js` | 两方 `/real` 页：GS 引擎、MPC 执行方式、通过/`⊥` 结果 |
| `demo/web/psi2p-node.html` / `demo/web/psi2p-node.js` | 单方节点页：本节点上传、`stage_id`、TLS 证书指纹 |
| `demo/server/psi2p.py` | 两方双节点编排：暂存、TLS 证书下发、节点启动、结果汇总、清理 |
| `demo/thirdparty/blazingfast-psi/tls_bridge.py` | 节点间 TLS 1.2+ 桥：双向证书固定，PSI 二进制不改 |
| `demo/thirdparty/blazingfast-psi/loopback_bind.c` | TLS 模式把 PSI 二进制监听强制改到回环，避免绕过 TLS |
| `demo/thirdparty/blazingfast-psi/run_psi.py` | 单方运行器：只读本方输入，支持 TLS server/client |
| `demo/web/real.html` | 三方真实文件模式 `/real3` |
| `demo/web/node.html` | 参与方节点上传页 `/node`，只上传自己的集合并返回 `staged_id` |
| `demo/server/node_agent.py` | 单角色节点代理：暂存本角色哈希、启动本角色 C++ 进程、回报状态 |
| `demo/server/distributed.py` | 分布式控制面：只下发任务和读取状态，直传/各方自传模式不接收集合 |
| `demo/server/component.py` | 平台组件清单、版本查询、演示注册表、按组件区分验收证据、接入包导出 |
| `demo/web/component.html` / `demo/web/component.js` | `/component` 组件版本、变更记录、输入输出、超限策略、验收证据、生命周期与接入包 |
| `demo/scripts/batch_test.py` | 8 组 × 100 条三方真实/回放回归测试，默认写脱敏报告 |
| `demo/scripts/psi2p_tls_check.py` | 两方 TLS 端到端验收：100×100、p2p 通过、relay 拒绝、清理与证书固定 |
| `demo/scripts/verify_component.py` | 一条命令核对组件列表、两份证据、未知组件 404 与接入包内容 |
| `demo/data/batch-report.json` | 三方 8 组 × 100 条验收证据（已脱敏，不含 IP/路径） |
| `demo/data/psi2p-tls-report.json` | 两方 TLS 验收证据（与三方证据分开统计） |

如果 IDEA 的项目树里看不到新文件：`File -> Reload from Disk`；仍然看不到时，确认打开的是项目根目录（含 `PSI-Demo.iml` 的目录），不是只打开了 `demo` 子目录。

## 3. Windows：演示模式（不需要后端）

在项目根目录执行：

```powershell
cd demo
.\start.ps1
```

如果 PowerShell 执行策略不方便，双击 `demo\start.cmd` 也可以。

脚本会自动寻找 Python 3.10+，然后启动：

```text
python server/app.py --host 127.0.0.1 --port 8787
```

浏览器打开 <http://127.0.0.1:8787>。演示模式不需要 Linux 二进制，适合讲三张业务场景卡、A/B/C 三方数据、门限 k 和结果页。

如果 IDEA 里使用运行配置，选择 `PSI Demo Server (Windows - Demo)` 即可。配置里不写死远程地址，服务会按下面的顺序寻找真实后端：

1. `PSI_REMOTE` 环境变量；
2. `demo/remote-backend.txt` 第一行非注释内容；
3. 都没有时只使用演示模式。

## 4. Windows/macOS：远程真实后端桥接

Windows 不能直接运行 Linux ELF，因此需要一台 Linux 机器先启动本项目。Linux 端设置：

```bash
cd demo
export MYPSI_BIN=/path/to/myPSI-frontend-patched
export MYPSI_PATCHED=1
export MYPSI_TIMEOUT=300
python3 server/app.py --host 0.0.0.0 --port 8787
```

在本地电脑复制配置模板：

```powershell
cd demo
Copy-Item remote-backend.example.txt remote-backend.txt
notepad remote-backend.txt
```

把 Linux 服务地址写进去，例如：

```text
http://192.0.2.10:8787
```

然后重新运行 `.\start.ps1`。本地服务会把 `live` 和 `/real3` 请求转发到 Linux 后端，浏览器仍然只访问本机 8787。远程不可达时演示模式仍可用，`/real3` 顶部会提示原因。

`remote-backend.txt` 已在 `.gitignore` 中，不能提交到 GitHub。也可以不用文件，直接设置：

```powershell
$env:PSI_REMOTE = "http://192.0.2.10:8787"
.\start.ps1
```

## 5. Linux：真实数据模式

在 Linux 上编译并自检真实后端后：

```bash
cd demo
export MYPSI_BIN=/path/to/myPSI-frontend-patched
export MYPSI_PATCHED=1
export MYPSI_TIMEOUT=300
export MYPSI_LD_LIBRARY_PATH=/path/to/relic/build-linux/lib
python3 server/app.py --host 0.0.0.0 --port 8787
```

IDEA Remote Development 的 Linux 运行配置对应：

```text
Script:       <项目根目录>/demo/server/app.py
Interpreter:  /usr/bin/python3
Working dir:  <项目根目录>/demo
Options:      --host 0.0.0.0 --port 8787
Env:          MYPSI_BIN=<真实二进制路径>; MYPSI_PATCHED=1; MYPSI_TIMEOUT=300
```

如果使用远程开发，请把上面的 `<...>` 替换成服务器上的实际路径。不要把自己的服务器地址或路径写进公开 README。

## 6. 浏览器入口

```text
http://<地址>:8787/       首页、场景、参数、运行、结果、性能
http://<地址>:8787/real3  三方真实文件模式（两方用 /real）（需要真实后端）
http://<地址>:8787/node   参与方节点上传页（每个节点各自打开，只上传本角色集合）
http://<地址>:8787/orchestrate  两方双节点拖拽编排（Alice / Bob 各持数据）
http://<地址>:8787/component  平台组件清单与版本（?name=blazingfast-psi-2p 看两方组件）
```

这些入口由同一个 Python 服务提供。服务启动时会自动检测本地 `MYPSI_BIN` 或 `remote-backend.txt`：可用则首页默认真实模式；不可用则停在演示模式，不会让页面变成死路。

## 6.1 分布式真实模式（老师要求的真实通信）

1. 三台 Linux（或两台，其中一台承担 P0/P1）分别按 `demo/DISTRIBUTED.md` 启动节点代理；
2. 在控制面复制 `demo/distributed-nodes.example.json` 为 `demo/distributed-nodes.json`，填三个节点的 URL、`advertise_host` 和 `roles`；
3. IDEA 里可选用现成运行配置 `PSI Demo Server (Linux - Distributed Node)`（端口 8788、`MYPSI_PORT_BASE=1320`、`PSI_NODE_NAME=p0`）；
4. 控制面打开 `/real3`，默认就是“真实分布式 · 各方自传”；每位参与方在自己电脑打开 `http://<自己的节点>:8788/node` 上传，控制台只填 `staged_id`；
5. 运行结束后，交集只留在 P0 节点；在 P0 的 `/node` 页输入控制台返回的 `run_id` 查看本地明细，控制台不接收这些元素；
6. 验证命令：

```powershell
python demo\scripts\batch_test.py --mode auto --control http://127.0.0.1:8787
python demo\scripts\psi2p_tls_check.py --control http://127.0.0.1:8787
python work\test_distributed_control.py
node work\test_distributed_ui.js
```

## 6.2 两方双节点（BlazingFastPSI）

这条路径和 Qin-3 是两套协议，汇报时不要混：

- Qin-3：三方 + 门限 `k`，未达门限只回 `⊥`；
- BlazingFastPSI：两方 + 精确，只回交集基数，没有门限。

启动与排错见 `demo/PSI2P_DEPLOY.md`，要点：

1. LYS（Alice）：`sudo systemctl restart psi-demo`，二进制在 `~/psi-demo/paper-psi/src/alice`；
2. new1（Bob）：`bash ~/psi-demo/PSI-Backend/start-new1-2p.sh`，二进制在 `<demo>/bin/alice`；
3. 两边都用 HTTPS 自检 `binary.available=true`：
   `https://59.70.82.96:8443/api/psi2p`、`https://59.70.82.129:8444/api/psi2p`，
   服务端请求时用 `demo/state/tls/trusted.pem`；
4. Alice 上传页 `https://59.70.82.96:8443/psi2p/node?role=alice`，Bob 上传页
   `https://59.70.82.129:8444/psi2p/node?role=bob`；自签证书首次打开点“继续访问”。
   各自上传后把 `stage_id` 填到 `http://59.70.82.96:8787/psi2p`；
   旧版 `/orchestrate` 的浏览器直传已统一停用，只用于查看编排；
5. 控制台“生成样例”会让两台节点各自本地生成 100 条数据，控制面只收 `stage_id`；
6. 期望：100 条样例交集 `50`；中转模式额外显示中继字节且 `plaintext_inspected=false`。

链路加密默认开启：两台节点在 `demo/state/tls/` 保存 web 证书和私钥，
执行时互相固定 SHA-256 指纹；结果页应显示 `TLS 1.2+`、具体 cipher 和
“双向证书固定”。浏览器到节点的上传也走 HTTPS，并在浏览器内先用节点公钥做
RSA-OAEP + AES-256-CTR/HMAC-SHA256 信封加密；控制面到节点走 HTTPS，并用
`trusted.pem` 校验。任一端证书不可用会直接失败，不会静默退回明文。

IDEA 运行配置：

- `PSI Demo Server (Linux - 2-party 8787)`：在 LYS 上作为 Alice 节点/控制面；
- `PSI Demo Server (Windows - 2-party orchestration)`：本机只做控制面（端口 8790），
  打开 `http://127.0.0.1:8790/orchestrate` 驱动两台 Linux 节点；本机不需要二进制。

接口自检：

```bash
# LYS / new1 各跑一次
python3 -c "import json,urllib.request;d=json.load(urllib.request.urlopen('http://127.0.0.1:8787/api/psi2p'));print(d['binary']['available'],d['binary']['path'])"
```
## 7. 常见问题

- `python` 指向 3.7：使用 `.\start.ps1`，它会优先找 Python 3.10+；或设置 `$env:PYTHON`。
- 8787 被占用：设置 `$env:PORT=8788` 后重新启动，或结束占用进程。
- IDEA 报 `PYTHONUNBUFFERED=1` 不是命令：这是 Linux shell 的写法，Windows PowerShell 不支持。改选 `PSI Demo Server (Windows - Demo)`，并不要在 Windows 的 Shell Script 运行配置里添加 `变量=值` 形式的环境变量；直接运行 `.\start.ps1` 最稳。
- Linux 真实模式报 `MYPSI_BIN` 不存在：检查二进制路径、执行权限和动态库路径。
- `/real3` 报远程后端不可达：先访问 `http://<Linux-IP>:8787/api/health`，再检查防火墙和安全组。
- 只想做动画/口头演示：不要配置 `MYPSI_BIN` 和 `PSI_REMOTE`，直接使用演示模式。
