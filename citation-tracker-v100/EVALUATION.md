# 评分维度对照与证据

本文件把实现和可复核证据对应到题面五个评分维度。它是自评材料，不是平台分数；正式分数以平台固定案例为准。

## 实际效果（40）

| 评分点 | 证据 |
|---|---|
| 任务完成度 | 39 个单测；20 个模拟案例；35 条公开真实抽查；多类留存材料（Crossref/EPMC、JATS、PubMed/BioC、HTML、PDF） |
| 结果正确性 | 引用方向 `from cites to`；单调路径；版本/身份合并有 DOI/accession/显式关系；不按标题单独合并 |
| 结果完整性 | LIGO 直接路径目标漏失 0；PRISMA BioC 已解析；ACL 三份抽查全过；PubMed/EPMC 窗口显式 |
| 可核验性 | 每条边 path + locator + evidence + confidence；路径逐跳带 source/locator/evidence；`evidence-audit.json` |

公开回放关键指标（详见 `REAL-CASES.md`）：

```text
LIGO      416 edges, 155 paths, 156 candidates, 10/10, partial
ACL       143 edges,  52 paths,  78 candidates,  3/3, complete
PRISMA    140 edges,  70 paths,  71 candidates,  3/3, complete
AlphaFold 101 edges,  85 paths,  85 candidates,  6/6, partial
JATS       84 edges,  84 paths,  84 candidates,  5/5, complete
PLOS HTML  30 edges,  30 paths,  30 candidates,  4/4, complete
arXiv      67 edges,  67 paths,  67 candidates,  4/4, complete
```

## 使用增益（25）

| 评分点 | 证据 |
|---|---|
| 质量增益 | LIGO 修复 15 个直接路径目标漏失；ACL 由 0/3 到 3/3；PRISMA 由 1/3 到 3/3；新增 BioC/JATS/HTML 解析 |
| 效率增益 | ACL 同一批四份 PDF 从超过 7 分 40 秒到约 1 秒；本机真实回放均在 2 秒内 |
| 增益可验证 | `REAL-CASES.md` 给出原始来源、材料范围、抽查项和复跑命令；回放材料保留在 `real-replay/` |

这些是公开留存语料上的可复核差异，不是官方对照实验或统计结论。

## 创新增益（15）

- **方向感知的单调路径**：`reference_chain` 与 `citation_chain` 分开，混合方向只进 related；
- **跨库身份规则**：DOI → 唯一 PMID/PMCID/arXiv/OpenAlex → 显式版本关系 → 精确标题/作者/年份；
- **可解释路径**：每跳保留方向和来源，二跳不冒充直接引用；
- **覆盖协议**：保留窗口、部分窗口、superseded 窗口、断边、缺口和停止理由；
- **审计降噪**：related basis 使用原始字段值；大团队/直接邻居重复关系不进入边表。

## 可靠体验（10）

- 39 个离线单测，无网络、无模型调用；
- 20 个模拟案例；35 条公开真实抽查；
- 所有当前回放 audit blocking = 0，warning 也降为 0；
- 失败态区分 `partial` / `empty` / `error`，保留 `case_id` 和缺口；
- PDF 无文本层才 OCR；OCR 后端缺失时明确 `ocr_unavailable`；
- `review-queue.json`、`canonical-result.json`、`evidence-audit.json` 便于人工复核。

## 生态贡献（10）

- `README.md`：输入、输出、方法、限制、运行、自查；
- `DESIGN.md`：数据模型、算法、失败处理、测试；
- `SIMULATED-CASES.md` / `REAL-CASES.md`：20 个合成案例 + 公开真实回放；
- `CHANGELOG.md`：分数与修复历史；
- `GITHUB_URL.txt` + 公开只读仓库：`https://github.com/workeveryday114/-/tree/main/citation-tracker-v100`；
- 可复用的单文件脚本结构与确定性输出。

## 边界

- 不覆盖实时联网检索；只消费留存材料；
- 不提供全文语义阅读/情感分析；
- 公开回放抽查不等于官方 precision/recall；
- 正式平台分数尚未验证，不能用本文件替代。
