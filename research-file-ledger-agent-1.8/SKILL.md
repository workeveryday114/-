---
name: research-file-ledger
description: 为科研资料库提供确定性落库、元数据出处、去重、版本候选、归档、正文索引与引用校验；语义字段提供带引用的 decisions.review.json 供 Agent 复核和覆盖，未确认时使用证据兜底。以 SHA-256 判定重复，同名不同内容绝不覆盖，异常不静默跳过；契约仍有缺口或自检不通过时不报 complete。
whenToUse: 需要对科研资料目录做盘点、入库、去重、版本整理、归档与交付时；需要让 Agent 基于真实文件证据复核当前稿、别名、检索/问答，并留下可覆盖记录时。
compatibility: Python 3.9+；核心仅标准库、离线运行；PDF 文本/OCR 可选依赖 pdftotext/tesseract/pdftoppm（缺失则记 no_text）；不需要模型调用或网络。
---

# 科研资料落库与归档（Agent 复核简化版）

目标是**真的把文件按约定落库，并留下可复核的记录**。本版把 Agent 交接压缩成一个文件：

- `/app/work/decisions.review.json`：Skill 生成的、带引用的当前稿/别名/检索候选；
- Agent 核对/修改后，把 `agent_confirmed` 改为 `true` 并重跑，或另存 `/app/work/decisions.json`；
- **没有 Agent 确认时，Skill 仍会用证据候选兜底**，结果标明 `semantic_mode=evidence-fallback`，不会冒充已复核。

不再生成 `agent-brief.json`、空模板或单独的 draft 文件。

## 运行

```bash
cd /app/work
runner=/skills/weekly-skill/scripts/run_case.py

# 一次执行（同时生成 review 文件）
python3 -B "$runner"

# 可选：Agent 复核后设置 agent_confirmed=true，再重跑
# python3 -B /skills/weekly-skill/scripts/library_index.py /app/output "关键词" --content
# python3 -B "$runner"

# 交付前复核
python3 -B "$runner" --verify-delivery
```

## Agent 优先与证据兜底

| 字段 | 没有 Agent 确认 | Agent 确认 review / decisions |
|---|---|---|
| `current_version` | 取唯一管理说明当前稿 | 采用通过引用核验的 Agent 值 |
| `alias_groups` | 取别名候选组 | 采用 Agent 覆盖 |
| `searches` | 取自动检索证据 | 采用 Agent 覆盖 |
| `questions` | 取自动检索证据 | 采用 Agent 覆盖 |

- 未确认时：`semantic_mode="evidence-fallback"`，`semantic_warning` 说明语义字段来自证据候选；
- 确认后：通过引用核验的字段进契约，`semantic_mode="agent-confirmed"`；未覆盖的字段仍保留证据兜底；
- 决策无效或被拒绝时，该条不采用、列入 `uncertainty`，结果不会伪装成已确认；
- 引用必须能在源文本或生成表中核验；`current` 的值路径必须出现在引用原文中。

## `decisions.review.json`

```json
{
  "case_id": "案例标识",
  "agent_confirmed": false,
  "decisions": [
    {
      "id": "current_version",
      "kind": "current",
      "value": "资料/正文_v2.txt",
      "citations": [
        {"path": "交接说明.md", "line": 2, "text": "当前使用 资料/正文_v2.txt。"}
      ],
      "note": "证据候选；Agent 核对后可确认或覆盖"
    }
  ]
}
```

- `id` 应与 `output_contract` 字段同名；也可用于内部判断。
- `kind`：`answer` / `current` / `alias` / `search` / `review`。
- `citations` 至少一条；路径可以是源相对路径、正文缓存或 `output/` 下的生成表。
- 只需核对/修改本文件，并把 `agent_confirmed` 改为 `true`；也可另存为 `decisions.json`。

## 输入

`/input/case.json` 的已识别字段：`case_id`、`input_root`、`materials`、`policy`/`policy_path`、`output_contract`、`searches`/`queries`/`questions`。`task.md` 是题面；脚本只处理 case 中显式给出的查询串，不猜自然语言答案。

## 六步硬流程

1. **盘点/哈希**：遍历全部输入，记录深度、权限、来源、未处理项；先算 SHA-256。
2. **落库**：按 policy 建目录树、复制、落库后复核哈希；失败/异常进入未处理清单。
3. **元数据**：每个文件 × 每个字段写值、来源、定位符、方法、置信度、状态。
4. **去重与版本**：同内容归重复组；有显式版本证据才建版本链；同名不同内容不覆盖。
5. **归档**：生成清单和归档包，逐成员复核 sha256；不把失败包装成成功。
6. **日志/报告**：记录跳过、失败、恢复；写 `result.json`、`audit.json` 和契约字段。

## 硬约束

- 不静默跳过：过大、过深、中文名、无权限、损坏、缺依赖进入 `unprocessed`、`errors` 或 `uncertainty`。
- 同名不同内容不覆盖；同名冲突只记录并标注。
- 版本关系必须有显式证据；标题相似度只是候选。
- 任何失败/自检失败都不得报 `complete`；证据兜底不等于 Agent 已确认。
- 不调用模型、不写密钥；PDF 文本/OCR 缺失时记 `no_text`，不编造内容。

## 输出

`result.json`：`case_id`、`status`、`status_reason`、`summary`、`phases`、`inputs`、`output_contract`、`contract_gaps`、`semantic_mode`、`semantic_warning`、`agent_review`、`agent_decisions`、`auto_queries`、`current_version`、`alias_groups`、`searches`、`questions`、`self_check`、`audit` 等；另生成 `migration-table.csv`、`metadata.csv`、`duplicates.csv`、`version-chains.csv`、`version-relations.csv`、`alias-candidates.csv`、`admin-notes.csv`、`library/`、`archive/`、`audit.json`、`operation-log.csv`、`tree.txt`、`ARTIFACTS.txt`、`library.sqlite` 与 `work/fulltext/`（可用时）。
