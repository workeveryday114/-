# 运行证据与对照

> 本文件只记录**实际跑过的东西**。所有数字都可以用第 8 节的命令重新得到；
> 合成数据与平台固定案例无关，也没有任何"预制答案"。

## 1. 环境

| 项 | 值 |
|---|---|
| Python | 3.14.4（仅标准库） |
| 系统 | Linux x86_64 |
| 网络 / 模型调用 | 0 次 |
| 运行方式 | 单进程、顺序处理 |

## 2. 单元测试

```bash
$ python3 -m unittest discover -s tests
Ran 26 tests in 0.160s
OK
```

覆盖：文件名清理（含 CJK/控制字符/保留名/超长）、已知 SHA-256 向量、盘点异常（不可读文件与目录、超大、深层、符号链接、排除项）、哈希缓存复用、规划与冲突后缀、重复复制幂等、源缺失失败、元数据四种来源与冲突、重复/版本/同名冲突判定、Office 文本差异、归档确定性与篡改检测、压缩包越界拒绝、自检与状态诚实性、端到端契约映射/重跑/交付复核。

## 3. 对抗性验证（12 个场景）

```bash
$ python3 validation/simulate_cases.py
[ 1/12] clean-small      complete files=7   ingested=7   dupes=0  chains=0  unprocessed=0  ok
[ 2/12] dupes-and-renames complete files=12  ingested=12  dupes=3  chains=0  unprocessed=0  ok
[ 3/12] version-chain    complete files=11  ingested=11  dupes=1  chains=1  unprocessed=0  ok
[ 4/12] awkward-names    complete files=12  ingested=12  dupes=1  chains=0  unprocessed=2  ok
[ 5/12] permissions      partial  files=9   ingested=8   dupes=1  chains=0  unprocessed=2  ok
[ 6/12] size-and-depth   partial  files=9   ingested=7   dupes=1  chains=0  unprocessed=2  ok
[ 7/12] links            partial  files=5   ingested=5   dupes=0  chains=0  unprocessed=2  ok
[ 8/12] archive          complete files=8   ingested=8   dupes=0  chains=0  unprocessed=2  ok
[ 9/12] everything       partial  files=27  ingested=24  dupes=5  chains=1  unprocessed=8  ok
[10/12] mostly-clean     complete files=17  ingested=17  dupes=2  chains=0  unprocessed=0  ok
[11/12] empty-input      empty    files=0   ingested=0   dupes=0  chains=0  unprocessed=0  ok
[12/12] single-file      complete files=2   ingested=2   dupes=0  chains=0  unprocessed=0  ok

12 scenarios, 0 invariant failures
```

每个场景独立断言 10 类不变量（不是只信 `result.json` 的自述）：

1. 每个目标文件在盘上存在，且复算哈希等于源哈希；
2. 不存在"一个目标路径对应两份内容"；
3. 重复组内所有成员内容一致；
4. 版本对的前后哈希不同；
5. 扫描计数到的异常（超大/不可读/链接）至少都有对应的未处理行，且每行都有原因与建议；
6. 已填元数据行都有 source + locator；缺失行写明"留空不猜"；
7. 归档成员数等于入库数且逐成员校验通过；
8. 8 项自检全过；
9. 两次全新运行指纹与归档哈希一致；
10. `--verify-delivery` 退出码为 0。

## 4. 演示案例（合成，非平台固定案例）

`examples/make_demo_case.py` 生成 24 个文件（1.5 MB），刻意包含：3 份同内容不同名的副本、同一报告 v1/v2、两组同名不同内容、15 层深路径、中文/控制字符文件名、不可读文件与目录、超限大文件、断链符号链接、扩展名与文件头不符、0 字节文件、OS 垃圾文件、带 `../` 与绝对路径成员的压缩包、CSV/XLSX 伴随表、人工补录。

一次完整运行（`partial` 是**正确**结果——有 6 项阻断异常未入库）：

| 指标 | 值 |
|---|---|
| 扫描文件 / 字节 | 25 / 1,589,518（含压缩包展开的 3 个成员） |
| 可入库 / 实入库 | 22 / 22 |
| 重复组 / 副本 | 2 / 3（全部按内容哈希） |
| 版本链 / 替代关系 | 1 / 1（`结题报告_v1.docx` → `结题报告_v2.docx`，含 Office 文本差异） |
| 同名冲突（未判版本） | 2 组（`会议纪要.docx`、`metadata.csv`） |
| 元数据 | 44 行带出处；154 行标注缺失；2 处跨来源冲突（年份、作者） |
| 未处理项 | 14 条（其中阻断 6 条：超大、过深、不可读文件、不可读目录、2 个符号链接） |
| 归档 | 22 个成员，逐成员复核通过；`library-snapshot-e192978f.tar.gz` |
| 自检 | 8/8 通过 |
| 运行指纹 | `b8bbb16cb93accc37fa914e7d395d9133637e1b79b1bc25f76c68489843bceb9` |

`metadata.csv` 里两类冲突都是有意的：

- `P1234_2023_uvvis.csv`：文件名年份 2023（入库年）vs 伴随表 2022（采集年）→ 取伴随表（priority），两个候选都保留；
- 论文 PDF：伴随表作者"张三"vs PDF `/Info` 作者"Zhang San"→ 取伴随表，冲突留痕。

## 5. 确定性、幂等与交付复核

| 检查 | 结果 |
|---|---|
| 两次全新运行（不同输出目录） | 指纹相同、归档 SHA-256 相同、目录树逐字节相同 |
| `--resume` 重跑 | 22 个文件全部 `already_present`，复制 0 次，指纹不变 |
| `--verify-delivery` | 重新读盘复算 22 个目标哈希 + 归档成员 + 归档自身 SHA-256，8/8 通过，退出码 0 |
| 篡改归档（追加字节）后复核 | `--verify-delivery` 返回 1，`archive_integrity` 阻断（`archive_sha_mismatch`） |
| 归档哈希 | `e192978ff0f0366249b57a3a58ac35007f335c9cde4285d28c331237228f4ba3` |

## 6. 同条件对照：脚本化「无 Skill」基线 vs 本 Skill

```bash
$ python3 validation/compare.py
```

| 检查项 | 脚本化基线（无 Skill） | 本 Skill |
|---|---|---|
| 可读输入内容有下落 | 19/21 复制，2 条丢失 | 21/21 入库或列入未处理清单 |
| 不可读输入 | 复制失败 1 条，无记录 | 未处理清单列明 1/1 条 |
| 同名不同内容 | 直接覆盖 2 次，丢失 2 份 | 同名目标从不覆盖；同名冲突 2 组另列 |
| 重复副本 | 按（文件名, 大小）去重，命中 0 次 | 按内容哈希识别 2 组 / 3 份副本 |
| 版本链 | 无 | 1 条链 / 1 组替代关系（含差异摘要） |
| 元数据出处 | 0 行 | 44 行带 file+locator（缺失 154 行也标注原因） |
| 异常清单 | 0 条（静默跳过 2 个垃圾文件、1 条不可读） | 14 条未处理 / 6 条阻断，含原因与建议 |
| 哈希校验 | 0 次 | 落库前 + 落位后各一次，22 个目标全部复核 |
| 归档 | 无 | 22 个成员，逐成员复核通过 |
| 复跑一致性 | 不可复跑（无指纹） | 指纹 `b8bbb16c…`，交付复核通过 |
| 状态诚实性 | 无状态概念（失败也不报） | `partial`；自检 8/8 通过 |

**这不是平台基础 Agent 的实测分数。** 基线是 `validation/baseline_naive.py` 按常见无 Skill 步骤（`walk` + 按文件名复制 + 同名覆盖 + 按名字去重 + 不记录）脚本化复现的对照组，用同一份输入、同一台机器跑出来的。它的每个缺陷都是该做法的自然结果，没有人为注入 bug：

- 同名覆盖：两份 `会议纪要.docx`、两份 `metadata.csv` 各覆盖一份 → 2 份内容丢失；
- 按（名字, 大小）去重：改名副本（`P1234_2023_uvvis - 副本.csv`）识别不出 → 副本全部留在库里；
- 不可读文件复制失败后继续 → 无任何记录；
- 没有哈希，所以无法证明任何一份复制是完整的。

本 Skill 在同样输入上：2 份冲突内容都保留（加 `__c2` 后缀）、3 份副本识别、2 处冲突显式留痕、6 项阻断异常全部列出、22 个目标双重校验、归档可复算。

## 7. 这个评估**不能**证明什么

- 不能证明在平台 3 个固定案例上的得分——那些案例没有公开，本包也没有针对它们做任何预制；
- 不能证明"比基础 Agent 强 25 分"——基线是脚本化复现，不是平台 Agent 的运行结果；
- 不能证明对任意规模数据都高效：只测了 25 个文件 / 1.5 MB 的演示库和 12 个小型对抗场景；
- 不能证明元数据抽取的准确率：演示数据里 PDF `/Info` 与 docx 属性是自造的，真实 PDF 的编码/压缩对象更复杂（工具对此的答案是"留空 + 降置信度"，不是"猜一个"）。

## 8. 复现命令

```bash
# 1) 合成演示库
python3 examples/make_demo_case.py

# 2) 单元测试
python3 -m unittest discover -s tests -v

# 3) 对抗验证
python3 validation/simulate_cases.py

# 4) 演示案例完整运行 + 交付复核
python3 -B scripts/run_case.py --case examples/case.json --out .runs/out --work .runs/work
python3 -B scripts/run_case.py --verify-delivery --out .runs/out --work .runs/work

# 5) 基线对照
python3 validation/compare.py
```

运行环境要求：Python 3.9+，无第三方依赖。所有输出都在 `--out` 指定的目录内，不写系统其他位置。
