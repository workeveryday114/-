# Citation Tracking & Related-Work Discovery Skill

> 候选包。  
> 目标题目：玻尔第五期 `challenge-60a8202d`「引文追踪与关联文献发现」。  
> 与第三题「学术文献检索」(`challenge-a2909a72`) 的固定案例、提交次数和排名完全独立。

本目录是一个可离线运行、可复核的 Skill 候选包。它从 `/input/case.json` 的种子论文出发，读取案例实际提供的留存材料，构建带方向的引文图，做最多两跳扩展、身份/版本合并、共被引/耦合/作者/数据集关联、逐跳路径和证据审计，最后写 `/app/output/result.json`。

**没有内置任何平台固定案例答案。** 所有示例均使用 `10.5555/...` 合成 DOI，并明确标注为合成示例。

---

## 1. 与第三题的区别

| 项 | 第三题 学术文献检索 | 本题 引文追踪 |
|---|---|---|
| 起点 | 研究问题/关键词 | 种子论文 |
| 核心 | 查询规划、召回、排序 | 引用方向、路径、身份/版本合并 |
| 证据 | query/source/relevance | edge/source/locator/direction |
| 失败点 | 关键词不足、泛结果 | 断边、无前向引用、同名歧义 |
| 输出 | 候选列表 | 候选 + 边表 + 版本簇 + 路径 |

本 Skill **不把第三题的检索结果直接当引文图**。它只依据材料中真实出现的参考文献列表、施引列表、结构化关系或声明边建图。

---

## 2. 文件结构

```text
citation-tracker/
├── SKILL.md                     # 平台加载入口（YAML name/description）
├── README.md                    # 本文件
├── DESIGN.md                    # A–F 设计说明
├── SIMULATED-CASES.md           # 20 个模拟案例、实际输出与修复记录
├── REAL-CASES.md                # 公开真实论文回放（非官方固定案例）
├── CHANGELOG.md                 # 版本与评分/修复记录
├── EVALUATION.md                # 五个评分维度的证据对照
├── GITHUB_URL.txt               # 匿名可打开的公开仓库链接
├── SUBMISSION_CHECKLIST.md      # 提交前检查
├── examples/
│   ├── README.md                # 合成示例说明与调用方式
│   ├── case.json                # 合成案例
│   └── materials/*.json         # 合成 Crossref 材料
├── scripts/
│   ├── core.py                  # 文本/标识符/确定性工具
│   ├── case_input.py            # case.json、种子、材料、契约发现
│   ├── sources.py               # Crossref/EPMC/OpenAlex/S2/PubMed/BioC/JSONL/HTML/PDF/CSV/JSON 解析
│   ├── identity.py              # 去重、版本簇、冲突、撤稿 flags
│   ├── graph.py                 # 边解析、方向、路径、共被引/耦合
│   ├── expand.py                # 两跳路径选择、剪枝、停止理由
│   ├── rank.py                  # 候选组装与透明排序
│   ├── contract.py              # output_contract 投影（V21 结构复用）
│   ├── audit.py                 # 逐条证据审计 + CLI
│   └── run_case.py              # 主入口
├── validation/
│   └── simulate_citation_cases.py     # 20 个模拟案例生成/断言脚本
└── tests/
    └── test_citation_tracker.py # 39 个离线回归测试
```

资源统计（当前候选包）：27 个文件，文本总量远低于 2MB；每个文件小于 500KB；无 symlink。

---

## 3. 输入

### 3.1 最小 `case.json`

```json
{
  "case_id": "your-case-id",
  "seeds": [{"doi": "10.1000/seed"}],
  "direction": "both",
  "max_depth": 2,
  "sources": ["materials/crossref-seed.json"],
  "output_contract": {
    "case_id": "original",
    "seeds": "seeds",
    "citation_edges": "edges",
    "papers": "candidates",
    "citation_paths": "paths",
    "versions": "version_clusters",
    "status": "status",
    "uncertainty": "uncertainty"
  }
}
```

### 3.2 种子接受的形状

```json
{"seeds": [{"doi": "10.1000/seed"}]}
{"seeds": [{"pmid": "12345678"}]}
{"seeds": [{"pmcid": "PMC1234567"}]}
{"seeds": [{"arxiv": "2401.00001"}]}
{"seeds": [{"openalex": "W123456789"}]}
{"seeds": [{"title": "A paper title", "authors": ["Jane Smith"], "year": 2020}]}
{"seed": "10.1000/seed"}
{"reference_search": {"seeds": ["10.1000/seed"], "direction": "both", "max_depth": 2}}
```

一个种子可以同时声明 DOI 和 PMID/PMCID。脚本会把这两个 accession 都作为种子声明证据，允许 Crossref 记录与 Europe PMC 施引列表的记录在身份阶段桥接。

如果没有显式种子，脚本会**有记录地自动选种**（最完整、且参考文献边最多的记录），标 `seed_auto_selected`，并把状态降为 `partial`；不会假装案例给了种子。

### 3.3 材料声明

支持：

```json
"sources": ["materials/a.json", "materials/b.xml"]
"materials": [{"path": "materials/seed.pdf", "provider": "Publisher PDF"}]
"documents": ["materials/follow.html"]
"reference_graph": {"edges": [...]}
"citation_graph": {"seed": {...}, "references": [...], "citations": [...]}
"provider_responses": [{"response": ...}]
```

也支持没有声明时的自动发现：扫描 `case.json` 所在目录和 `/input`，跳过 `task.md`、输出目录、隐藏目录和答案/评分/标准答案类文件名。

**不联网。** 若案例只给 URL，脚本记 `remote_source_not_fetched`，不会抓取。

### 3.4 支持的材料格式

| 格式 | 解析内容 |
|---|---|
| Crossref JSON | work 元数据、`reference[]`、`reference-count`、`relation`、`update-to`/`updated-by` |
| OpenAlex JSON | `ids`、`authorships`、`referenced_works`、`citations`/`cited_by`、`cited_by_count` |
| Europe PMC JSON | `resultList`、`referenceList`、`citationList`、`hitCount`、`commentCorrectionList` |
| JATS XML / `.nxml` | `article-meta`、`ref-list`、`xref` 引用语境、`related-article` |
| PubMed XML | `MedlineCitation`、`ArticleIdList`、`ReferenceList`、`CommentsCorrections` |
| NCBI BioC XML/JSON | `collection/document/passage` 或 BioC JSON；`section_type=REF`、`pub-id_doi`/`pub-id_pmid` |
| JSONL | 每行一个 Crossref/EPMC/OpenAlex/Semantic Scholar 响应，逐行解析后合并 |
| Semantic Scholar JSON | `externalIds`、`references.citedPaper`、`citations.citingPaper` |
| `.md` / `.txt` | 纯文本参考文献段；无结构的退化路径 |
| 出版方 HTML | Highwire/`citation_*` meta、JSON-LD、`citation_reference`、参考文献 `<li>` |
| PDF | `pdftotext` 首页 DOI/标题、References/Bibliography 段落、页码+行号定位 |
| CSV/TSV | `from/to` 边表或 `doi/title` 记录表 |
| JSON 引文图 | `edges`、`reference_graph`、`citation_graph`、`seed/references/citations` |
| TXT/MD | 明确 `References` 标题后的参考文献段落 |

PDF 是启发式：能识别 DOI 时置信度约 0.68，只有标题/年份时约 0.42；没有 References 段时写 `no_reference_section`，不编造。

---

## 4. 输出

默认在 `/app/output/` 写入三个文件。

- `result.json` 按原 `output_contract` 投影，并保留 `case_id`。
- `result.evidence.json` 保存完整候选、引文边、逐跳路径、冲突、来源与覆盖范围。契约裁掉的字段可以在这份文件中查到。
- `result.audit.json` 保存源材料审计、交付验收、两个结果文件的 SHA-256 和阻断项。验收从已写入的文件重新加载数据，检查主结果能否由证据重现，并核对候选、路径、边及证据位置。

自定义 `--out` 时，证据和报告以主文件名为前缀。工作目录保留 `canonical-result.json`、`evidence-audit.json` 与 `review-queue.json`。如果任务明确只接收一个结果文件，在干净的输出目录用 `--result-only`，本次运行的证据和验收报告会保存在工作目录。

### 4.1 顶层字段

| 字段 | 说明 |
|---|---|
| `case_id` | 原样保留 |
| `task` | 固定 `citation_tracking` |
| `seeds` | 种子及请求 ID、来源、证据、是否在材料中、版本/撤稿状态 |
| `edges` | 解析后的引用边和 `related` 边 |
| `candidates` | 去重后的候选、排序、路径摘要、provenance、不确定性 |
| `version_clusters` | 真实多版本（预印本/会议/期刊/增补）簇、合并证据、冲突值 |
| `metadata_conflict_clusters` | 单版本字段冲突的专用簇，不冒充版本簇 |
| `paths` | 从种子出发的单向引用链 |
| `related_edges` | 结构化关联的独立视图 |
| `coverage` | 种子、方向、层、窗口、缺口、剪枝、来源指纹、身份统计、`suppressed_related_edges`、`superseded_windows` |
| `errors` | 真实读取/解析/服务错误 |
| `uncertainty` | 元数据冲突、缺口、可能未合并版本、撤稿等 |
| `status` | `complete` / `partial` / `empty` / `error` |
| `process` | 0 模型请求、0 远程请求、耗时、文件/字节/记录数 |
| `quality_review` | 审计摘要 + 契约投影结果 |
| `citation_graph` | `seeds`、`retained_edges`、`related_edges`、`unresolved_edges`、`paths`、方向可用性 |

### 4.2 边示例

```json
{
  "edge_id": "e:2f1c0d3a4b5c6d",
  "from": "doi:10.1000/seed",
  "to": "doi:10.1000/method",
  "direction": "reference",
  "relation_type": "bibliographic_reference",
  "status": "resolved",
  "confidence": 0.96,
  "source": "Crossref",
  "source_path": "/input/materials/seed.json",
  "locator": "/message/reference/0",
  "evidence": "Doe A. Method paper. J Meth. 2018. doi:10.1000/method",
  "context": "We use the method of Doe et al. [1].",
  "locations": [
    {
      "path": "/input/materials/seed.json",
      "provider": "Crossref",
      "locator": "/message/reference/0",
      "locator_kind": "json_pointer",
      "evidence": "Doe A. Method paper. J Meth. 2018. doi:10.1000/method"
    }
  ],
  "observed_via": ["reference"]
}
```

### 4.3 候选示例

```json
{
  "rank": 1,
  "id": "doi:10.1000/method",
  "title": "Method paper",
  "authors": ["Ann Doe"],
  "year": 2018,
  "venue": "Journal of Methods",
  "doi": "10.1000/method",
  "version_status": "published",
  "identity_cluster": "vc:...",
  "depth": 1,
  "evidence_role": "cited_by_seed",
  "relation_reason": "Seed doi:10.1000/seed cites this work; evidence at /message/reference/0 (Crossref).",
  "provenance": [{"role": "reference", "source": "Crossref", "locator": "/message/reference/0", "...": "..."}],
  "path": {"depth": 1, "direct": true, "hops": ["..."]},
  "score": 0.9675,
  "score_components": {
    "connection": 1.0,
    "edge_confidence": 0.96,
    "corroboration": 0.5,
    "metadata_completeness": 1.0,
    "penalties": [],
    "cited_by_count_used": false
  },
  "flags": [],
  "validity": "valid"
}
```

### 4.4 版本簇示例

```json
{
  "cluster_id": "vc:...",
  "canonical_work_id": "doi:10.1000/journal",
  "status": "merged",
  "members": [
    {"work_id": "doi:10.1000/journal", "doi": "10.1000/journal", "version_status": "published", "year": 2021},
    {"work_id": "doi:10.1000/journal", "doi": "10.48550/arXiv.2001.00001", "version_status": "preprint", "year": 2020}
  ],
  "merge_evidence": [
    {"kind": "version_relation", "relation": "is_preprint_of", "source": "...", "locator": "..."}
  ],
  "conflicts": [
    {"field": "year", "kind": "version_variant", "values": [{"value": 2021}, {"value": 2020}]}
  ]
}
```

### 4.5 路径示例

```json
{
  "path_id": "p:...",
  "from": "doi:10.1000/seed",
  "to": "doi:10.1000/theory",
  "path_type": "reference_chain",
  "depth": 2,
  "direct": false,
  "confidence": 0.72,
  "hops": [
    {"from": "doi:10.1000/seed", "to": "doi:10.1000/method", "step": "reference",
     "edge_id": "e:...", "source": "Crossref", "locator": "/message/reference/0",
     "evidence": "Doe A. Method paper. 2018.", "confidence": 0.96},
    {"from": "doi:10.1000/method", "to": "doi:10.1000/theory", "step": "reference",
     "edge_id": "e:...", "source": "Crossref", "locator": "/message/reference/0",
     "evidence": "Roe B. Theory. 2017.", "confidence": 0.75}
  ]
}
```

`direct` 只有在 `depth=1` 时为 `true`。两跳不会被写成直接引用。

---

## 5. 方法

### 5.1 方向

`from` = 引用方，`to` = 被引用方。

- `reference`：从 `from` 的参考文献列表读到；
- `citation`：从 `to` 的施引列表读到；
- `related`：非直接引用，必须有 `relation_type` 和 `basis`。

两者都表示 `from` cites `to`，区别是证据视角。一条边被两种视角同时观察时，`observed_via` 记录两个值，`locations` 保留全部来源。

### 5.2 两跳扩展

每个种子分别沿施引方向和参考方向扩展。全部直接邻居进入候选排序，默认另外保留最多 240 个只在第二层出现的目标。第二跳要求边置信度至少 0.35。案例指定的候选上限在排序后应用，范围和删减记录保存在 `coverage`。

### 5.3 路径

每个种子、目标与走向组合保留一条最佳路径。优先选最短路径，再比较最弱一跳和平均置信度，并记录替代路线数。每跳保留原始引文边的两个端点、`edge_id`、方向、来源、定位和证据。两跳中途切换方向的关系可进入关联发现。

### 5.4 身份与版本

按优先级：DOI → 唯一 PMID/PMCID/arXiv → 显式版本关系 → 精确标题+第一作者+年份±1+作者兼容。

- 同标题不同第一作者：**不合并**，写 `same_title_different_first_author`；
- 同 DOI 不同标题：合并（同 DOI 是强证据），标题差异进 `conflicts`；
- 不同 DOI、不同标题、无版本关系：**不合并**，即使摘要相似；
- 预印本/期刊版由 `is-preprint-of` 等关系合并；冲突保留；
- 撤稿或更正通知以 `editorial_relation` 连接到被处理论文，保留 `flags` 和 `validity`。
- 身份合并会检查整个已合并簇的 DOI。独立 DOI 只能由明示版本关系合并。PDF 首部以可核对的完整标题和第一作者匹配留存元数据，带标题、第一作者和年份的无标识参考条目可回连唯一留存作品。

### 5.5 跨源覆盖

同一 work + direction 下，一个来源的完整列表（如 EPMC `citationList`）会覆盖另一个来源只有计数的窗口（如 Crossref `is-referenced-by-count`）。被覆盖窗口写入 `coverage.superseded_windows`，不再进入 `incomplete_windows`，对应 `forward_citations_not_retained`/`references_not_retained` 注记被抑制，避免假 `partial`。

### 5.6 关联发现

- 共被引：至少一个共同引用方同时引用两篇；记录引用方、locator、evidence；
- 文献耦合：两篇参考文献列表共享至少一条目标；
- 作者：规范化后重叠；至少两个共同作者或共同第一作者；
- 机构：`affiliations` 规范化后重叠；
- 数据集/方法：只在材料显式给出 `datasets`/`methods` 字段且标签相同时生成；
- **标题/摘要主题相似、高被引、同期刊、同关键词不生成 related 边。**

### 5.7 排序

```text
score = 0.45 × connection
      + 0.25 × edge_confidence
      + 0.15 × corroboration
      + 0.15 × metadata_completeness
      - penalties
```

- `connection`：1 跳 1.0，2 跳 0.72，related-only 0.2–0.35；
- `corroboration`：独立来源/位置数量 + provider 数量；
- `metadata_completeness`：full/partial/reference_only/minimal；
- penalties：reference-only、identity unresolved、retracted、expression of concern、missing title；
- `cited_by_count` 只写入 `cited_by_count_context`，**不参与排序**；`score_components.cited_by_count_used` 固定为 `false`。

---

## 6. 状态与异常

| 情况 | 输出 |
|---|---|
| 无前向材料 | `forward_direction_unavailable`；状态 `partial`（除非案例只要求后向） |
| 材料明确 0 条施引 | 视为已覆盖，不记 unavailable |
| 分页不完整 | `incomplete_window`；状态 `partial` |
| 断边（参考文献无 ID/标题） | `coverage.unresolved_edges`，不进图/路径，`unresolved_citation_edges` gap |
| 限流/权限 | `source_error` + `errors` + `uncertainty`；`partial`/`error` |
| 元数据冲突 | 主值 + `conflicts` + 来源；不隐藏 |
| 撤稿/更正 | `editorial_relation` + flags；候选保留但降权 |
| 只有 URL | `remote_source_not_fetched`；不联网 |
| 契约字段缺失 | `null` + `unresolved_contract_fields`；`partial` |
| 审计 blocking | `partial`，不能 `complete` |

`empty` 表示读取了材料但没有可用引文/关联；`error` 表示案例不可读或无有效种子。两者都保留 `case_id` 和说明。

---

## 7. 运行

### 7.1 平台运行时

```bash
cd /app/work
python3 -B /skills/weekly-skill/scripts/run_case.py --dry-run
python3 -B /skills/weekly-skill/scripts/run_case.py
python3 -B /skills/weekly-skill/scripts/run_case.py --verify-delivery
```

`--verify-delivery` 重新读取最终文件，检查契约、证据链接和验收记录中的摘要。自定义了 `--out`、`--result-only` 或 `--contract-map` 时，沿用生成时的参数。如需重新对照原始材料，用 `audit.py --result /app/output/result.evidence.json`。

### 7.2 本地合成示例

```bash
cd citation-tracker
python3 scripts/run_case.py --dry-run --case examples/case.json \
  --out /tmp/citation-example/result.json --work /tmp/citation-example/work --input-dir examples

python3 scripts/run_case.py --case examples/case.json \
  --out /tmp/citation-example/result.json --work /tmp/citation-example/work --input-dir examples
```

示例是合成数据，见 [examples/README.md](examples/README.md)。

### 7.3 命令行参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--case` | `/input/case.json` | 案例文件 |
| `--out` | `/app/output/result.json` | 结果 |
| `--work` | `/app/work` | 工作目录（canonical、audit、review queue） |
| `--input-dir` | `/input` | 额外材料根目录 |
| `--direction` | 案例或 `both` | `both`/`backward`/`forward` |
| `--max-depth` | 2 | 1 或 2 |
| `--k` | 案例或全部 | 候选上限（默认保留全部合格候选） |
| `--no-auto-discovery` | 关闭 | 只读显式声明材料 |
| `--dry-run` | 关闭 | 只打印计划，不写结果 |
| `--verify-delivery` | 关闭 | 只读核验已有交付文件 |
| `--result-only` | 关闭 | 证据与验收报告写入工作目录 |
| `--audit-out` | 无 | 额外写审计报告 |
| `--contract-map` | 无 | 用 JSON 映射补充案例要求的字段 |

退出码 `0` 表示 complete、partial 或 empty 的交付通过验收。`1` 表示任务报错或审计与交付检查发现阻断项。`2` 表示案例、参数或文件读写失败。

---

## 8. 测试

```bash
cd citation-tracker
python3 -m unittest discover -s tests -v
```

当前 39 个测试，覆盖要求中的：

1. 方向（reference/citation）；
2. 两跳路径且不冒充直接引用；
3. 断边；
4. 同名不同文；
5. 同文不同名（需要显式关系）；
6. 预印本/期刊版合并；
7. 冲突保留；
8. 空图；
9. 重复边去重；
10. 路径防环/直接优先；
11. partial 窗口；
12. 契约别名投影；
13. 契约缺字段降级；
14. 共被引结构化依据；
15. 主题相似不生成 related；
16. 撤稿 flags/不合并；
17. 审计抓缺失 locator；
18. complete + critical gap 被审计拦截；
19. 确定性；
20. 自动选种标记；
21. JATS 语境 + HTML 前向路径；
22. 声明图方向/关联；
23. 资源上限；
24. 无 relation_type 的 related 被拒绝；
25. Provider 推断不读取目录名；
26. Crossref 计数被 EPMC 完整列表覆盖；
27. reference-only stub 不制造版本簇；
28. 扫描 PDF 在 OCR 后端可用时使用 OCR；
29. PubMed XML 的 PMID/DOI 作用域与参考文献边；
30. JSONL provider 响应合并；
31. Semantic Scholar references/citations 方向；
32. 嵌套种子和材料声明、强类型契约与证据指针；
33. 无 DOI 记录无法桥接两个已知 DOI；
34. 大于 80 条的直接引文全部进入候选；
35. PDF 超链接注释复原换行处的 DOI；
36. NCBI BioC XML 的 REF passage 与 DOI 作用域；
37. Europe PMC referenceList 的 hitCount 生成完整 backward 窗口；
38. 出版商 `citation_reference` Highwire 字段拆分；
39. NCBI BioC JSON 的 document/passage 与 DOI。

测试全部使用 `10.5555/...` 合成标识，不使用平台固定案例。20 个端到端模拟案例见 [SIMULATED-CASES.md](SIMULATED-CASES.md)，运行脚本为 [validation/simulate_citation_cases.py](validation/simulate_citation_cases.py)。

### 真实论文离线回放

以下案例用公开论文的原始 PDF 或留存 API 响应测试证据抽取。抽查先核对原始参考文献，再检查引用方向、身份、路径和定位。复跑时以同一组文件和种子作为输入。

| 语料 | 原有版本 | 当前版本 |
|---|---|---|
| LIGO 引力波，4 份 Crossref 响应 | 10/10 项抽查，候选表漏出 15 个有直接路径的文献 | 10/10 项抽查，保留全部直接路径目标 |
| 文学证据检索，4 份 ACL 原始 PDF | 完整流程运行超过 7 分 40 秒后停止。为诊断提取问题而跳过 OCR 的运行通过 0/3 项 | 3/3 项抽查，包括 `Reading Subtext` 种子、施引方 PDF 第 7 页和一跳路径 |
| PRISMA 系统综述报告规范，PubMed XML 与 BioC | 1/3 项抽查，无 DOI 记录错误连接两个 DOI 簇 | 3/3 项抽查，精确 DOI 都可回查；BioC 已解析，状态 complete |
| AlphaFold / Europe PMC，65 refs + 20 citations | 新增公开回放 | 6/6 抽查，65/65 后向窗口，36,277 前向样本明确 partial |
| AlphaFold / Europe PMC JATS，84 refs | 新增公开回放 | 5/5 抽查，84 条引用边/84 个候选，complete |
| PLOS ONE 出版方 HTML，30 refs | 新增公开回放 | 4/4 抽查，30 条引用边/30 个候选，complete |
| arXiv RAG，67 refs | 新增公开回放 | 4/4 抽查，67 条引用边/67 个候选，complete |

原始 16 项抽查仍全部通过；加上 AlphaFold EPMC 6/6、JATS 5/5、PLOS HTML 4/4、arXiv 4/4，共 35/35 项。详细材料、来源与复跑方式见 [REAL-CASES.md](REAL-CASES.md)。PDF 处理借鉴书目抽取与身份匹配分离的做法，在留存语料中解析身份并保留书目原文和证据坐标。验证材料可从原始来源重建。 [LIGO 研究论文](https://doi.org/10.1103/PhysRevLett.116.061102) · [Reading Subtext](https://aclanthology.org/2024.tacl-1.71/) · [施引论文](https://aclanthology.org/2025.acl-short.29/) · [PRISMA 2020](https://www.bmj.com/content/372/bmj.n71) · [GROBID 书目抽取说明](https://grobid.readthedocs.io/en/latest/Grobid-service/)

---

## 9. 与 V21 的复用关系

本包复用了 V21 学术文献检索 Skill 的**证据模型与契约投影思路**：

- 证据定位：`path` + `locator` + `evidence` + `pointer/field_pointers`；
- provider 窗口不完整时区分“已保存页”和“源站声明总数”；
- accession/身份冲突保留；
- `output_contract` 字段别名与 JSON Schema 投影（`contract.py` 由 V21 版本改写）；
- 撤稿/更正/预印本关系的处理原则。

但本题的以下对象是**重新定义**的，不复用第三题答案：

- `seeds`：从 case.json 的种子声明解析，不来自检索结果；
- 边方向：`from` cites `to`，区分 `reference`/`citation`/`related`；
- 两跳路径：单向链，不混合方向；
- `version_clusters`：DOI/accession/版本关系驱动，只放真实多版本；
- `metadata_conflict_clusters`：单版本字段冲突专用；
- `related` 的 `relation_type` 和结构化 `basis`。

没有复制第三题的固定案例、答案、白板或排名数据。

---

## 10. 限制

- 只覆盖留存材料；不做实时 Crossref/Europe PMC/OpenAlex 查询；
- PDF 是启发式解析；扫描件会尝试 `rapidocr`/`pytesseract`/`tesseract` OCR，三者都不可用时才记 `ocr_unavailable`；OCR 文本仍按启发式引用抽取；
- 标题相似但不同 DOI/无版本关系的作品不会自动合并，会留在 `possible_unmerged_version` 供人工核对；
- 前向引文可由施引列表或其他留存论文的书目证明。零条需要显式记录。分方向的状态按种子记录；
- 关联发现只用结构化字段，不做语义相似度；
- 不提供全文阅读、引文内容情感/立场分析；

---

## 11. 公开仓库

公开只读仓库（匿名可打开）：

```text
https://github.com/workeveryday114/-/tree/main/citation-tracker-v100
```

`GITHUB_URL.txt` 第一行保存同一链接。仓库内容是 `citation-tracker/` 的完整副本，不包含平台固定案例或正式答案。

---

## 12. 维护

- 新增材料格式：在 `scripts/sources.py` 增加 `parse_*` 并在 `read_source` 分派；
- 新增身份规则：在 `scripts/identity.py` 的 `build_works`/`same_work_pair` 增加，并补测试；
- 新增关联类型：在 `scripts/graph.py` 的 `RELATED_TYPES`/`related_edges` 增加，必须有结构化 basis；
- 新增契约别名：在 `scripts/contract.py` 的 `CONTRACT_ALIASES` 增加；
- 修改输出字段：同步 `run_case.base_result`、`README`、测试和 `audit.py`。

提交前检查见 [SUBMISSION_CHECKLIST.md](SUBMISSION_CHECKLIST.md)。
