---
name: research-file-ledger
description: 为科研资料库提供单命令确定性落库、元数据出处、去重、版本候选、归档、正文索引与契约投影；自动用候选证据填充 current_version、alias_groups、searches/questions。以 SHA-256 判定重复，同名不同内容绝不覆盖，异常不静默跳过；契约仍有缺口或自检不通过时不报 complete。
whenToUse: 需要对科研资料目录做盘点、入库、去重、版本整理、归档与交付时；需要在没有 Agent 二次决策的情况下一次执行得到契约化结果时。
compatibility: Python 3.9+；核心仅标准库、离线运行；PDF 文本/OCR 可选依赖 pdftotext/tesseract/pdftoppm（缺失则记 no_text）；不需要模型调用或网络。
---

# 科研资料落库与归档（自动执行版）

这是一版**单命令、不等待 Agent 二次决策**的 Skill：确定性文件操作由脚本完成，语义字段直接从 Skill 生成的候选/证据自动投影。适合只能一次执行、或不能要求 Agent 回写 decisions 的 harness。

> 与 Agent 决策版的区别：Agent 版由 Agent 核对证据、写 `decisions.json` 后重跑；本版不生成、不等待 decisions 文件，所以不会把 Agent 的独立判断混入自动结果。代价是别名、问答等语义判断只有候选证据，没有 Agent 复核。

## 运行

```bash
cd /app/work
runner=/skills/weekly-skill/scripts/run_case.py

# 一次执行
python3 -B "$runner"

# 交付前复核
python3 -B "$runner" --verify-delivery
```

入口默认读取 `/input/case.json`，写 `/app/output/result.json`；默认输入目录、输出目录、工作目录可通过参数或 policy/case 指定。进程启动先写 `status=partial` 占位结果，完成后覆盖。

## 自动语义投影

| 输出字段 | 本版来源 | 局限 |
|---|---|---|
| `current_version` | `admin_notes` 中唯一、明确的“当前使用/以…为准”证据 | 没有唯一说明或存在冲突时保留 `null` 并进入 `contract_gaps` |
| `alias_groups` | 同 SHA-256、同 DOI、标题相似等别名候选组 | 是候选分组，未经 Agent 复核 |
| `searches` | 对 case 中查询串的全文检索命中，带 source/line/snippet/matched_terms | 是检索证据，不是人工撰写的检索结论 |
| `questions` | 同上，取自动检索证据 | 不等同于完整问答答案；case 只给 task.md 时可能仍缺 |

结果会写：

- `semantic_mode: "auto-one-shot"`；
- `semantic_warning`：明确提示上述字段未经 Agent 独立语义复核；
- `current_version_candidates`、`alias_candidates`、`admin_notes`、`auto_queries`：保留原始候选与证据；
- 契约仍缺字段时，`status` 不能是 `complete`，并列出 `contract_gaps`。

如果题目要求严格区分“证据”“候选”与“最终答案”，本版会如实标记自动模式；需要 Agent 复核的版本请使用 Agent 决策版。

## 六步硬流程

1. **盘点/哈希**：遍历全部输入，记录深度、字节、权限、来源、未处理项；SHA-256 先算。
2. **落库**：按 policy 建目录树，复制到目标，落库后复核哈希；失败/异常进入未处理清单。
3. **元数据**：每个文件 × 每个字段写出值、来源、定位符、方法、置信度、状态。
4. **去重与版本**：同内容归重复组；有显式版本证据才建立版本链；同名不同内容不覆盖。
5. **归档**：生成清单和归档包，逐成员复核 sha256；不把失败包装成成功。
6. **日志/报告**：记录跳过、失败、恢复；写入 `result.json`、`audit.json` 和契约字段。

## 硬约束

- 不静默跳过：过大、过深、中文名、无权限、损坏、缺依赖都必须进入 `unprocessed`、`errors` 或 `uncertainty`。
- 不同名的同名文件不覆盖；同名冲突只记录和标注，不擅自替代。
- 版本关系必须有显式证据；标题相似度只是候选，不能冒充已确认版本关系或别名。
- 任何失败/自检失败都不得报 `complete`。
- 不调用模型、不写密钥；PDF 文本/OCR 缺失时记录 `no_text`，不编造内容。

## 输入

`/input/case.json` 已识别字段：`case_id`、`input_root`、`materials`、`policy`/`policy_path`、`output_contract`、`searches`/`queries`/`questions`。`task.md` 是题面；脚本只自动处理 case 中显式给出的查询串，不猜自然语言答案。

## 输出

- `result.json`：`case_id`、`status`、`status_reason`、`summary`、`phases`、`inputs`、`output_contract`、`contract_gaps`、`semantic_mode`、`semantic_warning`、`auto_queries`、`current_version`、`alias_groups`、`searches`、`questions`、`self_check`、`audit` 等；
- `migration-table.csv`、`metadata.csv`、`duplicates.csv`、`version-chains.csv`、`version-relations.csv`、`alias-candidates.csv`、`admin-notes.csv`；
- `library/`、`archive/`、`audit.json`、`operation-log.csv`、`tree.txt`、`ARTIFACTS.txt`；
- `library.sqlite` 与 `work/fulltext/`（可用时）。
