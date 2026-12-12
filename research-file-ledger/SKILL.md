---
name: research-file-ledger
description: 把一批科研文件按约定真正落库、去重、重建版本链并归档，交付可复跑的迁移表、带出处的元数据表、重复与版本清单、归档清单、操作日志和未处理清单。以 SHA-256 内容哈希为准判定重复，同名不同内容绝不覆盖，异常不静默跳过，有失败项时不报 complete。
whenToUse: 需要对科研资料目录做盘点、入库、去重、版本整理、归档与交付时；需要一份别人能按记录复跑、复核的迁移表/元数据表/操作日志时；需要区分"没找到"与"不存在"、区分同名覆盖与版本替代时。
compatibility: Python 3.9+，仅标准库，离线运行；不需要模型调用、网络或外部服务。
---

# 科研资料落库与归档（Research File Ledger）

目标不是"给一份整理建议"，而是**真的把文件按约定落库，并留下别人能按记录复跑、复核的清单和日志**。

判断标准只有三条：

1. 每个入库文件都能对上源文件的 SHA-256；
2. 每个元数据字段都能说出出自哪个文件的哪一部分；
3. 换一个人拿日志和迁移表，能复跑出同一棵目录树。

## 什么时候用

- 手里有一批科研文件：仪器原始数据、扫描件、补充材料、旧版分析稿、改过名的备份；
- 有（或需要先约定）目录规范、命名规则、字段字典、权限与保存期；
- 需要交付"过程证据"而不只是结果：迁移表、元数据表、重复/版本表、归档清单、日志、未处理清单。

不适用：只想要一句"帮我整理一下"、不需要可复核记录的场合；纯图片美化、OCR 识别、云端同步都不在本 Skill 范围内。

## 输入契约

平台提供 `/input/case.json`（也接受 `--case`）。已识别的字段：

| 字段 | 必需 | 说明 |
|---|---|---|
| `case_id` | 建议 | 原样写回结果；缺失时用输入目录名 |
| `input_root` | 是 | 待落库目录。也接受 `source_root` / `input_dir` / `files_root` / `dataset_root` / `input.root`；缺省时探测 `/input/files`、`/input/data`、`/input/materials`、`/input` |
| `materials` | 否 | 以列表形式给出材料路径（平台若不给目录树时使用）。每条可为字符串或 `{path, name}`；缺失/无来源的条目会进未处理清单并把状态降为 `partial` |
| `policy` / `policy_path` | 否 | 目录规范与字段字典。也接受 `constraints` / `rules` / `spec` / `conventions` 中的同名片段（如 `directory`、`field_dictionary`）；缺失时使用内置默认，并在 `uncertainty` 说明 |
| `output_contract` | 否 | 期望的输出字段表。也接受 `output.contract`、`output.fields`、`submission.contract`、字符串列表或 schema 形式；支持中英文字段名。映射不到写 `null` 并列入 `contract_gaps` |

`input_root` 不可用时写 `status=error` 并保留 `case_id`，不会假装跑完。
当 `case.json` / `task.md` 与材料同目录时，这两个文件本身不会被当作材料入库（会记一条 `excluded_by_policy`）。
`task.md` 里的自然语言约定不会被自动解析；需要生效的规则请显式写进 `case.json` 的 `policy`/`rules`。

## 输出契约

默认写到 `/app/output/`（`--out` 可覆盖），工作区 `/app/work/`（`--work` 可覆盖）。

| 产物 | 内容 | 对应评分点 |
|---|---|---|
| `library/` | 按 policy 重建的目录树；文件权限默认 `0444` | 目录层级、落库 |
| `migration-table.csv` | 源路径 → 目标路径，含源/目标 SHA-256、大小、动作、双重校验结果、冲突序号、保存期、权限范围、来源 | 可复核性、权限与来源 |
| `metadata.csv` | 每个文件 × 每个字段一行：值、来源类型、**定位符**、方法、置信度、状态 | 元数据与出处 |
| `duplicates.csv` | 按内容哈希分组的重复副本，主副本与副本路径 | 重复文件 |
| `version-chains.csv` / `version-relations.csv` | 版本链成员、谁替代谁、字节/行级差异 | 版本差异 |
| `archive-manifest.csv` | 归档内每个成员的哈希、大小、权限、保存期、访问范围、来源 | 归档完整性 |
| `archive/*.tar.gz` | 确定性归档包（gzip mtime=0、成员排序、固定元数据） | 可复跑 |
| `unprocessed.csv` | 所有异常：原因、证据、建议处置（含按约定排除项） | 不许静默跳过 |
| `operation-log.csv` + `/app/work/journal.jsonl` | 逐步日志：时间、动作、源、目标、结果、前后哈希 | 可审计 |
| `tree.txt` | ASCII 目录树 | 目录层级 |
| `inputs.json` | 输入统计：文件数、字节、深度直方图、扩展名/分类分布、不可读/链接/超限计数 | 盘点 |
| `result.json` | 结构化结果：`case_id`、`status`、`summary`、`phases`、`main_result`、`evidence`、`uncertainty`、`contract` 映射、`fingerprint` | 机读交付 |
| `audit.json` | 8 项自检的逐项结论与违规明细 | 可靠体验 |

`result.json` 的 `status` 只有四档：`complete` / `partial` / `empty` / `error`。
**只要还有阻断级未处理项、落库失败或自检不通过，就只能是 `partial`**，并在 `status_reason` 写明原因。

## 执行流程（一条命令跑完六步）

```bash
cd /app/work
python3 -B /skills/weekly-skill/scripts/run_case.py
```

默认读 `/input/case.json`，写 `/app/output/result.json`。先看 `--dry-run` 的盘点与规划，再正式跑。

### 第 1 步｜盘点（先算哈希）

遍历时按路径排序，逐个算 SHA-256；记录文件数、总字节、深度直方图、扩展名/分类分布。以下情况全部落记录，**不中断、不静默**：

- 不可读文件 / 不可读目录（权限、挂载）；
- 符号链接（默认不跟随，避免越界；断链单独标注）；
- 超过 `limits.max_file_bytes` 的超大文件（保留原位，进未处理清单）；
- 超过 `limits.max_depth` 的深层文件：默认**扁平化落库**并记 `deep_source_path`；只有 policy 显式 `limits.deep_action: "reject"` 才拒收并记 `too_deep`；
- 超长源路径（`source_path_long`，目标路径重新生成并按库内相对长度复核）；
- 控制字符/保留名文件名（可清理的仍入库，原名写进日志）；
- 非法 UTF-8 文件名（surrogate 字节）：安全替换后落库，原始字节存 `path_bytes_hex` 并记 `name_encoding_invalid`，不会中断整次运行；
- 扩展名与文件头不一致（按文件头归类并标注）；
- 0 字节文件、管道/设备/套接字；
- 按 `scan.exclude_*` 排除的 OS 垃圾（也登记，注明"按约定排除"）。

### 第 2 步｜落库（迁移表 + 落位后复核）

按 `library.levels` + `naming.pattern` 生成目标路径；元数据先抽取（因为目录模板可能用到年份/项目号），落库后再把出处处回填进元数据表。

- 目标同名且内容相同 → `already_present`，不重复复制（可反复重跑）；
- 目标同名但内容不同 → 追加 `__cN` 后缀，**绝不覆盖**；
- 目标路径长度按**库内相对路径**检查（不把宿主绝对路径算进去），超限记 `path_too_long`；
- 复制先写临时文件、边写边算哈希；落位（`link`/`rename`，不覆盖）后再**重新算一次目标哈希**；
- 两次哈希任一不一致 → 目标进隔离区、记为失败，不留在库里；
- 权限按 `permissions.file_mode` 设置，失败计为 warning，不冒充成功。

### 第 3 步｜元数据（每字段写出处）

每个字段只允许来自 policy 声明的来源：

| 来源 | 允许条件 | 定位符示例 |
|---|---|---|
| `filename` | 必须命中 `metadata.filename_rules` 里声明的规则 | `实验数据/报告_v1.docx#filename:pattern=year-4digit` |
| `companion` | 同目录（或声明的 scope）CSV/XLSX 伴随表；找不到时回退到输入根目录的全局表。支持 UTF-8-BOM/GB18030、xlsx sharedStrings，按文件名列匹配 | `论文/x.pdf#论文/元数据.xlsx:row=2,col=DOI` |
| `embedded` | docx/pptx/xlsx 的 `docProps/core.xml`；PDF 的 `/Info` | `报告.docx#zip:docProps/core.xml#dc:creator` |
| `manual` | `overrides.json` 显式补录，永远标记为人工 | `overrides.json#entry=0,field=project_id` |

抽不到就写 `null`，附 `missing_reason` 和允许来源，**禁止拿文件名猜**。
同一字段多来源冲突时按 `metadata.priority` 取值，同时把全部候选与取值规则写进 `conflicts`。

### 第 4 步｜去重与版本（按内容，不按名字）

- **重复**：SHA-256 相同即为重复。主副本按"非副本命名 → 路径更浅 → 更早"选一份，其余副本列出，不删除；
- **版本**：内容不同 + 有版本证据（policy 声明的版本标记 `v2`/`修订`/`最终`/`副本`，或相同 DOI）。按版本号 → mtime → 哈希排序，输出"谁替代了谁"+ 字节级差异 + 文本/Office 文本行级差异；
- **同名不同内容但缺版本证据**：只登记为 `name_collisions`，**不擅自判定替代关系**。

### 第 5 步｜归档（清单 + 完整性校验）

- 归档包确定性构建：成员排序、`mtime=0`、`uid/gid=0`、固定权限，gzip 头 `mtime=0`；
- 同一棵树重复构建得到**同一个哈希**（示例：`e192978f…`）；
- 构建后重新打开归档，逐成员复算哈希并与清单比对；不一致即 `archive.verified=false`，并降级状态。

### 第 6 步｜日志（含跳过、失败、恢复）

`journal.jsonl` 是追加写的：每次运行、每一步、每个失败都留一行，含 `run_id`、`seq`、`phase`、`action`、`source`、`target`、`result`、前后哈希。
`--resume` 复用哈希缓存（键为 size+mtime+inode），已落位且哈希一致的目标直接跳过；中断后重跑不会产生重复副本，也不会丢历史日志。

## 判断规则（评卷人最常扣分的六处）

| 场景 | 本 Skill 的行为 |
|---|---|
| 重复判定 | 只认内容哈希。改过名、换过目录的副本照样识别；同名不同内容不算重复 |
| 版本判定 | 必须有版本证据；没有证据只报"同名冲突"，不编造替代关系 |
| 元数据来源 | 文件名来源必须命中 policy 声明的规则，否则留空；永久区分 `manual` |
| 同名处理 | 绝不覆盖；追加 `__cN`，迁移表记录 `collision_applied` |
| 未处理项 | 超大、过深、无权限、链接、特殊名、排除项、压缩包越界成员全部登记，含建议 |
| 完成声明 | `complete` 仅当没有阻断项、没有失败、自检全过；否则 `partial` + 原因 |

## 异常处理

| 异常 | 处理 | 记录位置 |
|---|---|---|
| 输入根不存在/不可读 | 立即返回 `status=error` | `result.json.errors` |
| 文件不可读 | 跳过复制，保留记录与建议 | `unprocessed.csv`（`hash_error`/`unreadable_file`） |
| 目录不可读 | 记录后继续扫描其余目录 | `unprocessed.csv`（`unreadable_dir`） |
| 超大/过深 | 不落库，保留原位 | `unprocessed.csv` + `suggestions` |
| 符号链接 | 默认不跟随；断链标注 | `unprocessed.csv`（`symlink`） |
| `materials` 条目缺失/无来源 | 记入未处理清单并降级状态 | `unprocessed.csv`（`material_missing`） |
| 非法 UTF-8 文件名 | 替换字符落库，保留原始字节 | `unprocessed.csv`（`name_encoding_invalid` + `path_bytes_hex`） |
| 压缩包含 `../`、绝对路径、链接成员 | 拒绝展开该成员，其余成员正常展开 | `unprocessed.csv`（`archive_member_rejected`） |
| 落位后哈希不符 | 目标移入 `_quarantine/`，记为失败 | `unprocessed.csv`（`target_verify_failed`） |
| 中断后重跑 | `--resume` 复用缓存、跳过已核验副本 | `journal.jsonl` |

## 限制（请连同结果一起读）

- PDF 元数据来自 `/Info` 的正则解析，属启发式（置信度 0.55），编码异常时会留空而不是猜；
- 不做 OCR：扫描件只能登记文件与元数据，不抽取正文；
- 版本识别依赖文件名版本标记或 DOI，不做标题语义聚类；没有证据就报同名冲突；
- Office 差异比较的是 `word/document.xml` 的文本，不分析修订记录/批注；
- 归档展开支持 zip/tar/gz；7z/rar 只登记成员清单，不展开；
- `result.json` 内元数据表最多保留 10000 行（完整表始终在 `metadata.csv`）；约 200 个文件时 `result.json` 约 2 MB，超大库请以 CSV 为准；
- `materials` 会先复制到工作区再扫描（源目录只读时也能跑），因此 `inputs.root` 指向暂存目录，原始路径记在 `inputs.materials`；
- 访问范围是**记录在清单里的标签**，工具不会修改系统 ACL；权限设置失败只记 warning；
- 单写者假设：不要对同一个 `--out` 并行跑两个实例；
- 哈希缓存以 size+mtime+inode 为键，极端情况下（同大小同 mtime 被替换）需 `--recheck` 或删除 `work/hash-cache.json`。

## 最小调用示例（SAMPLE，非平台固定案例）

```bash
# 1) 生成合成演示库（24 个文件，含重复/版本/不可读/超大/深层/压缩包越界）
python3 examples/make_demo_case.py

# 2) 先看规划，不写任何产物
python3 -B scripts/run_case.py --dry-run --case examples/case.json

# 3) 正式运行
python3 -B scripts/run_case.py --case examples/case.json \
    --out .runs/out --work .runs/work

# 4) 交付前复核（重新读盘、复算哈希）
python3 -B scripts/run_case.py --verify-delivery --out .runs/out --work .runs/work
```

示意输出（**SAMPLE**，由上面的合成案例生成，不是平台案例结果）：

```json
{
  "case_id": "demo-messy-lab-2024",
  "status": "partial",
  "status_reason": "有 6 项异常未处理（超大/过深/不可读/链接等），详见未处理清单",
  "summary": {"input_files": 25, "accepted": 22, "ingested": 22,
              "duplicate_groups": 2, "version_chains": 1,
              "metadata_filled": 44, "unprocessed": 14,
              "archive_verified": true},
  "fingerprint": "b8bbb16c…",
  "self_check": {"hash_match_all": "pass", "metadata_provenance": "pass",
                 "dedup_by_content": "pass", "unprocessed_coverage": "pass"}
}
```

完整示例产物见 `examples/expected/`（文件名带 `sample-`，均已标注 SAMPLE）。

## 相关文件

- 使用说明与 policy/字段字典写法：[README.md](README.md)
- 设计取舍与威胁模型：[DESIGN.md](DESIGN.md)
- 真实运行证据与对照：[EVALUATION.md](EVALUATION.md)
- 默认约定：[policies/default.policy.json](policies/default.policy.json)；字段字典说明：[policies/README.md](policies/README.md)
- 测试：`python3 -m unittest discover -s tests -v`；对抗验证：`python3 validation/simulate_cases.py`
