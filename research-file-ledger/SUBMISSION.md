# 提交说明（Submission）

> 题目：`challenge-2bfd9194` 科研资料库与文件管理 — *Research File Ingestion, Versioning, and Archiving*
> 作品：`research-file-ledger` v1.0.1（Skill 包，不是案例答案）
> 演示数据：全部为合成数据（`examples/make_demo_case.py` 生成），与平台固定案例无关。
> 公开地址：<https://github.com/workeveryday114/-/tree/main/research-file-ledger>

## 一、好任务：这道题真正难在哪

题面写的是"落库、元数据、去重、版本、归档、日志"，但六个动词里没有一个能靠一段话完成。真正决定分数的，是三条约束：

1. **不许静默跳过**——超大的、太深的、中文名的、没权限的，都得有下落；
2. **不许同名覆盖**——覆盖一次，版本链就断了，而且"哪份是哪份"再也说不清；
3. **不许谎报完成**——报告"全部完成"而实际有失败项，比失败本身更糟。

所以我把它当成**取证工作**来做：交付物不是"整理好的文件夹"，而是"任何人都能按记录复跑的目录树 + 一份说明每个文件从哪来、到哪去、凭什么这么判的清单"。

这三条约束也直接决定了实现形态：状态由证据推导（`audit.py`）、异常是一等产物（`unprocessed.csv`）、落库做两次哈希（复制时 + 落位后）、归档可复算（确定性 tar.gz）。这些都不是"功能"，是**对不诚实的防御**。

## 二、好作品：交付了什么

### 2.1 结构

```text
SKILL.md                 # 平台加载：触发条件、输入输出、六步、判断规则、限制
README.md                # 用法、policy/字段字典写法、产物字段、FAQ
DESIGN.md                # 取舍、算法、威胁模型、已知不足
EVALUATION.md            # 真实运行证据、12 场景验证、基线对照
policies/                # 默认约定 + 逐字段说明
scripts/                 # 11 个模块，纯标准库
examples/                # 合成演示库 + 示例产物（全标 SAMPLE）
tests/                   # 34 个测试
validation/              # 12 个对抗场景 + 脚本化基线 + 对照表
```

### 2.2 与题面六类要素的对应

| 题面要素 | 交付位置 | 怎么证明 |
|---|---|---|
| 文件类型 | `inputs.json` 的扩展名/分类分布；文件头识别（`magic`） | 扩展名与内容不符的 `其实是PNG的.pdf` 被识别并归到 `images/pdf/`，同时记 `ext_mismatch` |
| 元数据字段 | `metadata.csv`（每文件 × 每字段一行） | 每行带 `source` + `locator`；文件名来源必须命中 policy 声明的规则，否则自检失败 |
| 目录层级 | `tree.txt` + `library/` | 15 层深路径不中断扫描；目标树固定按 `levels` 生成 |
| 重复文件 | `duplicates.csv` | 3 份改名副本按 SHA-256 识别为 2 组；同名不同内容不算重复 |
| 版本差异 | `version-chains.csv` / `version-relations.csv` | `报告_v1` → `报告_v2`，含字节差异 + docx 文本行级差异；同名无证据只报冲突 |
| 权限与来源 | `migration-table.csv` 的 `access_scope`、`retention_years`、`expires_on`；`permissions` 落盘 | 权限 `0444` 实际生效；保存期按类别计算；不可读文件与目录进清单 |
| 日志与恢复 | `operation-log.csv` + `journal.jsonl` | 每行含 seq/时间/动作/源/目标/结果/前后哈希；`--resume` 不产生重复副本 |

### 2.3 与提示词 A 的逐条对应

| 提示词要求 | 实现 |
|---|---|
| 1 盘点：总数、字节、深度、扩展名、不可读、先算 SHA-256 | `inventory.py`，`inputs.json`；遍历按路径排序，逐文件哈希 |
| 2 落库：目录树 + 迁移表 + 落库后复核哈希 | `ingest.py`，`migration-table.csv`；复制时算一次、落位后再算一次 |
| 3 元数据：每字段写出处，抽不到留空，禁止用文件名猜 | `metadata.py`；`filename_rules` 白名单 + `locator`；缺失写 `null` + 允许来源 |
| 4 去重与版本：按内容哈希，说明谁替代谁、差异是什么 | `versions.py`；重复=同哈希，版本=不同哈希+证据，差异含字节/行级 |
| 5 归档：包 + 清单 + 完整性校验 | `archive.py`；确定性 tar.gz，逐成员复核 |
| 6 日志：每步操作 + 跳过/失败/冲突/恢复 | `journal.py`；追加写，失败也留痕 |
| 禁止：静默跳过 / 同名覆盖 / 谎报完成 / 编造元数据 | `unprocessed.csv` 全覆盖；`__cN` 后缀不覆盖；`status_honesty` 自检；缺失留空 |
| 自检 5 问 | `audit.json` 8 项（把"不覆盖"和"不谎报"也变成机器检查） |
| 交付：SKILL.md + 脚本 + 使用说明 + 最小示例 + GITHUB_URL | 全部具备；示例输出在 `examples/expected/`，文件名带 `sample-`，正文标 SAMPLE |

### 2.4 几个有意的设计

- **文件名来源白名单**：不是"从文件名里抽年份"，而是"只有 policy 显式声明了年份规则，才允许从文件名取年份"。这样评卷人问"这年份哪来的"时，答案是一条规则 ID + 一个定位符，而不是"看着像"。
- **同名不同内容 ≠ 版本**：只报 `name_collisions`，说明"缺版本证据"。宁可少链，不可错链——错链会让用户以为旧版被替代，从而删掉唯一副本。
- **归档确定性**：同一棵树两次构建得到同一个 SHA-256（`e192978f…`），让"归档有没有被改过"可以独立验证。
- **状态由证据决定**：`complete` 需要"无阻断项 + 无失败 + 自检全过"三者同时成立；演示案例是 `partial`，因为确实有 6 项异常没入库——这是正确结果，不是失败。

## 三、好效果：实测，不是声称

完整数据见 [EVALUATION.md](EVALUATION.md)，这里只摘三条：

1. **34 个测试全过**，**12 个对抗场景 0 不变量失败**（每个场景独立读盘复算，不只看 `result.json` 的自述）；
2. **两次全新运行**：指纹相同、归档 SHA-256 相同、目录树逐字节相同；`--resume` 重跑 22 个文件全部 `already_present`，复制 0 次；`--verify-delivery` 退出码 0；
3. **仿平台评测 4 种案例形态**（目录 / materials 列表 / 235 文件规模 / 只读+bad-name 边界）：修复后四个形态均通过、分维度 40/25/15/10/10（诊断用，不是官方分数）；这轮评测发现并修掉 12 处问题，清单见 [EVALUATION.md](EVALUATION.md) 第 9 节；
4. **同条件对照**（脚本化"无 Skill"基线，非平台 Agent 实测）：基线同名覆盖 2 次、丢 2 份内容、不可读文件无记录、0 次哈希校验；本 Skill 内容 21/21 有下落、6 项阻断异常全部列明、22 个目标双重校验、归档可复算。

演示案例的 `status=partial` 与 `6 项阻断` 是刻意保留的：如果把超限/不可读文件静默丢掉，状态会变成 `complete`，但那正是题面禁止的行为。

## 四、提交清单

- [x] `SKILL.md` 有合法 YAML `name` / `description` / `whenToUse` / `compatibility`
- [x] 交的是 Skill（脚本 + 约定 + 说明），不是案例答案
- [x] 六类要素全覆盖（见 2.2）
- [x] 最小调用示例已标明 SAMPLE，未冒充平台案例结果
- [x] `examples/` 全部为合成数据（虚构 DOI `10.5555/...`、虚构作者）
- [x] 包内无账号、密码、令牌、API Key
- [x] 纯标准库、离线、无模型调用
- [x] `GITHUB_URL.txt` 在包根目录
- [x] 已推送到公开 GitHub 仓库（`workeveryday114/-` 的 `research-file-ledger/` 目录）

## 五、GitHub 发布（已完成）

`GITHUB_URL.txt` 指向：

```text
https://github.com/workeveryday114/-/tree/main/research-file-ledger
```

- 仓库：`workeveryday114/-`（public，`main` 分支）
- 目录：`research-file-ledger/`
- 内容：本包全文（不含 `.runs/`、`examples/demo-case/` 等生成物）
- 校验：匿名浏览即可打开；`raw.githubusercontent.com` 上的 `SKILL.md` 可直接取到

如需更新：

```bash
git clone git@github.com:workeveryday114/-.git && cd ./-
rsync -a --delete --exclude '.runs' --exclude 'examples/demo-case' \
  /path/to/research-file-ledger/ research-file-ledger/
git add research-file-ledger && git commit -m "update research-file-ledger" && git push origin main
```

演示库不入库，用 `python3 examples/make_demo_case.py` 一键重建（生成的 `examples/demo-case/` 已在 `.gitignore` 之外，请勿提交）。

## 六、已知限制（与 SKILL.md 一致）

- PDF `/Info` 为启发式解析；不做 OCR；加密/压缩对象可能取不到值（留空，不猜）；
- 版本链依赖版本标记或 DOI，不做标题语义聚类；
- 7z/rar 只列成员不展开；
- `access_scope` 是清单标签，不修改系统 ACL；
- 单写者假设，不要对同一输出目录并行跑两个实例；
- 演示数据规模小（25 个文件 / 1.5 MB），未做大库性能基准。
