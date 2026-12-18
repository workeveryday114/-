# Research File Ledger · Agent 决策版

把一批科研文件按约定落库、去重、重建版本链并归档，同时把**语义判断**留给 Agent：

- Skill 负责确定性的文件操作、证据抽取、检索和引用核验；
- Agent 读题、读实际文件，用带引用的 `decisions.json` 提交当前稿、别名、问答或核查结论；
- 脚本只采纳能在原文中核验的决策；没有决策/核验失败时结果保持 `partial`。

- 入口：`scripts/run_case.py`
- 版本：**1.7.0**（Agent 决策版）
- 依赖：Python 3.9+；核心仅标准库、离线运行；PDF 文本/OCR 可用可选外部命令（缺失则记 no_text）；不调用模型、不写密钥
- 平台安装位置：`/skills/weekly-skill/`
- 默认输入：`/input/case.json`；默认输出：`/app/output/`；默认工作区：`/app/work/`

---

## 1. 快速开始

```bash
cd /app/work
runner=/skills/weekly-skill/scripts/run_case.py

# 1) 准备确定性结果与证据（不需要 plan）
python3 -B "$runner"

# 2) 读 /app/output/agent-brief.json、result.json、/input/task.md 和实际文件
#    需要正文证据时可检索：
python3 -B /skills/weekly-skill/scripts/library_index.py /app/output "关键词" --content

# 3) 把语义判断写入 /app/work/decisions.json
#    可核对 /app/work/decisions.draft.json（带引用候选），或从 decisions.template.json 开始填写

# 4) 重跑前可单独预检引用（不重跑全流程）
python3 -B scripts/decisions.py --out /app/output --work /app/work

# 5) 重新运行；自动检测 decisions.json 并核验引用
python3 -B "$runner"

# 6) 交付前复核
python3 -B "$runner" --verify-delivery
```

进程启动时先写 `result.json`（`status=partial` 占位），随后覆盖为最终结果。**没有 `decisions.json` 时不会替 Agent 决定语义答案**，`current_version`、`searches`、`questions`、`alias_groups` 等保持空缺并进入 `contract_gaps`。

## 2. Agent 决策入口

决策文件固定放在 `/app/work/decisions.json`（或用 `--decisions PATH`）：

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
      "note": "Agent 的判断依据"
    }
  ]
}
```

- `id` 应与 `output_contract` 的字段名一致；也可用于记录内部判断。
- `kind`：`answer` / `current` / `alias` / `review`。
- `citations` 至少一条，逐条核验：
  - 源相对路径；纯文本按源文件行号，docx/pptx/xlsx/PDF 按 `work/fulltext/<sha256>.txt` 行号（`library_index.py --content` 返回该行号）；
  - 也可引用 `output/` 下生成的 `metadata.csv`、`migration-table.csv` 等；
  - `line` 为正整数或 `"auto"`，`text` 是原文连续文字；
  - `current` 的 `value` 路径必须出现在引用原文中。
- 引用不符、没有引用、重复 id 或试图覆盖核心字段的决策不会被采用；结果降为 `partial` 并列出原因。Agent 修正后重跑即可。
- `agent-brief.json` 会按每个缺失契约字段给出相应当选证据（当前稿候选、管理说明、检索命中、元数据行），并生成 `work/decisions.template.json` 与 `work/decisions.draft.json`。
- `decisions.draft.json` 是带引用的**候选草稿**（目前含当前稿候选与别名候选），必须由 Agent 核对后另存为 `decisions.json`；Skill 不会自动应用 draft。
- `decisions.py --out ... --work ...` 可只校验决策，不重跑整个 Skill。
- 脚本只核验“证据真实存在并对得上”，不判断观点本身；观点由 Agent 负责。

## 3. 输入

| 字段 | 说明 |
|---|---|
| `case_id` / `id` / `task_id` | 案例标识 |
| `input_root` | 输入目录 |
| `materials` | 平台以列表给材料时使用；每项可为字符串或 `{path,name}` |
| `policy` / `policy_path` | 目录规范、字段字典等约定 |
| `constraints` / `rules` / `spec` | 约束片段，与 policy 合并 |
| `output_contract` | 输出字段契约 |
| `searches` / `queries` / `questions` | 自动全文检索查询；结果写入 `auto_queries`，只作证据，不是最终答案 |

## 4. 输出

`/app/output/result.json`：

- `case_id`、`status`（`complete`/`partial`/`empty`/`error`）、`status_reason`
- `output_contract`、`contract_gaps`
- `content`（正文统计）、`auto_queries`（检索证据）
- `current_version_candidates`、`current_version_candidate_paths`
- `alias_candidates`（候选）、`admin_notes`（交接说明原文与行号）
- `agent_decisions`（经核验的 Agent 决策与引用）
- `current_version`、`searches`、`questions`、`alias_groups`：只有 Agent 决策通过核验后才写入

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
| `agent-brief.json` | 给 Agent 的决策摘要（契约缺口、候选、引用规则） |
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
- `current_version`、`alias_groups`、`searches`、`questions` 不由脚本自动定论；它们来自 Agent 的带引用决策。
- 正文检索只给证据，不冒充问答答案；答案由 Agent 写决策并用引用核验。

## 7. 限制

- PDF 文本层优先用 `pdftotext`；无文本层且系统有 `pdftoppm`/`tesseract` 时尝试可选 OCR（默认最多前 5 页），否则记 `content_no_text`。不在包内硬依赖 OCR。
- OCR 对扫描件、手写或低质量图像不保证质量；未安装工具时只登记文件与元数据。
- `pdftotext` 不存在时 PDF 只登记文件，不抽取正文。
- 标题相似度是启发式候选，不能替代 Agent 对版本/别名关系的判断。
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
SKILL.md                     # 平台加载的 Skill 说明（含 Agent 决策流程）
README.md                    # 本说明
SUBMISSION.md                # 提交说明：好任务/好作品/好效果
GITHUB_URL.txt               # 作品链接
policies/default.policy.json # 默认目录规范与字段字典
scripts/
  run_case.py                # 入口：六步流程、索引、报告、决策应用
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
  decisions.py               # Agent 决策/候选草稿/引用预检
```

## 10. 链接

GitHub：<https://github.com/workeveryday114/-/tree/main/research-file-ledger>

官方结果（当前）：attempt `156015`（1.0.0）**67.6667**；attempt `166908`（1.3.3）**63.6667**；attempt `168185`（1.5.0）待评分。本包为 v1.7.0 Agent 决策版，已提交官方 attempt `168474`（待评分）；1.5.0 的 `168185` 仍待评分。
