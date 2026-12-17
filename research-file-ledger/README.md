# Research File Ledger · 使用说明

一个把「一批科研文件」真正落库、去重、重建版本链并归档的 Skill。
纯标准库、离线、无模型调用；产出物是**可复核的过程证据**，不是整理建议。

- 入口脚本：`scripts/run_case.py`
- 平台安装位置：`/skills/weekly-skill/`（`$SKILL` 指该目录）
- 默认输入：`/input/case.json`；默认输出：`/app/output/`；默认工作区：`/app/work/`
- 版本：1.4.0；依赖：Python 3.9+；不写任何密钥

---

## 1. 快速开始

### 在平台里跑

默认不需要计划文件：一条命令完成盘点、落库、元数据、版本、归档、正文抽取和 SQLite 索引。计划模式是可选的增强项（需要 task_results / current / review 时再用）。

```bash
cd /app/work
python3 -B /skills/weekly-skill/scripts/run_case.py --dry-run
python3 -B /skills/weekly-skill/scripts/run_case.py
python3 -B /skills/weekly-skill/scripts/run_case.py --verify-delivery

# 可选：Agent 读题后生成计划，再逐项核验
python3 -B /skills/weekly-skill/scripts/run_case.py --plan plan.json
```

### 在本仓库里跑（合成演示库）

```bash
python3 examples/make_demo_case.py                 # 生成 examples/demo-case/inbox
python3 -B scripts/run_case.py --dry-run --case examples/case.json
python3 -B scripts/run_case.py --case examples/case.json --out .runs/out --work .runs/work
python3 -B scripts/run_case.py --verify-delivery --out .runs/out --work .runs/work
```

`examples/demo-case/` 与 `.runs/` 都是生成物，不入库、不提交。

### 换成自己的资料

```bash
python3 -B scripts/run_case.py --input-dir /data/lab-p1234 --out /tmp/out --work /tmp/work
```

不提供 `--case` 时使用内置默认约定（`policies/default.policy.json`），并在结果的 `uncertainty` 里标明「案例未提供约定」。要贴合本实验室规范，写一份 policy 即可（见第 4 节）。

---

## 2. 目录结构

```text
research-file-ledger/
├── SKILL.md                    # 平台加载的技能说明
├── README.md                   # 本文件
├── DESIGN.md                   # 设计取舍、算法、威胁模型
├── EVALUATION.md               # 真实运行证据与基线对照
├── SUBMISSION.md               # 提交说明（好任务/好作品/好效果）
├── CHANGELOG.md
├── GITHUB_URL.txt
├── policies/
│   ├── default.policy.json     # 默认目录规范 + 字段字典
│   └── README.md               # policy 逐字段说明
├── scripts/
│   ├── run_case.py             # 入口：六步流程 + 自检 + 报告
│   ├── inventory.py            # 盘点/哈希/异常
│   ├── metadata.py             # 元数据抽取与出处
│   ├── ingest.py               # 规划/落库/双重校验
│   ├── versions.py             # 重复与版本链
│   ├── archive.py              # 归档构建/校验/安全展开
│   ├── journal.py              # 追加日志与未处理清单
│   ├── audit.py                # 8 项自检
│   ├── contract.py             # output_contract 映射
│   ├── policy.py               # 约定加载/校验/合并
│   ├── lib_core.py             # 哈希、路径、JSON/CSV 工具
│   ├── fulltext.py             # 正文抽取（txt/docx/pptx/xlsx/pdf）
│   ├── library_index.py        # SQLite 索引 + 内容全文检索
│   ├── task_plan.py            # 可选计划校验/求值
│   ├── plan_template.py        # 生成待填计划
│   ├── notices.py              # 管理性版本说明解析
│   └── aliases.py              # 别名/实体候选分组
├── examples/
│   ├── make_demo_case.py       # 生成混乱演示库（确定性）
│   ├── case.json               # 演示案例
│   ├── demo.policy.json        # 演示约定（覆盖默认值）
│   ├── overrides.json          # 人工补录示例
│   ├── expected/               # 示例产物（全部标 SAMPLE）
│   └── README.md
├── tests/                      # 93 个测试（pipeline/task_plan/revision/content/entities）
└── validation/
    ├── simulate_cases.py       # 12 个对抗场景 + 不变量断言
    ├── platform_eval.py        # 仿平台评测：4 种案例形态 + 基线 + 分维度打分
    ├── baseline_naive.py       # 脚本化「无 Skill」基线
    └── compare.py              # 同条件前后对照表
```

---

## 3. 输入：`case.json`

```json
{
  "case_id": "lab-p1234-2024",
  "input_root": "/input/files",
  "policy_path": "policy.json",
  "output_contract": {
    "case_id": "string",
    "directory_tree": "string",
    "migration_table": "array",
    "metadata_table": "array",
    "unprocessed": "array"
  }
}
```

| 字段 | 别名 | 说明 |
|---|---|---|
| `case_id` | `id` / `task_id` | 原样写回；缺失时用输入目录名 |
| `input_root` | `source_root` / `input_dir` / `files_root` / `dataset_root` / `data_root` | 相对路径按 case 文件所在目录解析 |
| `policy` | — | 内联 policy（优先级最高） |
| `policy_path` | `policy_file` / `rules_path` | 相对路径按 case 文件所在目录解析 |
| `output_contract` | `output.contract` / `output.fields` / `submission.contract` / `contract` | 字段名 → 类型或映射；也接受字段名列表与 schema；支持中文字段名；只做重命名/取值，不编造 |
| `materials` | `files` / `documents` | 材料列表（字符串或 `{path, name}`）。没有 `input_root` 时先暂存到工作区再扫描；缺失条目进未处理清单 |
| `policy` 片段 | `constraints` / `rules` / `spec` / `conventions` | 这些对象里的 `directory`、`field_dictionary`、`size_limits` 等会映射到 policy |

`output_contract` 支持两种写法：

```json
{ "migration_table": "array" }                                  // 类型：按同名字段映射
{ "moves": {"from": "migration_table", "items": "target_relpath"} }  // 映射 + 取列
```

映射不到的值写 `null`，并在 `contract_gaps` 与 `uncertainty` 中列出原因。

---

## 4. 约定：policy 怎么写

policy 是「目录规范 + 命名规则 + 字段字典 + 权限与保存期」的机器可读形式。
任何字段都可以省略，省略时继承 `policies/default.policy.json`；列表整体替换，不做追加。

```json
{
  "policy_name": "lab-p1234",
  "library": {
    "levels": ["category", "year", "ext_class"],
    "defaults": {"year": "unknown", "category": "other"}
  },
  "naming": {"pattern": "{project}_{year}_{stem}{ext}", "collision": "suffix"},
  "limits": {"max_file_bytes": 209715200, "max_depth": 20},
  "scan": {"exclude_names": [".DS_Store", "Thumbs.db"]},
  "archives": {"expand": true},
  "metadata": {
    "priority": ["manual", "companion", "embedded", "filename"],
    "companion_tables": [
      {"id": "sidecar", "glob": ["metadata.csv"], "key_columns": ["文件名"],
       "scope": "same_dir", "map": {"year": ["年份"], "project_id": ["项目编号"]}}
    ],
    "filename_rules": [
      {"id": "rule-year", "field": "year", "pattern": "year-4digit"}
    ]
  },
  "retention": {"by_category": {"raw_instrument": 15, "documents": 10}},
  "access": {"by_category": {"raw_instrument": "restricted-raw"}}
}
```

### 4.1 目录层级 `library.levels`

可选 token：`category`、`year`、`doc_type`、`project`、`ext_class`、`hash4`。
取不到值的 token 落到 `library.defaults`（默认 `unknown`），**不会**因为缺元数据就不落库。

默认两层：`library/<category>/<ext_class>/<文件名>`，例如：

```text
library/spreadsheets/csv/P1234_2023_uvvis.csv
library/documents/pdf/10.5555_j.demo.2023.001.pdf
library/images/pdf/其实是PNG的.pdf          # 扩展名与文件头不一致，按文件头归类
```

分类由 `categories`（扩展名 → 类别）决定；文件头识别出真实格式且与扩展名冲突时，按文件头归类并在 `unprocessed.csv` 标注 `ext_mismatch`。

### 4.2 命名 `naming`

- `pattern`：可用 `{stem}`、`{ext}`、`{hash8}`、`{category}`、`{ext_class}`、`{year}`、`{doc_type}`、`{project}`；
- 模板不含 `{ext}` 时自动补原扩展名；
- `max_component_bytes`：UTF-8 字节上限，截断时保留扩展名；
- `collision: "suffix"`：同名不同内容追加 `__c2`、`__c3`…；`collision: "error"` 则记为失败。**没有覆盖模式**。

### 4.3 字段字典 `metadata.fields`

```json
{
  "year": {
    "type": "integer",
    "description": "材料所属年份",
    "sources": ["filename", "companion", "manual"],
    "patterns": [{"id": "year-4digit", "regex": "(?<!\\d)((?:19|20)\\d{2})(?!\\d)", "group": 1}],
    "range": [1900, 2100]
  },
  "doc_type": {
    "type": "enum",
    "enum": ["report", "data", "paper"],
    "keyword_map": {"report": ["报告", "结题"], "data": ["数据"]}
  }
}
```

| 键 | 说明 |
|---|---|
| `type` | `string` / `integer` / `enum` / `date` |
| `sources` | 允许来源，取值 `filename` / `companion` / `embedded` / `manual`；**不在此列的来源一律不用** |
| `patterns` | 仅用于文件名来源；必须有 `id`，供 `filename_rules` 引用 |
| `enum` + `keyword_map` | 枚举归一；关键词表同时用于文件名 `doc_type` 规则 |
| `range` / `max_len` | 越界值被拒绝并记入 `metadata_warnings`，不静默截断成错值 |

`filename_rules` 是文件名来源的**白名单**：

```json
{"id": "rule-year", "field": "year", "pattern": "year-4digit"}
{"id": "rule-doctype", "field": "doc_type", "keyword_map": true}
```

没有出现在 `filename_rules` 里的字段，即使文件名里明显有年份/项目号，也不会被采用——自检会拦「文件名来源但未命中声明规则」。

### 4.4 伴随表 `metadata.companion_tables`

支持 CSV/TSV 与 XLSX（首个工作表、首个非空行为表头）。`key_columns` 与文件名/相对路径/去扩展名后的名字匹配；`map` 的键是字段名，值是候选列名列表。定位符精确到 `row` 与 `col`。

### 4.5 人工补录 `overrides.json`

```json
{"entries": [
  {"match": {"relpath": "混杂/损坏的.pdf"},
   "fields": {"project_id": {"value": "P1234", "note": "组会确认"}},
   "by": "lab-manager", "at": "2024-06-01"}
]}
```

人工值优先级最高，但永远标 `source=manual`，并在 `locator` 中写明条目序号——不会伪装成自动抽取。

### 4.6 保存期与权限

- `retention.by_category` → `expires_on = 文件 mtime + 年数`（UTC 日期）；
- `access.by_category` → `access_scope` 标签（`public` / `project-members` / `pi-only` / `restricted-raw`）；
- `permissions.file_mode` 默认 `0444`、`dir_mode` 默认 `0755`；设置失败只记 warning。

> 访问范围只是**写进清单的标签**，工具不修改系统 ACL，也不做加密。需要强制隔离时请在文件系统/存储层配置。

---

## 5. 命令行

| 参数 | 说明 |
|---|---|
| `--case PATH` | case.json（默认 `/input/case.json`） |
| `--input-dir PATH` | 覆盖输入根目录 |
| `--out DIR` / `--work DIR` | 输出/工作目录（默认 `/app/output`、`/app/work`；不可写时退到 `./output`、`./work`） |
| `--dry-run` | 只扫描/抽元数据/规划，不写任何产物 |
| `--resume` | 复用哈希缓存；已落位且哈希一致的目标跳过 |
| `--recheck` | 对已存在目标强制重新哈希复核 |
| `--move` | 移动而非复制（默认复制，源保持不变） |
| `--verify-delivery` | 对已完成交付重新读盘、复算哈希并跑 8 项自检 |
| `--expect-fingerprint HEX` | 复跑一致性检查：指纹不一致即自检失败 |
| `--keep-extracted` | 保留压缩包展开的临时文件 |
| `--json` | stdout 输出完整结果 |

退出码：`0` = `complete`/`partial`/`empty`；`1` = `error`（输入不可用、未捕获异常等）。

---

## 6. 产物字段速查

### `migration-table.csv`

`source_relpath, source_path_hex, source_sha256, source_bytes, target_relpath, target_sha256, target_bytes, action, staging_verified, final_verified, collision_applied, category, retention_years, expires_on, access_scope, origin`

`source_path_hex` 只在源文件名不是合法 UTF-8 时填写，保存原始字节串。

`action` 取 `copied` / `already_present` / `moved`；`origin` 为 `original` 或 `archive:<压缩包>!/<成员>`。

### `metadata.csv`

`file, field, value, source, locator, method, confidence, status, note`

`status` 取 `filled` / `missing` / `conflict`；`missing` 行的 `note` 写明允许来源与"留空不猜"。

### `duplicates.csv`

`group, sha256, bytes, count, canonical, copies, rule, basis`；`basis` 恒为 `sha256_equal`。

### `version-relations.csv`

`chain, superseded, superseded_by, superseded_target, superseded_by_target, bytes_delta, first_diff_offset, changed_bytes, changed_ratio, changed_lines, similarity, note`

### `unprocessed.csv`

`id, path, kind, reason, suggestion, evidence, bytes, sha256, depth, stage`

`kind` 包括：`oversize`、`too_deep`、`path_too_long`、`unreadable_file`、`unreadable_dir`、`symlink`、`hash_error`、`special_file`、`ext_mismatch`、`name_sanitized`、`name_control_chars`、`name_too_long`、`zero_byte`、`excluded_by_policy`、`archive_member_rejected`、`copy_failed`、`target_verify_failed`。

### `result.json`（关键字段）

| 字段 | 说明 |
|---|---|
| `status` / `status_reason` | 四档状态与原因 |
| `phases` | 六步各自的耗时与计数 |
| `inputs` | 盘点统计（文件数、字节、深度直方图、分布、异常计数、压缩包清单） |
| `summary` | 入库/重复/版本/元数据/未处理/归档摘要 |
| `directory_tree` | ASCII 树 |
| `fingerprint` | 排序后的 `(target_relpath, sha256)` 摘要，用于复跑一致性 |
| `evidence` | 每条结论对应哪个产物、哪一列、是否已验证 |
| `uncertainty` | 缺证、冲突、默认约定、契约缺口、压缩包拒绝等 |
| `audit` / `self_check` | 8 项自检 |
| `output_contract` / `contract_gaps` | 契约映射及缺口；映射成功且非空的字段同时写到 `result.json` 顶层 |

### `audit.json` 的 8 项自检

1. `hash_match_all` — 每个入库文件对得上源哈希（`--verify-delivery` 会重新读盘）
2. `metadata_provenance` — 每个字段都有出处；文件名来源必须命中声明规则
3. `dedup_by_content` — 重复组内容一致；版本对哈希不同
4. `unprocessed_coverage` — 扫描到的每类异常都在未处理清单里
5. `no_silent_overwrite` — 一个目标只对应一份内容
6. `reproducible` — 运行指纹一致
7. `archive_integrity` — 归档逐成员复核
8. `status_honesty` — 有阻断项时不允许 `complete`

---

## 7. 常见问题

**Q：为什么结果是 `partial`？**
看 `unprocessed.csv` 里的阻断项（`oversize`/`too_deep`/`unreadable_*`/`symlink`/`copy_failed`）。这是有意为之：这些文件没有入库，就不能报全部完成。处理后在源端调整或放宽 `limits`，重跑即可（已入库部分不会重复）。

**Q：重跑会不会产生重复副本？**
不会。目标存在且哈希一致 → `already_present`；内容不同 → `__cN` 新名字，旧文件不动。

**Q：`metadata.csv` 里大量 `missing` 正常吗？**
正常。默认字段字典有 9 个字段，一个小型资料库通常只填得上 3–5 个/文件。`missing` 行本身是交付内容：它说明"查过允许来源，确实没有"，而不是"没找到=不存在"。

**Q：PDF 的作者/标题取不到？**
`/Info` 可能是压缩对象、十六进制编码或干脆没有。解析失败会留空并降低置信度，不会用文件名猜。扫描件请先 OCR 或补伴随表。

**Q：中文文件名会不会乱码？**
CSV 以 UTF-8-BOM 写出（Excel 可直接打开）；排序按 Unicode 码位，跨机器稳定。文件名清理保留 CJK，只替换文件系统非法字符。

**Q：压缩包里的 `../evil.txt` 去哪了？**
被拒绝展开，记入 `unprocessed.csv` 的 `archive_member_rejected`；其余合法成员正常展开并落库，原始压缩包按内容哈希保留。

**Q：平台只给 `materials` 列表、不给目录？**
会先把列表里的文件暂存到 `work/_case_materials` 再走同一条管线；`inputs.root` 指向暂存目录，`inputs.materials` 保留原始路径。缺失的条目进 `unprocessed.csv`（`material_missing`），状态降为 `partial`。

**Q：文件名不是合法 UTF-8（乱码字节）会崩吗？**
不会。会安全替换后落库，原始字节写进 `source_path_hex` / `path_bytes_hex`，并记 `name_encoding_invalid`。

**Q：`case.json` 有 BOM 怎么处理？**
按 UTF-8-BOM 读取；`policy_path` 文件同样兼容。

**Q：能不能直接改库里文件的权限/ACL？**
权限位会按 policy 设置（默认 `0444`）；ACL 不修改，`access_scope` 只是清单标签。

---

## 8. 测试与验证

```bash
python3 -m unittest discover -s tests -v        # 93 个测试
python3 validation/simulate_cases.py            # 12 个对抗场景
python3 validation/platform_eval.py             # 仿平台评测（4 种案例形态 + 基线 + 评分）
python3 validation/compare.py                   # 基线与本 Skill 的同条件对照
python3 validation/baseline_naive.py --json     # 单独跑脚本化基线

# 正文检索（输出目录内的 library.sqlite）
python3 -B scripts/library_index.py .runs/out "关键词" --content
```

---

## 9. 安全与隐私

- 不联网、不调用模型、不写密钥；所有处理在本地完成；
- 不跟随符号链接，压缩包拒绝绝对路径/`..`/链接成员，落库用 `link`/`rename` 而非覆盖；
- 日志与迁移表会记录文件名与哈希：如果文件名本身含敏感信息，请在交付前按机构要求脱敏；
- 权限与保存期是**记录**，实际隔离需在存储层落实。

## 1.3.3 便携索引与恢复

计划模式在输出目录生成 library.sqlite。文件表保留原路径与库内目标，names 表索引路径、文件名和哈希，fields 表保留非空字段、状态及证据定位。以下命令查询或重建索引。

```bash
python3 -B scripts/library_index.py /app/output "旧文件名.txt"
python3 -B scripts/library_index.py /app/output "2024" --field year
python3 -B scripts/library_index.py /app/output --rebuild
```

重建依赖可信的 migration-table.csv 与 metadata.csv，只重建索引。缺失文件内容不能由哈希恢复。复核仍需要对应工作目录。原名检索可能有多个结果，程序不擅自选取。对照实际原件与哈希后再决定。SQLite 文件摘要跨 SQLite 版本可能不同，迁移时应使用原版工作记录核对数据。落库要求目标文件系统支持独占硬链接，无法保证独占落位时停止该文件并记录失败。

### 证据自动定位

可将 review.citations 中每条引文写为 `{"path":"原始说明.md","line":"auto","text":"可逐字核实的原文"}`。程序读取已迁移文件并复算哈希，再查找所有包含这段原文的行。唯一匹配时在交付结果写入真实行号和 method=unique_line。若出现多处，改用完整、唯一的引文或经人工查验的具体行号。引用对象与肯否判断由 Agent 负责。

### 生成计划骨架

先运行 `python3 -B scripts/plan_template.py --case /input/case.json` 查看案例输出约定和可用动作。对照题面，为每个操作提供一个“字段=动作”参数，例如 `folders=layout question=review`。生成的 JSON 是待填模板。这个工具不决定问题含义或自动构造证据。请按 SKILL.md 逐项补齐后预演、执行、复核。

## 1.4.0 路线修正（2026-12-16/17）

在 1.3.3 官方 63.6667、1.0.0 官方 67.6667 之后，1.4.0 不再把所有希望押在 plan 上：

- **默认完整流程**：无 plan 时照常执行盘点/落库/元数据/版本/归档/正文/索引，不再退回“基础整理 + partial”；
- **先落 partial 占位**：进程开始即写 `result.json`（status=partial），避免超时后没有结果；
- **正文与全文检索**：txt/docx/pptx/xlsx/PDF（`pdftotext`，可选）抽取正文，写入 SQLite `content` 表；`library_index.py --content` 返回源/目标/哈希/行号/片段；计划新增 `search` 操作；
- **初始检索证据**：`case.json` 的 `searches`/`queries`/`questions` 自动检索并写入 `auto_queries`；
- **管理性说明**：从交接说明/版本备注中解析“当前稿/旧稿/替代”，输出 `admin_notes`、`current_version` 和 `admin-notes.csv`；
- **别名候选**：同内容哈希、同 DOI、标题高度相似的候选分组输出 `alias_groups`/`alias-groups.csv`（不改写版本链）；
- **测试**：93 项通过；正文抽取/检索/计划 search/占位结果/说明与别名均有回归；仿平台评测 100.0，12 个对抗场景 0 失败。
- **版本口径回摆**：恢复 1.0.1 的“单一已知项目不因其他文件缺项目而断链”规则；冲突项目仍分区；同内容重复副本共享元数据伴随行。

边界：不做 OCR；pdf 文本层缺失记为 `content_no_text`；标题相似度是启发式；管理说明解析只采信显式命名的说明文件。
