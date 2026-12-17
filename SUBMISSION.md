# 科研知识库问答 · Source-Linked Research KB QA

提交的是一个 **Skill 包**，不是答案包。平台把本包安装到 `/skills/weekly-skill` 后，用 3 个固定案例分别运行基础 Agent 与加载本 Skill 的 Agent；正式案例不会预置在本包中。包内只保留运行必需的脚本、说明和最小示例。

## 好任务

科研团队真正需要的不是“再读一遍文件”，而是**能回到原文的答案**。同一个结论可能来自已淘汰的版本、重复副本、扫描件或权限受限材料；如果只写“根据资料显示”，读者无法判断这句话能不能用。

本题要求多文件检索、带来源的引用、证据回链、证据不足/冲突时的诚实提示，以及可复核的目录、元数据、重复、版本和权限记录。它值得做成 Skill，因为它把“看起来通顺”的回答变成团队可以复核、交接和追责的证据链。

## 好作品

`source-linked-research-kb-qa` 是一个可被 Agent 调用的 Skill：

- 输入：`/input/case.json`、`task.md`、真实资料库；
- 输出：`/app/output/result.json`，按 `output_contract` 投影，保留 `case_id`、`answers`、`citations`、`supporting_passages`、`evidence_gaps`、`conflicts`、`index`、`versions`、`duplicates`、`status`；
- 运行：`python3 scripts/run_case.py run`，纯 Python、无网络、无模型调用；
- 复核：`prepare` 生成按题证据包，Harness 可填写 `decisions.json`，`finalize` 只接受能回查的 `E#`，`audit` 重读交付文件；
- 状态：`success/partial/insufficient_input/failed`；缺口、冲突、不可读、无文本层、权限限制都会降级。

关键流程：

```text
盘点（SHA-256/权限/目录）
  → 抽取（PDF/OCR/DOCX/XLSX/CSV/JSON/… + locator）
  → 元数据（每字段写出处）
  → 去重（内容哈希）与版本（显式说明 + 版本标记 + 内容相似度）
  → 检索（子查询 + 命中/未命中日志）
  → 作答（claim 级 [E#] + 五档不确定性 + 缺证/冲突）
  → 审计（quote 回查、版本混用、状态诚实）
```

最小调用示例见 `SKILL.md` 与 `examples/`；示例是合成资料，不是正式答案。

## 好效果

在合成九文档/最小示例上的本地验证：

| 项目 | 结果 |
|---|---:|
| 单元测试 | 315/315 |
| 模拟契约检查 | 548/548 |
| 年份专项复测 | 1050/1053 |
| 日期措辞对照 | 264/264 |

说明：3 项年份失败是同一组材料只写“实验在某年进行”、没有随机分组，程序保守拒答；不是新缺陷。平台历史提交曾取得 **70.0/100（partial）**；当前 4.28.1 为本地验证版本，正式隐藏案例分数以平台评测为准。以上是合成资料结果，不是官方 3 个案例的答案或得分。

## 交付

```text
SKILL.md            触发条件、输入输出、执行步骤、引用规则
SUBMISSION.md       本文件
README.md           运行与边界
GITHUB_URL.txt      公开作品链接
scripts/            运行脚本（13 个纯标准库模块）
examples/           最小合成输入（3 个文件）
```

GitHub：https://github.com/workeveryday114/-/tree/research-kb-qa-v1

不包含正式案例答案、白板、隐藏测试或测试输出文件；不写账号、密码、令牌或 API Key。
