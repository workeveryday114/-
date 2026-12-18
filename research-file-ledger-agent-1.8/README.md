# Research File Ledger · Agent 复核简化版

把一批科研文件按约定落库、去重、重建版本链并归档，同时保留 Agent 的语义复核入口：

- Skill 生成带引用的 `work/decisions.review.json`，包含当前稿、别名、检索/问答的候选；
- Agent 可以修改并把 `agent_confirmed` 改为 `true` 后重跑，或另存 `decisions.json`；
- **Agent 未确认时，语义字段直接使用证据候选兜底**，并标明 `semantic_mode=evidence-fallback`，不冒充已复核；
- 不再生成 `agent-brief.json`、空模板或单独的 draft 文件。

- 入口：`scripts/run_case.py`
- 版本：**1.8.0**（Agent 复核简化版）
- 依赖：Python 3.9+；核心仅标准库、离线运行；PDF 文本/OCR 可用可选外部命令（缺失则记 no_text）；不调用模型、不写密钥
- 平台安装位置：`/skills/weekly-skill/`
- 默认输入：`/input/case.json`；默认输出：`/app/output/`；默认工作区：`/app/work/`

---

## 1. 快速开始

```bash
cd /app/work
runner=/skills/weekly-skill/scripts/run_case.py

# 一次执行（语义字段先按证据兜底，同时生成 review 文件）
python3 -B "$runner"

# 可选：Agent 核对 /app/work/decisions.review.json，
#       必要时修改结论并把 agent_confirmed 改成 true，然后重跑
# python3 -B "$runner"

# 交付前复核
python3 -B "$runner" --verify-delivery
```

进程启动先写 `result.json`（`status=partial` 占位），完成后覆盖为最终结果。**没有 Agent 确认时仍会完成证据兜底**，结果用 `semantic_mode` 标明来源；契约仍缺字段时进入 `contract_gaps`。

## 2. 单文件复核与证据兜底

`/app/work/decisions.review.json` 是唯一需要 Agent 处理的交接文件：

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
      ]
    }
  ]
}
```

- `agent_confirmed=false`：使用 Skill 的证据兜底，结果 `semantic_mode=evidence-fallback`；
- Agent 核对后将 `agent_confirmed` 设为 `true` 并重跑：通过引用核验的决策覆盖兜底值，`semantic_mode=agent-confirmed`；
- Agent 也可另存为 `/app/work/decisions.json`（同样自动检测）；
- 决策引用核验失败时，该条不会采用，结果列入 `uncertainty`，不能伪装成已确认；
- 不再生成 `agent-brief.json`、`decisions.template.json`、单独的 `decisions.draft.json`。

## 3. 输入

| 字段 | 说明 |
|---|---|
| `case_id` / `id` / `task_id` | 案例标识 |
| `input_root` | 输入目录 |
| `materials` | 平台以列表给材料时使用；每项可为字符串或 `{path,name}` |
| `policy` / `policy_path` | 目录规范、字段字典等约定 |
| `constraints` / `rules` / `spec` | 约束片段，与 policy 合并 |
| `output_contract` | 输出字段契约 |
| `searches` / `queries` / `questions` | 自动全文检索查询；结果写入 `auto_queries`，并作为 review/兜底证据 |

## 4. 输出

`/app/output/result.json`：

- `case_id`、`status`（`complete`/`partial`/`empty`/`error`）、`status_reason`
- `output_contract`、`contract_gaps`
- `content`（正文统计）、`auto_queries`（检索证据）
- `current_version_candidates`、`current_version_candidate_paths`
- `alias_candidates`（候选）、`admin_notes`（交接说明原文与行号）
- `agent_decisions`（经核验的 Agent 决策与引用，若有）
- `semantic_mode` / `semantic_warning`：`agent-confirmed` 或 `evidence-fallback`
- `agent_review`：单文件复核入口与是否已确认
- `current_version`、`searches`、`questions`、`alias_groups`：Agent 确认则覆盖，未确认则用证据兜底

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
| `tree.txt` / `inputs.json` / `audit.json` | 目录树、输入统计、8 项自检 |

## 5. 六步核心流程

1. **盘点**：路径排序、SHA-256、深度/扩展名分布；不可读、超大、过深、链接、特殊名、排除项全部登记。
2. **元数据**：只从 policy 声明来源取值（文件名规则/伴随表/嵌入属性/人工补录），逐字段带定位符；抽不到就留空并说明。
3. **落库**：同名同内容为 `already_present`；同名不同内容追加 `__cN`，绝不覆盖；落位后重新计算目标哈希。
4. **去重与版本**：同 SHA-256 为重复；版本链必须有显式数字版号/DOI 等证据，未确认关系不冒充已确认；同名无证据只报冲突。
5. **正文、索引与归档**：txt/docx/pptx/xlsx 直接解析，PDF 用可选的 `pdftotext`；正文写入 SQLite，解析交接说明和别名候选；归档包逐成员复核哈希。
6. **日志与报告**：每步、每个失败和恢复动作追加到 `journal.jsonl`，同时交付 `operation-log.csv`。

## 6. 关键规则

- 内容哈希是重复判定的唯一依据；文件名/目录变化不影响重复判断。
- 目标绝不覆盖；冲突有编号，旧文件保留。
- 未处理项必须进入 `unprocessed.csv`，不允许静默跳过。
- 有阻断项、落库失败或自检不通过时，状态只能是 `partial` 或 `error`。
- `current_version`、`alias_groups`、`searches`、`questions` 有证据兜底；Agent 确认可用于覆盖，结果用 `semantic_mode` 区分。
- 正文检索只给证据；未确认的问答字段只按自动检索证据兜底，并明确标记。

## 7. 限制

- PDF 文本层优先用 `pdftotext`；无文本层且系统有 `pdftoppm`/`tesseract` 时尝试可选 OCR（默认最多前 5 页），否则记 `content_no_text`。不在包内硬依赖 OCR。
- OCR 对扫描件、手写或低质量图像不保证质量；未安装工具时只登记文件与元数据。
- `pdftotext` 不存在时 PDF 只登记文件，不抽取正文。
- 标题相似度是启发式候选；证据兜底和 Agent 覆盖都在结果中标明来源。
- `result.json` 最多显示 10000 行元数据；完整表在 `metadata.csv`。
- 访问范围是清单中的标签，工具不改系统 ACL；单写者假设，不要并行写同一输出目录。
- 哈希缓存键为 size+mtime+inode；同大小同时间被替换时用 `--recheck` 或删除 `work/hash-cache.json`。
- 本包不包含平台固定案例、隐藏测试或预生成正式答案。

## 8. 最小调用示例（SAMPLE，非平台固定案例）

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

## 9. 包内文件

```text
SKILL.md                     # 平台加载的 Skill 说明（Agent 复核简化流程）
README.md                    # 本说明
SUBMISSION.md                # 提交说明：好任务/好作品/好效果
GITHUB_URL.txt               # 作品链接
policies/default.policy.json # 默认目录规范与字段字典
scripts/
  run_case.py                # 入口：六步流程、索引、报告、证据兜底与决策覆盖
  inventory.py               # 盘点/哈希/异常
  metadata.py                # 元数据抽取与出处
  ingest.py                  # 规划/落库/双重校验
  versions.py                # 重复与版本链
  archive.py                 # 归档构建/校验
  journal.py                 # 日志与未处理清单
  audit.py                   # 8 项自检
  contract.py                # output_contract 映射与证据优先
  policy.py                  # 约定加载/校验/合并
  lib_core.py                # 哈希、路径、JSON/CSV 工具
  fulltext.py                # 正文抽取
  library_index.py           # SQLite 索引与全文检索
  notices.py                 # 管理性版本说明证据
  aliases.py                 # 别名候选分组
  decisions.py               # Agent 复核/证据兜底/引用核验
```

## 10. 链接

GitHub：<https://github.com/workeveryday114/-/tree/main/research-file-ledger>

官方结果（当前）：attempt `156015`（1.0.0）**67.6667**；attempt `166908`（1.3.3）**63.6667**；attempt `168185`（1.5.0）**61.0**；1.7.0 两个变体 `168474`/`168475` 待评分。本包为 v1.8.0 Agent 复核简化版；提交被本题 5/5 配额拒绝（失败记录 `168710`，未进入评测）。
