# 医疗 AI 问诊 / 基因匹配：论文调研与可落地 Demo 方案

> 目标：回应老师 2026-11-30 的要求——重点挖掘医疗 AI 问诊隐私保护、基因匹配两类场景的隐私计算痛点，3 天内梳理完整落地流程，先做能跑通、能讲清楚的小 Demo，后续再封装成标准组件。

## 一、先说结论

这两个场景都不适合一上来做“大而全的 AI 医疗平台”，适合先做**隐私求交 + 门限判断**的小闭环：

1. 三方各有一份标签/位点集合，谁也不交出全量数据；
2. 只计算三方共同命中的数量；
3. 数量达到业务门限 k，才进入下一步；否则只输出 `⊥`；
4. 医疗/基因场景页面**只展示交集条数和门限结论**，不展示具体疾病、用药、过敏或位点明细。

这样既能复用现有 Qin-3 三方门限 PSI 和 `/real3` 页面，又能把“AI 问诊/基因匹配”讲成业务故事，不需要先训练模型，也不碰真实患者数据。

## 二、场景 1：医疗 AI 问诊风险核对

### 2.1 真实痛点

- 患者问诊记录、既往病史、用药和过敏记录分散在医院、体检机构、个人健康档案里。
- AI 问诊服务需要知道“这个患者是否命中某类风险规则”，但医院不能把原始病历交给第三方 AI 服务商，患者也不愿上传完整病史。
- 真正需要回答的不是“把病历给我”，而是“患者健康标签、医院病历标签、AI 风险规则三方共同命中的数量是否达到门槛”。
- 如果没达到门槛，AI 服务只应知道“未命中风险规则”，不应拿到具体疾病、用药或过敏记录。

### 2.2 为什么用 PSI/TPSI，而不是同态/联邦学习

- 任务是“找共同命中的风险标签”，不是通用计算，也不是训练模型；PSI 更轻、结果可解释。
- 门限 TPSI 天然适合“够不够 k”的业务判断：达到才进入高风险提示，未达到只返回 `⊥`。
- 同态/MPC 可以用于后续更复杂的规则计算；联邦学习解决的是模型训练，不解决“两家名单求交”。
- 当前 Demo 的定位是 AI 问诊前的**数据协作层**，不是诊断模型本身。

### 2.3 三方数据契约

| 角色 | 数据 | 元素格式 | 示例 |
|---|---|---|---|
| A 患者/个人健康档案 | 个人健康标签 | `dx_` / `med_` / `allergy_` + 编码 | `dx_E11_0001` |
| B 医院/电子病历库 | 门诊、用药、过敏记录标签 | 同上 | `med_A10AB04_0001` |
| C AI 问诊服务/规则库 | 风险与禁忌规则 | 同上 | `allergy_PENICILLIN_0001` |

门限语义：**最少共同风险标签数 k**。

### 2.4 Demo 业务流

1. 患者端把自己的健康标签在浏览器本地哈希，只提交哈希。
2. 医院端把病历标签在本地哈希，只提交哈希。
3. AI 问诊服务把风险规则标签在本地哈希，只提交哈希。
4. 三方进入 Qin-3 门限 PSI；只计算三方共同命中数量。
5. 共同数量 ≥ k：AI 问诊提示“高风险，建议线下复诊/避免相关用药”，页面只显示命中条数和规则类别。
6. 共同数量 < k：只显示“未达到风险门限”，不返回具体疾病、用药或过敏记录。

### 2.5 现场演示脚本（30 秒）

> 患者、医院、AI 问诊服务各自有一份标签。患者不想把完整病史给 AI，医院也不能把病历交出去。三方只算“共同命中了多少条风险标签”。达到 k，AI 才提示高风险；没达到，AI 只知道“不够”，拿不到具体病历。

### 2.6 可引用论文

| 优先级 | 论文 | 会议/期刊 | DOI / PMID | 和 Demo 的关系 |
|---|---|---|---|---|
| ★★★ | Privacy-Preserving Patient-Centric Clinical Decision Support System on Naïve Bayesian Classification | IEEE JBHI 2016 | `10.1109/JBHI.2015.2407157` / PMID 26960216 | 患者-centric 临床决策支持，说明“数据不出域也能做辅助判断” |
| ★★★ | PPCD: Privacy-preserving clinical decision with cloud support | PLoS One 2019 | `10.1371/journal.pone.0217349` / PMID 31141561 | 云辅助临床决策，适合讲“医院 + 云服务”的隐私边界 |
| ★★ | New Approach to Privacy-Preserving Clinical Decision Support Systems for HIV Treatment | J Med Syst 2022 | `10.1007/s10916-022-01851-x` / PMID 36261621 | 具体疾病治疗场景的隐私临床决策 |
| ★★ | Privacy-Preserving Multi-Class Support Vector Machine Model on Medical Diagnosis | IEEE JBHI 2022 | `10.1109/JBHI.2022.3157592` / PMID 35259122 | 隐私保护多分类诊断模型，作为后续“模型推理”扩展 |
| ★★ | FedSPL: federated self-paced learning for privacy-preserving disease diagnosis | Brief Bioinform 2022 | `10.1093/bib/bbab498` / PMID 34874995 | 联邦学习路线对照，说明它解决训练、不解决名单求交 |
| ★★ | Privacy-preserving artificial intelligence in healthcare: Techniques and applications | Comput Biol Med 2023 | `10.1016/j.compbiomed.2023.106848` / PMID 37044052 | 医疗隐私 AI 综述，适合做背景引用 |
| ★★★ | Local large language models for privacy-preserving accelerated review of historic echocardiogram reports | JAMIA 2024 | `10.1093/jamia/ocae085` / PMID 38687616 | 本地 LLM 处理病历，和“AI 问诊服务不拿原始病历”直接相关 |
| ★★★ | MediGuard: Protecting Sensitive Healthcare Data with Privacy-Preserving Language Models | IEEE JBHI 2025 | `10.1109/JBHI.2025.3602983` / PMID 40864576 | 隐私保护医疗语言模型，适合作为 AI 问诊的延伸阅读 |
| ★ | Adaptive Compressed-Based Privacy-Preserving Large Language Model for Sensitive Healthcare | IEEE JBHI 2026 | `10.1109/JBHI.2025.3558935` / PMID 40198302 | 隐私医疗 LLM 的新进展，作为远期方向 |

## 三、场景 2：基因位点匹配

### 3.1 真实痛点

- 患者基因数据、医院参考位点库、科研库标注位点三方不能互传全量基因数据。
- 业务需要判断“共同致病/药物代谢位点是否达到科研或辅助诊断门槛”，而不是把全基因组交给某一方。
- 基因数据一旦泄露不可撤销，且可能牵连亲属；所以比普通名单更强调最小披露。
- 当前 Demo 不做全基因组比对、不做变异 calling，只做“脱敏位点集合求交 + 门限”。

### 3.2 三方数据契约

| 角色 | 数据 | 元素格式 | 示例 |
|---|---|---|---|
| A 患者 | 脱敏变异位点 | `locus_rs` + 6 位数字 | `locus_rs123456` |
| B 医院/参考位点库 | 医院参考位点 | 同上 | `locus_rs234567` |
| C 科研库/标注位点库 | 科研标注位点 | 同上 | `locus_rs345678` |

门限语义：**最少共同位点数 k**。

### 3.3 Demo 业务流

1. 患者端只在本地读取脱敏位点并哈希，不上传原始基因数据。
2. 医院端只在本地哈希参考位点，科研库只在本地哈希标注位点。
3. 三方跑 Qin-3 门限 PSI，只得到共同位点数量和是否达到 k。
4. 达到 k：进入科研复核/辅助诊断流程；页面只显示共同位点数和结论。
5. 未达到 k：不输出位点明细，只显示“未达门槛”。

### 3.4 现场演示脚本（30 秒）

> 患者、医院、科研库各自有一份脱敏位点。谁都不把全量基因数据交出去。三方只算共同位点有多少条。达到 k，进入科研复核；没达到，就只返回“不够”。页面不展示具体位点，避免把“能算”变成“能看”。

### 3.5 可引用论文

| 优先级 | 论文 | 会议/期刊 | DOI / PMID | 和 Demo 的关系 |
|---|---|---|---|---|
| ★★★ | Privacy-preserving genomic testing in the clinic: a model using HIV treatment | Genet Med 2016 | `10.1038/gim.2015.167` / PMID 26765343 | 临床基因检测隐私模型，直接对应“医院 + 基因数据” |
| ★★★ | Private queries on encrypted genomic data | BMC Med Genomics 2017 | `10.1186/s12920-017-0276-z` / PMID 28786359 | 加密基因数据私有查询，适合讲“只查所需” |
| ★★ | Secure approximation of edit distance on genomic data | BMC Med Genomics 2017 | `10.1186/s12920-017-0279-9` / PMID 28786362 | 基因序列相似度的安全近似，作为后续“相似度”扩展 |
| ★★★ | Secure genome-wide association analysis using multiparty computation | Nat Biotechnol 2018 | `10.1038/nbt.4108` / PMID 29734293 | MPC 全基因组关联分析，说明多方基因计算的可行性 |
| ★★★ | Secure Similar Patients Query on Encrypted Genomic Data | IEEE JBHI 2019 | `10.1109/JBHI.2018.2881086` / PMID 30442622 | 加密基因数据相似患者查询，和“辅助诊断/科研复核”接近 |
| ★★ | Privately computing set-maximal matches in genomic data | BMC Med Genomics 2020 | `10.1186/s12920-020-0718-x` / PMID 32693838 | 基因集合匹配，和 PSI 思路最接近 |
| ★★ | P2GT: Fine-Grained Genomic Data Access Control With Privacy-Preserving Testing in Cloud Computing | IEEE/ACM TCBB 2022 | `10.1109/TCBB.2021.3063388` / PMID 33656996 | 云端隐私基因检测 + 访问控制 |
| ★★★ | Sequre: a high-performance framework for secure multiparty computation enables biomedical data sharing | Genome Biol 2023 | `10.1186/s13059-022-02841-5` / PMID 36631897 | 高性能 MPC 生物医学数据共享，适合作为性能/工程对照 |
| ★★ | Secure Comparisons of Single Nucleotide Polymorphisms Using Secure Multiparty Computation | JMIR Bioinform Biotechnol 2023 | `10.2196/44700` / PMID 38935952 | SNP 安全比较，直接对应位点级判断 |
| ★★ | Private detection of relatives in forensic genomics using homomorphic encryption | BMC Med Genomics 2024 | `10.1186/s12920-024-02037-9` / PMID 39563334 | 同态加密亲缘检测；Demo 不做法医/亲缘方向，只作技术参考 |
| ★ | NegSPQ: Similar Patient Query Based on Negative Representation of Genomic Data | IEEE TCBB 2025 | `10.1109/TCBBIO.2025.3555268` / PMID 40811371 | 相似患者查询的新表示方法 |
| ★ | A framework for privacy-preserving similarity search of massive multi-party genomic data | Front Plant Sci 2025 | `10.3389/fpls.2025.1684243` / PMID 41415666 | 大规模多方基因相似搜索，作为远期扩展 |
| ★ | NitroGene: privacy-preserving collaborative genomic analysis using AWS nitro enclaves | Bioinform Adv 2026 | `10.1093/bioadv/vbag191` / PMID 42610005 | TEE/云 enclave 路线，作为生产化参考 |

## 四、3 天落地流程

### 第 1 天：场景与数据契约

- 定医疗场景三方字段：`dx_` / `med_` / `allergy_` 标签。
- 定基因场景三方字段：`locus_rs` + 6 位数字。
- 生成合成样例：`med_A/B/C.txt`、`gene_A/B/C.txt`，保持 A 1,200 / B 1,000 / C 800，三方共同 300 条。
- 明确门限：医疗“最少共同风险标签数 k”，基因“最少共同位点数 k”。

### 第 2 天：接入现有 Demo

- `demo/server/scenarios.py` 增加 `med`，升级 `gene` 文案和业务动作。
- 首页场景卡、参数页、结果页自动从 `/api/config` 读取，不新增接口。
- `/real3?scenario=med|gene` 切换三方角色、门限标题和样例文件。
- 医疗/基因设置 `result_granularity=count_only`：服务端不返回交集元素，页面只显示条数与结论。
- 一键样例：`k=200` 通过，`k=400` 输出 `⊥`。

### 第 3 天：演示与汇报

- 在两台机器上跑 `med` 和 `gene` 样例，记录通过/拒绝、耗时和通信量。
- 准备两段 30 秒白话讲法（见 2.5 和 3.4）。
- 汇报时按“论文依据 → 场景痛点 → 三方数据 → 门限语义 → Demo 动作 → 隐私边界 → 后续组件化”讲。
- 明确说：医疗/基因是合成数据演示，不是临床诊断，也不是真实患者数据。

## 五、汇报时必须守住的口径

- 不说“AI 问诊模型已经训练好”；只说“AI 问诊前的风险标签隐私核对”。
- 不说“可以诊断”；只说“辅助诊断/科研复核流程演示”。
- 不说“原始数据绝对安全、零泄漏”；当前是半诚实模型 + 裸哈希演示，生产要换 OPRF/加盐哈希并评估合谋。
- 不说“交集元素也能给业务方”；医疗/基因场景只输出交集条数和门限结论。
- 不说“真实患者数据”；样例全部是合成数据。
- 不把 `2^20 / 7.36s` 说成本机实测；它是 CCS '23 论文口径。
- 不把 Qin-3 说成 CCS '23 原代码；Qin-3 是三方 TPSI 路径，CCS '23 是两方 pTPSI 路径。

## 六、和现有代码的对应关系

| 文件 | 作用 |
|---|---|
| `demo/server/scenarios.py` | 医疗/基因场景的三方角色、元素格式、门限语义、业务动作 |
| `demo/web/app.js` | 首页场景卡、参数页、结果页；医疗场景生成 `dx_/med_/allergy_` 元素 |
| `demo/web/real.js` | `/real3` 场景切换；医疗/基因只显示条数，不映射元素明细 |
| `demo/web/samples/med_*.txt` | 医疗合成样例，A/B/C = 1,200/1,000/800，共同 300 |
| `demo/web/samples/gene_*.txt` | 基因合成样例，A/B/C = 1,200/1,000/800，共同 300 |
| `demo/server/orchestrator.py` | `count_only` 场景不把交集哈希返回给页面 |

## 七、后续组件化方向

1. 把“医疗风险标签求交”和“基因位点求交”分别封装成组件描述：名称、版本、输入输出、门限参数、隐私边界。
2. 组件只暴露 `/api/run` 级别的入参和结果，不把 C++ 进程细节暴露给平台。
3. 多租户/生产化时增加：OPRF、登录鉴权、审计日志、任务隔离、TEE/秘密分享。
4. 性能路线：Qin-3 三方门限继续做真实通信演示；CCS '23 两方 pTPSI 做百万级性能对标；两条证据链分开汇报。

## 八、参考链接

- PubMed：在 `https://pubmed.ncbi.nlm.nih.gov/<PMID>/` 中把 `<PMID>` 换成上表编号。
- CCS '23 pTPSI 代码：`https://github.com/Frankhtu/pTPSI`
- 本项目真实数据入口：`/real3?scenario=med`、`/real3?scenario=gene`
