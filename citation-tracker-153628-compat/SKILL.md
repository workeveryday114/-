---
name: citation-tracking-discovery
description: 从种子论文出发做可复核的引文追踪与关联文献发现；读取 /input/case.json 与留存材料，构建带方向、来源、定位和证据的引文边，最多两跳扩展，输出候选、版本簇、逐跳路径、覆盖缺口与诚实状态。
---

# 引文追踪与关联文献发现

## 用途

在**只使用案例实际提供的材料**（Crossref / Europe PMC / JATS / 出版方 HTML / PDF / CSV / 留存引文图）时，从种子论文出发：

1. 后向追踪：沿 seed 的参考文献找方法、数据、理论出处；
2. 前向追踪：沿施引文献找后续改进、复现、质疑；
3. 关联发现：共被引、文献耦合、共同作者/机构、共享数据集/方法；
4. 身份合并：DOI、标题、作者、年份、卷期，预印本/会议版/期刊版/增补版；
5. 路径解释：seed 到远端文献的逐跳引用链；
6. 证据与异常：每条边可回查，空结果、断边、限流、权限、缺元数据、撤稿/更正有说明。

**不负责**普通关键词检索、全文阅读、引文内容语义理解、未经授权的在线抓取或实时联网补数。

## 触发条件

用户或平台给出以下任一情况时使用：

- `/input/case.json` 含 `seed` / `seeds` / `seed_paper` 等字段（DOI、PMID、PMCID、arXiv、OpenAlex 或标题）；
- 任务要求“从这篇论文出发找后续工作/方法出处/文献网络”；
- 需要“引用边、施引文献、被引文献、两跳路径、版本合并、共被引/耦合”；
- 已有留存 Crossref、Europe PMC、JATS、HTML、PDF 或引文图，需要整理成可复核结果。

如果输入只有研究问题和关键词，没有种子论文，应改用文献检索 Skill；本 Skill 只在无法识别种子时做**有记录的自动选种**并标 `partial`，不冒充检索。

## 输入

| 输入 | 必需 | 说明 |
|---|---|---|
| `/input/case.json` | 是 | `case_id`、种子、方向/深度、材料声明、`output_contract` |
| `task.md` | 否 | 仅用于确认任务边界，不作为文献证据 |
| 留存材料 | 是 | 实际文件：Crossref/Europe PMC/OpenAlex JSON、JATS XML、HTML、PDF、CSV/TSV、JSON 引文图 |
| `output_contract` | 否 | 字段列表或 JSON Schema；按别名投影，保留 `case_id` |

材料声明支持 `sources`、`materials`、`files`、`documents`、`reference_graph`、`citation_graph`、`provider_responses` 等常见键；相对路径按 `case.json` 所在目录解析，也接受 `/input`、`/app/work`。没有声明时可自动发现案例目录和 `/input` 下的材料，但不会读取答案/评分/标准答案类文件。

## 输出

默认在 `/app/output` 写：

- `result.json`：按案例契约投影的主结果；
- `result.evidence.json`：完整规范结果（不受契约裁剪）；
- `result.audit.json`：交付验收和源审计报告。

同时在 `/app/work` 保存 `canonical-result.json`、`evidence-audit.json` 和 `review-queue.json`。如果案例明确只允许一个文件，加 `--result-only`，证据和验收报告留在工作目录。

`result.json` 的核心字段：

| 字段 | 内容 |
|---|---|
| `case_id` | 原样保留 |
| `seeds` | 种子、请求的 ID、来源、证据、是否在材料中、版本/撤稿状态 |
| `edges` | `from`、`to`、`direction`、`relation_type`、`source`、`locator`、`evidence`、`context`、`confidence`、`locations` |
| `candidates` | 排序候选、版本、深度、`evidence_role`、`relation_reason`、`provenance`、`score_components`、flags |
| `version_clusters` | 成员、合并证据、冲突、状态 |
| `paths` | 逐跳 `source` + `locator` + `evidence` + `confidence`，区分直接/间接 |
| `related_edges` | 非引用的结构化关联（共被引/耦合/作者/机构/数据集/方法） |
| `coverage` | 种子、方向、层数、窗口、缺口、剪枝、来源指纹、身份统计 |
| `errors` | 真实执行/读取错误 |
| `uncertainty` | 元数据冲突、可能未合并版本、撤稿、方向不可用等 |
| `status` | `complete` / `partial` / `empty` / `error` |
| `process` | 0 次模型请求、0 次远程请求、运行时间、文件数 |
| `quality_review` | 审计摘要、契约投影结果 |

## 执行步骤

1. **先看计划和契约，不先编结果。**

   ```bash
   cd /app/work
   python3 -B /skills/weekly-skill/scripts/run_case.py --dry-run
   ```

   检查输出中的 `seeds`、`materials`、`direction`、`max_depth`、`contract`。若材料缺失或种子为空，先修正输入，不要补造。

2. **跑一次，尽早留下可审计结果。**

   ```bash
   python3 -B /skills/weekly-skill/scripts/run_case.py
   ```

   默认读 `/input/case.json`，写 `/app/output/result.json`、`result.evidence.json` 和 `result.audit.json`。需要指定路径时使用 `--case`、`--out`、`--work`、`--input-dir`；只允许一个文件时加 `--result-only`。

3. **看覆盖与缺口。** 重点看 `coverage.gaps`、`coverage.incomplete_windows`、`coverage.unresolved_edges`、`coverage.stop_reasons`：
   - 没有前向记录：`forward_direction_unavailable`；
   - 分页只拿到一部分：`incomplete_window`；
   - 参考文献缺 ID：`unresolved_citation_edges`；
   - 材料声明缺失/只有 URL：`missing_declared_material` / `remote_source_not_fetched`。

4. **看路径和候选。** 对 `paths` 逐跳核对 `step`、`source`、`locator`、`evidence`。两跳必须有两个 `hops` 且 `direct=false`；共被引/耦合只能出现在 `related_edges`，不能伪装成引用链。

5. **看身份合并。** `version_clusters` 中每个多成员簇必须有 `merge_evidence`；字段差异在 `conflicts`；`uncertainty` 中可能出现 `possible_unmerged_version`。不要为了“干净”手工合并没有 DOI 或版本关系的同名论文。

6. **交付验收。** 运行后检查 `result.audit.json` 的 `ok` 和 blocking；重跑只读核验：

   ```bash
   python3 -B /skills/weekly-skill/scripts/run_case.py --verify-delivery
   ```

7. **看证据审计。**

   ```bash
   python3 -B /skills/weekly-skill/scripts/audit.py \
     --result /app/output/result.json --case /input/case.json \
     --out /app/work/evidence-audit.json
   ```

   有 blocking 时，先修材料解析或结果字段；不能通过修改状态来“消除”问题。

7. **按案例契约交付。** `run_case.py` 已按 `output_contract` 投影并保留 `case_id`；若契约要求别名（如 `papers` → `candidates`、`citation_edges` → `edges`），脚本会映射。契约缺失的必需字段会写 `null` 并把状态降为 `partial`。

8. **自查后再结束。** 检查 `status` 是否诚实：有缺口/未解析端点/部分窗口时不能写 `complete`；无引文时写 `empty` 并说明原因；案例本身不可读时写 `error`。

## 边方向契约

`from` **永远是引用方**，`to` **永远是被引用方**。

| `direction` | 含义 | 证据来源 |
|---|---|---|
| `reference` | `from` 的参考文献列表包含 `to` | 读 `from` 的 bibliography |
| `citation` | `to` 被 `from` 引用（读 `to` 的施引列表） | 读 `to` 的 citing-article list |
| `related` | 非直接引用；必须带 `relation_type` 和结构化 `basis` | 共被引/耦合/作者/机构/数据集/方法 |

`reference` 和 `citation` 的语义方向相同（from cites to），区别是**证据视角**：从引用方书目读到，还是从被引方施引列表读到。`edges[].locations` 保留多次观察。

路径：

- `step=reference`：沿 `edge.from → edge.to` 走（后向）；
- `step=citation`：沿 `edge.to → edge.from` 走（前向）；
- `path_type=reference_chain` 或 `citation_chain`，**不混合方向**；混合方向只是共被引/桥接关联，放在 `related_edges`；
- `direct=true` 当且仅当 `depth=1`。

## 去重键与合并规则

按优先级：

1. **DOI 完全一致**（大小写归一、去 URL/`doi:` 前缀、去尾标点）；
2. **唯一 PMID / PMCID / arXiv ID**；同一 accession 指向多个 DOI 时记 `identifier_conflict`，不强行合并；
3. **显式版本关系**：`is-preprint-of`、`has-preprint`、`is-version-of`、`is-same-as`、`published-as` 等，且来源/定位/证据齐全；
4. **精确标题 + 第一作者 + 年份（±1）+ 作者列表兼容**。标题相似、副标题不同、大小写不同都不自动合并；
5. 卷/期/页码只作为佐证，不作为主键。

绝不合并：

- 同标题不同第一作者（记为 `same_title_different_first_author`，保留两篇）；
- 无 DOI、无版本关系、仅标题相似的不同论文；
- 撤稿通知与被撤稿论文（保留 `editorial_relation` 和 flags，不合并）。

合并后保留：

- `versions`：每个实际版本（预印本/会议版/期刊版/增补版）的 DOI、标题、年份、 venue、来源；
- `merge_evidence`：每条合并的 kind、来源、定位、说明；
- `conflicts`：标题/年份/venue/卷期/作者顺序差异，标 `version_variant` 或 `metadata_conflict`；
- `possible_duplicates`：疑似但未合并的对，写入 `uncertainty`。

## 关联发现规则

只允许有结构化依据的 `related` 边：

| `relation_type` | 依据 |
|---|---|
| `co_citation` | 至少一个共同引用方同时引用两篇；记录引用方与 locator |
| `bibliographic_coupling` | 两篇的参考文献列表共享至少一条被引记录；记录共享目标 |
| `shared_author` | 作者名规范化后重叠；至少两个共同作者或共同第一作者 |
| `shared_institution` | 机构字段规范化后重叠 |
| `shared_dataset` | 两篇的 `datasets` 字段有相同明确标签 |
| `shared_method` | 两篇的 `methods` 字段有相同明确标签 |

**不做**：标题/摘要词重叠、主题相似、高被引、同期刊、同关键词直接生成 related 边。高被引只作为 `cited_by_count_context`，不参与排序。

## 异常与状态

| 情况 | 处理 |
|---|---|
| 种子无引文记录 | `empty` 或 `partial`；`gaps` 说明无后向/前向记录，不补造 |
| 新预印本无施引 | `forward_direction_unavailable`，但若材料明确给 0 条施引则视为已覆盖 |
| 分页/窗口不完整 | `incomplete_window`，状态 `partial` |
| 参考文献无 ID/标题 | 该边进 `coverage.unresolved_edges`，不进入路径 |
| 限流/权限/服务错误 | 保留错误响应，`errors` + `uncertainty`，状态 `partial`/`error` |
| 元数据冲突 | 选主值，同时保留 `conflicts` 和来源 |
| 撤稿/更正 | `editorial_relation` + flags；候选保留但标 `validity`，降权 |
| 只有 URL 没有留存响应 | `remote_source_not_fetched`，不联网补 |
| 契约字段缺失 | 输出 `null` 并降为 `partial` |
| 审计 blocking | 状态降为 `partial`，不能写 `complete` |

`status` 语义：

- `complete`：种子解析成功，方向覆盖有材料依据，无关键缺口/断边/部分窗口/审计 blocking；
- `partial`：有可交付结果，但存在缺口、部分窗口、未解析端点、契约缺字段或审计问题；
- `empty`：读取了材料但没有可用引文边/关联；
- `error`：案例不可读、无有效种子或无法生成结果；仍写 `case_id` 和错误说明。

## 资源与运行预算

- 纯 Python 标准库；不调用模型、不联网；
- 默认 64 次模型请求/900 秒预算下，脚本通常只占几秒，模型请求为 0；
- Skill 资源 ≤50 个 UTF-8 文本文件、每个 ≤500KB、总计 ≤2MB；无 symlink；
- PDF 文本层依赖系统 `pdftotext`（Poppler）；无文本层时自动尝试 `rapidocr_onnxruntime`/`pytesseract`/`tesseract` + `pdftoppm` OCR；全部不可用时记 `ocr_unavailable`，不伪造全文；OCR 边标 `ocr_heuristic` 并降权。

## 测试

```bash
cd /skills/weekly-skill
python3 -m unittest discover -s tests -v
```

测试覆盖：方向、两跳、断边、同名不同文、同文不同名、预印本合并、冲突、空图、重复边、路径、partial、契约投影、共被引、主题相似不生成 related、撤稿、审计、自动选种、JATS/HTML/PDF/OCR、声明图、确定性、资源上限、跨源窗口合并、provider 推断、reference-only stub 不制造版本簇。

端到端模拟案例：

```bash
python3 validation/simulate_10_cases.py --out /tmp/citation-sim
```

10 个案例的输出、断言和修复记录见 `SIMULATED-CASES.md`。

## 不要做

- 不编造 DOI、标题、作者、引用边、全文、覆盖率或分数；
- 不把高被引当相关，不把主题相似当方法相关；
- 不把预印本和期刊版重复算成两篇；
- 不把共被引/耦合路径写成引用链；
- 不用预制答案替换实际运行；
- 不读取或复用第三题固定案例答案；
- 不把 `partial`/`empty` 写成 `complete`。

## 维护

- 解析器入口：`scripts/sources.py`；
- 身份/版本：`scripts/identity.py`；
- 图/路径/关联：`scripts/graph.py`；
- 扩展与剪枝：`scripts/expand.py`；
- 排序：`scripts/rank.py`；
- 契约：`scripts/contract.py`；
- 审计：`scripts/audit.py`；
- 主入口：`scripts/run_case.py`。
