# Submission — research-file-ledger

> 题目：`challenge-2bfd9194` 科研资料库与文件管理
> 作品：`research-file-ledger` v1.7.0 自动执行版（Skill 包，不是案例答案）
> 当前状态：v1.7.0 自动执行版已提交官方 **attempt `168475`**，待评分；官方最好成绩来自 v1.0.0 的 **67.6667**（attempt `156015`），v1.3.3 为 **63.6667**（attempt `166908`）；v1.5.0（attempt `168185`）待评分。
> 公开地址：<https://github.com/workeveryday114/-/tree/main/research-file-ledger-autopilot>（v1.7.0 自动执行版）
> 演示数据：本包不附带平台固定案例、隐藏测试或预生成答案；命令示例为合成数据。

## 一、好任务

科研资料库真正的难点不是“把文件移动进目录”，而是让整理后的资料在半年后仍能被找到、被信任、被交接：

- 同一作品可能有多个文件名、多个目录、多个版本和扫描件；
- 元数据散落在文件名、伴随表、Office/PDF 属性、交接说明里；
- 超大、深层、无权限、特殊字符、压缩包越界成员很容易被静默跳过；
- 同名覆盖一次，版本关系就断了；
- 扫描 PDF 没有文本层，检索和问答不能假装读到了正文。

本题要求真实落库、按内容去重、保留版本/来源证据，并留下可复跑清单；这些约束使它成为可核验的科研资料管理任务，而不是一条“整理建议”。

## 二、好作品：单命令自动执行，候选与契约一样透明

`research-file-ledger` 是一个纯标准库、离线的 Python Skill。它明确分成两层：

**Skill 负责确定性工作**

1. 盘点：路径排序、SHA-256、深度/扩展名分布；异常逐项登记；
2. 元数据：从 policy 声明来源逐字段抽取，带路径/行/单元格定位符；
3. 落库：同名同内容复用，同名不同内容追加 `__cN`，绝不覆盖，落位后复算哈希；
4. 去重/版本：内容哈希去重；显式数字版号/DOI 才建立候选版本链，未确认关系不冒充确认；
5. 正文、索引与归档：抽取 txt/docx/pptx/xlsx/PDF 文本层，写入 SQLite；解析交接说明和别名**候选**；归档逐成员复核；
6. 日志与报告：`journal.jsonl` 与 `operation-log.csv` 记录每一步、失败和恢复。

**自动语义投影**

- 当前稿：只在管理说明给出唯一、明确的当前稿时写入 `current_version`；否则留空并列为缺口；
- 别名：把同 SHA-256、同 DOI、标题相似的候选组写入 `alias_groups`，明确保留 `alias_candidates` 证据；
- 检索/问答：自动全文检索结果写入 `searches`/`questions`，带 source/line/snippet/matched_terms；
- 这版不生成、不等待 `decisions.json`；结果用 `semantic_mode=auto-one-shot` 明确声明这些字段未经 Agent 独立语义复核。

这样，在只能一次执行、不能要求 Agent 回写的 harness 里也能得到完整契约；代价是语义判断只有候选/证据，不冒充 Agent 的独立结论。

## 三、好效果

- 官方记录（当前）：v1.0.0 67.6667；v1.3.3 63.6667。当前官方最好成绩是 v1.0.0。
- v1.7.0 自动执行版：在 1.6 六项改进上，不等待 Agent 二次决策；current_version/alias_groups/searches/questions 直接从候选/自动检索投影，并写入 semantic_mode=auto-one-shot。v1.5.0 已提交官方（168185）待评分；v1.7.0 尚未提交，不预先声称增益。
- 开发期验证（未随最小包提交）：基础测试 64/65 通过；唯一失败是旧断言要求自动模式下 `current_version=None`，本版已按自动模式改为取唯一管理说明，属于预期差异；九文档场景 `status=complete`、契约无缺口。
- 本版不做 Agent 决策对照；自动模式的语义限制见 README 第 2 节与 `semantic_warning`。官方对照仍由平台生成。

## 提交清单

- [x] `SKILL.md`、运行脚本、默认 policy；
- [x] 使用说明、六步流程、输入输出解释、限制与失败处理；
- [x] 标为 SAMPLE 的最小调用示例；
- [x] `GITHUB_URL.txt` 与 `SUBMISSION.md`；
- [x] 无账号凭证/API Key；无预生成正式答案；
- [x] 最小包：20 个文本文件；
- [x] GitHub 更新到 v1.7.0 自动执行版；
- [x] 官方提交 v1.7.0 自动执行版（attempt `168475`；v1.5.0 仍待评分）。
