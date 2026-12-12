# Changelog

## 1.0.1 — 2026-12-12

评测反馈修正版。新增 `validation/platform_eval.py`（仿平台评测：目录 / materials 列表 / 内联 case / 边界四种形态 + 脚本化基线 + 40/25/15/10/10 打分），据此修复：

- 契约抽取：`output.contract`、`output.fields`、字段名列表、schema、中文别名；投影字段同时写 `result.json` 顶层。
- 输入形态：`materials` 列表暂存后落库；材料缺失进未处理清单并降级状态；`case.json`/`task.md` 与材料同目录时排除。
- 策略形态：`constraints` / `rules` / `spec` / `conventions` 片段合并进 policy。
- 元数据：根目录全局伴随表回退；UTF-8-BOM 与 GB18030；xlsx sharedStrings；`result.json` 行上限 10000。
- 深层目录默认扁平化落库（`deep_source_path`），`deep_action: "reject"` 可保留旧行为。
- 路径长度改按库内相对路径判断。
- 非法 UTF-8 文件名 / BOM case.json 不再中断运行；原始字节保存在 `source_path_hex`。
- 版本链按项目或顶层目录分区，避免跨项目误合并。
- 测试 26 → 34；新增 4 种仿平台场景。

## 1.0.0 — 2026-12-12

首个可交付版本，对应题目 `challenge-2bfd9194`（科研资料库与文件管理）。

### 六步能力

- 盘点：排序遍历、逐文件 SHA-256、深度直方图、扩展名/分类分布，异常全量登记（不可读文件/目录、符号链接、超大、过深、超长路径、控制字符、扩展名与文件头不符、0 字节、非普通文件、按约定排除项）。
- 落库：按 policy 生成目标树；同名同内容幂等跳过，同名不同内容追加 `__cN` 且绝不覆盖；复制时算哈希、落位后再算一次；失败目标隔离。
- 元数据：四类来源（文件名规则 / CSV·XLSX 伴随表 / docx·pptx·xlsx 内嵌属性与 PDF `/Info` / 人工补录），每字段带 `source` + `locator`；缺失留空并说明允许来源；冲突按优先级取值并保留全部候选。
- 去重与版本：重复=内容哈希相等；版本=不同哈希 + 版本标记或 DOI 证据；输出主副本、替代关系、字节级与 Office/文本行级差异；同名无证据只报冲突。
- 归档：确定性 `tar.gz`（成员排序、`mtime=0`、固定权限、gzip 头 `mtime=0`），构建后逐成员复算哈希；输入压缩包可安全展开（拒绝绝对路径/`..`/链接/加密/超限成员）。
- 日志：追加式 `journal.jsonl`（run_id/seq/时间/动作/源/目标/结果/前后哈希/恢复），`--resume` 复用哈希缓存、跳过已核验副本。

### 质量保障

- 8 项机器自检：哈希一致、元数据出处、按内容判重、未处理覆盖、不覆盖、可复跑指纹、归档完整性、状态诚实性。
- 4 档状态（complete/partial/empty/error）由证据推导；有阻断项或失败时不允许 `complete`。
- `--verify-delivery` 重新读盘复算哈希并跑全部自检。
- 26 个单元/端到端测试、12 个对抗场景验证、脚本化无 Skill 基线对照。

### 交付物

- `SKILL.md`、`README.md`、`DESIGN.md`、`EVALUATION.md`、`SUBMISSION.md`、`CHANGELOG.md`、`GITHUB_URL.txt`
- `policies/`（默认约定 + 逐字段说明）、`examples/`（合成演示库生成器 + SAMPLE 产物）、`tests/`、`validation/`

### 已知限制

见 `SKILL.md`「限制」与 `DESIGN.md`「已知不足」：PDF `/Info` 启发式解析、无 OCR、版本链不含标题语义聚类、7z/rar 不展开、`access_scope` 不落 ACL、单写者假设。
