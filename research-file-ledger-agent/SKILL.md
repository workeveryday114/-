---
name: research-file-ledger
description: 为科研资料库提供确定性落库、元数据出处、去重、版本候选、归档、正文索引与引用校验；语义判断（当前稿、别名、检索问答、核查结论）由 Agent 在证据上作出，并用带引用的 decisions.json 提交，脚本核验后写入 output_contract。以 SHA-256 判定重复，同名不同内容绝不覆盖，异常不静默跳过，有未完成项时不报 complete。
whenToUse: 需要对科研资料目录做盘点、入库、去重、版本整理、归档与交付时；需要区分“没找到”与“不存在”、区分同名覆盖与版本替代时；需要让 Agent 基于真实文件和行级证据做判断、并留下可复核记录时。
compatibility: Python 3.9+；核心仅标准库、离线运行；PDF 文本/OCR 可选依赖 pdftotext/tesseract/pdftoppm（缺失则记 no_text）；不需要模型调用或网络。
---

# 科研资料落库与归档（Research File Ledger）

目标不是“给一份整理建议”，而是**真的把文件按约定落库，并留下别人能按记录复跑、复核的清单和日志**。

## Agent 与 Skill 的分工

| 由 Agent 判断 | 由 Skill 确定执行 |
|---|---|
| 读题、读实际文件、解释交接说明 | 盘点、SHA-256、同名不覆盖、双重哈希 |
| 当前稿、旧稿、别名/同一作品 | 正文抽取、元数据出处、版本与别名**候选** |
| 检索/问答、核查结论、是否采用某证据 | 正文索引、字段查询、行级引用核验 |
| 按 `output_contract` 组织语义答案 | 迁移表、归档、日志、未处理清单、契约投影 |

**默认流程不替 Agent 决定语义问题。** `current_version`、`searches`、`questions`、`alias_groups` 等字段只有在 Agent 提交带引用决策后才会进入最终契约；否则保留为空并进入 `contract_gaps`，结果标 `partial`。Skill 提供候选 `current_version_candidates`、`alias_candidates`、`admin_notes` 与 `auto_queries` 作为证据。

## Agent 工作流

```bash
cd /app/work
runner=/skills/weekly-skill/scripts/run_case.py

# 1) 准备确定性证据（不需要 plan）
python3 -B "$runner"

# 2) 读 /app/output/agent-brief.json、result.json、/input/task.md 和实际文件；
#    可用正文检索/字段查询核验：
python3 -B /skills/weekly-skill/scripts/library_index.py /app/output "关键词" --content

# 3) 把语义判断写入 /app/work/decisions.json（格式见下）
#    可核对 /app/work/decisions.draft.json（带引用候选），或从 decisions.template.json 开始填写

# 4) 可选：先单独校验引用，不重跑全流程
python3 -B /skills/weekly-skill/scripts/decisions.py --out /app/output --work /app/work

# 5) 重新运行同一 out/work；会自动检测 decisions.json 并核验引用
python3 -B "$runner"

# 6) 复核
python3 -B "$runner" --verify-delivery
```

- 第一次运行会先生成 `result.json`（`partial` 占位）和 `/app/output/agent-brief.json`。
- 没有 `decisions.json` 时，Skill 只做确定性整理与证据：`current_version` 为空，语义性候选放在 `*_candidates`/`admin_notes`/`auto_queries`，不冒充最终答案。
- 第二次运行自动检测 `/app/work/decisions.json`（也可用 `--decisions PATH`）；通过核验的决策才会填入 `output_contract`。
- 输出契约字段仍然缺失或引用未通过时，状态为 `partial`，`contract_gaps`/`uncertainty` 给出缺口。

## 决策文件 `decisions.json`

```json
{
  "case_id": "案例标识",
  "decisions": [
    {
      "id": "current_version",
      "kind": "current",
      "value": "资料/正文_v2.txt",
      "citations": [
        {"path": "交接说明.md", "line": 2, "text": "当前使用 资料/正文_v2.txt。"}
      ],
      "note": "Agent 判断依据"
    }
  ]
}
```

- `id` 应与 `output_contract` 的字段名一致；也可以用于记录不进入契约的内部判断。
- `kind`：`answer`、`current`、`alias`、`review`。
- `citations` 至少一条；每条 `path`、`line`、`text` 都会核对：
  - `path` 用源相对路径；纯文本按源文件行号；docx/pptx/xlsx/PDF 用 `work/fulltext/<sha256>.txt` 的行号（`library_index.py --content` 会返回该行号）；
  - 也可引用 `output/` 下的 `metadata.csv`、`migration-table.csv` 等生成表；
  - `line` 可为正整数或 `"auto"`；`text` 是原文中的连续文字；
  - `current` 的 `value` 路径必须出现在引用原文中。
- 引用核验失败、决策没有引用、重复 id 或核心字段被覆盖时，该条不会被采用，结果降为 `partial` 并列出原因；Agent 修正后重跑即可。`agent-brief.json` 会按缺失字段给出对应证据，并生成待填的 `work/decisions.template.json` 与带引用候选的 `work/decisions.draft.json`；draft 不会自动生效，必须 Agent 核对后另存为 decisions.json。`decisions.py --out ... --work ...` 可只预检引用。
- 决策由 Agent 负责语义；脚本只核验“这段证据真的存在且对得上”，不判断观点是否成立。

## 输入契约

平台提供 `/input/case.json`（也接受 `--case`）。已识别的字段：

| 字段 | 必需 | 说明 |
|---|---|---|
| `case_id` | 建议 | 原样写回结果；缺失时用输入目录名 |
| `input_root` | 是 | 待落库目录；也接受 `source_root` / `input_dir` / `files_root` / `dataset_root` / `input.root` |
| `materials` | 否 | 以列表给出材料路径；每项可为字符串或 `{path,name}`；缺失材料进未处理清单并降级 |
| `policy` / `policy_path` | 否 | 目录规范与字段字典；也接受 `constraints`/`rules`/`spec` 片段 |
| `output_contract` | 否 | 期望输出字段表；也接受 `output.contract`、`output.fields` 等 |
| `searches` / `queries` / `questions` | 否 | 自动全文检索的查询串；结果写入 `auto_queries`，作为 Agent 的证据，不是最终答案 |

`task.md` 是题面；自然语言要求由 Agent 读取判断。`case.json`/`task.md` 与材料同目录时不会作为材料入库。

## 输出

默认写 `/app/output/`（`--out` 覆盖），工作区 `/app/work/`（`--work` 覆盖）。

`result.json` 包含：

- `case_id`、`status`（`complete`/`partial`/`empty`/`error`）、`status_reason`、`summary`、`phases`、`inputs`、`fingerprint`；
- `output_contract`、`contract_gaps`；
- `content`（正文统计）、`auto_queries`（自动检索证据）；
- `current_version_candidates`、`current_version_candidate_paths`（当前稿候选与出处）；
- `alias_candidates`（同哈希/同 DOI/标题相似候选，不确认结论）、`admin_notes`（交接说明原文与行号）；
- `agent_decisions`（经核验的 Agent 决策及引用）；
- `current_version`、`searches`、`questions`、`alias_groups` 等语义字段：只有 Agent 决策通过核验后才写入。

主要文件：

| 文件 | 内容 |
|---|---|
| `library/` | 按 policy 落库的目录树，默认权限 `0444` |
| `migration-table.csv` | 源/目标路径、源/目标 SHA-256、大小、动作、双重校验、冲突序号、权限范围、来源 |
| `metadata.csv` | 每个文件 × 每个字段一行：值、来源类型、定位符、方法、置信度、状态 |
| `duplicates.csv` | 按内容哈希的重复组与副本 |
| `version-chains.csv` / `version-relations.csv` | 候选版本、数字版号顺序、字节/行级差异 |
| `archive-manifest.csv` / `archive/*.tar.gz` | 归档成员清单与确定性归档包 |
| `unprocessed.csv` | 所有跳过、失败、冲突、无权限、超限项及建议 |
| `operation-log.csv`、`work/journal.jsonl` | 逐步操作日志（含失败与恢复） |
| `library.sqlite` | 文件/原名/目标/哈希、元数据字段、正文全文的可重建索引 |
| `alias-candidates.csv` / `admin-notes.csv` | 别名候选证据、管理性版本说明证据 |
| `agent-brief.json` / `work/decisions.template.json` / `work/decisions.draft.json` | 分字段证据、待填模板与带引用候选草稿 |
| `tree.txt` / `inputs.json` / `audit.json` | 目录树、输入统计、8 项自检 |

## 六步核心流程

1. **盘点**：路径排序、SHA-256、深度/扩展名分布；不可读、超大、过深、链接、特殊名、排除项全部登记。
2. **元数据**：只从 policy 声明来源取值（文件名规则/伴随表/嵌入属性/人工补录），逐字段带定位符；抽不到就留空并说明。
3. **落库**：同名同内容为 `already_present`；同名不同内容追加 `__cN`，绝不覆盖；落位后重新计算目标哈希。
4. **去重与版本**：同 SHA-256 为重复；版本链必须有显式数字版号/DOI 等证据，未确认关系不冒充已确认；同名无证据只报冲突。
5. **正文、索引与归档**：txt/docx/pptx/xlsx 直接解析，PDF 用可选的 `pdftotext`；正文写入 SQLite，解析交接说明和别名候选；归档包逐成员复核哈希。
6. **日志与报告**：每步、每个失败和恢复动作追加到 `journal.jsonl`，同时交付 `operation-log.csv`。

## 关键规则

- 内容哈希是重复判定的唯一依据；文件名/目录变化不影响重复判断。
- 目标绝不覆盖；冲突有编号，旧文件保留。
- 未处理项必须进入 `unprocessed.csv`，不允许静默跳过。
- 有阻断项、落库失败或自检不通过时，状态只能是 `partial` 或 `error`。
- `current_version`、`alias_groups`、`searches`、`questions` 不由脚本自动定论；它们来自 Agent 的带引用决策。候选没有引用或引用不符时，脚本不放行。
- 正文检索只给证据，不冒充问答答案；答案由 Agent 写决策并用引用核验。

## 限制

- PDF 优先用 `pdftotext`；无文本层且系统有 `pdftoppm`/`tesseract` 时尝试可选 OCR（默认最多前 5 页），否则记 `content_no_text`。包内不硬依赖 OCR。
- OCR/`pdftotext` 工具不存在时 PDF 只登记文件，不抽取正文；扫描件、手写或低质量图像不保证 OCR 质量。
- 标题相似度是启发式候选，不替代 Agent 对版本/别名关系的判断。
- `result.json` 最多显示 10000 行元数据；完整表在 `metadata.csv`。
- 访问范围是清单中的标签，工具不改系统 ACL；单写者假设，不要并行写同一输出目录。
- 哈希缓存键为 size+mtime+inode；同大小同时间被替换时用 `--recheck` 或删除 `work/hash-cache.json`。
- 本包不包含平台固定案例、隐藏测试或预生成正式答案。

## 最小调用示例（SAMPLE，非平台固定案例）

```bash
mkdir -p /tmp/ledger-sample/in
printf 'alpha\n' > /tmp/ledger-sample/in/a.txt
printf 'alpha\n' > /tmp/ledger-sample/in/b.txt
python3 -B scripts/run_case.py \
  --input-dir /tmp/ledger-sample/in \
  --out /tmp/ledger-sample/out \
  --work /tmp/ledger-sample/work
```

示意输出（**SAMPLE**，不是平台案例结果）：

```json
{
  "case_id": "in",
  "status": "complete",
  "summary": {
    "input_files": 2,
    "ingested": 2,
    "duplicate_groups": 1,
    "archive_verified": true,
    "content_extracted": 2
  }
}
```

带语义判断的决策示例（**SAMPLE**，行号和文件需按实际案例核验）：

```json
{"case_id":"sample","decisions":[
  {"id":"current_version","kind":"current","value":"资料/正文_v2.txt",
   "citations":[{"path":"交接说明.md","line":2,"text":"当前使用 资料/正文_v2.txt。"}]}
]}
```

## 相关文件

- 使用说明：[README.md](README.md)
- 默认约定：[policies/default.policy.json](policies/default.policy.json)
- 作品链接：[GITHUB_URL.txt](GITHUB_URL.txt)
