
GitHub: https://github.com/workeveryday114/-
# 刺激控制台 · 原生 DSH 插件

> 面向语言认知实验以及其他图像刺激研究的使用者：眼动、阅读、句子理解、语音/词汇、心理学行为实验。
> 变量表**可选**：用推荐模板直接开始；需要精细控制再展开。

## 1. 安装

```bash
cd /path/to/p9submit
dsh plugin --profile web add "$PWD/plugin/stimulus-control"
```

重启 DSH web，右侧栏出现 **刺激控制台**。

## 2. 两步使用

1. **目标确认（必填说明文字）**：写清楚研究问题、图片给谁看、每张图表达什么、张数/风格；或选择已有项目。Excel **可选**。
2. **图片生成**：填用户自己的 API key → 4 张 pilot → 通过 → 审核/审计。

没有默认 VWP 项目；示例项目只是可选项。

1. **变量（可选）**：选“通用语言认知 / 眼动 / 阅读 / 语音”模板，或直接点“用推荐模板，直接开始”；高级变量可展开。
2. **Excel 上传**：上传你的 `.xlsx`；Host 用 openpyxl 解析，显示 sheet、列名、行数、前几行。
3. **API 通道**：填 base_url / model / **你自己的 API key**。key 只在 Host 内存，不写入包、不写入共享 project。
4. **Pilot**：先 4 张；通过 pilot 才解锁全量。
5. **审核**：一次表格查看白底、底部、物品 bbox、灰度 mean/contrast、同名、状态；批量通过/退回。
6. **灰度审计**：本地 PIL/numpy，0 LLM token。

## 3. 192 张真实产物

- `actual/images/`：G1-1 … G48-4，共 **192 张**，1024×1024 PNG；
- `actual/manifest.json`：SHA-256 + 决策；
- `actual/audit/`：确定性灰度审计（188 PASS / 4 WARN / 0 FAIL）；
- 1–24 的 23 个名字重复是设计；同名同脸 = 同一资产，不是缺陷。

单独图片包：

```text
../stimuli_192_v3_2026-12-04.zip
```

## 4. 节省的精力和 token

旧 Qoder：

- 20 条人类消息；
- Bash 138 / Read 434 / Write 24 / Edit 16；
- 768 张 PNG / 650 MB；
- 至少 3 波返工；
- transcript usage 约 **584,539 input + 26,805 output ≈ 611K tokens**。

新插件：

- 变量表可选，默认模板直接开始；
- Excel 解析、灰度审计 **0 LLM token**；
- 约 6 个界面步骤；
- 0 次反复读文件；
- 图片 API 额度仍由使用者自己的 key 承担；
- 不写固定节时百分比。

详见 `SAVINGS.md`。

## 5. 目录

```text
plugin/stimulus-control/  原生 DSH 插件（client.js + index.js + Typert remote）
actual/images/             192 张
actual/audit/              灰度审计
data/projects/vwp-final-192 reviews / spec
samples/                   8 张样例
evidence/                  Qoder 基线、使用记录、模拟交互
verify.py                  包完整性
```

## 6. 边界

- 控制组 72 张未纳入；
- Excel 目前是解析预览，不是自动把 223 行映射成最终 spec；
- 名牌 OCR、同脸 embedding 未做；
- 这是一个链路/工具交付，不把实验效果当作本插件的前提。

## 模范图 / 跨 item

可选上传 1–3 张模范图，`person_`/`scene_`/`object_` 前缀按角色学习；审计学习 mean/contrast/edge/border，reference distance >5.5 才报异常；跨 item 记录 style spread/balance，不把正常角色差异判错。详见 `actual/EXEMPLAR-AUDIT.md`。

## 模范图来源

1. 插件内置（无需 key）；2. 插件通过使用者 API 生成；3. 外部 PNG 上传。


## 全局记忆

跨项目硬约束/风格/偏好放在 `data/memory/global.json`，项目目标/退回/审计/模范图放在项目 `memory.json`；生成只注入最多 6 条相关记忆，不存 API key。详见 `MEMORY.md`。

## Excel 映射

上传第一张工作表后，选择 id/item/role/name/desc/image 列；目标说明仍必填。

## API URL

API 通道不是只填 key：Base URL 必填，实际请求地址为 `Base URL + /images/generations`；UI 显示 endpoint 并提供测试按钮。

## 自检

`SELF-REVIEW-10.md` 记录 10 个角度的发现与修复；`SELF-CHECK.md` 记录 11 项可执行检查。

## 真实 pilot

`evidence/REAL-RUN.md`：4 张并发 46 秒；纯目标 3 PASS/1 WARN；加分镜 4 PASS/0 WARN，但同一个人物仍不一致（无 identity anchor）。

## 实践报告

`REPORT.md`：真实 pilot、bug、节省、用户反馈与边界。
