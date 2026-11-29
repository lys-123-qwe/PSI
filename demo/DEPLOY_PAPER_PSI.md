# 部署两方论文路径（GS / F-count / PSI）

这条路径是性能参考，不是 Qin-3 的替代品。部署完成后，性能页的
`PAPER PATH · 2-PARTY` 会多出一行“最终 PSI（两方精确 PSI）”，只有真实
跑成功才会变成 `已实测`。

## 1. 更新文件

把更新包解压到现有项目根目录（和 `demo/` 同级），覆盖同名文件：

```bash
cd ~/psi-demo/PSI-Backend
tar -xzf PSI-Paper-PSI-Update-20261127.tar.gz
```

至少包含：

- `demo/server/paper_psi.py`（新增）
- `demo/server/paper_fcount.py`（新增）
- `demo/server/paper_path.py`
- `demo/server/app.py`
- `demo/server/remote.py`
- `demo/server/diagnostics.py`
- `demo/web/index.html` / `app.js`
- `demo/scripts/build_blazingfast_psi.sh`（新增）
- `demo/thirdparty/blazingfast-psi/`（新增）
- `demo/thirdparty/ptpsi-ccs23/fcount/`（新增：模板、运行器、样例）

## 2. 构建 BlazingFastPSI

需要 Linux、GCC 10+、cmake、make、OpenSSL、GMP、OpenMP：

```bash
sudo apt-get install -y build-essential cmake git libssl-dev libgmp-dev libomp-dev
bash demo/scripts/build_blazingfast_psi.sh
```

默认源码和二进制在：

```text
~/psi-demo/paper-psi/blazingfast/src/alice
~/psi-demo/paper-psi/blazingfast/src/bob
```

脚本会先跑 6 个元素、3 个共同元素的样例，输出应包含：

```json
{"intersection": 3, "result_scope": "intersection cardinality only", "ok": true}
```

## 3. 启动服务

```bash
export PAPER_PSI_ALICE_BIN="$HOME/psi-demo/paper-psi/blazingfast/src/alice"
# 可选：慢机器放宽超时
export PAPER_PSI_TIMEOUT=900
# 小机器先冒烟，确认页面链路
export PAPER_PSI_N=65536
python3 demo/server/app.py --host 0.0.0.0 --port 8787
```

正式演示 2^20 时去掉 `PAPER_PSI_N`（默认就是 `1048576`），或显式：

```bash
export PAPER_PSI_N=1048576
```

如果 IDEA 里启动服务，把这两个环境变量加到 Run Configuration 的
Environment variables 中；工作目录设为项目根目录或 `demo/` 均可，服务端
按文件位置解析 `thirdparty/blazingfast-psi/run_psi.py`。

## 4. 验证

先查状态：

```bash
curl -s http://127.0.0.1:8787/api/paper-path
```

PSI 行应为 `available`（已构建）或 `measured`（已跑过）。再跑小规模：

```bash
curl -s -X POST http://127.0.0.1:8787/api/paper-path/run \
  -H 'Content-Type: application/json' \
  -d '{"stage":"psi","n":65536,"threads":8}'
```

期望：`intersection=32768`、`expected_intersection=32768`、`matches_expected=true`。
然后跑百万级：

```bash
curl -s -X POST http://127.0.0.1:8787/api/paper-path/run \
  -H 'Content-Type: application/json' \
  -d '{"stage":"psi","n":1048576,"threads":32}'
```

期望：`intersection=524288`，`result_scope="intersection cardinality only"`。

## 4.1 部署 MP-SPDZ F-count

`/real` 的 MPC 引擎现在直接用官方 `F-count-SPDZ.mpc`：

- 官方文件保持原样：`demo/thirdparty/ptpsi-ccs23/F-count-SPDZ.mpc`；
- 适配层 `fcount/F-count-SPDZ.runtime.mpc.in` 只补官方原型缺的
  `P2_count`、每轮桶长度和 `sint` 计数，不改隐私边界；
- 运行器按官方的变长桶 / index 结构生成输入，桶宽度超限直接报错，
  不再静默截断。

内置电路仍是**小规模参数化验证**，不是论文 2^20 的优化实现。先构建
MP-SPDZ 的编译器与两种执行后端：

```bash
export PAPER_MP_SPDZ_DIR="$HOME/TPSST/MP-SPDZ"
bash demo/scripts/build_mp_spdz_fcount.sh
# 或手动：
make -C "$PAPER_MP_SPDZ_DIR" -j$(nproc) compile.py emulate.x semi2k-party.x
```

启动服务：

```bash
export PAPER_MP_SPDZ_DIR="$HOME/TPSST/MP-SPDZ"
export PAPER_FCOUNT_TIMEOUT=300
# 可选：固定协议。不设置时按 auto 处理：有 semi2k 用 semi2k，否则退回 emulate
# export PAPER_FCOUNT_PROTOCOL=semi2k
python3 demo/server/app.py --host 0.0.0.0 --port 8787
```

`GET /api/psi2p/config` 会返回 `mpc.semi2k`、`mpc.emulate`、
`mpc.official_circuit_present` 和 `mpc.protocol_default`；`/real` 页面据此
启用“MPC 执行方式”下拉（`auto / semi2k / emulate`），不可用的协议会自动禁用。

`semi2k` 首次运行前生成两方证书：

```bash
bash "$PAPER_MP_SPDZ_DIR/Scripts/setup-ssl.sh" 2
```

### 跨发行版搬运现成 MP-SPDZ

MP-SPDZ 二进制带的是编译机的绝对 RUNPATH，直接拷贝到另一台机器会报
`libSPDZ.so: cannot open shared object file`。本仓库的运行器会把
`<MP-SPDZ>/local/lib:<MP-SPDZ>` 前置到 `LD_LIBRARY_PATH`，所以只要把整棵
目录搬过去即可；如果目标机缺 18.04 的系统库，把
`libssl.so.1.1`、`libcrypto.so.1.1`、`libboost_system.so.1.65.1` 一并放进
`local/lib`（new1 就是这样从 LYS 复用的，不需要重新编译）。

先跑样例（12 个桶、每个桶最多 8 个元素、共同命中 12 轮）：

```bash
curl -s -X POST http://127.0.0.1:8787/api/paper-path/run \
  -H 'Content-Type: application/json' \
  -d '{"stage":"fcount","rounds":12,"max_set":8,"target":10}'
```

期望：`compare=true`、`expected_count=12`、`count=null`。官方电路只
`reveal` 门限比较位，不公开 count；本地明文预期请用
`run_fcount.py --dry-run`。把 `target` 改成 `13` 应为 `compare=false`。

两种执行模式：

- `emulate.x` 是单进程、只有 P0，运行器把两方桶合并到 `Input-P0-0`，
  只验证电路与计数，不含网络/隐私开销；
- `semi2k` 启动两个进程，分别读取 `Input-P0-0` 和 `Input-P1-0`，才是真两方
  在线执行（含 live preprocessing）。

`/real` 页面请求 `/api/psi2p/run` 时用这两个字段选择引擎：

```json
{"gs_gate": true, "gs_engine": "mpc", "gs_protocol": "auto", "gs_rounds": 200}
```

如果你已经有服务器上的 2^20 优化管线，不需要改代码，把
`PAPER_FCOUNT_RUNNER` 指向它，并让它输出同样的 JSON 字段：

```bash
export PAPER_FCOUNT_RUNNER=/path/to/optimized_fcount_runner.py
```

内置电路的边界必须如实说明：

- `emulate.x` 只证明电路正确，不含网络；它把两方输入合并给 P0；
- `semi2k` 才是两方进程，但仍是小规模电路，且需要 SSL 证书；
- 电路只 `reveal()` 门限比较位，不公开交集计数（与官方
  `F-count-SPDZ.mpc` 一致）；页面上的“明文预期”只是本地讲解值；
- 论文 `1.62s` 是优化管线的参考值，不是本机小规模成绩。

## 5. Windows 本地服务 + Linux 远程后端

Windows 端只改页面和服务端文件，不需要编译 C++。若 `demo/remote-backend.txt`
指向 Linux 服务，且本机没有 GS/PSI 二进制，`/api/paper-path/run` 会自动转发；
本机一旦有二进制则优先本机运行，避免把远程结果误当成本机实测。顺序必须是：

1. 先更新 Linux 服务端并构建 PSI；
2. 重启 Linux 的 8787 服务；
3. 再更新 Windows 端并重启本地服务。

只想验证 Windows 自己的论文路径、不转发时：

```powershell
$env:PSI_REMOTE_DISABLE='1'
python demo/server/app.py --host 127.0.0.1 --port 8787
```

此时 PSI 会显示 `unavailable`，因为 Windows 上没有 Linux 二进制；这是正确行为。

## 6. 回滚

```bash
cp -a demo demo.backup.$(date +%Y%m%d-%H%M%S)
# 恢复旧文件后重启 8787
```

回滚只影响两方论文路径和页面阶段卡片，不影响 Qin-3 `/real3`。

## 7. 不能说的话

- 不能说“完整 CCS '23 pTPSI 7.36s 已复现”；
- 不能说“两方 PSI 就是 Qin-3”；
- 不能说“两方 PSI 返回交集元素”（它只返回交集基数）；
- 不能把 `0.34s` 论文阶段值说成本机实测。
- 不能把内置 MP-SPDZ 小规模 F-count 说成论文 2^20 的 `1.62s`。
