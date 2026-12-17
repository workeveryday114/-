---
name: source-linked-research-kb-qa
description: >-
  Source-linked question answering over a multi-file research library. Use for
  /input/case.json plus task.md when questions need answers tied to a specific
  file, version and page/paragraph, with duplicate, history, permission,
  scanned-file, conflict and missing-evidence handling. Triggers: 科研知识库问答,
  文件库问答, 带引用回答, 证据回链, 版本差异, 重复文件, 权限受限,
  source-linked QA, evidence traceback, no-evidence abstention. It inventories
  and hashes files, extracts text with locators, models duplicates, versions and
  permissions, retrieves evidence, answers with [E#] citations and writes
  /app/output/result.json.
---

# 带版本与段落引用的科研知识库问答

把“读一批科研文件并回答问题”做成可复核的证据链，而不是一段无法回溯的文字。

## 何时使用

- 输入含 `/input/case.json` 和 `task.md`，要求在多文件资料库中检索并回答；
- 答案需要落到文件 + 版本 + 页码/段落/行/字符区间 + 原文；
- 资料含重复副本、历史版本、扫描件、无权限文件、空目录或证据冲突；
- 用户明确要求“带引用回答 / 证据回链 / 科研知识库问答 / source-linked QA”。

普通闲聊、纯写作、纯代码修改，或没有可读资料时不要触发。

## 先运行

```bash
cd /skills/weekly-skill
python3 scripts/run_case.py run \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

它会在几秒内完成盘点、抽取、索引、作答和审计，写出 `/app/output/result.json`。

### 推荐操作顺序（有模型预算时）

1. 先跑上面的 `run`，保留基线 `result.json`。
2. 查看每题的 `answers[].uncertainty`、`evidence_gaps`、`conflicts`。
3. 若仍有模型预算，运行 `prepare`，读 `/app/work/qa_pack.md` 和 `answers-template.md`，只把需要修正的题写成 `/app/work/answers.md`；每句事实后写证据包中真实存在的 `[E#]`。
4. 运行 `finalize` 合并，再运行 `audit` 复核。无效 `[E#]` 会丢弃整题并回退基线，不会凭空补证据。
5. `ask --question "..."` 只用于临时核对单个问题，结果不写入 `result.json`；不要把它当最终输出，最多用于 2-3 个不确定问题。

`prepare` 生成的 `qa_pack.md` 是证据包；`finalize` 只接受能回查的 `[E#]`。

## 输入与输出

输入：`case.json`（`case_id`、`questions`、`library_root`、`output_contract`，可选 `aliases`、`version_notes`、`permissions`、`documents`）、`task.md` 和真实资料文件。`output_contract` 支持 schema、字段列表或逗号分隔字段。

输出：`result.json` 保留 `case_id` 和契约字段，同时写：

- `answers`：逐题答案、claim 级 `[E#]`、五档 `uncertainty`、`citations`、`coverage`；
- `citations` / `evidence`：文件、版本、页/行/字符区间、`quote`、`quote_sha256`、文件哈希；
- `supporting_passages`、`evidence_gaps`、`conflicts`；
- `index`、`versions`、`duplicates`、`permissions`、`skipped`；
- `status`（`success/partial/insufficient_input/failed`）与 `internal_status`；
- 其余复核字段和 `/app/work` 下的 `evidence.json`、`qa-report.md`、`inventory.csv`、`audit.json`。

## 核心规则

1. **先盘点，不静默跳过。** 所有真实文件记录相对路径、大小、哈希、权限和可读性；不可读、无文本层、不支持的文件写入 `skipped`，不能伪装成已回答。
2. **引用必须回查。** 每条非弃权 claim 至少一个 `E#`；`E#` 含相对路径、版本、locator、原文片段、`quote_sha256` 与文件哈希。`quote` 必须是原文连续片段，不能改写。
3. **结构化问题优先。** 作者、年份、版本、权限、重复、文件类型、目录层级等问题先走结构化模型，不从正文猜；文件名不能单独证明作者/年份。
4. **重复按内容，版本按证据。** 重复先按完整 SHA-256，同文不同容器再按规范化全文；版本依赖显式 `supersedes/取代`、版本标记、同标题/基名与内容相似度；当前版本优先级：显式 current/latest > final > 最高版本 > 最新 mtime。同一版本的多份副本不当作新版本。
5. **不混版本。** 单条 claim 只引用一个版本；跨版本变化拆成“新版新增”和“旧版被替换”两条；历史版本不能当当前版本引用。
6. **缺口与冲突要说话。** 无依据时写“在本次检索范围内没有找到支持该问题的依据；这不等于该说法不成立”，并列出缺的词/文件/时间/实验；冲突并列呈现出处，不擅自选边；权限受限、无文本层、读取失败分别说明。
7. **状态诚实。** 存在缺口、冲突、不可读、无文本层、权限限制时不能输出 `success`；有 blocking 时由审计降级为 `partial`，不靠改状态消除问题。
8. **审计。** 交付前检查：引文能否逐字回查、locator 是否存在、是否混用版本、每个非弃权 claim 是否有证据、每个弃权是否写原因、六维是否覆盖。

五档不确定性：`sufficient`（有直接证据）、`insufficient`（检索不到/证据弱）、`conflicting`（多源数值或结论不同）、`unreadable`（无文本层/读取失败）、`permission_limited`（权限受限）。不要编造文件、页码、引文、版本、哈希或元数据；不要联网补数。

## 最小示例（合成资料，不是正式答案）

`examples/case.json` + `examples/library/` 只有 2 个合成文件：

```bash
python3 scripts/run_case.py run \
  --case examples/case.json --out /tmp/kb-example-out --work /tmp/kb-example-work
```

示例问题：v2 的 sample_size；哪个版本是当前版本；量子纠缠结果。示意输出：

```json
{
  "case_id": "SYNTH-MINI-001",
  "status": "partial",
  "answers": [
    {"question_id": "Q1", "uncertainty": {"level": "sufficient"},
     "answer": "《Protocol v2》的 sample_size 为 60 [E0001]"},
    {"question_id": "Q2", "uncertainty": {"level": "sufficient"},
     "answer": "版本链 V001 的当前版本是 02_protocol_v2.md（v2）[E0002]"},
    {"question_id": "Q3", "uncertainty": {"level": "insufficient"},
     "answer": "在本次检索范围内没有找到支持该问题的依据"}
  ]
}
```

正式案例必须现场运行；示例数字和路径不属于正式案例。

## 依赖与边界

纯 Python 标准库；无网络、无模型调用。可选 Poppler（`pdftotext`/`pdfinfo`/`pdftoppm`）、`openpyxl`、`rapidocr_onnxruntime`/`tesseract`、`beautifulsoup4`；缺失时降级并记录，不伪造文本。资源限制：≤50 个 UTF-8 文本文件、每个 ≤500KB、总计 ≤2MB、无 symlink；运行预算 64 次模型请求 / 900 秒。不读取 `answer/gold/rubric/score/solution/checker` 类文件，不在 Skill 中写凭证。

版本：1.3.1。包内只保留 `SKILL.md`、`SUBMISSION.md`、`README.md`、`GITHUB_URL.txt`、`scripts/` 和最小 `examples/`。
