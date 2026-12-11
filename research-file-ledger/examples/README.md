# 示例（全部为合成数据）

本目录只用于验证调用，**不是平台固定案例，也不包含任何预制答案**。
所有数据由 `make_demo_case.py` 确定性生成（虚构 DOI `10.5555/...`、虚构作者"张三/李四"）。

## 生成

```bash
python3 examples/make_demo_case.py          # 写入 examples/demo-case/inbox
python3 -B scripts/run_case.py --case examples/case.json \
    --out .runs/out --work .runs/work
```

`examples/demo-case/` 是生成物，不提交、不打包；需要时一条命令重建。

## 文件与场景

| 文件 | 演示的约束 |
|---|---|
| `实验数据/结题报告_v1.docx`、`报告/结题报告_v2.docx` | 版本链：版本标记 + docx 文本差异 |
| `报告/备份/结题报告_终稿副本.docx` | 同内容不同名 → 重复组（按哈希，不按名字） |
| `实验数据/2023/UV-Vis/P1234_2023_uvvis.csv` 及两份"副本" | 3 份同哈希副本，主副本选原路径 |
| `实验数据/metadata.csv`、`.../UV-Vis/metadata.csv` | CSV 伴随表：项目号/年份/仪器/数据类型/作者，定位到 row+col |
| `论文/元数据.xlsx` | XLSX 伴随表：DOI / 作者 |
| `论文/10.5555_j.demo.2023.001.pdf` | PDF `/Info` 的 Title/Author/CreationDate（启发式，置信度 0.55） |
| `报告/会议纪要.docx`、`旧/会议纪要.docx` | 同名不同内容 → 只报同名冲突，不建版本链 |
| `深层01/…/深层15/深层说明.txt` | 15 层深路径：扫描不中断，超 `max_depth` 进未处理清单 |
| `特殊字符/数据（最终版）#2 [修订].csv` | 中文、空格、括号、`#`、`[` 的命名清理 |
| `特殊字符/bad\x01name.txt` | 控制字符文件名：清理 + 留痕 |
| `权限/只读数据.csv`、`权限/locked/` | 不可读文件与不可读目录：记录后继续 |
| `大文件/huge_raw.bin` | 超过 1 MiB 上限：不落库、保留原位、给处置建议 |
| `混杂/其实是PNG的.pdf` | 扩展名与文件头不符：按文件头归到 `images/pdf/`，记 `ext_mismatch` |
| `混杂/空文件.txt` | 0 字节文件：入库但标注 |
| `混杂/.DS_Store`、`混杂/~$临时.docx` | 按约定排除，但也登记（不许静默） |
| `链接/uvvis_link.csv`、`链接/broken_link.txt` | 符号链接与断链：不跟随，记录 |
| `压缩包/补充材料.zip` | 含 `../evil.txt`、`/abs/evil2.txt`：拒绝这两个成员，其余 3 个正常展开并落库 |
| `overrides.json`（在 `examples/`） | 人工补录：损坏 PDF 的项目号，标 `manual` |

演示 policy 把 `max_file_bytes` 设为 1 MiB、`max_depth` 设为 12，故意制造 6 项阻断异常，用来验证"不许谎报完成"——因此结果是 `partial`，不是 `complete`。

## 示例产物（SAMPLE）

`expected/` 下是从上述合成案例实际运行得到的产物，文件前缀 `sample-`，`sample-result.json` 内含 `_sample_note`：

| 文件 | 内容 |
|---|---|
| `sample-result.json` | 结果 JSON（为控制体积，`output_contract` 数组截断为前 3 条） |
| `sample-tree.txt` | 落库后的 ASCII 目录树 |
| `sample-migration-table.csv` | 迁移表（含双重校验列） |
| `sample-metadata.csv` | 元数据表（含缺失行与冲突行） |
| `sample-unprocessed.csv` | 未处理清单（含建议） |
| `sample-version-chains.csv` / `sample-version-relations.csv` | 版本链与差异 |
| `sample-archive-manifest.csv` | 归档清单 |
| `sample-audit.json` | 8 项自检 |

**这些是示例输出，不是平台案例结果**，请勿把它们当作评分依据；评分以平台现场运行为准。
