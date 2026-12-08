# 医疗 Agent 结构化样例（合成数据）

这三份 CSV 用于演示“元素哈希 + 白名单分析字段一起加密上传，节点本地聚合，控制台只收统计”。

| 文件 | 角色 | 行数 | 分析列 |
|---|---|---:|---|
| `med_A.csv` | P0 患者 / 可穿戴 | 500 | `age/sex/sleep_hours/steps/resting_hr/night_wakeups` |
| `med_B.csv` | P1 医院 / 电子病历 | 500 | `diagnosis_code/hemoglobin/tsh` |
| `med_C.csv` | P2 AI 风险规则 | 500 | `risk_rule/risk_level/recommended_test/followup_days` |

每份 500 行 = 400 行 `cohort=shared` + 100 行 `cohort=local`。

PSI 元素列请选 `tag`（第 1 列）。勾选“只分析共同队列”或 CLI 使用
`--scope cohort` 后，节点只聚合 400 行共同队列，得到：

- 睡眠均值 `6.25h`，睡眠 `<6h` 占 `50%`；
- Hb 均值 `128.75 g/L`，Hb `<120` 占 `25%`；
- TSH `>4.2` 占 `12.5%`，高风险规则占 `75%`。

控制台画像只包含均值、分位、比例、相关系数和类别计数；不包含
`patient_id`、`tag`、元素哈希或原始行。类别计数 `<50` 会被合并为
“其他/已抑制”。

## 上传方式

参与方网页：`/participant?role=0|1|2&scenario=med`，选择对应 CSV，
确认“医疗 Agent 分析字段”，勾选“只分析 cohort=shared 的行”，再提交。

命令行：

```bash
python3 demo/scripts/participant_upload.py --role 0 --file demo/web/samples/agent/med_A.csv \
  --column tag --analysis-template med-auto --scope cohort --node http://<节点>:8788
```

重新生成：

```bash
python3 demo/scripts/generate_agent_samples.py
```
