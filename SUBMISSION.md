# 科研知识库问答 · Source-Linked Research KB QA

提交的是一个 **Skill 包**，不是答案包。平台把本包安装到 `/skills/weekly-skill` 后，用 3 个固定案例分别运行基础 Agent 与加载本 Skill 的 Agent；正式案例内容不会预置在本包中。

## 好任务

科研团队真正需要的不是“再读一遍文件”，而是**能回到原文的答案**。同一个结论可能来自已淘汰的版本、某份重复副本、一个没有文本层的扫描件，或者一份权限受限的补充材料；如果回答只写“根据资料显示”，读者无法判断这句话到底能不能用。

本题的难点正好在这里：

- 多文件、跨格式，重复副本与历史版本混在一起；
- 回答必须逐句落到**文件 + 版本 + 页码/段落**；
- 知识库确实没有依据时，要敢说“没有找到”，并说清缺哪类文件/哪段时间/哪个实验；
- 证据冲突时不能擅自选边；
- 换一个人拿着记录，要能重走一遍问答。

这件事值得做成 Skill，因为它把一个“看起来通顺”的聊天结果，变成了团队可以复核、交接、追责的证据链。

## 好作品

### 它是什么

`source-linked-research-kb-qa` 是一个可被 Agent 调用的 Skill：

- 输入：`/input/case.json`、`task.md`、真实资料库；
- 输出：`/app/output/result.json`（按 `output_contract` 投影）+ 一整套可复核清单；
- 运行：`scripts/run_case.py`，纯 Python、无网络、无模型调用；
- 推荐 Harness 使用 `prepare` 生成证据包，逐题核对人群、结局、版本与证据。必要时用 `finalize` 合并通过校验的修订，再用 `audit` 检查交付文件。

### 关键流程

```text
盘点（SHA-256/权限/目录）
  → 抽取（PDF/OCR/DOCX/XLSX/CSV/JSON/… + locator）
  → 元数据（每字段写出处）
  → 去重（内容哈希）与版本（显式说明 + 版本标记 + 内容相似度）
  → 检索（子查询 + 命中/未命中日志）
  → 作答（claim 级 [E#] + 五档不确定性 + 缺证/冲突）
  → 审计（quote 回查、版本混用、状态诚实）
```

### 输入 / 输出约定

- 默认读 `/input/case.json`；材料路径按 case 目录或 `library_root` 解析；
- 默认写 `/app/output/result.json`，并在 `/app/work` 保留 `canonical-result.json`、`qa_pack.md`、`evidence_pool.json`；
- 同时写 `manifest.json`、`catalog.json`、`evidence.json`、`search-log.json`、`operations-log.json`、`duplicates.json`、`versions.json`、`permissions.json`、`inventory.csv`、`index.jsonl`、`qa-report.md`、`audit.json`、`six-dimensions.json`；
- `result.json` 对题目常见的 9 键契约逐键产出：`answers`、`citations`、`supporting_passages`、`evidence_gaps`、`conflicts`、`index`、`versions`、`duplicates`、`status`；
- 同时保留 `case_id`、`internal_status`、`evidence`、`library`、`inventory`、`documents`、`metadata_fields`、`directories`、`version_chains`、`duplicate_groups`、`permissions`、`search_log`、`operations`、`failures`、`uncertainty`、`coverage`、`quality_review`、`contract_notes`、`contract_extras`；
- `status` 映射为 `success/partial/insufficient_input/failed`；`internal_status` 保留 `complete/partial/empty/error`，二者由同一审计结果映射，不会“内部 partial、对外 success”；
- 有 `output_contract` 时按字段/别名投影；缺失的必需字段写 `null` 并降级状态，不编造。

### 适用条件与边界

适用：

- 多文件科研资料库、项目档案、实验室资料、补充材料；
- 需要带来源引用、版本区分、重复处理、权限说明的问答；
- 需要“没有依据时说明缺什么”的审计型问答。

不适用 / 有限：

- 加密 PDF 解密、旧版 `.doc/.xls` 二进制解析、压缩包内嵌全文的自动展开；
- 手写体 OCR 的准确率保证；
- 需要跨语言深层语义蕴含的开放域问答（本 Skill 用可复核词法检索 + 目录模型，不假装是通用推理机）；
- 正式案例的答案不能预置，必须在现场文件上运行。

### 最小调用

```bash
cd /skills/weekly-skill
python3 scripts/run_case.py run \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

Harness 复核时直接按以下步骤执行，可省去前面的 run。

```bash
python3 scripts/run_case.py prepare  --case /input/case.json
# 读 /app/work/qa_pack.md，写 /app/work/answers.md（事实句后写 [E#]）
python3 scripts/run_case.py finalize --case /input/case.json
```

完整示例（合成资料，明确标为示例）见 `examples/README.md` 与 `SKILL.md` 的“最小调用示例”。

## 好效果

### 先说明：这不是平台正式分数

下面是**本包在合成九文档案例上的实际对照**，由 `validation/run_synthetic.py` 生成，结果在 `validation/REPORT.md` / `validation/results.json`。它不是官方 3 个案例的得分，也不包含任何正式案例输出。正式效果由平台在同条件、同案例、基础 Agent vs Skill Agent 的对照中评定。

### 对照设置

- 同一批文件、同一组问题；
- 基线：读同样的文件，按关键词重叠取最高句，直接回答；没有版本、重复、权限、locator 模型；
- Skill：完整跑盘点 → 抽取 → 元数据 → 去重/版本 → 检索 → 引用 → 审计；
- 合成案例包含：精确重复、两条版本链、受限文件、不可读文件、空目录、无文本层 PDF、中文文件名、DOCX 表格、XLSX、文本 PDF、一个知识库没有依据的问题。

### 实测结果（合成案例）

| 指标 | 基线 | Skill |
|---|---:|---:|
| `inventory_coverage` | 0.000 | 0.895 |
| `six_dimensions` | 0 | 1 |
| `citation_valid` | 1.000 | 1.000 |
| `locator_completeness` | 0.000 | 1.000 |
| `abstention_correct` | 0 | 1 |
| `negative_finding_correct` | 0 | 1 |
| `version_current` | 0 | 1 |
| `permission_level` | 0 | 1 |
| `duplicate_evidence` | 0 | 1 |
| `status_honest` | 0 | 1 |

说明：

- 基线的 `citation_valid=1.0` 是因为它只引用自己抄下来的那一句，确实逐字来自文件；但它没有 locator、没有版本、没有权限、没有缺证判断，遇到“量子纠缠/Mars sample”这种知识库没有依据的问题会硬答。
- Skill 的 `citation_valid=1.0` 来自逐条回查：每条 `document_text` 证据的 quote 都在原文中；`locator_completeness=1.0` 表示每条文本证据都有 page/paragraph/line/char 之一。
- `inventory_coverage=0.895` 表示 19 份材料中有 17 份逻辑文档。1 份因权限声明受限、1 份因文件不可读未进入文档集，仍在文件清单中。空白扫描件保留记录，正文为空。
- `status_honest=1` 表示存在不可读/无文本层文件时状态为 `partial`，没有写“全部完成”。

### 回归测试

```bash
python3 -m unittest discover -s tests -v
```

当前 315 项测试全部通过，覆盖：

- 内容哈希去重（不同文件名、同内容）；
- 版本链、当前版本、版本差异（显式说明与文件名标记）；
- 不可读文件、空目录、无文本层 PDF、中文文件名；
- DOCX 表格、XLSX、文本 PDF；
- 知识库无依据时的 abstention 与缺失项；
- “no 12-week follow-up”这类**否定性发现**不被误判为“没有证据”；
- 权限受限的五档不确定性；
- 契约字段投影、`prepare/finalize`、审计无 blocking。

### 对抗评测（本地模拟平台契约）

除了单元测试，还写了一套 **10 个合成案例 / 548 项检查** 的本地评测器
`validation/simulated_eval.py`，模拟平台常见的 9 键契约检查：契约键、状态枚举、
引用逐字回查、line/char 定位、版本组、重复哈希、六维、绝对路径、确定性、密钥与
异常输入。

实测结果：**548 项检查 0 失败**。这轮测试发现并修复了以下真实问题：

1. `result.json` 里的时间戳/耗时/cwd 导致同输入两次运行**不是字节一致**；
2. `library.root`、不可读文件错误信息、symlink target 里带**绝对路径**；
3. 符号链接被跟随，可能读到库外文件；
4. `60 participants` 这类“数字在前”的样本量没有被元数据抽取；
5. `permission_limited` 答案没有写 `missing` 原因；
6. 文件类型/目录层级问题没有专用 handler，被当成普通检索弃权；
7. schema 形态的 `output_contract` 被误当成字段名；
8. 文件名/哈希/旁表证据直接进 `citations`，quote 不是原文片段；
9. 路径式问题（`ddddddd/doc.md`）被 basename 误匹配到所有同名文件；
10. 无文档/无问题/非法 case 的状态与契约字段不一致。

修复后，参考 5 文档 demo 和 9+ 文档 messy case 都能输出
`answers / citations / supporting_passages / evidence_gaps / conflicts / index /
versions / duplicates / status`，且 `status`、`conflicts`、`evidence_gaps` 自洽。

### 可复核入口

```bash
python3 validation/run_synthetic.py
python3 validation/simulated_eval.py
python3 -m unittest discover -s tests -v
python3 scripts/run_case.py audit --case /input/case.json --out /app/output --work /app/work
```

`validation/_work/` 会保留合成案例的完整输入、输出与审计；该目录不放入提交包，避免被误认为正式案例答案。

## 交付清单

| 文件/目录 | 作用 |
|---|---|
| `SKILL.md` | Skill 本体：触发、输入输出、流程、规则、异常、限制、示例 |
| `scripts/` | 实际运行的 Python 脚本（无网络、无模型调用） |
| `templates/` | 元数据字段字典、答案草稿模板 |
| `examples/` | 合成案例、README、示例输出说明（明确标为示例） |
| `tests/` | 315 项离线回归测试 |
| `validation/` | 合成对照脚本与实测报告 |
| `README.md` | 安装、调用、字段、故障排查、维护 |
| `DESIGN.md` | 架构、数据模型、算法与取舍 |
| `EVALUATION.md` | 评测协议、指标、结果、局限 |
| `SUBMISSION.md` | 本文件 |
| `GITHUB_URL.txt` | 公开仓库/目录链接（评审无需登录可打开） |

## 诚实声明

- 本包不包含任何正式案例的预置答案、评分表或隐藏测试；
- 不包含账号、密码、令牌、API Key；
- 合成案例的数字只用于回归测试，不代表真实科研结论；
- 正式案例中若出现本包未覆盖的格式/权限/版本规则，Skill 会记录失败或降级为 `partial`，不会伪造“完成”。


### 1.3.0 专项复核

`tests/test_semantic.py` 使用公开合成样例和临时构造的资料，覆盖当前与历史 p 值、样本量口径、跨行权限期限、同一文件族的版本差异、错误引用回退、受限正文隔离、恢复歧义、过期证据包和交付文件篡改。该组检查用于开发回归，无法估计正式平台分数。模拟评测器逐条计数，引用数量及可读文件范围会影响检查总数。对照程序为关键词首句检索，官方基础 Agent 的增益需由平台另测。

已知限制包括多组别同指标归属、隐含版本关系、自由文本权限和复杂跨语言推理。自动核验只能检查部分数值和结构，需逐句核对语义。恢复写入索引映射，未移动或重写源文件。
