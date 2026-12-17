# Research KB QA · 运行说明

一个面向科研知识库的可复核问答 Skill：把每个关键论断落成 `E# → 文件 + 版本 + 位置 + 原文 + 哈希`，无依据时明确说“没有找到”，冲突时并列呈现。

## 运行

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
  --out /tmp/kb-example-out --work /tmp/kb-example-work
```

可选复核：

```bash
python3 scripts/run_case.py prepare --case /input/case.json --out /app/output --work /app/work
# 读 /app/work/qa_pack.md，写 /app/work/answers.md
python3 scripts/run_case.py finalize --case /input/case.json --out /app/output --work /app/work
python3 scripts/run_case.py audit --case /input/case.json --out /app/output --work /app/work
```

## 输入输出

- 输入：`/input/case.json`、`/input/task.md` 和资料库；
- 输出：`/app/output/result.json`，保留 `case_id`、`answers`、`citations`、`supporting_passages`、`evidence_gaps`、`conflicts`、`index`、`versions`、`duplicates`、`status` 等；`/app/work` 保存复核材料；
- 状态：`success/partial/insufficient_input/failed`；有缺口、冲突、不可读、无文本层或权限限制时不会写成 `success`。

## 包内容

```text
SKILL.md            技能说明（Agent 主要读取）
SUBMISSION.md       提交说明（好任务/好作品/好效果）
README.md           本文件
GITHUB_URL.txt      公开作品链接
scripts/            11 个运行脚本
examples/           最小合成输入（3 个文件）
```

纯 Python 标准库，无网络、无模型调用；可选 Poppler、openpyxl、OCR、BeautifulSoup。资源 ≤50 个 UTF-8 文本文件、每个 ≤500KB、总计 ≤2MB、无 symlink。当前包 18 个文本文件、约 400KB。

不包含测试、验证报告或正式案例答案；不写账号、密码、令牌或 API Key。

版本：1.3.1。
