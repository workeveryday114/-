# 设计说明（A–F）

> 对应提示词 A 要求的六项输出。实现与测试一致；所有示例标识均为合成数据。

## A. 文件结构

```text
citation-tracker/
├── SKILL.md                 # 平台入口：YAML name/description、步骤、异常、限制
├── README.md                # 使用与方法说明
├── DESIGN.md                # 本文件
├── SUBMISSION_CHECKLIST.md  # 提交前检查
├── examples/                # 合成示例（非平台案例）
│   ├── case.json
│   ├── README.md
│   └── materials/*.json
├── scripts/
│   ├── core.py              # 文本/标识符/确定性
│   ├── case_input.py        # case、种子、材料、契约
│   ├── sources.py           # 多格式材料解析
│   ├── identity.py          # 身份/版本/冲突/撤稿
│   ├── graph.py             # 方向、去重、路径、关联
│   ├── expand.py            # 两跳路径选择、剪枝、停止理由
│   ├── rank.py              # 候选与透明排序
│   ├── contract.py          # 契约投影
│   ├── audit.py             # 证据审计 + CLI
│   └── run_case.py          # /input/case.json → /app/output/result.json
└── tests/
    └── test_citation_tracker.py
```

## B. 数据模型

### B.1 记录（解析层，未合并）

```json
{
  "title": "...", "authors": ["..."], "year": 2020, "venue": "...",
  "doi": "...", "pmid": "", "pmcid": "", "arxiv": "", "openalex": "",
  "version_status": "published|conference|preprint|supplement|unknown",
  "metadata_completeness": "full|partial|reference_only|minimal",
  "source": {
    "path": "/input/materials/seed.json",
    "locator": "/message/reference/0",
    "locator_kind": "json_pointer|xml_path|html_locator|pdf_location|table_row|text_lines",
    "provider": "Crossref",
    "field_pointers": {"title": "...", "authors": "...", "doi": "..."}
  },
  "evidence": "..."
}
```

### B.2 边

```json
{
  "edge_id": "e:...",
  "from": "doi:...", "to": "doi:...",
  "direction": "reference|citation|related",
  "relation_type": "bibliographic_reference|citing_list|co_citation|bibliographic_coupling|shared_author|shared_institution|shared_dataset|shared_method",
  "status": "resolved|unresolved",
  "confidence": 0.96,
  "source": "Crossref",
  "source_path": "/input/...",
  "locator": "/message/reference/0",
  "evidence": "Doe A. ...",
  "context": "We use the method of Doe et al.",
  "locations": [{"path": "...", "locator": "...", "evidence": "...", "provider": "..."}],
  "observed_via": ["reference", "citation"],
  "from_raw": "...", "to_raw": "..."
}
```

### B.3 工作 / 版本簇

```json
{
  "work_id": "doi:...",
  "identity_cluster": "vc:...",
  "title": "...", "authors": ["..."], "year": 2020, "venue": "...",
  "version_status": "published",
  "versions": [{"doi": "...", "version_status": "preprint", "source": {"...": "..."}}],
  "merge_evidence": [{"kind": "same_doi|shared_accession|title_author_year|version_relation", "source": "...", "locator": "..."}],
  "conflicts": [{"field": "year", "kind": "version_variant|metadata_conflict", "values": [...]}],
  "flags": ["retracted|corrected|..."], "validity": "valid|retracted|..."
}
```

### B.4 路径

```json
{
  "path_id": "p:...",
  "from": "doi:seed", "to": "doi:target",
  "path_type": "reference_chain|citation_chain",
  "depth": 2, "direct": false, "confidence": 0.72,
  "hops": [{"from": "...", "to": "...", "step": "reference|citation",
            "edge_id": "e:...", "source": "...", "locator": "...",
            "evidence": "...", "confidence": 0.9}]
}
```

### B.5 顶层结果

`case_id`、`seeds`、`edges`、`candidates`、`version_clusters`、`metadata_conflict_clusters`、`paths`、`related_edges`、`coverage`、`errors`、`uncertainty`、`status`、`process`、`quality_review`、`citation_graph`。

## C. 去重键与合并规则

### C.1 主键优先级

1. DOI：`NFKC` + 小写 + 去 `https://doi.org/`、`doi:`、尾标点；
2. PMID / PMCID / arXiv / OpenAlex：只接受**唯一映射**；同一 accession 指向多个 DOI 时不合并，记 `identifier_conflict`；
3. 显式版本关系：`is-preprint-of`、`has-preprint`、`is-version-of`、`is-same-as`、`published-as` 等；
4. 精确标题 + 第一作者 + 年份（±1）+ 作者列表兼容；
5. 卷/期/页码仅作佐证，不作主键。

### C.2 `same_work_pair` 约束

- 两边都有 DOI 且不同：返回 `False`（除非已有显式版本关系）；
- 标题归一后不完全相等：`False`；
- 年份缺失或相差 >1：`False`；
- 第一作者不同：`False`；
- 两边都 ≥2 作者时，作者 Jaccard <0.5：`False`；
- 只有 reference-only stub 与完整记录可因精确标题+第一作者+年份合并；
- 标题相似、副标题不同、大小写不同：不合并。

### C.3 合并后保留

- `versions`：每个实际版本的 DOI、标题、年份、venue、来源、完整性；
- `merge_evidence`：kind、记录、来源、locator、关系；
- `conflicts`：字段差异；版本差异标 `version_variant`，普通元数据差异标 `metadata_conflict`；
- `possible_duplicates`：疑似未合并对，进 `uncertainty`。

### C.4 撤稿/更正

- `retraction`/`erratum`/`expression_of_concern` 不合并，只建 `editorial_relation`；
- `flags_from` / `flags_to` 区分通知方和被通知方；
- 候选保留，`validity` 标记，排序降权。

## D. 边方向与路径算法

### D.1 方向

- `from` = 引用方，`to` = 被引用方；
- `reference`：从 `from` 的参考文献列表读到；
- `citation`：从 `to` 的施引列表读到；
- 两者都表示 `from cites to`，区别是证据视角；
- `related`：非直接引用，必须有 `relation_type` + 结构化 `basis`。

### D.2 去重

键：`(from, to, kind, relation_type)`；kind 为 `citation` 或 `related`。

- 同一对引用方/被引方多次出现：合并为一个边，`locations` 保留全部来源，`confidence=max`，`observed_via` 记录 `reference`/`citation`；
- 自引（from == to）丢弃并记 `self_citation_dropped`；
- 无 relation_type 的 related 丢弃并记 fault；
- 端点无法解析的边走 `coverage.unresolved_edges`，不进图/路径。

### D.3 两跳扩展

后向沿出边走，前向沿入边走。任一深度均保持走向一致。保留全部直接目标，按路径证据强度为新增的二跳目标设置上限。候选和路径共享这套扩展结果，覆盖报告列出停止节点、缺少留存边的方向和被删减的路径。

### D.4 路径

按种子、目标、走向分别选择证据最好的路径。先比较跳数，再比较最弱一跳和平均置信度。路径终点跳回种子时跳过。每个 hop 可通过 `edge_id` 回查原引用边，`step` 标明遍历方向，`direct` 取决于跳数。

### D.5 关联

- 共被引：共同引用方同时引用两篇；
- 文献耦合：两篇共享至少一条参考文献；
- 作者：规范化作者重叠（≥2 共同作者或共同第一作者）；
- 机构：`affiliations` 重叠；
- 数据集/方法：`datasets`/`methods` 显式标签相同；
- 已直接引用/已共被引的对不重复生成；
- 每条 related 有 `basis`、来源、locator、evidence。

## E. 失败处理

| 失败 | 处理 | 状态 |
|---|---|---|
| case.json 缺失/不可读/无 case_id | 写 error 结果（如可写），退出码 2 | `error` |
| 无种子 | 自动选种并标 `seed_auto_selected`；无合适记录则 error | `partial`/`error` |
| 种子无引文记录 | `no_reference_list`/`forward_direction_unavailable` | `empty`/`partial` |
| 材料声明缺失 | `missing_declared_material` | `partial` |
| 只有 URL | `remote_source_not_fetched`，不联网 | `partial` |
| 限流/权限/服务错误 | `source_error` + `errors` + `uncertainty` | `partial`/`error` |
| 分页窗口不完整 | `incomplete_window` | `partial` |
| 参考文献无 ID/标题 | 进 `unresolved_edges`，不补造 | `partial` |
| 元数据冲突 | 主值 + `conflicts` + 来源 | 可 `complete` |
| 撤稿/更正 | `editorial_relation` + flags | 可 `complete` |
| 契约缺字段 | `null` + `unresolved_contract_fields` | `partial` |
| 审计 blocking | 降级并写入 `audit_blocking_downgraded_status` | `partial` |
| 无任何材料 | `no_materials` | `partial`/`error` |

`empty` 只表示“读了材料但没有可用边/关联”；`error` 表示无法生成有效结果。两者都保留 `case_id`。

## F. 测试清单

`tests/test_citation_tracker.py` 共 39 个测试：

1. `test_reference_and_citation_direction` — 方向；
2. `test_two_hop_path_is_not_reported_as_direct` — 两跳且不冒充直接；
3. `test_broken_edge_is_reported_and_not_invented` — 断边；
4. `test_path_avoids_cycle_and_prefers_direct` — 路径防环/直接优先；
5. `test_same_title_different_author_not_merged` — 同名不同文；
6. `test_same_work_different_title_requires_relation` — 同文不同名；
7. `test_preprint_and_journal_versions_merge_with_evidence` — 预印本合并；
8. `test_conflicting_metadata_is_preserved` — 冲突保留；
9. `test_duplicate_edge_is_deduplicated` — 重复边；
10. `test_empty_graph_returns_empty_status` — 空图；
11. `test_partial_window_sets_partial_status` — partial；
12. `test_contract_aliases_keep_case_id` — 契约投影；
13. `test_contract_unknown_required_field_marks_partial` — 契约缺字段；
14. `test_co_citation_has_structured_basis` — 共被引依据；
15. `test_topic_overlap_alone_does_not_create_related_edge` — 主题相似不生成 related；
16. `test_related_edge_without_relation_type_is_rejected` — 无 relation_type 被拒；
17. `test_retraction_flags_and_not_merged` — 撤稿；
18. `test_audit_catches_missing_locator` — 审计缺 locator；
19. `test_audit_detects_complete_with_critical_gaps` — complete + gap 被拦；
20. `test_deterministic_core_output` — 确定性；
21. `test_no_seed_auto_selection_is_flagged` — 自动选种；
22. `test_jats_context_and_html_forward_path` — JATS/HTML；
23. `test_json_declared_graph_direction_and_related` — 声明图；
24. `test_resource_limits` — 资源上限；
25. `test_provider_labels_use_filename_not_directory` — provider 不被目录名污染；
26. `test_crossref_count_is_superseded_by_complete_epmc_list` — 跨源窗口合并；
27. `test_reference_only_stub_does_not_create_version_cluster` — stub 不制造版本簇；
28. `test_scanned_pdf_uses_ocr_when_backend_available` — 扫描 PDF OCR；
29. `test_pubmed_xml_reference_and_ids` — PubMed XML ID 作用域与引用边；
30. `test_jsonl_provider_responses_are_merged` — JSONL 多响应合并；
31. `test_semantic_scholar_references_and_citations` — Semantic Scholar 双向。
32. 嵌套输入、种子证据指针和强类型契约。
33. 防止无 DOI 记录造成不同 DOI 的传递合并。
34. 验证直接邻居进入候选且保留直接路径。
35. 验证超链接注释还原 PDF 中的 DOI；
36. `test_bioc_xml_reference_and_ids` — NCBI BioC REF passage 与 DOI；
37. `test_epmc_backward_hit_count_creates_complete_window` — EPMC backward 窗口；
38. `test_highwire_citation_reference_metadata_is_split` — 出版商 Highwire 字段；
39. `test_bioc_json_reference_and_ids` — NCBI BioC JSON。
