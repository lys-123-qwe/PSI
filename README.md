# PSI Lab Demo

把 CCS '23 pTPSI（Qin-3 三方概率门限隐私求交）包成可点击、可讲解、可现场演示的 Web Demo。

> 医疗 AI 问诊 / 基因匹配场景的论文调研、三方数据契约和 3 天落地流程，见 `demo/MEDICAL_GENE_SCENARIOS.md`。

同一个 Python 服务同时提供：

- **演示模式**：不需要 C++ 后端，浏览器打开即可讲场景、门限 k、通过/拒绝和性能口径。
- **真实数据模式**：浏览器读取 A/B/C 三份文件并在本地哈希，服务端调用 Linux 上的 Qin-3 二进制，返回真实交集或 `⊥`。
- **真实分布式模式**：A/B/C 分别进入 P0/P1/P2 节点，三方 Qin-3 进程通过网络直接交换协议消息；直传模式下控制台不接收三方哈希。老师 2026-11-25 要求的“真实通信、各方自持数据”对应这一模式。

> 分布式部署、端口、节点配置、组件清单和测试方法，见 **`demo/DISTRIBUTED.md`**。

> 重要：GitHub Pages 只能托管静态网页，不能运行 `/api/run`、`/real3` 和 Qin-3 进程。别人要使用真实数据模式，必须在他自己的电脑/服务器上启动本项目的 Python 服务，或把 `demo/remote-backend.txt` 指向一台已经部署好的 Linux 真实后端；分布式模式还需要三个节点代理。

> 换一台电脑、发给别人、局域网共享、生成压缩包，见 `demo/SHARE.md`：
> 对方解压后双击 `start-demo.cmd` 即可演示；需要真实模式时双击 `connect-server.cmd` 并粘贴服务器地址。
> 重新打包运行 `demo\scripts\make-share-package.ps1`，产物在 `outputs\PSI-Demo-Windows-*.zip`。

## 快速开始（演示模式，跨平台）

要求 Python 3.10+，不需要 `pip install`，不需要 C++ 后端。

Windows PowerShell：

```powershell
cd demo
.\start.ps1
```

也可以双击 `demo\start.cmd`（它只负责用 PowerShell 执行同一个脚本）。

Linux / macOS：

```bash
cd demo
bash start.sh
```

也可以手动启动：

```bash
python3 demo/server/app.py --host 127.0.0.1 --port 8787
```

浏览器打开 <http://127.0.0.1:8787>。首页右上角可以切换“演示模式 / 真实后端”，两方真实求交入口是 <http://127.0.0.1:8787/real>，三方门限入口是 <http://127.0.0.1:8787/real3>，个人健康 Agent 控制台是 <http://127.0.0.1:8787/agent>，组件清单入口是 <http://127.0.0.1:8787/component>。参与方上传页在各自节点上打开：<http://<节点IP>:8788/participant>（`/node` 仍兼容；本机单进程调试时也可用 8787）。

如果希望同一局域网的其他电脑访问，启动时把监听地址设为 `0.0.0.0`：Windows 先执行 `$env:HOST="0.0.0.0"`，Linux 使用 `HOST=0.0.0.0 bash start.sh`；再用本机 LAN 地址访问。

## 个人健康 Agent（`/agent`）

`/agent` 把医疗场景包装成“用户提问 → 三方各自密文上传 → 真实 Qin-3 门限 PSI → DS/DE/HC 三个 Agent → 审计日志”的可演示闭环：

- 控制台不再接收文件、明文、哈希集合或加密信封，只接收 P0/P1/P2 的三个 `staged_id`，以及各节点返回的条数、摘要和有效期。
- 每位参与方在自己的节点打开 `/participant?role=0|1|2&scenario=med` 上传。页面支持拖拽文件、点击选择、直接粘贴，CSV/TSV 可选元素列；文件只在参与方浏览器内做 SHA-256（截取 128 位），再用该节点 RSA 公钥封装；节点只在内存解封本角色的 32-hex 哈希并暂存，运行后清理。`/real3` 与 `/agent` 每 2 秒自动发现新上传并填入 `staged_id`，也保留手工粘贴兜底。
- 控制台可调门限 `k`，范围是 `1..三方最小上传条数`；合成样例三方共同 3 条，`k≤3` 输出 accept，`k≥4` 只输出 `⊥`。门限由真实三方协议判定，前端不会自行求交。
- Agent 只拿到“共同风险标签数 / 是否达到 k”，不拿原始睡眠、活动、病历、用药或交集元素；审计记录上传、授权、计算、输出、权限与风险，可导出 JSON 或撤销授权。审计只存在内存，服务重启清空。
- 提问区有“有隐私层 / 没有隐私层”对比开关：有隐私层走真实 Qin-3，只拿计数或 `⊥`；没有隐私层只使用内置合成记录做对照，展示会暴露的 14 个原始字段（睡眠、心率、门诊、用药、过敏等），不启动 PSI、不接收任何真实上传。
- LLM 走 OpenAI 兼容接口：`PSI_AGENT_LLM_BASE_URL`、`PSI_AGENT_LLM_API_KEY`、`PSI_AGENT_LLM_MODEL`；未配置 Key 时自动回退本地规则，页面显示“本地规则回退”。
- 当前是半诚实模型下的 Qin-3 概率门限 PSI 演示，输入令牌为 `SHA-256(元素)` 截断，不是 OPRF/零知识方案；所有医疗、基因数据均为合成数据，不构成诊断。

## 真实数据模式

真实模式需要 Linux 上的 myPSI-Qin-3 `frontend` 二进制。Windows 不能直接执行 Linux ELF，所以有两种部署方式。

### 方式 A：Linux 本机直接运行

在 Linux 上准备好项目、编译依赖和二进制，然后：

```bash
cd demo
export MYPSI_BIN=/path/to/myPSI-frontend-patched
export MYPSI_PATCHED=1
export MYPSI_TIMEOUT=300
python3 server/app.py --host 0.0.0.0 --port 8787
```

如果二进制依赖 RELIC/libOTe 动态库：

```bash
export MYPSI_LD_LIBRARY_PATH=/path/to/relic/build-linux/lib
```

部署到服务器时，防火墙/安全组只放行你实际需要的端口，并建议放在内网或反向代理之后。

### 方式 B：Windows/macOS 通过远程 Linux 后端桥接

1. 在 Linux 上按方式 A 启动同一个 Demo 服务，确认 `http://<Linux-IP>:8787/api/health` 返回 `ok: true`。
2. 在本地电脑复制配置模板：

```powershell
cd demo
Copy-Item remote-backend.example.txt remote-backend.txt
notepad remote-backend.txt
```

3. 在 `remote-backend.txt` 写入 Linux 服务地址，一行一个，按优先级从主到备；只写一行也可以：

```text
http://192.0.2.10:8787
http://192.0.2.11:8787
```

4. 启动本地服务：

```powershell
.\start.ps1
```

浏览器仍然只访问本机 `http://127.0.0.1:8787`。本机 Python 服务会把 `live`、`/real`（两方）和 `/real3`（三方）请求转发给第一个可达的真实后端；主后端连接失败时自动尝试下一个，两台都不可用时演示模式仍然可用。

也可以直接用脚本写主/备两个地址并启动：

```powershell
.\connect-server.cmd -Primary http://192.0.2.10:8787 -Backup http://192.0.2.11:8787
```

首页参数区和 `/real3` 顶部会显示“主 / 备”状态点，点“重新检测”立即重新探活。第二个实例（可以就在导师同一台 Linux 上）的启动方法和完整主备切换步骤见 `demo/BACKENDS.md`。

两个人共用导师同一台 Linux 时，不需要再申请第二台机器，只要各起一个实例：

```bash
# A：Web 8787，真实协议 1212/1213
HOST=0.0.0.0 PORT=8787 MYPSI_PORT_BASE=1200 bash demo/start.sh

# B：Web 8788，真实协议 1332/1333
HOST=0.0.0.0 PORT=8788 MYPSI_PORT_BASE=1320 bash demo/start.sh
```

两边都设置 `MYPSI_BIN` 和 `MYPSI_LD_LIBRARY_PATH`（或各自写 `demo/backend.env`）。同一实例内仍串行，不同实例可以同时跑真实任务。

`remote-backend.txt` 已加入 `.gitignore`，不要把真实服务器地址提交到公开仓库。也可以不建文件，直接设置环境变量：

```powershell
$env:PSI_REMOTE = "http://192.0.2.10:8787;http://192.0.2.11:8787"
.\start.ps1
```

### 真实模式的前置条件

- Linux x86_64 和可执行的 myPSI `frontend`；
- `MYPSI_BIN` 指向该二进制，必要时设置 `MYPSI_LD_LIBRARY_PATH`；
- 当前运营上限由 `PSI_MAX_ITEMS` 控制，默认 `2^20 = 1048576` 条/方；三方任务在单实例内串行执行；
- 编译/自检脚本见 `demo/scripts/bootstrap_linux.sh` 和 `demo/scripts/verify_backend.sh`。

论文中的 `2^20 / 7.36s` 是 CCS '23 的 32 线程 LAN 口径，不是本仓库默认机器的实测值；页面已单独标注。

## 配置项

| 配置 | 用途 |
| --- | --- |
| `MYPSI_BIN` | Linux 真实后端二进制路径；不设置就只跑演示模式 |
| `MYPSI_PATCHED` | 是否为支持 `common != threshold` 和真实文件输入的补丁版 |
| `MYPSI_TIMEOUT` | 单次真实协议超时时间，默认 300 秒 |
| `MYPSI_LD_LIBRARY_PATH` | 真实二进制依赖的动态库目录 |
| `PSI_REMOTE` | 远程 Linux Demo 地址，可写多个（`;` 或 `,` 分隔，主到备）；也可以写入 `demo/remote-backend.txt` |
| `PSI_PUBLIC_URL` | 页面上展示给现场观众的远程服务地址 |
| `PSI_REMOTE_RUN_TIMEOUT` | 本地桥接等待远程真实任务的超时，默认 420 秒 |
| `PSI_MAX_ITEMS` | 单方可处理的哈希条数上限，默认 1048576，范围 1024..1048576 |
| `PSI_DISTRIBUTED_CONFIG` | 分布式节点配置文件路径，默认 `demo/distributed-nodes.json` |
| `PSI_NODE_NAME` | 节点代理显示名（如 p0/p1/p2） |
| `PSI_ADVERTISE_HOST` | 节点对其他节点可达的地址 |
| `PSI_BIND_HOST` | 节点 C++ 进程监听地址，默认 `0.0.0.0` |
| `PSI_NODE_ROLES` | 本节点接受的角色，如 `0`、`1`、`2` 或 `0,1`；不设置则三个角色都可暂存 |
| `PSI_NODE_TOKEN` | 节点代理令牌；控制面与三个节点必须一致 |
| `PSI_NODE_RESULT_EXPORT` | P0 节点是否允许在其 `/node` 页查看本地交集，默认 `1`；设为 `0` 可关闭 |

## 安全与隐私边界

- 浏览器只上传元素的 SHA-256 截断值，不上传 `/real3` 页面的明文文件；服务端临时目录只写哈希并在任务结束后删除。
- 参与方默认走专属一键页：`http://<节点>:8788/participant?role=0|1|2&scenario=med`，选文件后浏览器本地哈希、加密并直接提交，不需要 Python 或离线工具包。
- 无法访问节点时可回退到离线密文包：用自己的电脑运行 `demo/scripts/participant-upload.cmd` / `.sh`，用节点 `node-pubkey.pem` 在本地生成 `envelope.json`；控制台只导入密文包，节点只在本地解封并暂存本角色哈希。
- `/real3` 默认使用“各方自传”：三方各自在本人电脑的 `/participant` 上传，提交后控制台自动填入 3 个 `staged_id` 并核对条数；控制台不接收任何一方的明文或哈希。
- 分布式运行的交集元素只保留在 P0 节点；控制面只收到交集条数和摘要，结果页明确显示“仅 P0 节点本地”。P0 在 `/node` 输入 `run_id` 查看明细。
- “单人直传”会让同一个浏览器接触 A/B/C 三份明文，只用于联调；现场隐私演示应使用“各方自传”。
- 两方 `/psi2p` 的 Alice/Bob 上传页走 HTTPS（8443/8444）；控制台只通过 `trusted.pem`
  取节点状态和 `stage_id`，不从浏览器直连另一台节点，也不接收上传内容。
- 上传正文在浏览器内再做一层信封加密：一次性 AES-256 密钥 + HMAC-SHA256，正文用
  AES-256-CTR，密钥用节点 RSA-OAEP 公钥封装；节点收到密文，默认拒绝明文 `text` 上传。
- 上传公钥在 `/api/psi2p/node/pubkey`，私钥只在节点 `demo/state/upload/upload.key`
  （0600），不提交 Git、不入发布包；节点解封后只把 32 位哈希写入暂存。
- 自签证书浏览器首次打开会提示“继续访问”；私钥只留在节点 `demo/state/tls/`，不提交 Git、不入发布包。
- 当前演示使用裸 SHA-256 + 截断，**不等价于生产级 OPRF**。手机号、身份证号等低熵数据不能直接这样处理。
- 不要提交真实用户、订单、患者或未成年人数据；医疗和基因场景只使用合成数据。
- 医疗/基因场景只展示交集条数与门限结论，不展示具体病历、用药、过敏或位点明细；它们用于流程演示，不构成诊断建议。
- 当前服务没有登录、限流和公网多租户隔离，不建议直接把实验室 8787 端口暴露到互联网。
- 当前是 Qin-3 半诚实/论文路径的演示实现；不要把它宣传成完整的恶意模型或抗量子生产系统。

## 仓库结构

```text
demo/server/       Python 零依赖 HTTP 服务、参数校验、单机/分布式编排、节点代理
demo/web/          首页、参数页、运行页、结果页、性能页、/psi2p、/real3、/node、/component
demo/component/    可注册到平台的组件清单 component.json
demo/patches/      Qin-3 C++ 工程补丁：门限/共同元素解耦、真实文件输入输出
demo/scripts/      Linux 依赖安装、编译、自检、benchmark 脚本
demo/data/         bench.json 和合成数据生成脚本
sources/           myPSI-Qin-3 与 libOTe 源码/依赖副本
```

更细的页面流程、API、论文映射和现场讲解脚本见 `demo/README.md`。

## 上传 GitHub 前检查

```powershell
git status --short
git check-ignore demo/remote-backend.txt
python -m py_compile demo/server/app.py demo/server/backends.py demo/server/remote.py
node --check demo/web/app.js
node --check demo/web/real.js
node --check demo/web/node.js
python demo/scripts/batch_test.py --self-check
```

以下内容不应提交：`demo/remote-backend.txt`、`.idea/`、`outputs/`、`work/`、真实数据文件、服务器日志和任何私钥。仓库中的 `sources/libOTe` 体积较大，如果只需要运行 Web Demo，可以只克隆 `demo/` 目录；需要编译真实后端时再准备完整依赖。

> 如果旧仓库的历史提交里曾经包含服务器 IP、用户名或本机绝对路径，清理当前工作区并不会删除历史中的副本。要公开时，建议新建一个干净仓库并上传当前文件，或使用 `git filter-repo` 清理历史后再公开。

## 已验证的两种启动方式

- 只有 Python 3.10+：演示模式可用，真实模式显示“未配置真实后端”提示，不会卡死。
- 配置 `MYPSI_BIN` 或 `PSI_REMOTE`：一次启动同时提供演示模式和真实数据入口；远程不可达时自动退回演示模式。

## 许可证与第三方代码

本仓库包含/引用了 `myPSI-Qin-3`、`libOTe`、`ptpsi-ccs23` 等第三方代码和论文实现。公开发布前请分别核对其许可证和引用要求；论文中的性能数字与代码实现不能替代真实生产安全评估。
