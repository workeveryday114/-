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
├── SIMULATED-CASES.md           # 10 个模拟案例、实际输出与修复记录
├── SUBMISSION_CHECKLIST.md      # 提交前检查（含 GITHUB_URL.txt 项）
├── examples/
│   ├── README.md                # 合成示例说明与调用方式
│   ├── case.json                # 合成案例
│   └── materials/*.json         # 合成 Crossref 材料
├── scripts/
│   ├── core.py                  # 文本/标识符/确定性工具
│   ├── case_input.py            # case.json、种子、材料、契约发现
│   ├── sources.py               # Crossref/EPMC/JATS/HTML/PDF/CSV/JSON 解析
│   ├── identity.py              # 去重、版本簇、冲突、撤稿 flags
│   ├── graph.py                 # 边解析、方向、路径、共被引/耦合
│   ├── expand.py                # 两跳 BFS、剪枝、停止理由
│   ├── rank.py                  # 候选组装与透明排序
│   ├── focus.py                 # 按研究问题匹配留存证据
│   ├── contract.py              # output_contract 投影（V21 结构复用）
│   ├── audit.py                 # 逐条证据审计 + CLI
│   └── run_case.py              # 主入口
├── validation/
│   └── simulate_10_cases.py     # 10 个模拟案例生成/断言脚本
└── tests/
    └── test_citation_tracker.py # 33 个离线回归测试
```

资源统计（当前候选包）：24 个文件，文本总量低于 2MB；每个文件小于 500KB；无 symlink。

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
| JATS XML | `article-meta`、`ref-list`、`xref` 引用语境、`related-article` |
| 出版方 HTML | Highwire/`citation_*` meta、JSON-LD、`citation_reference`、参考文献 `<li>` |
| PDF | `pdftotext` 首页 DOI/标题、References/Bibliography 段落、页码+行号定位 |
| CSV/TSV | `from/to` 边表或 `doi/title` 记录表 |
| JSON 引文图 | `edges`、`reference_graph`、`citation_graph`、`seed/references/citations` |
| TXT/MD | 明确 `References` 标题后的参考文献段落 |

PDF 是启发式：能识别 DOI 时置信度约 0.68，只有标题/年份时约 0.42；没有 References 段时写 `no_reference_section`，不编造。

---

## 4. 输出

默认 `/app/output/result.json`。完整规范结果另存 `/app/work/canonical-result.json`，审计报告存 `/app/work/evidence-audit.json`。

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

- 默认 `max_depth=2`，最多两层；
- 每一层分别走后向（outgoing reference）和前向（incoming citation）；
- 剪枝理由：`already_visited`、`low_confidence`、`branch_limit`、`node_budget`、`parent_metadata_incomplete`、`no_retained_reference_edges`、`no_retained_citation_edges`、`frontier_empty`；
- `coverage.stop_reasons` 和 `coverage.pruning` 保留每个节点的停止/剪枝原因；
- 允许经过只有 DOI 的引用端点，但标记 `metadata_completeness=reference_only`，且不再从该节点继续扩展。

### 5.3 路径

- 只使用 `citation_edges`，不用 `related`；
- 每个种子分别跑 `reference_chain` 和 `citation_chain`；
- 不混合方向：`seed → A`（reference）再 `A ← B`（citation）属于共被引/桥接，不进 `paths`，只在 `related_edges` 表达；
- 每个目标保留最优路径（深度优先、置信度高优先）；
- 每个 hop 有 `source`、`locator`、`evidence`、`edge_id`、`confidence`；
- 防环：每个种子一个 visited 集合。

### 5.4 身份与版本

按优先级：DOI → 唯一 PMID/PMCID/arXiv → 显式版本关系 → 精确标题+第一作者+年份±1+作者兼容。

- 同标题不同第一作者：**不合并**，写 `same_title_different_first_author`；
- 同 DOI 不同标题：合并（同 DOI 是强证据），标题差异进 `conflicts`；
- 不同 DOI、不同标题、无版本关系：**不合并**，即使摘要相似；
- 预印本/期刊版由 `is-preprint-of` 等关系合并；冲突保留；
- 撤稿/更正通知不合并，只建 `editorial_relation`，保留 `flags` 和 `validity`。

### 5.5 跨源覆盖

同一 work + direction 下，一个来源的完整列表（如 EPMC `citationList`）会覆盖另一个来源只有计数的窗口（如 Crossref `is-referenced-by-count`）。被覆盖窗口写入 `coverage.superseded_windows`，不再进入 `incomplete_windows`，对应 `forward_citations_not_retained`/`references_not_retained` 注记被抑制，避免假 `partial`。

### 5.6 关联发现

- 共被引：至少一个共同引用方同时引用两篇；记录引用方、locator、evidence；
- 文献耦合：两篇参考文献列表共享至少一条目标；
- 作者：规范化后重叠；至少两个共同作者或共同第一作者；
- 机构：`affiliations` 规范化后重叠；
- 数据集/方法：只在材料显式给出 `datasets`/`methods` 字段且标签相同时生成；
- 种子与平行文献共享引用方或被引方时，`seed_anchor` 标记种子关系；`basis` 保存两条引文边的标识、材料路径、定位和文本。元数据不完整的参考条目须由两个共享节点支撑。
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

通过 `case.json` 的 `research_question`、明确标记的任务研究问题段落，或 CLI 的 `--focus` 指定研究问题。有词项在可回查的标题、摘要或引用语境中命中时，排序分由原证据分的 70% 加匹配分的 30% 组成。候选的 `research_fit` 给出命中词和位置。完全未命中时沿用原证据排序。已核实的直接邻居保持候选资格，`--k` 控制清单长度。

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
python3 -B /skills/weekly-skill/scripts/audit.py \
  --result /app/work/canonical-result.json --case /input/case.json \
  --out /app/work/evidence-audit.json
```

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
| `--work` | `/app/work` | 工作目录（canonical + audit） |
| `--input-dir` | `/input` | 额外材料根目录 |
| `--direction` | 案例或 `both` | `both`/`backward`/`forward` |
| `--max-depth` | 2 | 1 或 2 |
| `--k` | 案例或全部 | 候选上限（默认保留全部） |
| `--focus` | 案例内研究问题 | 覆盖研究问题，按留存证据调整候选顺序 |
| `--no-auto-discovery` | 关闭 | 只读显式声明材料 |
| `--dry-run` | 关闭 | 只打印计划，不写结果 |
| `--audit-out` | 无 | 额外写审计报告 |

退出码：`0` 产出 complete/partial/empty；`1` 结果为 error；`2` 案例/参数/IO 失败。

---

## 8. 测试

```bash
cd citation-tracker
python3 -m unittest discover -s tests -v
```

当前 33 个测试，覆盖要求中的：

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
28. 扫描 PDF 在 OCR 后端可用时使用 OCR。

测试全部使用 `10.5555/...` 合成标识，不使用平台固定案例。另有 10 个端到端模拟案例见 [SIMULATED-CASES.md](SIMULATED-CASES.md)，运行脚本为 [validation/simulate_10_cases.py](validation/simulate_10_cases.py)。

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
- 前向引用依赖材料的施引列表或明确的 0 条声明；没有材料时状态是 `partial`，不是“0 引用”；
- 关联发现只用结构化字段，不做语义相似度；
- 不提供全文阅读、引文内容情感/立场分析；
- 公开 GitHub 链接：`https://github.com/workeveryday114/-/tree/v153628-research-focus/citation-tracker-research-focus`。

---

## 11. 维护

- 新增材料格式：在 `scripts/sources.py` 增加 `parse_*` 并在 `read_source` 分派；
- 新增身份规则：在 `scripts/identity.py` 的 `build_works`/`same_work_pair` 增加，并补测试；
- 新增关联类型：在 `scripts/graph.py` 的 `RELATED_TYPES`/`related_edges` 增加，必须有结构化 basis；
- 新增契约别名：在 `scripts/contract.py` 的 `CONTRACT_ALIASES` 增加；
- 修改输出字段：同步 `run_case.base_result`、`README`、测试和 `audit.py`。

提交前检查见 [SUBMISSION_CHECKLIST.md](SUBMISSION_CHECKLIST.md)。
