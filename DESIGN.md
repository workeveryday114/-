# Design — Source-Linked Research KB QA

## 1. 目标与不变量

目标不是“生成一段像样的回答”，而是让回答在**任意一次复核**中都能回到：

```text
claim → evidence ID → file → version → locator → exact quote
```

四个不变量：

1. **不编造**：没有读到的文本、哈希、版本、页码不写；
2. **不静默跳过**：不可读、无文本层、超大、缺失、权限受限都进入清单；
3. **不混版本**：一个 claim 只引用一个版本；跨版本差异拆成多条；
4. **状态诚实**：有 blocking/不可读文件时不能写 `complete`。

## 2. 总体架构

```text
/input/case.json + task.md + library
        │
        ▼
casefile.py  ── 发现 case / 问题 / 材料 / 别名 / 版本说明 / 权限 / 契约
        │
        ▼
extract.py   ── 分格式抽取 + block/locator + OCR + 失败状态
        │
        ▼
library.py   ── 清单 / 哈希 / 元数据 / 重复 / 版本 / 权限 / 六维 / 修复计划
        │
        ▼
index.py     ── BM25 + 句子排序 + 子查询扩展
        │
        ▼
answer.py    ── 目录问答 + 检索问答 + [E#] + 五档不确定性
        │
        ▼
validate.py  ── quote 回查 / 版本检查 / 状态诚实 / self-check
        │
        ▼
render.py    ── canonical-result / result.json（契约投影）/ 证据与清单文件
        │
        ▼
/app/output/result.json + manifest.json + evidence.json + qa-report.md + audit.json ...
```

设计取舍：

- **确定性优先**：默认流程不调用模型，保证同样的输入得到同样的证据链和可复现状态；
- **Agent 复核证据和科研口径**：可选的 `prepare/finalize` 只接受已存在、可回查的 `E#`，不扩大证据边界；
- **读原文而不是读标签**：文件名、目录名、case 里的标题都只是线索，事实来自实际抽取文本；
- **宁可 partial 不可假 complete**：审计优先于“看起来漂亮”。

## 3. 数据模型

### 3.1 InventoryRecord（每个文件）

```json
{
  "file_id": "F001",
  "path": "library/02_proposal_v2.md",
  "library_path": "02_proposal_v2.md",
  "name": "02_proposal_v2.md",
  "ext": ".md",
  "mime": "text/markdown",
  "size": 842,
  "sha256": "...",
  "readable": true,
  "permission_scope": "world-readable",
  "mode": "0664",
  "role": "document|admin|control|excluded",
  "source": "declared|recovered|filesystem_scan",
  "text_status": "ok|ocr|no_text_layer|empty|error|denied|unsupported_binary",
  "text_available": true,
  "doc_id": "D002",
  "duplicate_of": null,
  "version": "v2",
  "chain_id": "V001",
  "is_current": true
}
```

### 3.2 Document（逻辑文档）

一个逻辑文档对应一个可读文件（重复副本仍是文件，但不作为独立证据来源）。字段：

- `doc_id`、`path`、`title`、`ext`、`sha256`、`role`、`source`；
- `metadata`：`{field: {value, confidence, source, method}}`；
- `metadata_flat`、`metadata_conflicts`、`metadata_missing`；
- `version`、`version_label`、`chain_id`、`is_current`、`supersedes`、`superseded_by`；
- `is_duplicate`、`duplicate_of`、`duplicate_kind`；
- `permission`：`readable`、`mode`、`scope`、`restricted`、`reason`；
- `blocks`：含 `block_id`、`kind`、`text`、`locator`、`section`、`ocr`；
- `text`：全文（仅内部索引使用，不写进公开 `result.json`）。

### 3.3 Block / Locator

Block 是证据的最小单位，保留：

```json
{
  "block_id": "D002-B0007",
  "kind": "paragraph|heading|table_row|slide|record|code|ocr_line",
  "text": "...",
  "section": "Methods",
  "locator": {
    "page": 2, "paragraph": 7,
    "line_start": 16, "line_end": 17,
    "char_start": 320, "char_end": 390,
    "sheet": null, "row": null, "slide": null,
    "json_pointer": null, "xml_path": null
  },
  "ocr": false
}
```

PDF 的 `char_start` 相对页文本；全文级定位以 `page + paragraph + quote` 为主。文本类文件的 `char_start` 相对文档全文。审计优先用“quote 是否在全文/块中出现”做硬检查，locator 做可读定位。

### 3.4 Evidence

```json
{
  "evidence_id": "E0001",
  "claim_ids": ["C0001"],
  "question_id": "Q1",
  "doc_id": "D002",
  "path": "library/02_proposal_v2.md",
  "version": "v2",
  "chain_id": "V001",
  "is_current": true,
  "source_type": "document_text|admin_note|metadata_sidecar|version_note|filename|computed_hash|case_manifest",
  "locator": {...},
  "quote": "≤180 字符的原文片段",
  "quote_full": "完整句",
  "text_sha256": "...",
  "doc_sha256": "...",
  "support": "direct|indirect",
  "confidence": 0.9,
  "ocr": false
}
```

`source_type` 决定审计方式：

| 类型 | 审计 |
|---|---|
| `document_text` / `admin_note` | quote 必须在文档全文中逐字出现 |
| `version_note` | quote 在版本说明文件中出现 |
| `metadata_sidecar` | quote/value 与旁表字段一致；不要求逐字在正文 |
| `filename` | quote 是文件名/路径的一部分 |
| `computed_hash` | value 是 64 位 SHA-256，且与清单一致 |
| `case_manifest` | pointer 能在 `case.json` 中解析，或 value 一致 |

### 3.5 Answer / Claim

```json
{
  "question_id": "Q1",
  "answer": "... [E0001] ...",
  "claims": [
    {"claim_id": "C0001", "text": "...", "evidence_ids": ["E0001"],
     "support": "direct", "confidence": 0.9}
  ],
  "citations": ["E0001"],
  "uncertainty": {"level": "sufficient", "score": 0.9, "reasons": [],
                  "missing": [], "next_steps": []},
  "conflicts": [],
  "coverage": {...},
  "abstained": false
}
```

## 4. 算法

### 4.1 盘点与哈希

- `os.walk` 不跟随 symlink；记录目录错误与空目录；
- 每个文件流式 SHA-256；不可读记 `permission_denied`；
- case 声明但缺失的路径：只按 basename/后缀唯一匹配恢复；多个匹配记 `ambiguous_recovery`，不猜。

### 4.2 文本抽取

| 格式 | 方法 | locator |
|---|---|---|
| PDF | `pdftotext -layout` | page + paragraph + line/char |
| 扫描 PDF | `pdftoppm` + RapidOCR/Tesseract | page + line；`ocr=true` |
| DOCX | `word/document.xml` 段落/表格 | paragraph/table/row |
| XLSX | openpyxl / zip XML 回退 | sheet + row |
| PPTX | `ppt/slides/*.xml` | slide |
| HTML | BeautifulSoup / HTMLParser | tag + heading |
| CSV/TSV | csv reader | row + columns |
| JSON/JSONL | flatten + JSON pointer | record + pointer |
| XML | ElementTree | xml_path |
| TXT/MD | 段落/标题/代码块 | line + char |
| 图片 | OCR | page=1 + line |
| 未知二进制 | printable strings | string_run（仅 lead） |

预算：文本 2M 字符、表格 5000 行、OCR 全局 60 页、block 20000；超出写 `truncated` / `ocr_budget_exhausted`。

### 4.3 元数据

来源加权：

```text
case_manifest 0.97 > declared 0.94 > sidecar 0.90
> file_metadata 0.82 > content_pattern 0.66 > version_note 0.60
> filename_hint 0.30
```

每个字段保留所有候选；主值取最高权重，其他值进 `metadata_conflicts`。`title/authors/year/version/source/rights` 缺失进 `metadata_missing`，不猜。

### 4.4 重复

1. 完整 SHA-256 分组；
2. 规范化全文哈希（去空白/标点）分组；
3. 同角色、同格式、非同一版本链的非表格材料，按连续五个分词组成的片段集合计算 Jaccard 相似度。达到 0.90 才报告近重复，保留原件。全文合计超过 25 万字符时，先以 64 槽 MinHash 相似度 0.65 筛选，可能漏掉近重复。
4. 主副本选择：当前版本 > document 角色 > 元数据更完整 > 路径更短；
5. 同一版本多副本 → `same_version_copy`；不同版本不合并。

### 4.5 版本

- 家族键：显式 `family/work_id` → 规范化标题（去版本标记）→ 基名 → DOI；
- 只让 `role=document` 进入版本链；admin 的 `metadata.csv`/`version_notes.md` 不作为链成员；
- 顺序：版本标记 rank → 日期 → mtime → path；
- 当前：显式 `status=current/latest` → `final` → 最高 rank → 最新 mtime；
- 差异：`difflib.SequenceMatcher` 句级 opcode，统计新增/删除/数值变化；差异句必须能在原文中定位，否则退回版本说明引用。

### 4.6 检索

- 子查询：原问题、关键词、同义词扩展、引号短语；
- BM25：`k1=1.5, b=0.75`；标题/章节/文件名作为弱字段；
- 句子排序：`0.75 * base_coverage + 0.25 * expanded_coverage` + 短语/数字/版本/表格惩罚；
- 表格只回答数据类问题；非数据问题优先非表格段落；
- 近重复句按规范化哈希去重；每文档最多 2 条证据；每题最多 5 条。

### 4.7 作答

- 目录问题（作者/年份/版本/权限/重复/计数）优先结构化模型；
- 多部分问题合并 handler 结果，按严重程度取不确定性级别；
- 冲突：同链不同版本的数值差异、明确的肯定/否定对立；并列呈现，不选边；
- 弃权：缺词、弱证据、无命中、权限/不可读；写“没有找到”+缺什么；
- 五档级别：`sufficient / insufficient / conflicting / unreadable / permission_limited`。

### 4.8 审计

Blocking：

- quote 不在原文；
- 证据路径不在清单；
- 版本与文档不一致；
- 单 claim 混用同链多版本；
- claim 无证据 / 非弃权 answer 无引用；
- 弃权但没写缺什么；
- 契约必需字段缺失；
- 可读文件没有 SHA-256；
- 版本链/重复组结构断裂；
- 状态过声称。

Warning：

- locator 较弱；
- 元数据冲突；
- 近重复未合并；
- 旁表 quote 非逐字；
- 未使用证据；
- 状态因不可读而将降级。

## 5. 契约投影

`contract.py` 支持：

- JSON Schema（取 `required` 或 `properties`）；
- 字段列表；
- 逗号分隔字符串；
- 常见别名（`answers/qa/results`、`evidence/sources/citations`、`versions/version_chains` 等）。

缺失字段写 `null`，不编造；`contract_report` 记录声明字段与缺失项。`result.json` 是投影结果，`work/canonical-result.json` 是完整规范结果。

## 6. 失败模式与降级

| 情况 | 降级 |
|---|---|
| 无 PDF 工具 | `no_text_layer`；不伪造 |
| OCR 不可用/预算耗尽 | `ocr_unavailable` / `ocr_budget_exhausted` |
| DOCX/XLSX 损坏 | `error` + warning；不阻塞其他文件 |
| 文件不可读 | `denied` + `readable=false`；状态 partial |
| 目录不可读 | `directory_unreadable` |
| case 声明缺失 | 唯一 basename 恢复，否则 `missing_declared_material` |
| 契约字段缺失 | 写 null + 状态 partial |
| LLM 引用无效 | 丢弃该句，整题回退基线，写 `llm_review.warnings` |

## 7. 为什么不用向量库/在线模型

- 证据回查需要**字符级 quote**，词法索引足够且可解释；
- 平台预算有限（64 请求/900 秒），确定性流程几秒完成；
- 离线、无网络，避免把“检索不到”误判为“资料不存在”；
- 语义覆盖不足是已知边界，用目录模型 + 同义词 + 章节上下文 + Agent 逐题复核缓解，但不假装是通用语义检索。

## 8. 可扩展点

- 增加 `.doc/.xls` 解析（`antiword`/`libreoffice`）；
- 增加 zip/tar 内嵌全文（需安全路径与 locator 设计）；
- 增加 embedding 检索（必须保留 quote 回查与 locator）；
- 增加表格单元格级 locator；
- 增加多语言同义词表；
- 增加冲突裁决规则（仍不擅自选边，只做来源优先级建议）。

## 9. 版本

- 1.0.0：首版；确定性流程、六维、五档、审计、合成对照。
