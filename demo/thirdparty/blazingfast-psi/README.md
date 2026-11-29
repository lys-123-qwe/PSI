# BlazingFastPSI 两方精确 PSI（性能参考路径）

这条路径只回答一个问题：**百万级两方 PSI 的在线阶段到底有多快**。
它不是当前 Demo 的三方门限后端，也不替代 CCS '23 pTPSI 的完整协议。

## 来源与版本

- 上游：`https://github.com/BlazingFastPSI/BlazingFastPSI`
- 固定提交：`e5eef38457c8df06cadb1988123a2b5976fd5af6`
- 协议：两方、精确 PSI、半诚实；在线阶段使用 TTP 预生成的相关随机数。
- 本目录的 `src/alice.cpp` 只做三处工程改动：
  1. 支持 `--input` 读入每行一个 32 位整数（自动去重、`#` 注释）；
  2. 支持 `--json-out` 输出机器可读结果；
  3. 支持 `--threads`、`--host`、`--port` 参数。
- `src/hash.h` 只把两处硬编码的 `NELEMENTS` 循环改成传入的实际元素数，
  这样小规模冒烟测试不会把 2^20 个填充元素塞进哈希表。

## 明确边界

| 项目 | 本路径 | Qin-3 三方后端 |
|---|---|---|
| 参与方 | 2 | 3 |
| 门限 | 无 | 有，`k` |
| 结果 | 交集基数 | 门限比较结果 |
| 安全模型 | 半诚实 | 半诚实/演示 |
| 用途 | 性能对标 | 业务演示 |

本路径**只输出交集基数**，不输出交集元素；不要把它说成“完整 CCS '23 pTPSI”，
也不要把它和 Qin-3 的耗时相加。

## 双节点运行（P2P / 盲中继）

除了单机基准，本目录的 `run_psi.py` 还支持“Alice/Bob 分处两台机器”的真实双节点运行：

- `--role alice`：只读 `--input-a`，监听 `--port`；
- `--role bob`：只读 `--input-b`，连接 `--connect-host:--port`；
- `--transport p2p|relay`：直连或经 `tcp_relay.py` 盲转发；
- `--json-out`：只写本节点结果，Alice 侧给出交集基数。

控制面请走 `demo/server/psi2p.py` 的 `/api/psi2p/*` 接口和 `/orchestrate` 页面；
它只交换 `stage_id`、地址、端口和交集基数，不接触两方集合。
完整部署与排错见 `demo/PSI2P_DEPLOY.md`。
## Linux 构建

```bash
bash demo/scripts/build_blazingfast_psi.sh
```

默认安装到 `~/psi-demo/paper-psi`，二进制为
`~/psi-demo/paper-psi/blazingfast/src/alice`。

依赖：`gcc/g++`（建议 10）、`cmake`、`make`、OpenSSL、GMP、OpenMP。
Debian/Ubuntu：

```bash
sudo apt-get install -y build-essential cmake git libssl-dev libgmp-dev libomp-dev
```

## 手工运行

```bash
python3 demo/thirdparty/blazingfast-psi/run_psi.py \
  --alice ~/psi-demo/paper-psi/blazingfast/src/alice \
  --input-a a.txt --input-b b.txt --threads 32
```

样例（6 个元素、3 个共同元素）：

```bash
python3 demo/thirdparty/blazingfast-psi/run_psi.py \
  --alice ~/psi-demo/paper-psi/blazingfast/src/alice --sample
```

## Demo 服务端接入

```bash
export PAPER_PSI_ALICE_BIN="$HOME/psi-demo/paper-psi/blazingfast/src/alice"
python3 demo/server/app.py --host 0.0.0.0 --port 8787
```

性能页的 `PAPER PATH · 2-PARTY` 卡片会多出 `最终 PSI（两方精确 PSI）` 一行：

- 未构建：`unavailable`，显示构建提示；
- 已构建但未跑：`available`；
- 点“跑两方 PSI”并真实成功：`measured`，同时显示交集基数和耗时；
- 运行失败：`failed`，显示错误，不回退到任何假数字。

## 结果字段

`run_psi.py` 输出一行 JSON，关键字段：

- `elapsed_s`：Alice 在线阶段累计时间（发送、接收、求交）；
- `wall_s`：Alice 从连接开始到结束的墙钟；
- `runner_wall_s`：包含进程启动的墙钟；
- `intersection`：交集基数；
- `input_a` / `input_b`：去重后的元素数；
- `io_counter_bytes`：双方 `NetIO::counter` 之和（近似通信量）；
- `result_scope`：固定为 `intersection cardinality only`。

## 隐私说明

这是**单机基准运行器**：两个参与方进程和输入文件都在同一台机器上，
由 `paper_psi.py` 临时生成并在结束后删除。它用于测速，不应被描述为
“双方原始数据不出域”的部署方案。真正的两方部署需要双方各自运行
进程、只交换协议消息；当前 Demo 的隐私边界展示针对的是 Qin-3 `/real`
路径，不覆盖这条基准路径。
