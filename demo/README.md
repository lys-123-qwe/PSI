# PSI Lab Demo

把现有 C/C++ 隐私求交后端包成一个可点击、可讲解、可现场演示的 Web Demo。

> 换一台电脑、发给别人、局域网共享或部署到新服务器，见 `demo/SHARE.md`。
> 对方只装了 Python 时，解压后双击 `start-demo.cmd`；要用真实协议再双击 `connect-server.cmd`。
> 医疗 AI 问诊 / 基因匹配两个场景的痛点、论文清单、三方数据契约和 3 天落地流程，见 `demo/MEDICAL_GENE_SCENARIOS.md`。

## 这套东西是什么

- 5 屏 Web：场景选择 → 参数 → 运行 → 结果 → 性能。
- 运行模式（同一个服务同时提供）：
  - **演示模式（mock）**：不依赖后端，时间按 CCS '23 论文表 7.7 锚定；适合讲流程、讲门限翻转、做备份视频。
  - **单机真实**：在 Linux 上调用 `myPSI-Qin-3/bin/frontend`，三个角色在同一台机器上启动，用于对照和排障。
  - **分布式真实 · 直传**：三个节点代理各跑一个角色，浏览器按角色把集合上传到各自节点，控制台只收 `staged_id`。
  - **分布式真实 · 各方自传**：每位参与方打开自己节点的 `/node` 上传自己的文件，把 `staged_id` 交给控制台；最贴近“各方自持数据”的现场演示。
  - **分布式真实 · 转发**：控制面临时接哈希再转发，仅用于浏览器无法直连节点的网络。
  - Qin-3 是**三方协议**：角色 1 监听 `MYPSI_PORT_BASE+12`、角色 2 监听 `MYPSI_PORT_BASE+13`、角色 0 同时连接两端；默认基址 1200 即 1212/1213。分布式端口基址、节点配置和隐私边界见 `DISTRIBUTED.md`。
- 数据准备有三种方式：
  - **自动生成**：填集合规模 `2^n`、门限 `k`、共同元素数 `c`；用于百万级性能演示，对应现有 C++ 后端的伪随机集合。
  - **手动输入**：首页的 A/B 两方各填最多 200 条元素（每行一个，也支持逗号/空格分隔），由 Python 演示后端计算真实交集并做门限判断；用于现场讲清“双方各自有数据 + 交集够不够”。这是两方本地演示，不是密码学 PSI；三方真实文件请用 `/real3`。
  - **真实文件（三方，`/real3`）**：A/B/C 各选一个文本文件，浏览器本地哈希后交给 Qin-3 真实协议；明文不出浏览器。见下面「真实数据」一节。
- 运行页接真实进度：live 模式轮询 `/api/progress`，用后端 stdout 的阶段行驱动五步高亮；进度条、阶段 x/5、离线/份额/交集三段真实耗时都会实时显示。
- 取消按钮会真的 kill 收发进程；失败时错误停在红色卡片，可展开原始错误。
- `/api/run` 先校验参数（场景、`2^10..2^20`、门限范围，演示模式 2 方 / 真实后端 3 方），非法请求直接返回中文错误，不会先起进程再崩。
- 窄屏适配：≤640px 时导航单行、指标单列、按钮自动换行，手机/小屏也能演示。
- 结果页可“导出 JSON / 复制结论”，现场老师说“发我一份”时直接给文件或粘贴。
- 性能页可读本机实测 `data/bench.json`；没有实测数据时明确显示“尚无本机实测”，不拿论文数字冒充。
- 性能页支持“复制实测摘要 / 下载 bench.json”，现场被问“数据发我”时直接给结构化文件。
- 完整 2^20 的 2-party 论文路径怎么接、还缺什么、怎么验收，见 `demo/PAPER_PATH.md`；当前 GS、MP-SPDZ 小规模 F-count 和两方精确 PSI 可分开实测，完整 2^20 优化管线仍未打通，不把阶段结果冒充论文 7.36s。
- 运行失败的错误卡片支持“复制错误”，可把中文原因 + 原始堆栈直接发群里。
- 页脚“部署自检”会显示服务地址、版本、启动时间、前端资源时间，并检查前端文件、Python、真实后端、bench 数据、数据目录和任务状态。
- `/api/version`、`/api/selfcheck` 可在现场用 curl 快速核对；`--host 0.0.0.0` 时启动日志会打印可访问的 LAN 地址。
- 4 个场景：医疗 AI 问诊风险核对、基因位点匹配、广告转化归因、拼车路线匹配；医疗/基因只输出交集条数与门限结论，不展示元素明细。
- 儿童教育卡片只做合规提示，不接真实数据。
- 零第三方依赖：Python 标准库 + 原生 HTML/CSS/JS，离线可跑。

## 最快跑起来（Windows / macOS / Linux，演示模式）

要求 Python 3.8+（推荐 3.10+），不需要安装任何 pip 包。

Linux / macOS：

```bash
cd demo
bash start.sh
```

Windows PowerShell（或双击 `start.cmd`）：

```powershell
cd demo
.\start.ps1
```

浏览器打开 <http://127.0.0.1:8787>。

> GitHub Pages 只能托管静态文件，不能运行本项目的 `/api/*` 和真实协议；请在本机或服务器上启动 Python 服务。

## 一次启动，多种模式

同一个 Python 服务同时提供多个入口，不需要分别启动：

- `/`：首页，右上角可在“演示模式 / 真实后端”之间切换；
- `/real3`：三份真实文件的三方门限求交；`/real` 是两方各自上传的求交页。
- `/node`：每个节点自己的参与方上传页；支持拖拽、点击选择、直接粘贴，CSV/TSV 可选元素列，页面只返回 `staged_id`。

启动时会自动选择：本地 `MYPSI_BIN` 或 `PSI_REMOTE` / `remote-backend.txt` 中第一个可用的远程真实后端 → 首页默认进真实模式；不可用 → 首页默认演示模式。两种模式始终都能在页面上切换。

Windows 本地没有 Linux ELF 时，把 `remote-backend.example.txt` 复制成 `remote-backend.txt` 并写入 Linux 服务地址，一行一个，按主到备排列（或设置分号分隔的 `PSI_REMOTE`），即可把真实协议请求转发到服务器。主后端连接失败会自动尝试下一个；全部不可达时只影响真实模式，演示模式仍可用，`/real3` 顶部会给出可点击的服务器地址。

如果要让两台 Linux（或导师同一台 Linux 上的两个实例）互为主备，见 `BACKENDS.md`：每台 Windows 按“自己优先”写两行，页面会显示主/备状态点，主实例没启动时自动切到备用。需要真实跨机通信时，按 `DISTRIBUTED.md` 配置三个角色和节点代理。

## 真实数据（三方，`/real3`）

打开 `http://<服务器>:8787/real3`，或从首页右上角「真实数据（三方文件）→」进入。它与首页由同一个服务进程提供。

- 三方各选一个 `.txt/.csv`，每行一个元素（CSV 请先抽成一列）；A 方是接收方，B/C 是发送方。
- 样例区提供「载入样例并演示通过（k=200）」和「载入样例并演示拒绝（k=400）」：自动下载当前场景 A/B/C = 1,200/1,000/800 行样例（共同 300 条）、设置门限并启动真实三方协议，适合现场一键复现通过/⊥。
- 浏览器本地做 `SHA-256`，取前 16 字节（32 位 hex）后上传；HTTP 请求里没有明文，服务端临时目录也只写哈希（`tempfile.mkdtemp`，跑完即删）。
- 容量按最大集合自动取 `2^N`（N=8..17）；门限 k 由页面输入。交集由协议真实计算；广告/拼车场景会把哈希映射回浏览器里的原始元素，医疗/基因场景只显示交集条数与门限结论。
- 未达门限时协议输出 ⊥；页面上的「参考交集」是服务端对三份哈希本地比对的讲解值，不是协议输出。
- API：`POST /api/run`，`{"mode":"file","scenario":"ad","threshold":100,"set_a":"<hex\\n...>","set_b":"...","set_c":"..."}`。

限制与口径：

- 单方 ≤ 1,048,576 条（2^20），超了服务端直接拒绝。
- 参考实验机（含约 2.5s 进程启动）：`2^9≈3.5s`、`2^10≈4s`、`2^11≈14s`、`2^12≈55s`、`2^13≈3.5min`；不同机器需重新实测。
- 低熵数据不要直接用裸 SHA-256：手机号/身份证可被字典攻击；生产要换 OPRF/加盐哈希（论文里的 OPRF 阶段）。
- 三方进程都跑在同一台演示服务器上，这是“协议演示”，不是三方各自持机的真实部署。

## 健康 Agent + 隐私层（`/agent`）

打开 `http://<控制台>:8787/agent`，或从首页右上角「健康 Agent →」进入。它演示“用户提问 → 三方各自密文上传 → 真实 Qin-3 门限 PSI → DS/DE/HC Agent 分析与建议”的完整链路：

- 控制台页面不再提供 A/B/C 文件输入，也没有“无隐私层”开关。控制台只保存三个 `staged_id`、各节点返回的条数/摘要/有效期，以及最终交集计数或 `⊥`。
- **推荐：参与方专属一键链接。** 三方分别打开自己的 `http://<节点>:8788/participant?role=0|1|2&scenario=med`，选文件后点“生成密文并提交到本节点”即可。控制台 `/agent` 的参与方卡会自动给出这个链接；页面只有选文件、提交、下载密文包三个动作，不需要 Python、不需要工具包，也不需要先理解 `staged_id`。CSV/TSV 仍可自动识别列并选择元素列。
- **可选：医疗 Agent 分析字段。** 如果 CSV 表头包含白名单字段，参与方页会列出“医疗 Agent 分析字段”复选框；勾选后这些字段和元素哈希一起放进同一个密文信封。P0 可识别 `sleep_hours/steps/resting_hr/night_wakeups/sex/age`，P1 可识别 `hemoglobin/tsh/diagnosis_code`，P2 可识别 `risk_rule/risk_level/recommended_test/followup_days`。勾选 `cohort` 列的“只分析共同队列”后，节点只聚合 `cohort=shared` 的行；该标记不会离开节点。
- 节点管理员页仍是 `/node?role=0|1|2&scenario=med`，支持拖拽、粘贴和“载入样例并直接上传”。文件只在参与方浏览器内读取并做 SHA-256（截取 128 位），再用该节点 RSA 公钥封装成信封；HTTPS 走 RSA-OAEP-256 + AES-256-CTR + HMAC-SHA256，纯 HTTP 调试走 RSA-OAEP-256 + SHA-256-CTR + HMAC-SHA256。页面只提交密文信封。
- **离线密文包（参与方不打开 Demo）**：参与方可以先只下载节点公钥 `node-pubkey.pem`，在自己的电脑运行 `demo/scripts/participant-upload.cmd`（Windows）或 `participant-upload.sh`（Linux/macOS）生成本地加密的 `envelope-P0.json`，再通过微信/U 盘/邮件交给控制台。控制台在 `/node` 顶部切换到“方式二 · 导入参与方 envelope.json”，选择文件导入；节点解封后只暂存本角色 32-hex 哈希；整个过程参与方不需要打开 Demo 页面，也不需要把明文交给任何人。示例：

  ```powershell
  demo\scripts\participant-upload.cmd --role 0 --file med_A.txt --scenario med ^
    --pubkey-file node-pubkey.pem --offline-output envelope-P0.json
  ```

  ```bash
  python3 demo/scripts/participant_upload.py --role 0 --file med_A.csv --scenario med \
    --column 1 --header --pubkey-file node-pubkey.pem --offline-output envelope-P0.json
  ```

  需要让 Agent 做群体趋势分析时，用结构化上传；节点仍只做本地聚合，控制台只收统计：

  ```bash
  python3 demo/scripts/participant_upload.py --role 0 --file med_A.csv --scenario med \
    --column tag --analysis-template med-auto --scope cohort \
    --node http://<节点>:8788
  ```

  密文包只包含 RSA 信封、角色、条数、摘要和公钥指纹，不包含任何明文元素；控制台和 Demo 服务都不应接触参与方原始文件。参与方有网络时也可以把 `--offline-output` 换成 `--node http://<节点>:8788` 直接提交，效果相同。
  离线 CLI 与节点一样需要 OpenSSL 做 RSA-OAEP；Windows 没装 Git/OpenSSL 时设置 `PSI_OPENSSL=C:\Program Files\Git\usr\bin\openssl.exe`。
- 节点只在内存解封本角色的 32-hex 哈希，并写入 0600 暂存文件；不接收原始标签，不把哈希或信封回传给控制台。页面展示公钥指纹、角色绑定的 AAD 和截断密文 `ct`，便于现场说明“控制台看到的是引用，不是数据”。
- 控制台用 `POST /api/agent/staged` 核对每个 `staged_id` 的角色、场景、条数、摘要和有效期；三个都核对通过后才允许运行。门限 `k` 范围为 `1..三方最小上传条数`。
- 运行后控制台调用分布式 Qin-3：P1/P2 先启动，P0 最后启动并在本节点本地持有交集；控制台只读取交集条数、门限结论和时序，不读取交集哈希、明细或密文信封。未达到门限时只返回 `⊥`。
- PSI 通过后，P0/P1/P2 各自的节点会对本角色白名单字段做本地聚合（均值、分位、比例、交叉计数、相关系数、类别 top-k），小样本类别 `<50` 合并为“其他/已抑制”。控制台 `/agent` 新增 `STEP 03.5 · 三方本地聚合画像` 卡片，只展示这些统计，不展示原始行、患者 ID、哈希或信封；DS Agent 会据此给出睡眠与步数关系、Hb<120 比例、高风险规则占比等群体趋势，而不是只复述交集条数。
- 门限未通过时，协议只返回 `⊥`；三方聚合画像保留在节点侧，`profiles` 为空、`profile_boundary.reason=decision_reject`，控制台和 Agent 都不会收到。
- DS Agent 负责睡眠/活动/心率趋势分析，DE Agent 负责检索医学证据，HC Agent 负责给出可执行建议；三者都只消费隐私层返回的最小聚合结果。
- 页面审计卡片记录参与方上传、授权、计算、输出和撤销；审计只保存在服务进程内存中，重启即清空。P0 可通过本节点 `/node` 页面用 `run_id` 查看本地交集，控制台不会收到这些元素。
- LLM 走 OpenAI 兼容接口。推荐把配置写到 `demo/llm.env`（参考 `demo/llm.env.example`，该文件已被 .gitignore 忽略），服务会自动加载；也可用环境变量 `PSI_AGENT_LLM_BASE_URL`、`PSI_AGENT_LLM_API_KEY`、`PSI_AGENT_LLM_MODEL`、`PSI_AGENT_LLM_MAX_TOKENS`、`PSI_AGENT_LLM_TIMEOUT`。未配置 Key 时自动回退本地规则，页面显示“本地规则回退”。
- 默认模型使用 `gpt-5.4-mini`（同一提示实测约 3–5s）；`deepseek-v4-flash-vision-exp` 在同一任务上实测约 40s，容易让现场误以为 PSI 很慢。响应里的 `timings` 会分别给出聚合画像、PSI、LLM 和总耗时，页面也会显示这四项拆分。
- 实验室服务器出网受限（LYS 全断、new1 仅 HTTP 且被校园认证页劫持）时，运行 `demo/llm-tunnel.cmd` 会在本机启动 `127.0.0.1:18080` 的 CONNECT 代理，并用 SSH 反向隧道把服务器的 LLM 请求转回本机出网；用 `python tools/llm_tunnel.py --status` 查看状态，`--stop` 停止。本机关机或隧道断开时服务器会自动回退本地规则。
- API：`GET /api/node/pubkey`（节点公钥、指纹与可接受信封版本）、`GET /api/node/pubkey.pem`（下载 PEM，供离线 CLI 使用）、`POST /api/node/stage`（只接受 `{role, envelope, scenario, ttl}`，裸 `set/hashes` 返回 400）、`GET /api/node/staged?max_age=300`（最近上传的元数据，不含集合）、`GET /api/node/profile?id=<staged_id>`（节点本地聚合画像，只返回统计）、`POST /api/agent/staged`（只返回角色/条数/摘要/有效期）、`GET /api/agent/staged/live`（控制台自动发现用，只返回元数据）、`POST /api/agent/run`（只接受 `distributed + direct + staged`，拒绝 `envelopes/set_a/raw_demo/mock`）、`POST /api/agent/revoke`、`GET /api/agent/audit?limit=20`。
- 节点需要 `openssl` 做 RSA-OAEP 解封：Linux 用 `/usr/bin/openssl`；Windows 会自动查找 Git/OpenSSL 自带路径，找不到时设置 `PSI_OPENSSL=C:\Program Files\Git\usr\bin\openssl.exe`。缺失时 `/api/node/pubkey` 返回 503。
- 口径：当前实现是半诚实模型下的 Qin-3 概率门限 PSI 演示，输入令牌是 `SHA-256(元素)` 截断，不是 OPRF，不能宣称可抵抗低熵标签字典攻击，也不是零知识 PSI。医疗/基因只使用合成数据。

回归脚本：

```bash
python work/test_agent_api.py
python work/test_participant_upload.py
node work/test_agent_ui.js
```

`test_agent_api.py` 会自起一个临时节点服务，用真实 `/api/node/stage` 接收三份密文信封，只把 PSI 执行器替换成确定性桩，验证角色/场景绑定、裸集合拒绝、控制台无数据字段、旧版仅哈希上传不释放画像，以及 v3 结构化上传经 `/api/node/profile` 返回聚合统计且不泄露原始 ID/哈希。`test_participant_upload.py` 会验证 CLI 直传、离线 envelope 生成、节点导入、staged 元数据，以及 `--analysis-template med-auto --scope cohort` 的 400 人聚合画像。`test_agent_ui.js` 默认也会自起临时控制台，验证三张参与方卡、密文预览、门限超限提示、聚合画像卡渲染、参与方网页端结构化上传和移动端不溢出；设置 `PSI_BASE` 时改为对已部署环境做只读 UI 检查。

## 组件页与验收证据

打开 `http://<服务器>:8787/component`。页面按组件区分证据，避免把三方数据贴到两方组件上：

- `ptpsi-qin3`（三方概率门限）：`/api/component/evidence` 读取 `demo/data/batch-report.json`，展示 8 组 × 100 条真实分布式回归、门限 accept/reject、物理节点与 P0/P1 同居关系，以及每组运行后的暂存清理状态。
- `blazingfast-psi-2p`（两方 TLS）：`/api/component/evidence?name=blazingfast-psi-2p` 读取 `demo/data/psi2p-tls-report.json`，展示 100×100、交集 50、p2p k=40 通过、relay k=60 输出 ⊥、TLSv1.3 双向证书固定、明文口仅回环、运行后两节点删除暂存。
- 页面同时展示组件版本与变更、输入/输出/参数、超限报错策略、数据生命周期与隐私边界。
- `GET /api/component/package?name=<组件名>` 返回平台接入包（manifest + `ADAPTER.md` + checksums）；`/component` 顶部有“下载接入包 (.zip)”按钮。
- 两组证据分别生成：

```bash
python demo/scripts/batch_test.py --mode direct --control http://127.0.0.1:8787
python demo/scripts/psi2p_tls_check.py --control http://127.0.0.1:8787
python demo/scripts/verify_component.py --control http://127.0.0.1:8787
```

`verify_component.py` 会一次核对组件列表、两份证据、未知组件 404 和两个接入包内容，全部通过时退出码为 0。

> 三方 Qin-3 节点间当前传的是 128-bit 哈希份额/协议消息，演示环境未额外套 TLS；生产部署建议在节点间加 mTLS 或 VPN 隧道。两方 BlazingFastPSI 已启用 TLS 1.2+ 双向证书固定。

## 在 IDEA 里运行

直接用 IDEA 打开项目根目录（带 `PSI-Demo.iml` 的目录）。仓库不会提交 `.idea/`：

- Windows：运行配置选 **PSI Demo Server (Windows - Demo)**，或直接执行 `.\demo\start.ps1`。是否使用真实后端由本地 `demo/remote-backend.txt` / `PSI_REMOTE` 决定。
- Linux：选 **PSI Demo Server (Linux - Real A 8787)** 或 **PSI Demo Server (Linux - Real B 8788)**；A 用协议 1212/1213，B 用 1332/1333，可同时运行。
- 如果 IDEA 没立刻显示配置，执行一次 **File → Reload from Disk**，或重启 IDEA。
- 运行后打开 <http://127.0.0.1:8787>；服务器上则打开 `http://<服务器IP>:8787`。

### 在 IDEA 里接真实后端

Windows 本地 IDEA 不能直接执行服务器上的 Linux ELF。`MYPSI_BIN` 指向 Linux 路径只会在 Linux 上生效；Windows 上要把路径写成本地 `.exe` 也不成立，因为当前后端是 ELF。

替代方案是设置 `PSI_REMOTE`：Windows 服务把 `live` / `file` 请求转发给 Linux 服务器，浏览器仍只访问本地 8787。这样一次启动就能同时演示 mock 和真实数据；远程不可达时自动回退 mock。

推荐用 **IDEA Remote Development / JetBrains Gateway**：

1. IDEA 欢迎页选择 **Remote Development → SSH → New Connection**。
2. 主机填 `<服务器用户>@<服务器IP>`，选择 SSH Key 或密码认证。
3. 打开服务器上的项目目录，例如 `/path/to/psidemo`。
4. 选择运行配置 **PSI Demo Server (Linux - Real A 8787)**（或 B 8788），点绿色三角。
5. 打开 `http://<服务器IP>:8787/real3`。

Linux 运行配置 A 为：

```text
工作目录：<服务器项目>/demo
解释器：  /usr/bin/python3
命令：    python3 server/app.py --host 0.0.0.0 --port 8787
MYPSI_BIN=/path/to/myPSI-frontend-patched
MYPSI_PATCHED=1
MYPSI_LD_LIBRARY_PATH=/path/to/relic/build-linux/lib
MYPSI_PORT_BASE=1200
MYPSI_TIMEOUT=300
```

配置 B 只把端口改成 `8788` / `MYPSI_PORT_BASE=1320`。两个配置可以一起启动，各自跑真实任务不会抢端口；同一配置内仍然串行。

如果只想在 Windows 本地改代码、远程服务器保持运行，也可以把 IDEA 只作为编辑器和 SSH 终端。Windows 的 `PSI Demo Server (Windows - Demo)` 通过 `PSI_REMOTE` 或 `remote-backend.txt` 桥接真实协议；两者都为空则只跑 mock。

如果拿到的是 `PSI-Demo-*-custom-input.zip` 交付包（里面没有 `.idea`），
按上面的终端命令 `python server/app.py --port 8787` 启动即可。

运行配置实际执行的是：

```text
python demo/server/app.py --host 127.0.0.1 --port 8787
```

工作目录固定为 `demo/`，所以 `from scenarios import ...` 和静态文件路径都能正常解析。

## 现场自检（10 秒）

页面右下角点“部署自检”，或直接请求：

```bash
curl -s http://127.0.0.1:8787/api/selfcheck | python3 -m json.tool
```

- `overall: ok`：全部就绪。
- `overall: warn`：可以演示，但通常是“没配真实后端”或“没生成 bench.json”。
- `overall: fail`：有阻断项（前端文件缺失、Python 太旧、二进制不可执行），先修再上台。
- 自检里会列出 `http://<服务器IP>:8787`；用 `--host 0.0.0.0` 启动时启动日志也会打印同样地址。

Windows 上如果 `python` 指向 3.7，推荐直接使用启动脚本，它会自动寻找 Python 3.8+：

```powershell
cd demo
.\start.ps1
```

## 0. 先准备依赖（只需一次）

`myPSI-Qin-3/CMakeLists.txt` 要求同级目录有 `libOTe`：

```bash
bash demo/scripts/setup_deps_linux.sh --psi /path/to/myPSI-Qin-3
```

脚本会 clone **v1.6.0**（最新版 API 已变，编不过 2023 年的代码）、编译 libOTe，并把源码软链到 `~/psi/myPSI-Qin-3`。
## 接真实后端（Linux）

一条命令搞定（编译 → 基线 → 打补丁 → 重编 → 450/550 翻转 → 实测）：

```bash
cd demo
bash scripts/bootstrap_linux.sh --src /path/to/myPSI-Qin-3 --bench
# 如需改规模：--bench-sizes 10,11,12 --bench-k 512 --bench-common 512
```

下面是不用脚本时的手工步骤。

前提：Linux 上已经能跑 `myPSI-Qin-3/bin/frontend`（注意：这个文件是 ELF，不是 Windows PE；Windows 直接双击会报“版本不兼容”）。

```bash
cd demo
export MYPSI_BIN=/path/to/myPSI-Qin-3/bin/frontend
# 如果二进制依赖的 .so 不在系统默认路径：
export MYPSI_LD_LIBRARY_PATH=/path/to/relic/build-linux/lib:/path/to/myPSI-Qin-3/lib:/path/to/libOTe/out/build/linux
export MYPSI_TIMEOUT=180
python3 server/app.py --host 0.0.0.0 --port 8787
```

浏览器打开 `http://<服务器IP>:8787`，在“参数”页切到“真实后端”。

> 现场实测（优化后的单线程协议）：`2^12 / k=369` 约 2.2–2.4s（端到端约 4.5–5s），`2^16 / k=512` 约 18s，`2^18 / k=512` 约 105s。优化点：快速多点插值、`XHalfGCD` 半 GCD、快速多点验证、发送方快速份额生成。`2^20` 仍只作为论文口径展示；当前 Qin-3 三方实现不是论文的 2-party GS 协议。

> 论文 GS 阶段可单独复现：服务器上运行官方 `gs.cpp`（`N=2^20`、`Round=8000`、32 线程），本机实测约 2.1s；论文 pSize-Test 为 7.02s，完整 pTPSI 为 7.36s。页面“跑官方 GS 2^20”按钮调用 `/api/paper-bench`，会明确标注“仅 GS 阶段，不含 F-count/SPDZ 与 PSI”。

> 后端默认使用 `localhost:1212/1213`，可用 `MYPSI_PORT_BASE` 改基址（例如 1320 → 1332/1333）。**同一个 Demo 实例内一次只能跑一个真实任务**，服务端已有串行锁；不同实例只要 `PORT` 和 `MYPSI_PORT_BASE` 不同就可以并发。Qin-3 必须同时起两个发送方（角色 1/2），少一个接收方就会卡在 `client socket connect error`；Demo 后端已经自动按三进程编排。

## 与论文 Table IV/V 的数据对齐（N=3, t=0.6n）

论文实验条件：Intel Xeon E5-2630 v4 @ 2.2GHz、128GB、LAN 1000Mbps、N=3、t=0.6n。本机是**同型号 CPU** 的 32 vCPU VMware 虚拟机、125GB、localhost，因此时间可以直接对照。

| 集合规模 n | 论文 Table IV（LAN） | 本机墙钟 | 本机 C++ `总时间` | 本机通信 |
| --- | --- | --- | --- | --- |
| 1024 | 2.15s | 1.72s | 1.53s | 33.6 MB |
| 2048 | 7.10s | 6.31s | 4.80s | 67.2 MB |
| 4096 | 27.21s | 30.39s | 19.70s | 134.4 MB |

- 墙钟是 `/usr/bin/time` 的真实等待；`总时间` 是二进制 stdout 的值（代码用 `clock()`，更接近 CPU 时间）。论文表未说明计时口径，两个都给，避免拿不同口径硬比。
- 三次都是热运行。服务刚启动后的第一次会因接收方重连（`client socket connect error`）偏慢，可能多 5–15s；演示前建议先空跑一次热身。
- 通信量按论文 Fig. 14 的 N=3 线读约为 31 / 62.5 / 125 MB，本机分别高约 7–8%，与 `O(Nnλ)` 的线性关系一致。论文正文的精确点是 N=10、n=1024、125 MB；本机 N=3、n=1024 为 33.6 MB，按 N 线性外推到 N=10 约 112 MB，低约 10%。
- 截图里的 `n=4096, k=424, 38.20s` **不是**论文的 `t=0.6n` 配置（t=424≈0.10n），而且是冷运行；热运行墙钟约 28.0s、`总时间` 约 25.0s。要和论文对齐请用 `n=4096, k=2458`。
- 论文 Table VI/VII 是 Improved MP-TPSI、`t=0.2n`，Setup 占 26–860s；当前二进制的离线阶段只有 0.07–0.35s，耗时结构更接近 Table IV/V（MP-TPSI），不要拿 VI/VII 直接对比。
- 这篇论文最大规模到 `n=16384`（N=3, LAN, 415.04s）；页面上的 `2^20 / 7.36s` 是 CCS '23 pTPSI 的口径，不是这篇 IoV 论文的数据。

运行中点“取消（真实终止后端）”会调用 `POST /api/cancel`，服务端直接 kill sender/receiver；不会把进程留在后台占端口。运行失败时错误会停在运行页的红色卡片里，可展开原始错误并截图留档。

## 让“未达到门限”也能真实演示（推荐）

现有二进制把 `threshold` 同时当作“实际交集大小”和“门限”，所以每次都会“达到门限”。要演示老师最关心的“交集不够就输出 ⊥”，应用补丁把这两个参数拆开：

```bash
cd /path/to/myPSI-Qin-3
git apply /path/to/demo/patches/0001-decouple-common-from-threshold.patch

# 重新编译（二选一）
cmake --build build --config Release -j
# 或按原项目的 build 方式重新 make
```

如果原项目的 `libOTe` 是精简版（例如 MP-SPDZ 自带的 `ENABLE_IKNP=OFF`），
直接 make 会报 `IknpOtExtReceiver was not declared`。用仓库里的脚本重编：

```bash
bash demo/scripts/build_patched_linux.sh \
  --src ~/psi-demo/mypsi-src \
  --libote-src ~/TPSST/MP-SPDZ/deps/libOTe \
  --libote-prefix ~/psi-demo/libote-install
```

脚本做四件事：换一份可移植的 `CMakeLists.txt`（原版硬编码作者机器的
`/usr/local/lib/libgmp.a`）、用 IKNP + SimplestOT + libsodium 重编 libOTe、
编译 myPSI、跑 450/550 双向自检。参考环境（Ubuntu 20.04，gcc-11）：

| 配置 | 结果 | C++ 内部总时间 | 页面整轮 wall |
|---|---|---|---|
| `2^10, k=500, common=450` | `Not reach threshold value` | 1.09s | 3.7s |
| `2^10, k=500, common=550` | `mIntersection's size:550` | 1.73s | 4.3s |

两个坑已经修在脚本里：

- libOTe 的 `Acceptor::stop()` 在连接没握手完时每 4 秒轮询、可能永久循环，
  会让每次运行多等 50 秒；脚本把它改成 200ms 非阻塞返回。
- 2021 版 `block` 是类，`prng.get<block>() + i` 需要 `+ toBlock(i)`；
  脚本用 `-include compat/block_u64.h` 补一个 `block + u64` 重载，不改算法源码。

现场别用 `2^14 / k=9000`：实测离线阶段超过 5 分钟仍未结束（k≈n/2 时
多项式次数最大，服务默认 180s 直接超时）。真实后端建议停在
`2^11 / k=100` 或 `2^10 / k=500`；要讲“规模大”，用 `2^16 / k=100`
这种“集合大、门限小”的配置，别把 k 拉满。

补丁只做三件事：

1. `main.cpp` 增加第 5 个参数：`frontend <party> <log2n> <threshold> [common]`。
2. `TPsiMain.h` / `TpsiMain.cpp` 把 `common` 传进生成集合的循环。
3. 生成共同元素用 `common`，门限比较仍用 `threshold`。

验证（开三个终端，先两个 sender，最后 receiver）：

```bash
# 终端 1：实际交集 450 < 门限 500
cd bin && ./frontend 1 10 500 450
# 终端 2：另一个发送方，监听 1213
cd bin && ./frontend 2 10 500 450
# 终端 3
cd bin && ./frontend 0 10 500 450
# 期望 receiver 输出：Not reach threshold value

# 再试 550 > 500
cd bin && ./frontend 1 10 500 550
cd bin && ./frontend 2 10 500 550
cd bin && ./frontend 0 10 500 550
# 期望 receiver 输出：mIntersection's size:...
```

然后重启 Demo 服务：

```bash
export MYPSI_PATCHED=1
```

参数页的“实际交集”滑块会解锁，可以现场演示“门限调高 → 结果翻转”。

## 目录结构

```text
demo/
  server/
    app.py            # 零依赖 HTTP 服务：静态文件 + config/run/progress/cancel/bench/version/selfcheck
    orchestrator.py   # mock 估算 + live 进程编排 + stdout 实时解析 + 取消
    diagnostics.py    # 部署自检：版本、LAN 地址、前端/后端/bench/任务状态
    scenarios.py      # 四个场景的文案、默认参数、业务动作
  web/
    index.html        # 5 屏
    styles.css        # 深色演示主题
    app.js            # 状态机、真实进度轮询、错误卡片、结果导出、性能渲染
  patches/
    0001-decouple-common-from-threshold.patch
    original/         # 补丁前的 3 个文件（便于对照）
    patched/          # 补丁后的 3 个文件
  data/
    generate.py       # 合成数据生成器（CSV/JSON，后续接文件输入用）
```

## API

```http
GET  /api/config
GET  /api/health
GET  /api/version     # 版本、启动时间、Python/系统、可访问 URL、前端资源时间
GET  /api/selfcheck   # 现场自检：前端/后端/bench/数据目录/任务状态
GET  /api/progress    # live 任务快照：{active, stage, message, elapsed, run_id}
POST /api/run
POST /api/cancel      # kill 当前 live 的 sender/receiver
GET  /api/bench       # 读 data/bench.json（本机实测）
```

`POST /api/run` 请求（`parties` 目前只接受 2；`n_log` 范围 10..20）：

```json
{
  "scenario": "ad",
  "data_mode": "generated",
  "n_log": 20,
  "threshold": 8000,
  "common": 12345,
  "parties": 2,
  "mode": "mock"
}
```

手动输入模式（只支持 `mode: "mock"`；每方最多 200 条、单条最多 64 字符）：

```json
{
  "scenario": "ad",
  "data_mode": "custom",
  "set_a": ["u1", "u2", "u3", "u4"],
  "set_b": ["u3", "u4", "u5"],
  "threshold": 2,
  "parties": 2,
  "mode": "mock"
}
```

手动模式的响应会额外返回 `size_a`、`size_b`、`actual_intersection`、`intersection_preview`（前 20 条交集），并把耗时记为本地求交实测值、`comm_mb` 记为 0、`security` 记为 `demo-only`。它不会启动 C++ 协议。

响应（节选）：

```json
{
  "decision": "accept",
  "intersection_size": 12345,
  "metrics": {"total_s": 7.95, "online_s": 7.36, "comm_mb": 28.8},
  "stages": [{"id": "encode", "ms": 266}],
  "source": "演示模拟（时间锚定 CCS'23 论文表 7.7）"
}
```

## 本机实测数据（性能页）

`bootstrap_linux.sh --bench` 默认串行跑 `2^10 / 2^11 / 2^12`（每档单次，`k=512, common=512`），并把结果原子写入 `demo/data/bench.json`；可用 `--bench-sizes`、`--bench-k`、`--bench-common`、`--bench-timeout` 覆盖。字段形如：

```json
{
  "generated_at": "2026-11-09T10:30:00+0800",
  "host": "lab-server", "os": "Linux-...", "kernel": "6.8.0",
  "nproc": 32, "mem_gb": 128.0,
  "benchmark": {"mode": "serial", "runs_per_size": 1, "sizes": [10, 11, 12], "k": 512, "common": 512},
  "cases": [{"n": 10, "k": 512, "wall_s": 4.1, "total_s": 1.9, "comm_mb": 0.8, "intersection": 512, "accepted": true}]
}
```

口径：本机串行、单次实测，包含进程启动开销；不要与论文 `2^20 / 7.36s`（32 线程 LAN）混说。服务运行中重新生成该文件后，刷新性能页即可看到绿色“本机实测”柱和表格行；没有文件时页面显示“尚无本机实测”，柱状图只有论文数字。

### 论文 GS 阶段基准（2^20）

性能页右上角“跑官方 GS 2^20”调用 `GET /api/paper-bench`，在服务器上执行官方 `gs.cpp`（`N=2^20`、`Round=8000`、32 线程），返回：

```json
{"available": true, "gs_s": 2.08, "n": 1048576, "rounds": 8000, "threads": 32,
 "paper_gs_test_s": 7.02, "paper_total_s": 7.36,
 "scope": "仅 GS 阶段；完整 pTPSI 还需 F-count/SPDZ 与 PSI"}
```

该数字是 **GS 阶段**，不是完整 pTPSI；完整 7.36s 还需要 2^20 F-count 优化管线和 OPRF PSI。二进制默认在 `~/psi-demo/paper-gs/gs20`，可用 `PAPER_GS_BIN` 覆盖。

### 论文完整路径状态（GS / F-count / PSI）

性能页新增“完整 2^20 pTPSI 还差什么”卡片，调用：

- `GET /api/paper-path`：只查状态，不跑重任务；
- `GET /api/paper-path?stage=gs` 或 `POST /api/paper-path/run {"stage":"gs"}`：跑一次官方 GS；
- `POST /api/paper-path/run {"stage":"fcount","rounds":12,"target":10}`：跑一次 MP-SPDZ F-count；
- `POST /api/paper-path/run {"stage":"psi","n":1048576,"threads":32}`：跑一次两方精确 PSI；
- `POST /api/paper-path/run {"stage":"all"}`：依次跑 GS、F-count 和 PSI；
- Windows 本地服务配置了 `PSI_REMOTE` 时，这些请求会自动转发到 Linux 服务器；只想验证本机路径时设置 `PSI_REMOTE_DISABLE=1`。
  本机若已有 GS/PSI 二进制，则优先本机运行，不再转发。

页面会把三个阶段分开标注：`GS`（可实测）、`F∩-count`（官方 `F-count-SPDZ.mpc` 的变长桶/index 适配电路，或外部优化 runner）、`PSI`（两方精确 PSI 在线阶段，可实测交集基数）。只有三阶段都 `measured` 才可能出现 `local_total_s`；否则显示“未打通”，不会把 2.3s 和 1.6s 相加冒充 7.36s。详细接入步骤见 `demo/PAPER_PATH.md`。

### 门限 k 怎么读（GS 的保证区与模糊区）

`/real` 里的 `k` 是论文里的 `T`，不是“交集必须 ≥ k 才通过”的硬阈值。按 CCS'23
Theorem 2.6：

- 选 `ℓ` 使 `2^(ℓ-2) ≤ k ≤ 2^(ℓ-1)`，`p = k · 2^-ℓ ∈ [1/4, 1/2]`；
- 重复 `R` 轮，`τ = floor(R · 5p/8)`，命中数 `> τ` 才通过；
- 保证只有两端：`|A∩B| ≥ k` 时高概率通过（误拒 ≤ `e^{-pR/96}`），
  `|A∩B| ≤ k/2` 时高概率只回 `⊥`（误接受 ≤ `e^{-pR/72}`）。

所以 `k/2 < |A∩B| < k` 是**论文允许的模糊区**，通过或 `⊥` 都符合协议。
交集 50 时，`k=70`（区间 35–70）和 `k=75`（区间 37–75）都落在模糊区，
两次运行又各自重新采样挑战、重新上传数据，结果翻转是正常的；想看稳定结果，
取 `k ≤ 交集/2`（稳定通过）或 `k ≥ 2×交集`（稳定拒绝）。

页面上填 `k` 后会实时显示 `ℓ / p / τ`、保证区间、当前轮数下的误判上界和
建议轮数；`GS 重复轮数` 留空时 hash 引擎默认 2000 轮、MPC 默认 200 轮
（MPC 200 轮只验证隐私链路，严格门限请填 800 轮以上）。

### MP-SPDZ F-count 实测

内置电路在 `demo/thirdparty/ptpsi-ccs23/fcount/`。官方原文件
`F-count-SPDZ.mpc` 保留不变；`F-count-SPDZ.runtime.mpc.in` 按它真实的
“P1/P2 私有数组 + 每轮 index 长度 + 桶内求交 + 只公开门限比较位”结构生成
运行时代码，只补上官方原型缺失的 `P2_count` 和每轮桶长度。它适合小规模验证，
**不是论文 2^20 的优化实现**。

```bash
export PAPER_MP_SPDZ_DIR="$HOME/TPSST/MP-SPDZ"
bash demo/scripts/build_mp_spdz_fcount.sh
# 或手动：
make -C "$PAPER_MP_SPDZ_DIR" -j$(nproc) compile.py emulate.x
export PAPER_FCOUNT_PROTOCOL=semi2k   # 服务器没有 semi2k 时才用 emulate
```

电路用 `-R 128` 编译。`emulate.x` 是单进程明文模拟，运行器会把两方桶合并到
`Input-P0-0`；它只验证电路，不含网络。要跑真实两方进程：

```bash
make -C "$PAPER_MP_SPDZ_DIR" -j$(nproc) semi2k-party.x
bash "$PAPER_MP_SPDZ_DIR/Scripts/setup-ssl.sh" 2
export PAPER_FCOUNT_PROTOCOL=semi2k
```

LYS（Ubuntu 18.04）和 new1（Ubuntu 22.04）都已编译/部署好
`semi2k-party.x`，两台互为对方的 alice/bob 时谁当主控都能跑真两方 MPC。
`/real` 的“MPC 执行方式”默认选 `auto` 时会自动使用 `semi2k`；如果换到没有
该二进制的机器，会自动退回 `emulate`，页面的 `scope` 会明确写“单进程、不含
网络”，不会把 emulate 冒充成两方 MPC。

跨发行版搬运 MP-SPDZ 时注意：二进制里带的是编译机的绝对 RUNPATH，运行器
（`run_fcount.py`）会把 `<MP-SPDZ>/local/lib:<MP-SPDZ>` 前置到
`LD_LIBRARY_PATH`。18.04 的 `libssl.so.1.1` / `libboost_system.so.1.65.1`
已随目录放到 `local/lib`，22.04 上无需重编译即可运行。

100×100、200 轮样例实测：`k=40` 通过并返回交集 50，`k=100` 只返回 `⊥`；
`semi2k` 的 F-count 约 0.9–1.7s（含电路编译/启动，不含 GS 网络请求）。

页面按钮“跑 F-count”调用
`POST /api/paper-path/run {"stage":"fcount"}`。样例预期
`expected_count=12`、`target=10`、`compare=true`、`count=null`（官方电路
只公开门限比较位，不公开 count）；失败停在 `failed`，不会回退到论文
`1.62s`。如果服务器已有 2^20 优化管线，把 `PAPER_FCOUNT_RUNNER`
指向它即可，不需要改页面或协议。

### 两方精确 PSI 实测（BlazingFastPSI）

PSI 阶段使用上游 `BlazingFastPSI` 固定提交 `e5eef38457c8df06cadb1988123a2b5976fd5af6`，补丁只增加文件输入和 JSON 输出，不改协议。Linux 上构建：

```bash
bash demo/scripts/build_blazingfast_psi.sh
export PAPER_PSI_ALICE_BIN="$HOME/psi-demo/paper-psi/blazingfast/src/alice"
```

未设置 `PAPER_PSI_ALICE_BIN` 时默认使用上面的路径；也可以用 `PAPER_PSI_RUNNER` 指向自定义运行器。`PAPER_PSI_N` 控制页面按钮默认生成的集合规模（默认 `2^20`，小机器可设 `65536` 做冒烟）。这条路径**只返回交集基数，不返回交集元素**，是两方、精确、半诚实 PSI，不是 Qin-3 三方门限协议；不要把它和 Qin-3 或论文 7.36s 混说。详见 `demo/thirdparty/blazingfast-psi/README.md`。

### 两方双节点（Alice / Bob 各持数据）

`/psi2p` 是两方专用页面：Alice 和 Bob 各自打开自己节点上的 HTTPS 上传页
（Alice `https://59.70.82.96:8443/psi2p/node?role=alice`，Bob `https://59.70.82.129:8444/psi2p/node?role=bob`），
上传后调度台会自动发现并填入双方的 `stage_id`（仍可手填），确认后即可运行；
调度台只保存 `stage_id`、条数、有效期和交集基数。
`/orchestrate` 仍保留为可拖拽编排的查看页；旧版浏览器直传已统一停用，
上传请走 `/psi2p` 的 HTTPS 参与方页面。
Alice/Bob 的上传按钮只请求各自节点，浏览器到节点走 HTTPS，并在浏览器内先用节点公钥做
RSA-OAEP + AES-256-CTR/HMAC-SHA256 信封加密；控制面通过 `trusted.pem` 只取
节点状态和 `stage_id` 元数据，不从浏览器直连节点，也不接触上传内容。传输可选 P2P 直连或盲转发中继
（中继只转发协议字节，`plaintext_inspected=false`）。节点间默认强制 TLS 1.2+：
两端自签证书，执行时互相固定 SHA-256 指纹，Alice 的 PSI 二进制只监听回环，
公网只开 TLS 桥端口；任一端证书不可用会直接报错，不静默降级。控制台的“生成样例”
会让两台节点各自在本地生成 100 条数据，控制面仍只收 `stage_id`。自签证书首次在浏览器
打开会提示“继续访问”，服务端互验不受影响。接口、启动、端口和排错见
`demo/PSI2P_DEPLOY.md`，隐私细节见 `demo/PRIVACY.md`。这条路径只返回交集基数，
不返回交集元素，也没有门限。
### 两方精确 PSI 论文对标（Blazing Fast PSI）

性能页另有一张只读的橙色参考卡，数据来自论文 `Blazing Fast PSI from Improved OKVS and Subfield VOLE`：

- `2^20` fast 变体在线时间：`0.37s`（单线程）/ `0.16s`（4 线程）；
- 通信量：`251n bit`（fast）/ `157n bit`（low-comm）；`157n` 的耗时高于 fast，不能和 `0.16s` 组合阅读；
- 论文环境：i7-9750H、16GB、LAN、λ=40、κ=128。

这张卡只作**论文口径**对标：它是两方精确 PSI，没有门限 `k`，也不是本机实测，不能替换 Qin-3 三方概率门限后端，不能和本页 Qin-3 实测混比。

## 现场演示的 3 分钟脚本

1. **0:00-0:30** 首页：两边都有名单，但不能互看；广告归因 / 拼车怎么合作？
2. **0:30-0:50** 参数：A 方 100 万、B 方 100 万、门限 8,000；说明这是论文口径，本机实测会单独标注。
3. **0:50-1:50** 运行：live 模式五步跟着后端真实阶段亮；强调“原始数据不出域”，需要时点取消验证进程真的停了。
4. **1:50-2:20** 结果：12,345 ≥ 8,000 → 输出；点“改门限重跑”把门限调高 → 变成 ⊥；点“复制结论/导出 JSON”留档。
5. **2:20-2:50** 性能：先讲论文 7.36s（标注论文口径），再切到绿色“本机实测”柱说明本机串行跑的结果。
6. **2:50-3:00** 换场景、未来抗量子、请老师提问。

## 现在还不能做什么

- 当前真实后端有两条：Qin-3 三方门限（角色 0/1/2）和两方 BlazingFastPSI 双节点；5 方、10 方仍是远期目标。
- 默认运营上限是 `2^20`（1,048,576 条/方）；`2^18..2^20` 同时也是论文基准，页面会区分“本机实测”和“论文口径”。
- 真实文件模式已通过 `0002-real-data-input.patch` 支持哈希输入输出；浏览器负责把明文转成 32 位十六进制哈希，单方受 `PSI_MAX_ITEMS` 限制。生产环境要把裸 SHA-256 换成 OPRF/加盐哈希。
- 页面上的“手动输入”只调用 Python 演示后端做集合求交，不代表真实 C++ PSI 已支持任意文件/名单；现场不要把本地求交耗时说成协议耗时。
- 不接真实个人信息；所有数据为合成/演示数据。
