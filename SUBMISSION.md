# 科研知识库问答 · Source-Linked Research KB QA

提交的是一个 **Skill 包**，不是答案包。平台把本包安装到 `/skills/weekly-skill` 后，用固定案例分别运行基础 Agent 与加载本 Skill 的 Agent；正式案例不会预置在本包中。

## 好任务

科研团队需要的不是一段通顺的聊天文字，而是**能回到原文的答案**。同一个结论可能来自已淘汰的版本、重复副本、扫描件或权限受限材料；如果只写“根据资料显示”，读者无法判断这句话能不能用。

本题要求多文件检索、带来源的引用、证据回链、证据不足/冲突时的诚实提示，以及目录、元数据、重复、版本和权限记录。这个 Skill 把“看起来通顺”的回答变成可复核、可交接的证据链。

## 好作品

`source-linked-research-kb-qa` 是一个可被 Agent 调用的 Skill：

- 输入：`/input/case.json`、`task.md`、真实资料库；
- 输出：`/app/output/result.json`，按 `output_contract` 投影，保留 `case_id`、`answers`、`citations`、`supporting_passages`、`evidence_gaps`、`conflicts`、`index`、`versions`、`duplicates`、`status`；
- 运行：`python3 scripts/run_case.py run`，纯 Python、无网络、无模型调用；
- 复核：`prepare` 生成证据包，Harness 可填写 `decisions.json`，`finalize` 只接受能回查的 `E#`，`audit` 重读交付文件；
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

本地合成验证：28 项单元测试全部通过；552 项模拟契约检查 0 失败；示例运行可生成完整 `result.json` 与复核材料。

平台历史提交（同版 1.3.1）取得 **70.0/100（partial）**；正式隐藏案例的得分以平台评测为准。以上是本地合成结果，不是官方 3 个案例的答案或得分。

## 交付

```text
SKILL.md            触发条件、输入输出、执行步骤、引用规则
SUBMISSION.md       本文件
README.md           运行与边界
GITHUB_URL.txt      公开作品链接
scripts/            11 个纯标准库运行模块
examples/           最小合成输入（3 个文件）
```

GitHub：https://github.com/workeveryday114/-/tree/research-kb-qa-v1

不包含正式案例答案、白板、隐藏测试或测试输出文件；不写账号、密码、令牌或 API Key。版本：1.3.1。
