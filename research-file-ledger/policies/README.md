# policy 参考（目录规范、字段字典、权限与保存期）

policy 是交给 Agent 的"约定"，用 JSON 写。它可以很轻：

```json
{"library": {"levels": ["category", "ext_class"]}}
```

也可以完整到覆盖机构规范。`scripts/policy.py` 会用内置默认值做深合并（对象递归合并、列表整体替换），所以只写要改的部分即可。

## 1. 顶层结构

| 键 | 作用 | 默认 |
|---|---|---|
| `policy_name` / `policy_version` | 标识，便于审计时确认用的是哪套约定 | `builtin-default` / `1.0` |
| `library` | 目标目录层级与缺省 token | 见下 |
| `categories` | 扩展名 → 类别 | 内置 10 类 |
| `naming` | 文件命名模板与冲突策略 | `{stem}{ext}` / `suffix` |
| `limits` | 大小、深度、路径长度、哈希/归档上限 | 见下 |
| `scan` | 扫描排除规则 | 忽略 OS 垃圾与 VCS 目录 |
| `archives` | 输入压缩包是否展开及限额 | 不展开 |
| `metadata` | 字段字典、文件名规则、伴随表、人工补录、优先级 | 9 个字段 |
| `dedup` | 主副本选择规则 | `original_then_shallowest_then_oldest` |
| `versions` | 版本标记正则、排序、差异上限 | 见下 |
| `archive` | 归档格式、命名、压缩级别 | `tar.gz` |
| `retention` | 保存期（年） | 按类别 5–15 年 |
| `access` | 访问范围标签 | 按类别 |
| `permissions` | 落库后的文件/目录权限 | `0444` / `0755` |

## 2. `library`

```json
{
  "root": "library",
  "levels": ["category", "year", "ext_class"],
  "defaults": {"category": "other", "ext_class": "noext",
               "year": "unknown", "doc_type": "unknown", "project": "unknown"}
}
```

- `levels` 的 token 只能是 `category` / `year` / `doc_type` / `project` / `ext_class` / `hash4`；
- 未知 token 会被忽略并记 warning，不会中断；
- 取不到值的 token 用 `defaults` 里的值，**不会**因为缺年份就把文件留在原地。

## 3. `categories`

```json
{"documents": [".pdf", ".docx", ".md"], "raw_instrument": [".raw", ".wiff"]}
```

- 扩展名大小写不敏感，可写 `pdf` 或 `.pdf`；
- 同一扩展名只能属于一个类别，重复声明按首个处理并记 warning；
- 分类影响目标目录、保存期与访问范围；
- 文件头识别结果**优先于**扩展名（例如 PNG 内容 `.pdf` 扩展名 → `images`），并在未处理清单标注 `ext_mismatch`。

## 4. `naming`

| 键 | 默认 | 说明 |
|---|---|---|
| `pattern` | `{stem}{ext}` | 可用 `{stem}` `{ext}` `{hash8}` `{category}` `{ext_class}` `{year}` `{doc_type}` `{project}` |
| `max_component_bytes` | 180 | UTF-8 字节；超长截断时保留扩展名 |
| `collision` | `suffix` | `suffix` 追加 `__cN`；`error` 记为失败。没有覆盖模式 |
| `suffix_format` | `__c{index}` | 后缀模板 |

文件名清理：NFC 归一、去控制字符、把 `/ \ : * ? " < > |` 替换为 `_`、去首尾空格与点、Windows 保留名加 `_`、按字节截断。CJK 原样保留。

## 5. `limits`

| 键 | 默认 | 超限行为 |
|---|---|---|
| `max_file_bytes` | 5 GiB | 不落库，保留原位，进未处理清单（`oversize`） |
| `max_depth` | 16 | 默认扁平化落库并记 `deep_source_path`；`deep_action` 为 `reject` 时进 `too_deep` 并拒收 |
| `deep_action` | `ingest` | 深层文件的处置：`ingest`（扁平化）或 `reject` |
| `max_scan_depth` | 48 | 目录不再下探，记 `too_deep` |
| `max_path_bytes` | 240 | 不落库，进 `path_too_long` |
| `hash_oversize_max_bytes` | 8 GiB | 超过则不计算哈希，记 `hash_error`（无法判重） |
| `max_archive_members` | 10000 | 归档只列前 N 个成员并标记 |
| `max_archive_uncompressed` | 2 GiB | 归档标记 `archive_too_large`，不展开 |

演示 policy 故意把 `max_file_bytes` 设成 1 MiB，用来展示超限处置。

## 6. `scan`

```json
{
  "exclude_names": [".DS_Store", "Thumbs.db", "desktop.ini"],
  "exclude_globs": ["~$*", ".~lock.*"],
  "exclude_dirs": [".git", "__pycache__", ".ipynb_checkpoints"],
  "record_excluded": true,
  "follow_symlinks": false
}
```

`record_excluded=true` 时，被排除项也会以 `excluded_by_policy` 出现在未处理清单里——"按约定排除"同样需要留痕。
`follow_symlinks` 目前只支持 `false`；符号链接本身会被记录。

## 7. `archives`

```json
{"expand": false, "expand_max_files": 2000,
 "expand_max_bytes": 536870912, "expand_max_depth": 6}
```

- `expand=true` 时，zip/tar/gz 的合法成员展开到工作区后**按普通文件重新盘点、落库**，原始压缩包也按内容哈希保留；
- 拒绝成员：绝对路径、`..`、链接、设备文件、加密成员、超过文件数/字节/深度上限；
- 7z/rar 只列成员，不展开。

## 8. `metadata`

### 8.1 `fields`

```json
"year": {
  "type": "integer",
  "description": "材料所属年份",
  "sources": ["filename", "companion", "manual"],
  "patterns": [{"id": "year-4digit",
                "regex": "(?<!\\d)((?:19|20)\\d{2})(?!\\d)", "group": 1}],
  "range": [1900, 2100],
  "max_len": 40
}
```

| 键 | 必填 | 说明 |
|---|---|---|
| `type` | 否 | `string` / `integer` / `enum` / `date`，默认 `string` |
| `sources` | 否 | 允许来源；缺省 `["companion","manual"]` |
| `patterns` | 否 | 文件名规则用的正则，必须有唯一 `id` |
| `enum` | `type=enum` 时必填 | 允许取值 |
| `keyword_map` | 否 | 关键词 → 枚举值；用于文件名与伴随表归一 |
| `range` | 否 | 整数范围，越界值被拒绝并记 warning |
| `max_len` | 否 | 字符串上限，超出截断并记录原始值 |
| `description` | 否 | 写进文档与审计，便于评审对照 |

**来源白名单是硬约束**：没写进 `sources` 的来源不会被使用，即使能从那里抽到值。例如默认 `instrument` 只允许 `companion`/`embedded`/`manual`——不从文件名里的 "UV-2600" 猜。

### 8.2 `filename_rules`

```json
[
  {"id": "rule-project", "field": "project_id", "pattern": "project-P"},
  {"id": "rule-year", "field": "year", "pattern": "year-4digit"},
  {"id": "rule-doctype", "field": "doc_type", "keyword_map": true}
]
```

- `pattern` 必须指向该字段 `patterns` 里已声明的 `id`；
- `keyword_map: true` 表示用字段自己的 `keyword_map` 扫文件名；
- 引用未声明字段/正则的规则会被忽略并记 warning；
- 自检 `metadata_provenance` 会检查：所有 `source=filename` 的值，定位符必须含 `filename:pattern=` 或 `filename:keyword=`。

### 8.3 `companion_tables`

```json
{
  "id": "lab-sidecar",
  "glob": ["metadata.csv", "*_metadata.csv", "元数据.csv"],
  "key_columns": ["文件名", "file", "filename"],
  "scope": "same_dir",
  "map": {"project_id": ["项目编号", "project_id"], "year": ["年份"]}
}
```

- `scope`：`same_dir` / `input_root` / `ancestors:N`；同目录未命中时自动回退到输入根目录的全局表；
- 支持 CSV/TSV（编码依次尝试 UTF-8-BOM、UTF-8、GB18030）与 XLSX（首个工作表、首个非空行为表头）；
- 键列与文件名、相对路径、去扩展名后的名字匹配（大小写不敏感）；
- 定位符精确到 `表路径:row=N,col=列名`；
- 同一文件匹配到多张表时按声明顺序取第一个命中的行，不静默合并。

### 8.4 `priority` 与 `overrides`

`priority` 决定冲突取值顺序，默认 `["manual","companion","embedded","filename"]`。
所有候选（含被淘汰的）都写进 `conflicts`，取值规则写进 `rule`。

`overrides` 指向人工补录文件（默认 `overrides.json`，相对 case 目录解析）：

```json
{"entries": [{
  "match": {"relpath": "混杂/损坏的.pdf"},
  "fields": {"project_id": {"value": "P1234", "note": "组会确认"}},
  "by": "lab-manager", "at": "2024-06-01"
}]}
```

`match` 支持 `sha256`（优先）与 `relpath`（支持 glob）。

## 9. `versions`

```json
{
  "identity_fields": ["doi"],
  "order": ["version_token", "mtime", "sha256"],
  "diff_text_max_bytes": 4194304,
  "token_patterns": ["(?i)(?:^|[_\\-\\s])v(?:er)?\\.?\\s*(\\d{1,3})(?:$|[_\\-\\s])", "第\\s*(\\d{1,3})\\s*版"]
}
```

- 只有"哈希不同 + 证据成立"才建链；证据是 DOI 相等或版本标记命中；
- 链内按版本号 → mtime → 哈希排序；
- 差异：字节增量、首个差异偏移、差异字节数、文本/Office 文本的行差异与相似度；
- `diff_text_max_bytes` 控制逐行比较的文件大小上限，超过只给字节级差异。

## 10. `archive` / `retention` / `access` / `permissions`

```json
{
  "archive": {"format": "tar.gz", "name_pattern": "library-snapshot-{fingerprint8}.tar.gz",
              "compresslevel": 9},
  "retention": {"default_years": 10, "by_category": {"raw_instrument": 15}},
  "access": {"default_scope": "project-members",
             "scopes": {"restricted-raw": "原始数据，仅授权分析人员可读"},
             "by_category": {"raw_instrument": "restricted-raw"}},
  "permissions": {"apply": true, "file_mode": "0444", "dir_mode": "0755",
                  "preserve_mtime": true}
}
```

- 归档确定性：成员排序、`mtime=0`、`uid/gid=0`、固定权限、gzip 头 `mtime=0`；
- `expires_on = 文件 mtime（UTC）+ retention`；
- `access_scope` 是清单标签，不修改系统 ACL；
- 权限设置失败只记 warning，不改变 `hash_verified` 结论。

## 11. 校验与容错

`policy.py` 在加载时做静态校验，结果写进 `uncertainty`：

- 未知 `levels` token → 忽略 + warning；
- 非法 `max_*` → 回退默认 + warning；
- 正则编译失败 → 该 pattern 忽略 + warning；
- `filename_rules` 指向未声明字段/pattern → 忽略 + warning；
- 字段 `sources` 含未知来源 → 移除 + warning；
- 枚举字段没有取值 → 删除该字段 + warning；
- 类别重复声明同一扩展名 → 按首个处理 + warning。

校验不会中断运行：约定有问题时仍然产出一个**标明了约定问题**的结果，而不是静默按错误规则跑完。

## 12. 两套可直接用的约定

- `policies/default.policy.json`：通用科研资料库（10 类、9 个字段、5–15 年保存期）；
- `examples/demo.policy.json`：演示用（1 MiB 单文件上限、展开压缩包、中文伴随表、GitHub 示例同款）。

需要贴合本实验室规范时，复制一份、改 `library.levels`、`categories`、`metadata.fields` 与 `retention` 四块即可。

1.3.0 对伴随表优先使用包含目录的输入根相对路径。仅给文件名或词干时，在表的作用域内必须唯一。遇到歧义查看 metadata_warnings，并改用精确路径；同一文件多行不一致时记录冲突。默认年份规则跳过 P 或 p 紧接的四位数字。自定义重名后缀必须包含一个 {index}。

ancestors:N 从父目录开始向上查找最多 N 层，止于输入根。same_dir 默认兼容历史全局回退；需要限制到本目录时，在对应表规范设置 allow_fallback 为 false。
