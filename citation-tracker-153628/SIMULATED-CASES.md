# 10 个模拟案例与暴露问题

> 全部使用 `10.5555/...` 合成 DOI 和虚构作者，仅用于验证 Skill。
> **不是**平台固定案例，也**不是**任何预制答案。
> 运行脚本：[validation/simulate_10_cases.py](validation/simulate_10_cases.py)

## 运行方式

```bash
cd citation-tracker
python3 validation/simulate_10_cases.py --out /tmp/citation-sim
```

每个案例目录保留：

```text
<out>/<case>/
├── case.json
├── materials/                 # 合成 Crossref / EPMC / JATS / HTML / PDF / OpenAlex
├── result.json                # 最终契约投影
├── canonical-result.json      # 完整规范结果（含被契约裁掉的字段）
└── audit.json                 # 证据审计
```

最终一轮结果：

```text
case                         status     cite  rel cand path  ver
01-crossref-epmc             complete      6    0    5    5    0
02-jats-html-pdf             complete      3    0    3    3    0
03-versions                  complete      1    0    1    1    1
04-ambiguous                 complete      3    0    3    3    0
05-partial                   partial       2    0    2    2    0
06-related                   complete      9    4    5    5    0
07-editorial                 complete      1    0    1    1    0
08-empty                     empty         0    0    0    0    0
09-contract                  complete      1    0    1    0    0
10-openalex                  complete      2    0    2    2    0
```

`cite` = reference/citation 边；`rel` = related 边；`cand` = candidates；`path` = paths；`ver` = version_clusters。10 个案例的审计 blocking 均为 0。

## 案例矩阵

| # | 案例 | 材料形态 | 验证点 | 实际结果 |
|---|---|---|---|---|
| 01 | `crossref-epmc` | Crossref seed + EPMC reference/citation list + 6 个全文记录 | DOI/PMID 桥接、前后向、Crossref 计数被 EPMC 完整列表覆盖 | `complete`；6 条引用边、0 条 related（冗余已抑制）、5 个候选、5 条路径；`superseded_windows=1`，无 gap |
| 02 | `jats-html-pdf` | JATS seed + Publisher HTML + Publisher PDF + Crossref | JATS xref 语境、HTML `<meta citation_reference>`、PDF References 段落 | `complete`；3 条引用边、0 条 related、3 个候选；含 `context`，PDF/HTML 前向可达 |
| 03 | `versions` | arXiv/期刊 Crossref + `is-preprint-of` 关系 | 预印本/期刊版合并、版本冲突 | `complete`；1 个 version cluster，成员 `preprint`+`published`，冲突字段 `year`/`venue` |
| 04 | `ambiguous` | 种子的 3 篇参考文献，同名不同作者 + 同 DOI 字段冲突 | 同名不同文不合并、冲突保留 | `complete`；A/B 两篇同名同题不同作者保持独立；C 的 `year`/`venue` 冲突保留在 `metadata_conflict_clusters`；`possible_unmerged_version` |
| 05 | `partial` | Crossref + EPMC（hitCount=10 只回 2 条）+ 429 响应 | 断边、部分窗口、限流 | `partial`；2 条引用边；gaps：`source_error`、`unresolved_citation_edges`、`incomplete_window` |
| 06 | `related` | 声明图（works + edges） | 共被引、文献耦合、共享数据集/方法、主题相似不生成 related | `complete`；9 条引用边、4 条 related；A/B 为 2 跳平行工作；类型含 `co_citation`/`bibliographic_coupling`/`shared_dataset`/`shared_method` |
| 07 | `editorial` | Crossref `updated-by` 撤稿 + 更正 | 撤稿/更正不合并，flags/validity | `complete`；4 个 work；2 条 editorial link；seed flags=`retracted`+`corrected`，validity=`retracted` |
| 08 | `empty` | Crossref `reference-count=0` + EPMC 空 citationList | 明确零引用，不补造 | `empty`；0 边、0 候选；gap=`no_citation_edges` |
| 09 | `contract` | 内联引用图 + 严格 JSON Schema | 契约字段投影、`case_id` 保留、严格 `additionalProperties=false` | `complete`；payload 只保留 `case_id/seeds/edges/candidates/status`；路径等字段在 canonical 中保留 |
| 10 | `openalex` | OpenAlex seed + references + citations + 独立 work 文件 | OpenAlex ID、`referenced_works`/`citations`、OpenAlex 与 DOI 合并 | `complete`；2 条引用边、2 个候选；无重复 OpenAlex stub candidate |

## 暴露的问题与修复

### 1. 提交格式：`.gitignore` 被当成 Skill resource

第一次平台提交 `153235` 因此未进入评测：

```text
outputs/.gitignore 属于不支持的文件类型
results/.gitignore 属于不支持的文件类型
```

`.gitignore` 被 Playground 复制进 `outputs/` 和 `results/`，预检按“Skill resource”拒绝。已从包中删除；第二次提交 `153294` 预检通过。此类文件不应作为 Skill 资源提交。

### 2. Provider 推断误用完整路径

模拟案例的目录名是 `02-jats-html-pdf`，原先 `infer_provider` 对完整路径做子串匹配，导致该案例所有材料（Crossref JSON、HTML、PDF、JATS）都被标成 `JATS`。

修复：

- `infer_provider` 只看 `Path(path).name`；
- `parse_crossref` / `parse_europepmc` / `parse_jats` / `parse_html` / `parse_pdf` / `parse_openalex` 解析成功后写回实际 provider；
- JSON 解析后如仍是 `Local material`，用内容再推断一次。

修复后 01 的 provider 为 Crossref/Europe PMC，02 为 JATS/Publisher HTML/Publisher PDF/Crossref，10 为 OpenAlex。

### 3. 引用 stub / unknown 状态制造假版本簇

早期实现把“同 DOI 的完整记录 + 参考文献 stub”当成两个版本，产生：

- `method.1` 的 `unknown` + `published` 假版本簇；
- `follow.2` 的 `preprint` 单成员“conflicted”簇；
- 参考文献 stub 与完整记录之间的假 title/author 冲突。

修复（`scripts/identity.py`、`scripts/run_case.py`）：

- 版本成员排除 `reference_only`；
- 只有已知状态（preprint/conference/published/supplement）参与版本分类；unknown 仅在没有已知状态时作为单个观测保留；
- `version_clusters` 只为“实际多版本”或显式 version relation 生成；
- title/year/venue 冲突只比较 substantive 记录；
- 作者冲突按 `family + given initial` 归一后比较，`Doe A.` 与 `Ann Doe` 不再误报；
- 单版本元数据冲突保留在 seed/candidate 的 `conflicts` 与 `coverage.identity.identity_conflicts`，不再伪装成“版本簇”。

### 4. Crossref 计数 + EPMC 完整列表导致假 `partial`

Crossref 常给 `is-referenced-by-count`，但不给施引列表；EPMC 同时给了完整 `citationList`。旧逻辑会保留 Crossref 的“只有计数”窗口，把状态压成 `partial`。

修复（`scripts/run_case.py`）：

- provider 完整列表生成 `status=complete` 的窗口；
- 同一 work + direction 下，完整窗口覆盖仅计数窗口；
- 被覆盖窗口写入 `coverage.superseded_windows`，不再进 `incomplete_windows`；
- 对应 `forward_citations_not_retained`/`references_not_retained` 注记被抑制；
- 01 因此保持 `complete`，而不是被 Crossref 计数误伤。

### 5. 材料字段/形状补强

10 个案例同时暴露并修复了：

- `case.json` 种子别名：`seed_doi`、`seed_pmid`、`seed_pmcid`、`seed_arxiv`、`seed_openalex`、`paper`/`focus_paper`；
- EPMC `journalInfo.journal.title`、`journalInfo.yearOfPublication`、`journalInfo.volume/issue`；
- EPMC `referenceList`/`citationList` 为单个 dict 而非 list；
- JATS `ext-link` 中的 DOI/PMID/PMCID/arXiv；
- 出版方 HTML 用 `<div class="...reference...">` 而非 `<li>` 的参考文献块；
- JSON 引文图的 `links`/`nodes` 形式；
- OpenAlex `referenced_works_count`/`cited_by_count` 只有计数时的窗口与 gap；
- 契约别名扩充：`edge_list`、`candidate_papers`、`citation_network`、`path_explanations`、`version_merges`、`coverage_summary` 等。

### 6. 模拟脚本自身的路径错误

第一版脚本把材料写到案例根目录，却把 sources 声明为 `materials/...`，导致 8 个案例“缺材料”。已修正为写入 `materials/`。这是验证工具问题，不是 Skill 解析器问题；修正后 10 个案例通过。

### 7. 冗余共被引/耦合边

直接来自种子参考文献的两篇工作，已经都在候选清单里；再生成它们之间的 `co_citation`/`bibliographic_coupling` 只是重复上下文。现在：

- 两个端点都是种子直接邻居（`depth=1`）时，抑制 `co_citation`/`bibliographic_coupling`；
- related 边的一端是种子本身时，抑制（种子已经通过引用边连接）；
- 被抑制边写入 `coverage.suppressed_related_edges`（完整对象）和 `coverage.suppressed_related_count`；
- 只保留真正“平行工作”的 related 边。

案例 06 因此改成：seed → 两篇 bridge 综述 → A/B，A/B 为 2 跳平行工作；A/B 的共被引、耦合、共享数据集/方法保留。01/02/04 的冗余 related 全部转入 suppressed，不再污染边表。

### 8. 单版本元数据冲突的专用簇

单版本冲突不应伪装成“版本簇”，但也不应只散落在 seed/candidate。现在新增：

```json
"metadata_conflict_clusters": [
  {
    "cluster_id": "mc:...",
    "work_id": "doi:...",
    "status": "conflicted",
    "members": ["..."],
    "conflicts": [{"field": "year", "kind": "metadata_conflict", "values": ["..."]}],
    "merge_evidence": ["..."]
  }
]
```

`version_clusters` 只放真实多版本；`metadata_conflict_clusters` 专门承接“单版本 + 字段冲突”，审计会检查每个冲突值有来源。案例 04 的 C 因此同时出现在候选冲突、identity 冲突和 `metadata_conflict_clusters` 中。

### 9. 扫描 PDF OCR

`parse_pdf` 检测文本层：没有可用文本、或页面大部分为空时，自动走 OCR：

1. 优先 `rapidocr_onnxruntime`；
2. 其次 `pytesseract`；
3. 再次 `tesseract` CLI；
4. 用 `pdftoppm -png -r 180` 渲染页面，默认最多 20 页；
5. OCR 页面替换空页，边标 `extraction="ocr_heuristic"`，置信度乘 0.85；
6. 记录 `material["ocr"]`（engine/pages/confidence/limited_to）和 `ocr_applied` note；
7. 没有 OCR 后端时写 `ocr_unavailable`，OCR 无文本写 `ocr_failed`，不伪造内容。

新增 `test_scanned_pdf_uses_ocr_when_backend_available`（无后端时自动 skip）。本机用 RapidOCR 在合成扫描 PDF 上验证通过。

## 输出检查建议

- 01：看 `coverage.superseded_windows`，确认 Crossref 计数被 EPMC 列表覆盖；
- 02：看 PDF/HTML 边的 `source` 与 `locator`，以及 JATS 边的 `context`；
- 03：看 `version_clusters[0]` 的 `members`/`conflicts`；
- 04：看 seed 的 `conflicts`、候选中的 `possible_unmerged_version`，确认没有错误合并；
- 05：看 `coverage.gaps` 与 `errors`，确认没有补造前向或断边；
- 06：看 `related` 的 `relation_type` 与 `basis`；
- 07：看 seed flags 与 `coverage.editorial.links`；
- 08：看 `empty` 与 `no_citation_edges`；
- 09：看 payload 仅为 schema 字段，canonical 中仍有完整证据；
- 10：看 OpenAlex stub 是否已合并为 DOI 候选。

## 仍存在的限制

- OCR 依赖本机后端；三者都不可用时才记 `ocr_unavailable`，不伪造内容；
- 没有任何公开 GitHub 链接，因此 `GITHUB_URL.txt` 与 +5 附加分仍未解决；
- 10 个案例是合成验证，不代表平台固定案例得分；正式效果仍以平台 3 案例评分为准。
