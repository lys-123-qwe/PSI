# 两方双节点 PSI（BlazingFastPSI）部署与演示

这条路径回答老师的问题：“Alice 和 Bob 各自持有数据，怎么在不把明文给对方的前提下求交？”
它用的是 `BlazingFastPSI`（ACM CCS 2022，固定提交 `e5eef38457c8df06cadb1988123a2b5976fd5af6`）
的两方在线阶段。**它是两方、精确、半诚实 PSI，没有门限 `k`，只输出交集基数**；
不要和 Qin-3 三方概率门限协议、论文 `2^20 / 7.36s` 混在一起讲。

## 0. 数据流（与页面 `DATA FLOW` 面板一致）

1. **本地暂存（未同步）**：Alice、Bob 各自在自己的节点页面选择样本表或上传文件，
   数据只写入本机临时目录；控制面只回收两个 `stage_id`，手里没有集合。
2. **两端同时加密**：执行开始时，两端各自读取本机暂存，在本机完成编码与密码学
   编码（OKVS / VOLE / OT），明文不离开节点。
3. **建立加密通道**：两节点直接建立 TLS 1.2+ 通道，双向校验自签证书指纹；
   中继模式只盲转发 TLS 字节。
4. **只交换密文**：通道里只有协议密文，没有集合、元素或明文哈希；控制面不参与
   数据交换，只轮询状态。
5. **只回结果**：返回交集基数与判定（或 `⊥`），进程退出后两端立即删除暂存。

> 控制台的“生成样例”按钮只向两台节点各发一条“本地生成样例”的指令；
> 两个节点各自生成自己的 100 条数据，控制面只收到两个 `stage_id`，不接触样例内容。
> 因此它仍然遵守“数据不同步”的模型，可以直接用于彩排和现场演示。

## 1. 组成

| 角色 | 默认机器 | 端口 | 职责 |
|---|---|---|---|
| Alice 节点 | LYS `59.70.82.96` | 8787 / **8443(HTTPS)** | 只保存 Alice 集合；监听 PSI 端口（默认 19100） |
| Bob 节点 | new1 `59.70.82.129` | 8788 / **8444(HTTPS)** | 只保存 Bob 集合；连接 Alice 或中继 |
| 控制面 | 浏览器打开的 8787 | 8787 | 只收到 `stage_id`、地址、端口、状态、交集基数 |
| 盲中继（可选） | LYS | 19101 | 只转发 TCP 字节并计数，不解析、不落盘 |

浏览器到节点上传页这一段走 HTTPS，并在浏览器内做信封加密；控制面到节点的探测、`stage_id` 核对和样例指令
也由服务端用 `trusted.pem` 走 HTTPS。控制台本身仍在 `http://59.70.82.96:8787` 提供，
但它不再从浏览器直连节点，也不再接触上传内容。

对应配置：`demo/psi2p-nodes.json`。

## 2. 文件放在哪

两台机器上的 Demo 根目录分别是：

- LYS：`/home/ubuntu/psi-demo/demo`
- new1：`/home/new1/psi-demo/PSI-Backend/demo`

两方二进制：

- LYS：`/home/ubuntu/psi-demo/paper-psi/src/alice`
- new1：`/home/new1/psi-demo/PSI-Backend/demo/bin/alice`

`bob` 不需要单独编译：同一个二进制按 `--role bob` 运行。服务端会通过
`PSI2P_ALICE_BIN`、`PAPER_PSI_ALICE_BIN` 或默认路径（`~/psi-demo/paper-psi/src/alice`、
`<demo>/bin/alice`）自动查找。

## 3. 启动

### LYS（systemd）

```bash
sudo systemctl restart psi-demo
systemctl is-active psi-demo
```

服务内部用 `/usr/bin/python3.8`（LYS 默认 `python3` 是 3.6，不要用）。

### new1（脚本）

```bash
bash /home/new1/psi-demo/PSI-Backend/start-new1-2p.sh
```

脚本内容等价于：

```bash
cd ~/psi-demo/PSI-Backend/demo
export MYPSI_BIN=/home/new1/psi-demo/PSI-Backend/bin/myPSI-frontend-patched
export MYPSI_LD_LIBRARY_PATH=/home/new1/psi-demo/PSI-Backend/lib
export MYPSI_PATCHED=1 MYPSI_PORT_BASE=1320 MYPSI_TIMEOUT=300
export PSI_NODE_NAME=new1 HOST=0.0.0.0 PORT=8788
mkdir -p ../logs
exec python3 server/app.py --host 0.0.0.0 --port 8788 >> ../logs/new1-8788.log 2>&1
```

> 注意：不要用 `pkill -f "server/app.py"` 这种会匹配到自身命令行的写法，
> 会把执行命令的 shell 一起杀掉。用 `pkill -f "[s]erver/app.py"` 或按 PID 杀。

重启后自检：

```bash
python3 -c "import json,urllib.request;d=json.load(urllib.request.urlopen('http://127.0.0.1:8788/api/psi2p'));print(d['binary']['available'],d['binary']['path'])"
```

两台都应输出 `True` 和各自的二进制路径。

### 3.1 HTTPS + 信封加密上传通道（当前部署）

两台节点各自有一张 web 证书，只用于浏览器/控制面到节点的 HTTPS：

- LYS：`demo/state/tls/web.pem`、`web.key`，SAN 含 `59.70.82.96`、`qinly`、`127.0.0.1`；
- new1：`demo/state/tls/web.pem`、`web.key`，SAN 含 `59.70.82.129`、`new1-virtual-machine`、`127.0.0.1`。

每台机器的 `demo/state/tls/trusted.pem` 由“本机 `web.pem` + 对端 `web.pem`”拼成，
控制面用它验证两台节点。systemd 中需要有：

```bash
PSI_TLS_PORT=8443                  # new1 是 8444
PSI_TLS_CERT=<demo>/state/tls/web.pem
PSI_TLS_KEY=<demo>/state/tls/web.key
```

私钥 `web.key` 只留在节点本机，不提交 Git、不放入发布包。可用 `PSI2P_CA_BUNDLE`
指向另一份信任包；没有信任包时 HTTPS 节点请求会直接报错，不会静默退回明文。

浏览器首次打开 `https://59.70.82.96:8443` 或 `https://59.70.82.129:8444` 时，
因为证书是实验室自签的，会显示“不安全”。点“高级” → “继续访问”即可；
这只影响浏览器地址栏提示，不影响服务端之间的双向证书校验。

## 4. 演示方式

### 4.0 两方专用页面（推荐）

`http://59.70.82.96:8787/psi2p` 是两方调度台。两位参与方使用各自的 HTTPS 上传页：

- Alice：`https://59.70.82.96:8443/psi2p/node?role=alice`
- Bob：`https://59.70.82.129:8444/psi2p/node?role=bob`

1. Alice 在自己机器打开 Alice 上传页，提交后拿到 `stage_id`；Bob 打开 Bob 上传页，同样拿到自己的 `stage_id`；首次访问按浏览器提示信任自签证书；
2. 调度台每 2.5 秒向两台节点查询仍在有效期内的上传（默认 30 分钟），发现后自动填入 Alice / Bob 的 `stage_id`，并显示条数、节点和上传时间；手填仍然保留，不会被自动值覆盖；
3. 两个角色都核对通过后，点“开始两方求交”；
4. 两节点直接跑协议，调度台只显示交集基数和各节点状态。

每个 `stage_id` 是单次使用的：协议进程一退出，节点立即删除暂存文件，状态里 `staged_cleared=true`。上传页也有“销毁暂存”按钮，可以手动提前清理。
自动发现接口只返回 `stage_id`、条数、节点和有效期，不返回集合、元素、摘要或信封；
控制台也不会因为发现到 `stage_id` 就自动启动计算，仍需人工确认后运行。

上传内容不是明文：浏览器先从本节点取 `/api/psi2p/node/pubkey`，生成一次性
AES-256 密钥和 HMAC 密钥，正文用 AES-256-CTR 加密并做 HMAC-SHA256，两个密钥用
RSA-OAEP 封装；节点收到密文，校验 HMAC 后才解密，并且只把 32 位哈希写入暂存。
直接 POST `{"text": "..."}` 的明文上传默认返回 400；只有显式设置
`PSI2P_REQUIRE_ENVELOPE=0` 才允许本机调试。

现成的测试数据在 `demo/samples/psi2p/`（小样本 50 交集、手机号 1200 交集、零交集、脏数据、10 万级），
`expected.json` 写明每组的预期交集；重新生成用
`python demo/scripts/generate_psi2p_testdata.py --out <目录>`。

### 4.1 编排页（旧入口）

打开 `http://59.70.82.96:8787/orchestrate`：

> 这个页面仍在，但两份样例都放在同一个浏览器里，只适合单人联调。现场隐私演示请用 4.0 的 `/psi2p`。
> 旧版“浏览器直传”已统一停用：它无法在浏览器内完成信封加密，继续保留会绕过
> “上传必须是密文”的约束。本页只用于查看编排；上传和执行请走 4.0 的 `/psi2p`。

### 4.2 接口（无浏览器）

明文 `text` 上传已被默认拒绝。无浏览器时直接用现成脚本，它会取公钥、做信封加密、
跑完整两方流程：

```bash
python demo/scripts/psi2p_tls_check.py --control http://127.0.0.1:8787
```

如果只想手工发起运行，`stage_id` 仍从上传页或上面的脚本获取：

```bash
# 控制面只拿两个 stage_id 发起运行
curl -s -X POST http://59.70.82.96:8787/api/psi2p/run \
  -H 'Content-Type: application/json' \
  -d '{"alice_url":"https://59.70.82.96:8443","bob_url":"https://59.70.82.129:8444",
       "alice_stage":"<A>","bob_stage":"<B>","transport":"p2p","port":19100,"threads":8}'
```

需要自己构造信封时，复用 `demo/server/upload_crypto.py`：

```python
import sys
sys.path.insert(0, "demo/server")
import upload_crypto

pub = ...  # GET https://<node>:8443/api/psi2p/node/pubkey 的 JSON
envelope = upload_crypto.seal(pub["key"], "100000\n100001\n100002", "alice")
# POST /api/psi2p/node/stage  {"role":"alice","envelope":envelope,"mode":"raw"}
```

`transport` 改成 `relay` 时，加 `"relay_url":"https://59.70.82.96:8443","relay_port":19101`。
返回里的 `relay.bytes_forwarded > 0`、`plaintext_inspected=false`、`payload_logged=false`
就是“中继只转发字节”的证据。

## 5. 功能自检（8 组 × 100 条）

```bash
/usr/bin/python3.8 - <<'PY'
import json, urllib.request
req = urllib.request.Request(
    "http://127.0.0.1:8787/api/psi2p/selftest",
    data=json.dumps({"rounds": 8, "size": 100, "threads": 4}).encode(),
    headers={"Content-Type": "application/json"},
)
d = json.load(urllib.request.urlopen(req, timeout=1200))
print(d["available"], d["passed"], d["rounds"], d["elapsed_s"])
PY
```

2026-11-28 在 LYS 实测：`passed=8/8`，单轮在线约 `0.12–0.15s`，`communication_mb≈64.45`。
这个通信量由协议固定开销/填充决定，**不能**当成“100 条数据只需 64MB”的效率结论；
它只证明组件能反复跑通。百万级性能请引用论文口径或单独压测。

## 5.1 本机实测（2026-11-28，LYS 32 vCPU / 125 GB）

| 场景 | 规模 | 结果 | 时间 | 说明 |
|---|---|---|---|---|
| 单机回环 | 2^20 × 2^20 | 交集 524,288 | 在线阶段 0.162s；进程总耗时 2.22s | 16 线程；`communication_mb=64.45` |
| 双节点 P2P | 2^20 × 2^20 | 交集 524,288 | 协议往返 2.848s；Alice 节点 2.706s、Bob 节点 1.781s | 含哈希、初始化和两机通信 |
| 双节点 P2P | 100 × 100 | 交集 50 | 墙钟 2.34s | 主要花在进程启动和固定开销 |
| 组件自检 | 8 组 × 100 | 8/8 通过 | 单轮 0.12–0.15s | 只证明可重复运行 |

读数时注意：

- `0.162s` 是纯在线阶段；老师如果问“跑一次多久”，答“两节点端到端约 2.8s”。
- 100 条和 100 万条的通信量都是 `64.45 MB`，因为二进制按编译上限 `2^20` 分配桶；
  所以小集合的成绩不能当效率结论，**效率只能看 2^20 那一行**。
- 这些是本机实测，不是论文的 `0.37s / 0.16s`；论文环境是 i7-9750H、6 核、LAN。
- 两方没有门限，`⊥` 的演示仍由 Qin-3 负责。
## 6. 隐私边界（汇报口径）

- Alice 集合只落在 Alice 节点，Bob 集合只落在 Bob 节点；控制面只收到两个 `stage_id`。
- 浏览器到节点上传页走 HTTPS，并在浏览器内做 RSA-OAEP + AES-256-CTR/HMAC-SHA256 信封加密；控制面到节点走 HTTPS + `trusted.pem` 校验；
  `stage_id` 核对和“生成样例”也走服务端代理，浏览器不直连另一台节点。
- 结果只有交集基数；`result_scope = intersection cardinality only`，不支持还原交集元素。
- 中继是盲转发：只看到 PSI 协议字节，`plaintext_inspected=false`、`payload_logged=false`。
- 安全模型是半诚实；节点间 TLS 1.2+ 双向证书指纹固定，上传通道为 HTTPS + 浏览器端信封加密。
  公网生产还应加反向代理、真实 CA 证书、节点令牌（`PSI2P_NODE_TOKEN`）、限流和审计。
- 两方路径没有门限：门限/`⊥` 的叙事由 Qin-3 三方组件负责，两者不要混说。

## 7. 常见错误

| 现象 | 原因 | 处理 |
|---|---|---|
| `两方 PSI 二进制未就绪` | 节点上找不到 `alice` | 放到 `<demo>/bin/alice`，或设 `PSI2P_ALICE_BIN` |
| Alice 启动后立刻失败 | `alice` 缺少运行库 | `ldd <alice>` 检查；设 `LD_LIBRARY_PATH` 指向 `deps/lib` |
| Bob 连不上 | 防火墙 / Alice 端口没开 | 放行 19100（P2P）或 19101（中继） |
| `端口被占用` | 上一次运行没退出 | 换端口，或调 `/api/psi2p/node/cancel` |
| LYS 上 Python 报语法错误 | 用了系统 `python3`（3.6） | 用 `/usr/bin/python3.8` |
| 页面显示“控制面本机未找到两方二进制” | 只是控制面本机不跑协议 | 只要 Alice/Bob 节点 `binary.available=true` 即可演示 |
| 浏览器提示“您的连接不是私密连接” | 实验室自签证书 | 点“高级” → “继续访问”；服务端互验仍会校验 `trusted.pem` |
| `CERTIFICATE_VERIFY_FAILED` | 信任包没合并对端 `web.pem`，或两台时钟偏差过大 | 重做 `trusted.pem`；用 `date -u` 校时后重试 |
| 控制台显示节点不可达，但 HTTPS 浏览器能打开 | 控制面 `trusted.pem` 缺少对端证书 | 把对端 `web.pem` 追加到本机 `trusted.pem` 并重启服务 |
