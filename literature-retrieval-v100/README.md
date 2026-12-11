# 学术文献检索 Skill

支持 Python 3.10 及以上，核心运行器只用标准库。将本目录安装为 Agent Skill 后，读取案例原始材料并执行：

```bash
python3 -B scripts/run_case.py --case /path/to/case.json --out /path/to/result.json
```

在平台上可以省略路径参数，按 `/input/case.json`、`/app/input/case.json`、当前目录 `case.json` 依次查找，写入 `/app/output/result.json`。运行器执行保留语料的本地查询、筛选和排序。它保留源快照中已经记录的查询，区分历史数据库响应与本次本地完整词项匹配。状态由运行结果决定，人工复核可进一步补全正式案例的字段。

## 筛选简报与复核回路

生成一个本机浏览器可打开的离线页面。

```bash
python3 -B scripts/run_case.py --case examples/case.json --out ./result.json \
  --review-out ./literature-review.html --diagnostics ./contract-check.json
```

示例是接口演示。实际使用时换成本次案例文件。简报开头显示研究问题、状态和候选缺口。每条候选显示一段相关性依据及来源位置，更多证据按需展开。边界项按已有筛选优先级展示，查询区区分本地命中与留存响应。诊断 JSON 的 `review_focus` 单列前三条候选和前五条边界项，完整记录仍在证据 JSON。导出物不请求远程资源；点击 DOI 会打开对应站点。

在简报展开「记录人工判断」，选择决定、来源字段，填写逐字短引和理由，再点「下载复核 JSON」。在相同案例上加 `--reviews ./screening-reviews.json` 重跑。若首轮有 `--manifest`，保留同一计划。复核包须匹配原始案例 ID，原文片段会按来源及字段位置重查。必选方法和硬约束仍然适用；仅有有明确解释、可定位的原文才适合确认必选概念。已有计划对同一记录写过判断时，请保留一份，重复判断会提示冲突。预演可检查复核包的案例归属，运行后才能确认引文。简报引用本地原始材料路径，分享时请按材料权限处理。

## 从自然语言开始

提供研究问题、目标条数和实际文献材料即可进行首轮检索。`origin: current_question` 记录当前问题产生的本地查询，`origin: retained_query` 记录材料中的历史检索。前者按词组匹配、材料内区分度和题名证据排序。支持部分中文学术表达的英文对应。未覆盖的跨语种表达可能需要补充显式概念。同一概念的拼写变体和翻译共记一次。用户提供的布尔式、硬约束和引文范围仍用于正式筛选。

明确要求原始实证研究时，摘要中的样本或测量措辞、研究流程、数据复用由原文位置支撑。可识别的方案和复用工作保留为背景。研究角色仍不明的条目提示复核。候选不足时，优先核对简报中的边界项与未命中的概念。首轮状态和文献覆盖限于留存材料。

当问题明确包含系统识别的方法、对象或人群，且没有显式检索计划时，首轮需能回查这些条件的文献原文。方法名出现在其他方法的论文中时，会检查摘要有没有本研究采用该方法的依据。对照、歧义与证据缺口保留在待核列表。问题中明确有方法比较或多个备选条件时，自动流程避免单方面强制其中一个。术语和研究设计判断覆盖有限，必要时可用实际原文补录核验。

## 开放式问题的长摘要排序

问题没有显式计划、方法条件或可识别的范围条件时，运行器在保留可定位的词项证据基础上，以摘要和题名的词频、材料内区分度和文档长度共同排序。长摘要中的重复词不会按次数直线加分。词项和概念命中的最低支持要求仍然适用。明确条件、已有计划和引文任务走各自的证据流程。

## 按条件核验证据

运行器先汇集当前问题和留存查询的候选，然后核对题名或同一个摘要句子里的证据。不同条件可以来自同一篇论文的不同句子。一项方法或任务条件只得到既往研究、未来工作或明确否定的陈述时，标记待核。通过各条件的记录才进入排序。查询日志保留 `scope_clauses` 和 `scope_verified_ids`，待核条目保留缺失条件和已有证据。

自然语言问题里的 `using`、`during`、`evaluated on`、`evaluated against` 等明确措辞可提供条件边界。也支持常见的对象前置和方法前置问句。按要求排除参考译文时，需要文中支持无参考推断。随机试验和现场试验要求各自对应的设计证据。对语序复杂、歧义或跨语种的问题，可在输入或补充计划显式给出 `search_scope`。一项条件的 `all_of` 需要命中每组至少一个表达，各组证据须在同一个题名或摘要句子中。不同条件均须通过。如原始案例给出 `search_scope`，补充计划继承该范围。

```json
{"search_scope": [
  {"label": "研究指标", "all_of": [["long-term retention", "delayed recall"]]},
  {"label": "研究方法", "kind": "method", "all_of": [["retrieval practice", "repeated testing"]]}
]}
```

## 输入与检索计划

`case.json` 包含案例标识和 `output_contract`。优先使用 `case_id`，兼容 `caseId` 和 `id`，保留输入值和类型。支持 `question`、`task`、`prompt` 等问题字段，及 `facets` 与 `terms`、`keywords`、`words` 表达的检索范围。已知结构下可直接读取嵌套 Crossref、Europe PMC、出版方 JATS XML、带书目元数据的 HTML、记录数组、CSV、TSV 和 JSONL。路径在来源清单内声明，采用相对 `case.json` 或计划文件的路径。可以显式提供来源类型。有来源路径清单时，运行器读取清单文件；否则只扫描输入目录下可读取的结构化来源。对非通用格式，Agent 从提供的材料中提取需要的字段后，在计划中保留原文件定位。

| 计划字段 | 值与含义 |
| --- | --- |
| `question` | 实际研究问题 |
| `sources` | 来源路径字符串或带 `path`、`provider` 的对象列表 |
| `records` | 从材料提取的记录对象，填入实际查到的 title、authors、year、venue、doi、abstract 及 `evidence_locator` |
| `concepts` | 从概念名到一组同义表达的映射 |
| `queries` | 查询对象列表，含 `text`、`purpose` 和 `groups`。组内 OR、组间 AND |
| `constraints` | `year_from`、`year_to`、`languages`、`types`、`exclude_terms`、`required_concepts` |
| `reference_graph.edges` | 实际保留的 `from` → `to` 有向边，其中 `from` 引用 `to`，值可为保留的 ID 或 DOI |
| `reference_search` | 按显式种子追踪引文，详见下文 |
| `constraints.prefer_published` | 当来源有正式出版版与预印本的明确关系，并且正式版符合本案条件时，只保留正式版作为主候选 |
| `import_state.existing` | 旧状态记录或 ID 列表，仅用于生成增量计划 |
| `import_batch` | 指定要导入的记录或 ID 列表，或 `{ "path": "batch.json" }`。逐条处理，即使记录未进入检索前 k |
| `screening_reviews` | 对本案真实记录的复核，见下方示例 |
| `contract_map` | 将案例的目标字段映射到已有结果字段，例如用 `coverage.query_contributions` 指向各轮检索贡献 |
| `k` | 结果上限，默认 10 |

在原始案例上使用计划：

```bash
python3 -B scripts/run_case.py --case /path/to/case.json --manifest /path/to/search-plan.json --out /path/to/result.json
```

## 出版方网页及留存状态

HTML 读取页面明确提供的文章级书目标签和可唯一归属的 ScholarlyArticle JSON-LD。来源保留原始标签及行号。网页摘要性描述带有 `abstract_kind: source_summary`，实际摘要标为 `source_abstract`。arXiv 的显式版本地址优先于通用论文地址。普通导航和推荐链接不会生成候选或引文。缺少可验证的文章元数据时，改由 Agent 读取原材料并提供可定位的提取依据。

`coverage.source_assessment` 记录留存捕获中的数据库、查询、状态以及可知的返回数量。只有原响应确实明确报告零结果、查询与本轮匹配且没有其他来源故障时，才将无候选结果标为 `empty`。留存响应报错且已有其他证据时保留可用结果，标为 `partial` 并写明出错位置。

## 预演及契约投影

加 `--dry-run` 可预览查询、数据来源声明和字段映射。它不会读取声明的检索响应、联网、创建或覆盖结果。正式运行加 `--diagnostics /app/work/contract-check.json` 可保存字段检查，加 `--canonical-out /app/work/literature-evidence.json` 可单独保存完整证据，供审计脚本读取。

原契约可以是字段列表、字段说明或使用 `properties`、`required` 的 JSON Schema。运行器检查常用结构，包括嵌套必填、类型、枚举、数组数量、局部 `$ref` 和 `additionalProperties: false`。对于显式禁止附加字段的对象，脚本按契约逐层投影，候选和来源列表中的对象也适用。JSON Schema 未列为必填且无可用来源的字段可以省略。完整 JSON Schema 仍可由评测方独立校验。未能匹配字段时，诊断指出缺失位置，已获得的证据保留在完整证据文件中。

在计划的 `contract_map` 中可用路径、对象或列表投影，从可复查的已有字段生成契约所需结构：

```json
{
  "contract_map": {
    "deliverable": {"from": "candidates", "items": {"name": "title", "rank": "rank", "anchors": "sources"}},
    "execution": {"state": "status", "limitations": "uncertainty"}
  }
}
```

`items` 的字段路径相对于每条候选，其余字段路径相对于完整结果。映射只用于原契约中声明的字段。案例标识始终从原输入取得。

需要独立可编辑候选表时，加 `--table-out /app/output/candidates.tsv`。表中包含 DOI、排序和来源定位，JSON 的 `artifacts` 保存实际文件路径、数量和校验值。原契约字段若有其他名字，可把它映射到 `artifacts`。

`queries[].exclude_terms` 只约束该轮本地词项检索，历史库命中单独保留。案例的 `constraints.year_basis` 可指定 `bibliographic`、`online` 或 `print`，筛选依据缺失时进入待核状态。`constraints.exclude_retracted: true` 才执行排除，依据是材料中明确保留的撤稿或撤回关系，或 Europe PMC 原论文的 `Retracted Publication` 标签。撤稿通知、关注声明和原论文分开记录。Core 响应的 `commentCorrectionList` 保留关系方向及原始位置，Lite 响应的文献类型只能证明状态。更正和部分撤稿单列。没有留存声明的记录没有据此得到全局状态判断。

### 保留并执行布尔查询

当 `queries` 明确给出查询文本、且没有指定词项组时，可以使用大写 `AND`、`OR`、`NOT`、括号、双引号，以及 `title:`、`abstract:`、`title_abs:` 字段限定。运算顺序为 `NOT`、`AND`、`OR`。例如 `title:("forest bird" OR "passive acoustics") AND NOT title:"protocol"`。按字段作否定筛选时，缺失字段标为待核。已提供的词项组仍按原规则执行。

布尔匹配只在留存标题和摘要中执行，不复刻数据库专用语法。收到不支持的字段限定时，明确标注本地未执行；原式仍可与对应的真实留存响应绑定。`query_iterations` 分别保留本地匹配、待核数量、留存响应中的命中和最终入选增量。

### 需要明确方法或实验对象时

可用 `constraints.evidence_requirements` 指定文本证据规则。例如把明确的数据采集措辞和方法词分别作为一组。每组内匹配其一，所有组必须在同一个保留片段中出现。需要在同一句内验证时，设置 `unit: "sentence"`。相邻句里的词项仍保留为待核材料，不能通过该规则。句界用常见中英文标点判断。默认仅查摘要，网页摘要性描述需由规则显式允许。规则名称、词组、来源、字符范围及未确认项都可回查。词项靠近只能说明文段支持优先审阅，方法与结果的含义仍须核实。

案例已经指定的限制、必选概念和引文种子会保留。工作计划可补充或收紧范围。先检查待核候选，尤其是缺少方法描述的记录，再决定是否需读原文。

## 留存 PDF 的书目信息

可把 PDF 放入 sources。在有 Poppler 的环境，脚本通过 pdfinfo 和 pdftotext 复查嵌入标题是否出现在第一页，并从该页同标题的自引文区提取可证实的 DOI 等书目信息。只看到其它文献的 DOI 时留空。保留元数据字段和页码，扫描件或未确认的标题进入人工提取队列。此功能不解析全文、结果或 PDF 引文列表。

## 留存查询归因

从 Crossref 的 message.query.search-terms、Europe PMC 的 request.queryString 或留存查询封套读取原查询并保存字段位置。只有相同查询原文才绑定历史返回记录。本地词项匹配仍按单独的查询规则计算。可在 query_contributions 中复查独立的新返回记录，审计器会校验原查询字符串。

## 跨来源书目身份

带命名空间并且在留存记录中有明确 DOI 对应的 PMID 或 PMCID 可将引文条目接到同一书目。保留两端原始字段，独立审计器会验证标识和 DOI 的原值。同一标识指向多个 DOI 时列入待核；仅有未标注来源的数字 ID 不推进归并。

## 指定种子的引文检索

```json
{"reference_search": {"seeds": ["PMID:12345678"], "direction": "backward", "max_depth": 1}}
```

示例 ID 仅演示接口。正式执行可填真实 DOI、PubMed ID（`PMID:` 或 `MED:`）或已提供记录的 ID。`direction` 支持 `backward`、`forward`、`both`，`max_depth` 支持 1 或 2。默认返回种子一至两跳范围内的作品。若要同时纳入种子，设置 `include_seeds: true`。默认候选必须有保留路径。专门执行词项及引用的并集时，可按任务明确设置 `require_connection: false`。

脚本解析已给出的 Crossref `reference`、Europe PMC 参考文献和施引响应的条目、JATS 文末有 DOI 的参考文献，以及显式引文图。出版版本及同行评审的关系单列，`citation_paths` 只使用实际引文。同一条边可以有多个保留来源。缺少端点书目时保留边及其证据。两跳追踪可经过只有 DOI 或无冲突 PMID、PMCID 的中转节点，完整书目的下游作品可进入筛选。路径用 `intermediate_metadata_unavailable` 标明缺书目的中转节点。这些节点不会作为文献候选。分页缺口按已留存的唯一端点与来源报告数比对。页内没有 DOI 的文献可保留命名空间内的来源标识。

## 复核计划

`screening_reviews` 中的 `record_id` 或 `doi` 必须来自本次读入的语料。判断可为 `include`、`context` 或 `exclude`。纳入项可加 `role: supporting`，以区分直接研究和辅助证据。复核必须提供有依据的理由，以及标题或摘要里能定位的短片段。可指定来源文件和字段指针消歧，也可用 `confirms` 指明某片段所支持的命名概念。运行器逐条检查片段确实存在，再接纳复核结论。证据片段定位成功只确认引文可复查，解释仍以题面和实际研究设计为准。

```json
{"screening_reviews": [{"record_id": "record:1", "decision": "include",
  "reason": "示例记录确实以观察笔记校准为主题。",
  "evidence": [{"field": "title", "quote": "Observation notebook calibration", "confirms": "method"}]}]}
```

## 输出与复核

`candidates` 列出审核候选。DOI 优先去重，无 DOI 时用同标题、同首作者姓氏、同年份交叉识别。存在冲突时，候选级别保留各来源的原值；书目字段优先采用出版方，其次结合 Crossref 和其他数据源。候选携带每个字段的证据位置、真实查询与相关性命中位置。来源提供纸本刊期和在线出版两个年份时，默认引用刊期年份并同时保留在线年份。若案例对时间口径有特殊要求，按案例所需日期复核。 Europe PMC Core 的期刊全名、明确的纸本和电子出版日期保留嵌套字段位置。期刊简称仅在原始书目明确提供对应全名时作等价处理。Lite 的文献类型按分号拆分，避免把撤稿通知误作研究论文。结构化作者名单保留集体作者；同等来源优先采用该名单，保留不同观察的冲突。JSON 证据使用 JSON Pointer，表格与 XML 的数字索引指向归一化的行或文章序号，从零开始。若有 `original_locator`，实质证据以该来源位置复核。

`coverage` 记录查询贡献、去重前后数量、可确认的概念及待复核项。引文扩展只使用保留的原始引文边，缺书目端点保留在待核列表。词项匹配带有原片段、归一化字段内的字符范围及字段指针。词项命中是初筛，主题相关性、语言和版次冲突仍需按题面核对。覆盖记录中的 `screening_focus` 按距离核心条件的差距排序，供优先检查。 排序记录分别给出原始命中轮数和独立的查询证据片段数。相同来源字段内重复或重叠的片段按一处证据计入排序，查询日志仍保留每轮。古旧、跨语言或摘要缺失的结果可能需要人工找回。没有联网、全局新颖性或最新文献的推断。

`status` 为 `complete`、`partial`、`empty` 或 `error`。`error` 返回非零退出码，并尽可能留下结构化结果。`change_log` 记录实际运行操作。导入仅产生变更提案。支持保留来源中可唯一确认的 DOI 和 PMID/PMCID 映射。旧状态中同一作品的互补字段可合并，确实不同的值则保留为冲突。每项变更保留已知旧值、新值和两端字段位置；身份或字段冲突进入待核。可反复读取同一旧状态并得到同一提案。

检查证据可否回放：

```bash
python3 -B scripts/audit_result.py --case /path/to/case.json \
  --result /path/to/result.json --work-dir /path/to/work
```

审计逐项复算候选书目字段和冲突值。可以定位指向其他 DOI 的记录、存在但属于其他字段的来源指针，以及修改后缺少原始证据的字段。复算确认的是本案例保留材料中的值。

校验复查本地路径、字段指针、片段字符范围、候选 DOI 和原始图边端点。它也可用于将平台运行目录复制到本地后的审计。出版日期和研究结论仍需按来源语义人工判断。

## 最小示例

`examples/case.json` 含一个虚构的接口示例，不参与评测。

```bash
python3 -B scripts/run_case.py --case examples/case.json --out /tmp/literature-example-result.json
```

示例输出摘要 `{"case_id":"interface-example","status":"complete","candidates":[{"record_id":"record:1","rank":1}]}`。真实结果还包含证据路径和契约字段。

## Package self-check

Offline integrity check (no network, no attempt creation):

```bash
python3 scripts/self_check.py --run-tests
```

It verifies the required Skill files, frontmatter, Python compilation, secret-like patterns, and that no trace/cache is shipped inside the package.

## Regression tests

```bash
python3 -m unittest -q tests/test_sentence_boundaries.py
python3 scripts/self_check.py --run-tests
```

The sentence tests cover abbreviations, decimals, et al., Fig. and Chinese punctuation. Self-check covers package integrity and leak patterns; no network.


## 补查遗漏与复核方法证据

开放问题的默认检索按文献篇幅校正词项分数。若诊断显示关键方向缺失，可在补充计划写一个最多 240 字符的 `recovery_query`。新词只在论文还能定位原问题词时增加排序权重。原始查询和替代表述均保留，替代词的原文另有标记。原问题只有一个词项有支持时，可用同一个题名或摘要句中紧邻的三个不同替代词核实术语转换。带有明确筛选条件、已有检索式或有引文范围的案例沿用原筛选路线。已有计划中需保留的字段随补充计划一并传入。

在留存书目中，可为同一篇研究附上正文方法、补充材料或作者说明的一段逐字原文。保留原摘要，另存以下字段。

```json
{
  "method_evidence": {
    "text": "The exact text retained from the named source.",
    "url": "https://example.org/paper#methods",
    "section": "Methods"
  }
}
```

`screening_reviews` 的证据可使用 `field: "method_evidence"` 并指向该记录的 `/method_evidence/text`。理由应说明原文满足什么条件。审计会复查引文片段、所属记录、章节和链接。若题面明确要求从该字段寻找同句证据，也可在 `evidence_requirements` 的 `fields` 中列入它。方法原文不会参与普通词项打分或默认的自动方法核查。


### 使用材料中的缩写定义

对于开放研究问题，运行器会在所给题名和摘要中识别作者明确使用的“全称 (缩写)”及“缩写 (全称)”。每次最多使用三条同一语料中只有一个被观测到的释义，对两字母缩写或从全称反查缩写要求两条独立的定义。候选仍需有其他原问题依据，或查询本身只含这一概念。首轮合格结果排在前面，缩写扩展只补充余下名额。满额时，诊断的 `review_focus.abbreviation_followup` 最多保留三篇可复核的扩展结果。查询计划的 `corpus_abbreviations` 记录定义出处和实际命中的文本形式。词义在其他数据库仍可能不同。显式筛选条件、既有查询式与引文范围继续沿用各自的核验方式。


### 核实原始研究与实际方法

明确要求原始实证或实际采集的数据时，入选依据需要指向本项研究已执行的招募、分组或测量等原文。试验计划、系统综述和仅复用既有数据的研究留作背景。留存摘要若只能说明计划或主题，诊断会提示核实原始采集。只要求原创论文时，未确认原始采集的相关论文可以保留，便于查找材料、方法和计算类研究。作者实际使用某方法与原文明确否认使用该方法分别记录，后者不会满足该方法条件。方法名用名词表达时，候选的动词表达可由同句作者手段和研究对象共同支持。审核后可以提交来源可复查的补充证据。证据审计检查具体原文与位置，研究判断仍需结合案例实际需求。

## GitHub

Public source: https://github.com/workeveryday114/-/tree/main/literature-retrieval-v100

## 精确深度引文

`reference_search` 支持可选 `min_depth`，用于表达“只返回第二跳”而不是把第一跳也放进结果。默认 `min_depth: 1`，不改变既有行为。

## 调用与环境

平台把本目录安装到 `/skills/weekly-skill`。先读 `/input/case.json`、`task.md` 和 `environment/resources.yaml`（若存在），再运行。预算为 64 次请求、900 秒、每次 16384 tokens。输入指纹写入 `/app/work/input-manifest.json`，变更写入最终结果的 `change_log`。
