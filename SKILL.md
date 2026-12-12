---
name: source-linked-research-kb-qa
description: >-
  Source-linked question answering over a multi-file research library. Use when
  a case provides /input/case.json, task.md and a corpus with duplicate copies,
  historical versions, restricted files or scanned documents, and asks for
  answers whose every claim resolves to a specific file, version and
  page/paragraph plus a missing-evidence / conflict judgement. Triggers include
  科研知识库问答, 文件库问答, 带引用回答, 证据回链, 版本差异, 重复文件, 权限受限,
  source-linked QA, evidence traceback, no-evidence abstention. It inventories
  and hashes the real files, extracts text with locators, models duplicates /
  versions / permissions, retrieves evidence, answers with [E#] citations and
  writes /app/output/result.json.
---

# 带版本与段落引用的科研知识库问答

## 用途

把“读一批科研文件并回答问题”做成**可复核的证据链**，而不是一段通顺但无法回溯的文字。

运行时它会：

1. 盘点真实文件：类型、大小、目录层级、SHA-256、可读性、权限、来源；
2. 抽取文本：PDF（含 OCR 回退）、DOCX、XLSX、PPTX、HTML、CSV/TSV、JSON/JSONL、XML、TXT/MD、EML、图片；
3. 整理元数据：每个字段保留出处（case manifest / 文件内嵌 / 旁表 / 版本说明 / 文件名线索）；
4. 去重与版本：**按内容哈希去重**，按显式说明 + 版本标记 + 内容相似度重建版本链；
5. 检索作答：每个关键论断挂 `[E#]`，`E#` 指向文件 + 版本 + 页码/段落/行/字符区间 + 原文片段；
6. 缺证与冲突：知识库没有依据时明确说“没有找到”，并列出缺什么；证据矛盾时并列呈现；
7. 审计：逐条回查 quote 是否真的在原文中，检查版本混用、状态是否诚实。

它**不负责**：替用户编造文献、页码或结论；把“没找到”说成“不存在”；在未授权时读取受限文件；联网补数。

## 触发条件

满足任一条件时使用：

- 输入含 `/input/case.json` 和 `task.md`，且任务要求“在资料库/知识库中检索并回答”；
- 问题需要“每个论断有出处”“引用到文件/版本/段落”“资料库没有依据时说明缺什么”；
- 语料含重复副本、历史版本、扫描件、无权限文件、空目录、版本冲突；
- 用户明确说“知识库问答 / 文件库问答 / 带引用回答 / 证据回链 / source-linked QA”。

如果只是普通闲聊、纯写作、纯代码修改，或没有可读资料，不要触发本 Skill。

## 输入

| 输入 | 必需 | 说明 |
|---|---|---|
| `/input/case.json` | 是 | 至少含 `case_id`；通常含 `questions`、`library_root`、`output_contract`、`aliases`、`version_notes`、`permissions`、`documents` |
| `/input/task.md` | 否 | 用于补充问题、范围和完成标准；不会把任务说明当成事实证据 |
| 资料文件 | 是 | 真实文件；相对路径按 case 目录或 `library_root` 解析 |
| `output_contract` | 否 | JSON Schema、字段列表或逗号分隔字段；脚本会投影并保留 `case_id` |

支持别名：`questions/questions/query/queries/tasks`、`library_root/corpus_root/root/input_dir`、`output_contract/contract/output_schema/expected_fields`、`aliases/alias_map/renames`、`version_notes/revisions/history`、`permissions/access`。未声明的材料会扫描 case 目录；不会读取 `answer/gold/rubric/score/solution/checker` 类文件。

## 输出

默认写 `/app/output/result.json`，并在 `/app/work` 保留完整审计记录。核心字段：

| 字段 | 内容 |
|---|---|
| `case_id` | 原样保留 |
| `status` | 投影为 `success` / `partial` / `insufficient_input` / `failed`（与题目契约一致）；内部状态在 `internal_status`（`complete` / `partial` / `empty` / `error`） |
| `answers` | 每题：`question_id`、`question`、`answer`（含 `[E#]`）、`claims`、`citations`、`supporting_passages`、`uncertainty`、`conflicts`、`coverage` |
| `citations` | 契约就绪的引用表：`label`、`file`、`section`、`page`、`line_start/end`、`char_start/end`、`quote`、`quote_sha256`、`version_label`、`version_year` |
| `supporting_passages` | 排序后的支撑段落，含 `rank`、`score`、`matched_terms`、`citation` |
| `evidence_gaps` | 无充分依据的问题：缺失词、原因、检索范围 |
| `conflicts` | 跨来源/跨版本的数值或条件冲突：`left` / `right` / `resolution` |
| `index` | 契约就绪的文件清单：哈希、字节、字符、权限、标题、年份、版本标签 |
| `answer` | 第一个问题的答案（兼容单问题契约） |
| `confidence` | `moderate_lexical_support` / `low_lexical_support` / `no_evidence` / `no_question` / `no_material` |
| `skipped` | 不可读/无文本层/不支持的文件与原因 |
| `needs_human_confirmation` | 冲突、缺证、不可读的人工确认项 |
| `contract_notes` / `contract_extras` | 契约键映射、未知键、额外键说明 |
| `evidence` | `E#` → 文件、版本、页/段/行/字符区间、`quote`、`quote_full`、`doc_sha256`、`ocr` |
| `library` | 文件清单、目录、元数据字段、重复组、版本链、权限、六维摘要 |
| `inventory` / `documents` | 扁平清单与逻辑文档（含元数据出处） |
| `metadata_fields` | 字段字典、填充率、字段来源 |
| `directories` | 目录层级、深度、文件数、空目录 |
| `duplicates` | 契约就绪的重复文件列表（`file` / `duplicate_of` / `sha256`） |
| `versions` | 契约就绪的版本组（成员、年份/版本标签、是否内容不同） |
| `permissions` | 访问范围、只读/受限/不可读、来源 |
| `version_chains` | 完整版本链、当前版本、`supersedes` 关系、相邻版本差异 |
| `duplicate_groups` | 内容哈希重复组、主副本、处理动作 |
| `search_log` | 每个子查询、命中/未命中、覆盖文件 |
| `operations` / `failures` / `repairs` | 操作日志、失败项、只读修复计划 |
| `uncertainty` | 运行限制（字符串数组）；逐题五档在 `answers[].uncertainty` |
| `coverage` | 题目、文件、版本、重复、不可读、受限的覆盖统计 |
| `quality_review` | 审计 blocking/warnings/self-check |
| `process` | 运行时间、文件数、模型/网络请求数（确定性流程为 0/0） |

同时生成：`manifest.json`、`catalog.json`、`evidence.json`、`citations.json`、`supporting-passages.json`、`evidence-gaps.json`、`conflicts.json`、`search-log.json`、`operations-log.json`、`duplicates.json`、`duplicate-groups.json`、`versions.json`、`version-chains.json`、`permissions.json`、`inventory.csv`、`index.jsonl`、`qa-report.md`、`audit.json`、`six-dimensions.json`、`process.json`。

> 状态词汇：题目契约常要求 `success/partial/insufficient_input/failed`。`result.json` 的 `status` 使用契约词汇，`internal_status` 保留本 Skill 的 `complete/partial/empty/error`，二者由同一审计结果映射，不会出现“内部 partial、对外 success”。

## 快速开始（推荐先跑这一条）

```bash
cd /skills/weekly-skill
python3 scripts/run_case.py run \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

它会在几秒内完成“盘点 → 抽取 → 索引 → 作答 → 审计”，并写出 `result.json`。即使后续 LLM 步骤失败，这份基线结果仍然可用。

查看摘要：

```bash
python3 - <<'PY'
import json
r=json.load(open('/app/output/result.json'))
print(r['status'], len(r.get('answers',[])), len(r.get('evidence',[])))
for a in r.get('answers',[]):
    print(a['question_id'], a['uncertainty']['level'], a['answer'][:160])
PY
```

## 可选的 LLM 改进（不改变证据边界）

如果 Harness 还有模型预算，可先准备证据包，再让模型改写措辞：

```bash
# 1) 基线 + 证据候选包
python3 scripts/run_case.py prepare --case /input/case.json \
  --out /app/output --work /app/work

# 2) 读 /app/work/qa_pack.md，写 /app/work/answers.md
#    每题一个 ## Q1 段落；每个事实句后面写 [E#]；没有依据就明说
python3 scripts/run_case.py finalize --case /input/case.json \
  --out /app/output --work /app/work
```

`answers.md` 的格式：

```markdown
## Q1
当前方案的样本量是 60 [E0003]。v2 取代了 v1 [E0007]。

## Q3
在本次检索范围内没有找到 12 周随访的记录；方案写明随访在第 8 周结束 [E0010]。
```

`finalize` 只接受**已存在且能回查的** `E#`；没有有效引用的句子会被丢弃，整题回退到基线答案，并写入 `llm_review.warnings`。不会出现“模型说得好听但没有证据”的引用。

## 执行步骤（脚本内部顺序）

### 1. 盘点

- 递归扫描 `library_root`，记录每个文件的相对路径、大小、mtime、mode、可读性、symlink；
- 对可读文件计算 SHA-256；对不可读文件记录 `permission_denied`，**不静默跳过**；
- 目录层级、空目录、不可读目录单独记录；
- case 声明但缺失的路径进入 `failures`，只允许**唯一 basename/后缀恢复**，不做内容猜测。

### 2. 抽取

- PDF：`pdftotext -layout`；无文本层时按页渲染 + OCR；OCR 块标 `ocr=true`；
- DOCX：正文、标题、表格行；XLSX：sheet/row；PPTX：slide；
- HTML：标题/段落/表格；CSV/TSV：行 + 列名；JSON/JSONL：JSON pointer；
- TXT/MD：标题、段落、代码块、行号/字符区间；
- 图片：OCR；无 OCR 时 `no_text_layer`；
- 未知二进制：只保留 printable strings 作为 lead，标 `binary_strings`，不当作可引用正文；
- 单文件/全局预算：文本 2M 字符、表格 5000 行、OCR 60 页；超出写 `truncated`/`ocr_budget_exhausted`。

### 3. 元数据

字段字典见 `templates/metadata_fields.json`。每个字段保存：

```json
{"value": "...", "confidence": 0.9, "source": "library/metadata.csv", "method": "sidecar"}
```

来源优先级：case manifest > 旁表 > 文件内嵌元数据 > 正文模式 > 文件名线索。冲突字段保留 `metadata_conflicts` 与备选值；**不拿文件名猜作者/年份**。

### 4. 去重与版本

- **重复**：先按完整 SHA-256 分组；再按规范化全文哈希找“同文不同容器”；近重复（MinHash ≥ 0.90）只报告、不自动合并；
- **版本**：显式 `supersedes/replaces/取代/替代` + 文件名版本标记（`v2`、`第2版`、`final`）+ 同一标题/基名 + 内容相似度；只有 `role=document` 的文档进入版本链；
- **当前版本**：显式 `status=current/latest` > `final` 标记 > 最高版本号 > 最新 mtime；
- 每个 `supersedes` 边保留证据；相邻版本生成 `added_sentences` / `removed_sentences` / 数值变化；
- 同一版本的多份副本标 `same_version_copy`，不当作新版本。

### 5. 检索与作答

- 子查询：原问题、关键词、同义词扩展、引号短语；逐条记录命中与未命中；
- 句子排序：基础问题词权重 0.75 + 同义词权重 0.25；标题/章节上下文参与匹配；表格只回答数据类问题；
- 直接目录问题（作者/年份/版本/权限/重复/计数）优先走结构化模型，不从正文猜；
- 每个 claim 只引用一个版本；跨版本的“变化”拆成“v2 新增”和“v1 被替换”两条 claim；
- 输出五档不确定性：`sufficient` / `insufficient` / `conflicting` / `unreadable` / `permission_limited`。

### 6. 审计

`validate.py` 会重新读取原文并检查：

1. 每个 `E#` 的 `quote` 是否真的出现在对应文件；
2. `char_start/char_end`、page/paragraph/line 是否存在；
3. 版本是否与文档一致；单条 claim 是否混用同一链的两个版本；
4. 每个非弃权 claim 是否有证据；每个弃权是否写了缺什么；
5. `complete` 是否在存在不可读/无文本层文件时被误用；
6. 六维是否都有内容；契约字段是否齐全。

有 blocking 时状态降为 `partial`，并在 `quality_review` 写明原因，**不通过修改状态来“消除”问题**。

## 引用与不确定性规则

### 引用粒度

每个 `E#` 至少包含：

- `path`：相对路径（可回链）；
- `version` / `chain_id` / `is_current`：版本；
- `locator`：`page`、`paragraph`、`line_start/line_end`、`char_start/char_end`、`sheet/row`、`slide`、`json_pointer` 中至少一项；
- `quote`：原文片段（优先 ≤180 字符）；`quote_full`：完整句；
- `doc_sha256`：文件指纹；`ocr`：是否 OCR。

### 五档不确定性

| 级别 | 触发 | 输出要求 |
|---|---|---|
| `sufficient` | 有直接证据，版本/权限无阻断 | 正常作答 + `[E#]` |
| `insufficient` | 检索不到/证据太弱 | 明说“没有找到”，列出缺的词、缺的文件类型/时间/实验 |
| `conflicting` | 两个来源或版本给出不同数值/结论 | 并列呈现各自出处，不擅自选边 |
| `unreadable` | 相关文件无文本层/读取失败 | 指出文件与缺的 OCR/可读版本 |
| `permission_limited` | 相关文件被权限策略限制 | 指出文件与所需授权 |

**关键措辞**：知识库没有依据时写“在本次检索范围内没有找到支持该问题的依据；这不等于该说法不成立”，并说明缺什么。不要把“没找到”写成“不存在”，也不要把“存在一份文件”写成“已被证实”。

## 最小调用示例（示例，不是正式案例结果）

输入（`examples/case.json` + `examples/library/`，合成资料）：

```json
{
  "case_id": "SYNTH-9DOC-001",
  "library_root": "library",
  "questions": [
    {"id": "Q1", "question": "What is the final sample size, and which version supersedes which?"}
  ]
}
```

调用：

```bash
cd /skills/weekly-skill
python3 scripts/run_case.py run \
  --case examples/case.json \
  --out /tmp/kb-example-out \
  --work /tmp/kb-example-work
```

示意输出（**示例**，数字只属于合成案例）：

```json
{
  "case_id": "SYNTH-9DOC-001",
  "status": "success",
  "internal_status": "complete",
  "answers": [{
    "question_id": "Q1",
    "answer": "《Project P-2026-17 Proposal v2》的 sample_size 为 60 [E0001]；02_proposal_v2.md 取代 01_proposal_v1.md [E0003]。",
    "citations": ["E0001", "E0003"],
    "uncertainty": {"level": "sufficient", "score": 0.9}
  }],
  "evidence": [{
    "evidence_id": "E0001",
    "path": "library/09_metadata.csv",
    "version": "v2",
    "locator": {"field": "sample_size", "method": "sidecar"},
    "quote": "sample_size: 60"
  }]
}
```

不要把这个示例当成任何正式案例的答案；正式案例必须现场运行。

## 自检（交付前跑一遍）

```bash
python3 -m unittest discover -s tests -v
python3 validation/run_synthetic.py
python3 validation/simulated_eval.py
python3 scripts/run_case.py audit --case /input/case.json --out /app/output --work /app/work
```

逐项确认：

1. 每个入库文件都能对上源文件哈希？不可读的有没有进清单？
2. 每个元数据字段都有 `source`？有没有拿文件名猜作者/年份？
3. 重复与版本是按内容/显式说明判断的？有没有把版本当重复、把副本当新版本？
4. 每条引用的 quote 能否在原文中逐字找到？locator 能否一步回到原文？
5. 说“没有依据”的地方，有没有写清缺什么？
6. 换一个人拿 `qa-report.md` + `evidence.json` + `inventory.csv` 能不能重走一遍？

## 资源、依赖与限制

- 纯 Python 标准库；无网络、无模型调用；
- 可选：`pdftotext` / `pdfinfo` / `pdftoppm`（Poppler）、`openpyxl`、`rapidocr_onnxruntime` 或 `tesseract`、`beautifulsoup4`/`lxml`；
- 缺失可选依赖时降级并记录（如 `no_text_layer` / `ocr_unavailable`），不伪造文本；
- Skill 资源 ≤50 个 UTF-8 文本文件、每个 ≤500KB、总计 ≤2MB、无 symlink；
- 运行预算：平台 64 次模型请求 / 900 秒；确定性流程通常几秒，模型请求 0，OCR 总预算 60 页；
- 不支持：加密 PDF 解密、旧版 `.doc/.xls` 二进制解析、压缩包内嵌全文的自动展开、手写体 OCR 保证、跨语言语义蕴含的完整覆盖。

## 不要做

- 不编造文件、页码、引文、版本号、元数据或哈希；
- 不把文件名当作者/年份的唯一证据；
- 不把“同名”当同一文件，也不把“同内容不同名”当两个文档；
- 不把历史版本当作当前版本引用；
- 不把多个版本的结论混进同一条引用；
- 不把 `partial`/`empty` 写成 `complete`；
- 不在 Skill 包里写账号、密码、令牌或 API Key；
- 不在正式案例中复用任何预制答案。

## 维护

| 模块 | 职责 |
|---|---|
| `scripts/run_case.py` | CLI 入口、`run/prepare/finalize/audit/ask/demo` |
| `scripts/casefile.py` | case 发现、问题/材料/别名/版本说明/契约解析 |
| `scripts/extract.py` | 各格式文本抽取、PDF OCR、block/locator |
| `scripts/library.py` | 清单、元数据、重复、版本、权限、六维 |
| `scripts/index.py` | BM25、句子排序、子查询扩展 |
| `scripts/answer.py` | 目录问答、检索问答、引用、冲突、五档不确定性 |
| `scripts/validate.py` | 逐条证据回查、状态诚实性、self-check |
| `scripts/contract.py` | output_contract 投影 |
| `scripts/render.py` | canonical result 与所有输出文件 |
| `tests/` | 离线回归测试（合成资料，不含正式答案） |
| `validation/` | 与“无版本/无定位”基线的合成对照 |

版本：1.0.0。修改脚本后先跑 `python3 -m unittest discover -s tests -v`。
