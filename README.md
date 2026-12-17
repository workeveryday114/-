# Research KB QA · 精简运行说明

一个面向科研知识库的可复核问答 Skill。它把每个关键论断落成：

```text
E# → 文件 + 版本 + 页码/段落/行/字符区间 + 原文片段 + 文件 SHA-256
```

没有依据时明确说“没有找到”，证据冲突时并列呈现，不可读和权限受限单独分级。包内只保留运行必需的脚本、说明和最小示例。

## 运行

包根目录就是提交目录；平台通常安装到 `/skills/weekly-skill`。

```bash
cd /skills/weekly-skill
python3 scripts/run_case.py run \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

本地最小示例：

```bash
python3 scripts/run_case.py run \
  --case examples/case.json \
  --out /tmp/kb-example-out \
  --work /tmp/kb-example-work
```

需要进一步核对时：

```bash
python3 scripts/run_case.py audit \
  --case /input/case.json --out /app/output --work /app/work

python3 scripts/run_case.py prepare \
  --case /input/case.json --out /app/output --work /app/work
# 可选：由 Harness 在证据包上填写 decisions.json
python3 scripts/run_case.py finalize \
  --case /input/case.json --out /app/output --work /app/work
```

`prepare/finalize` 是可选复核路径；`run` 生成的基线结果始终保留，模型修订不能引用不存在或不能回查的 `E#`。

## 输入与输出

- 输入：`/input/case.json`、`/input/task.md` 和资料库。`case.json` 可含 `questions`、`library_root`、`output_contract`、`aliases`、`version_notes`、`permissions`、`documents`。
- 输出：`/app/output/result.json`，默认包含 `case_id` 和题目要求的契约字段，并保留 `status`、`internal_status`、逐题 `uncertainty`、`citations`、`evidence`、`evidence_gaps`、`conflicts`、`index`、`versions`、`duplicates`、`skipped`。
- 辅助产物：`/app/work` 下的 `canonical-result.json`、`evidence.json`、`citations.json`、`qa_pack.md`、`audit.json`、`inventory.csv`、`index.jsonl` 等，用于复核。

`status` 使用题目契约词汇：`success` / `partial` / `insufficient_input` / `failed`。有缺口、冲突、不可读、无文本层或权限限制时不会写成 `success`。

## 文件

```text
SKILL.md                 技能说明与触发条件
SUBMISSION.md            题目要求的提交说明（好任务/好作品/好效果）
README.md                本文件
GITHUB_URL.txt           公开作品链接
scripts/                 run_case.py 与 12 个纯标准库模块
examples/case.json       最小合成输入
examples/library/        2 个最小合成资料文件
```

脚本不调用外部模型或网络，确定性流程通常几秒完成。可选增强：Poppler（`pdftotext`/`pdfinfo`/`pdftoppm`）、`openpyxl`、`rapidocr_onnxruntime`/`tesseract`、`beautifulsoup4`。缺失时降级并记录，不伪造文本。

## 边界

- 只在输入资料范围内检索和回答，不联网补数；
- 不把“没找到”写成“不存在”；
- 不把同名当同一文件，不把历史版本当当前版本；
- 不编造文件、页码、引文、版本号、哈希或元数据；
- 权限受限或无文本层的文件不会被当作可回答正文。

资源预算：Skill 资源 ≤50 个 UTF-8 文本文件、每个 ≤500KB、总计 ≤2MB、无 symlink。当前包为 20 个文本文件，约 564KB。
