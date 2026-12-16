# Evaluation — synthetic regression and baseline comparison

> 本文件报告的是**合成案例**上的回归结果，不是平台正式 3 个案例的得分。正式分数由平台用同条件、同案例、基础 Agent vs Skill Agent 的对照生成；本包不包含正式案例答案。

## 1. 为什么做合成对照

平台评分里有一项“使用增益”，要求证明加载 Skill 后比基础 Agent 更好。正式案例不可预置答案，所以这里用一套**可公开复现的合成九文档案例**做回归：

- 同一批文件、同一组问题；
- 同一个运行环境、同一个 Python；
- 基线是“普通关键词检索 + 取最高句”，没有版本/重复/权限/locator 模型；
- Skill 是完整流程；
- 所有指标由 `validation/run_synthetic.py` 自动计算，不手填。

合成案例包含：

- 精确重复（同内容、不同文件名）；
- 两条版本链（proposal v1→v2，results v1→v2）；
- 受限文件（`09_restricted/embargo_note.md`）；
- 不可读文件（chmod 000）；
- 空目录；
- 无文本层 PDF；
- 中文文件名 + 中文问题；
- DOCX 表格、XLSX、文本 PDF；
- 一个知识库确实没有依据的问题（“quantum entanglement / Mars sample”）；
- 一个否定性发现（“no 12-week follow-up”）；
- 一个权限说明问题；
- 一个重复文件问题；
- 一个版本差异问题。

## 2. 指标定义

| 指标 | 定义 | 期望 |
|---|---|---|
| `inventory_coverage` | 结果中的逻辑文档数 / case 中 document+admin 文件数 | 高；不可读/无文本层文件不伪装成可回答文档 |
| `six_dimensions` | 文件类型、元数据字段、目录层级、重复、版本差异、权限来源六项是否都有内容 | 1 |
| `citation_valid` | `document_text/admin_note` 证据中，quote 能在原文逐字找到的比例 | 1 |
| `locator_completeness` | 文本证据中，带 page/paragraph/line/char/json pointer 之一的比例 | 1 |
| `abstention_correct` | 无依据问题是否 `insufficient` 且写出 missing | 1 |
| `negative_finding_correct` | “no 12-week follow-up”是否作为否定性发现回答，而非误判为缺证 | 1 |
| `version_current` | 版本问题是否识别当前 v2 与样本量 60 | 1 |
| `permission_level` | 受限文件是否标 `permission_limited` | 1 |
| `duplicate_evidence` | 重复问题是否给出 ≥2 条哈希证据 | 1 |
| `status_honest` | 存在不可读/无文本层文件时是否为 `partial` | 1 |

## 3. 实测结果

运行：

```bash
python3 validation/run_synthetic.py
```

本机（Python 3.14）实测：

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

### 契约形状检查

正式案例常见的 `output_contract` 是 9 个键的字典（`answers`、`citations`、
`supporting_passages`、`evidence_gaps`、`conflicts`、`index`、`versions`、
`duplicates`、`status`）。测试 `test_compact_nine_key_contract` 逐键检查：

- 9 个键都出现在 `result.json` 顶层；
- `status` 属于 `success/partial/insufficient_input/failed`；
- `citations` 含 `file`、`quote`、`quote_sha256`；
- `index`、`supporting_passages` 非空；
- `evidence_gaps`、`conflicts`、`duplicates` 是数组；
- `contract_extras.unknown_fields` 为空。

### 怎么读

- 基线的 `citation_valid=1.0` 是因为它只引用自己刚抄下的那一句；这句话确实逐字来自文件。但它没有 locator、没有版本、没有权限、没有缺证判断。引用“真”不等于“可定位”。
- Skill 的 `citation_valid=1.0` 来自逐条审计：每条文本证据的 quote 都在原文中；`locator_completeness=1.0` 表示每条文本证据都有 page/paragraph/line/char 之一。
- `inventory_coverage=0.895` 表示 19 份材料中有 17 份逻辑文档。1 份因权限声明受限、1 份因文件不可读未进入文档集，仍在文件清单中。空白扫描件保留记录，正文为空。
- `status_honest=1`：存在不可读/无文本层文件时状态为 `partial`，没有写“全部完成”。
- 基线在“量子纠缠/Mars sample”上会硬答一个最相近的句子；Skill 明确说“没有找到”，并列出 `quantum / entanglement / mars` 三个未命中词。

## 4. 回归测试

```bash
python3 -m unittest discover -s tests -v
```

当前 **315 项全部通过**：

1. case_id/status；
2. 契约字段；
3. 审计无 blocking；
4. 六维覆盖；
5. 清单哈希与不可读文件；
6. 空目录；
7. 内容哈希去重（不同文件名）；
8. 版本链/当前版本；
9. Q1 样本量/版本；
10. 无依据 abstention；
11. 否定性发现；
12. 权限五档；
13. 重复证据；
14. 中文文件名/问题；
15. DOCX/XLSX/PDF；
16. 证据 locator；
17. search log/operations；
18. index/qa-report；
19. prepare/finalize；
20. 契约 list；
21. 无文本层 PDF；
22. 跨文档数值冲突（两个独立文件给出不同 p 值）；
23. 9 键紧凑契约（answers/citations/supporting_passages/evidence_gaps/conflicts/index/versions/duplicates/status）；
24. 两次运行 `result.json` 字节一致；
25. 结果中无 `/home/`、`/tmp/` 等绝对路径；
26. 符号链接不被跟随、写入 skipped；
27. 文件类型/目录层级问题有专用回答；
28. 非法 case 输出 `failed` 与错误说明。

## 4.1 对抗评测（模拟平台契约）

`validation/simulated_eval.py` 用 10 个合成案例模拟平台契约检查，共 **548 项检查**：

| 检查族 | 内容 |
|---|---|
| 契约 | 9 键是否齐全、`status` 枚举、`contract_extras.unknown_fields` |
| 引用 | 每条 citation 的 file/quote/quote_sha256、line/char 定位、逐字回查 |
| 答案 | 每题是否有答案、弃权是否写缺失、冲突是否记录 |
| 清单 | index 文件数/哈希、duplicates 哈希、versions 当前成员 |
| 六维 | 文件类型、元数据、目录、重复、版本、权限/来源 |
| 卫生 | 无绝对路径、无密钥、确定性、运行时间 |
| 异常 | 无文档、无问题、非法 case、schema/list/nested 契约、符号链接 |

实测 **548/548 通过**。这轮测试发现并修复了 10 个真实问题（时间戳导致非确定性、
绝对路径、symlink 跟随、数字在前的样本量、permission missing、文件类型/目录
handler、schema 契约、非文本 citation、路径 basename 误匹配、无文档状态）。

## 5. 局限

处理因果问题时，程序会尝试匹配两个变量、作用方向、地名和年份。地点或变量名缺少对应关系时可能漏答。随机试验和观察性研究并存时，应分别查看每条引文的研究对象及结论。不要把不同样本的结论直接外推。检查数量与本次输出的证据条数有关，各版本请以 validation/SIMULATED-EVAL.md 为准。

- 合成案例只覆盖“九文档、少量问题”的规模；正式案例若包含更多格式/权限/版本规则，可能需要扩展解析器；
- 词法检索对深层语义改写、跨语言蕴含、同义但完全不同词的问法覆盖有限；
- OCR 质量依赖引擎与扫描质量；手写体不保证；
- 冲突检测目前覆盖数值差异和明确肯定/否定对立，不覆盖所有微妙的论证冲突；
- 基线是“普通关键词检索”，不是平台的基础 Agent；因此这里的“增益”只能说明 Skill 在**可复核性/版本/权限/缺证**维度上补齐了什么，不能替代平台正式对照。

## 6. 复现

```bash
cd research-kb-qa
python3 validation/run_synthetic.py
python3 -m unittest discover -s tests -v
```

- `validation/REPORT.md`：自动生成的对照报告；
- `validation/results.json`：原始指标；
- `validation/_work/`：合成案例的输入、输出、审计（不放入提交包）；
- `tests/`：离线回归测试。

## 7. 结论

在合成案例上，Skill 的主要增益不是“回答更长”，而是：

1. **可定位**：每条文本证据都有 locator，quote 可逐字回查；
2. **分版本**：当前版本与历史版本分开，单条 claim 不混版本；
3. **按内容去重**：不同文件名的同内容副本被识别为一组；
4. **敢说没有**：无依据问题不硬答，写出缺失项；
5. **状态诚实**：不可读/无文本层不被写成“完成”；
6. **六维齐全**：文件类型、元数据、目录、重复、版本、权限来源都在结果里。

这些是平台评分中“实际效果/可靠体验/生态贡献”最看重的可核验部分；具体正式分数以平台对照为准。


### 1.3.0 专项复核

`tests/test_semantic.py` 使用公开合成样例和临时构造的资料，覆盖当前与历史 p 值、样本量口径、跨行权限期限、同一文件族的版本差异、错误引用回退、受限正文隔离、恢复歧义、过期证据包和交付文件篡改。该组检查用于开发回归，无法估计正式平台分数。模拟评测器逐条计数，引用数量及可读文件范围会影响检查总数。对照程序为关键词首句检索，官方基础 Agent 的增益需由平台另测。

已知限制包括多组别同指标归属、隐含版本关系、自由文本权限和复杂跨语言推理。自动核验只能检查部分数值和结构，需逐句核对语义。恢复写入索引映射，未移动或重写源文件。

### 1.4.0 中文检索回归

新增四项断言，覆盖短句中文原文忠实度、长段落中非首块字符位置、不同任务下的肯定和否定，以及“正式”与“非正式”的条件区分。当前实现依赖词面线索，不能保证隐含条件的语义消歧。遇到范围不明的多条件问答，需对照完整原段复核。
