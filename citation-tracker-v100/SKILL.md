---
name: citation-tracking-discovery
description: 从种子论文追踪参考文献、施引论文、两跳引文路径和有证据的平行工作。用于已有 Crossref、Europe PMC、出版方全文或引文图的科研任务，交付可复核的候选、版本簇和覆盖缺口。
---

# 引文追踪与关联文献发现

1. 阅读平台提供的 `/input/task.md`（如有）和 `/input/case.json`。以实际文件、种子与输出契约为准。全程使用案例留存材料。
2. 先运行脚本，尽早交付结构化结果。路径参数可覆盖默认值。

   ```bash
   cd /app/work
   python3 -B /skills/weekly-skill/scripts/run_case.py
   ```

   默认在 `/app/output` 写 `result.json`、`result.evidence.json` 和 `result.audit.json`。主文件遵守案例契约，独立证据文件保留完整候选、引文边、逐跳路径和覆盖范围。如果案例明确只允许一个交付文件，加 `--result-only`。
3. 先看 `review-queue.json`。核对每个种子的前向与后向状态、材料读取失败、契约缺项和审计阻断。回看最重要的直接引用、两跳链和关联结果的原始证据。提供多份材料时，优先核对缺少解析记录的文件和证据冲突的高排位候选。
4. 如果有契约字段未映射，按原字段定义从 `canonical-result.json` 选择对应值，用 `--contract-map /app/work/contract-map.json` 重跑。映射值可用点分路径，例如 `{"selection_log":"coverage.candidates_omitted"}`，也可用 `{"from":"paths","items":{"origin":"from","destination":"to"}}` 映射数组。用 `--dry-run` 检查材料清单与投影计划。对确实缺证据的值保留明确的缺失原因。
5. 交付前查看 `result.audit.json` 的 `ok` 和阻断项。重跑核验用 `python3 -B /skills/weekly-skill/scripts/run_case.py --verify-delivery`，沿用生成时的自定义映射和输出参数。

## 核对要点

- 引用边的 `from` 是施引论文，`to` 是被引论文。`observed_via` 记录证据来自参考文献表还是施引列表。路径的 `step` 记录从种子出发的走向，`direct` 只适用于一跳。每个方向分别保留最短、证据最强的路径。
- 证据用留存文件路径、JSON Pointer、XML 元素或 PDF 页码和行范围回指。遇到 PDF 拆开的 DOI 时，可以用原页超链接核对完整标识。PDF 无文本页才尝试本机 OCR。
- DOI、唯一站点标识和明示版本关系优先。无标识书目只有在标题、作者和年份支持同一个留存记录时才回连。独立 DOI 需要明确的版本关系才能合并。同版本的冲突保留在 `metadata_conflict_clusters`。
- 关联结果保留共同引用方、共同参考文献或已记录的共享属性。平行工作与单向引文路径分开。候选排序使用路径强度、可核验性和元数据完整度。
- `complete` 适用于已完成的留存语料任务。`partial` 保留没有覆盖的方向、材料解析失败和断边。明确的零条记录与未知覆盖分开。只在材料支持时报告边、语境或版本归属。

本地示例、依赖、结果字段和常见异常见 [README.md](README.md)。算法细节见 [DESIGN.md](DESIGN.md)。样例限用于验证调用。

v100 公开参考版本见 `https://github.com/workeveryday114/-/tree/main/citation-tracker-v100`。
