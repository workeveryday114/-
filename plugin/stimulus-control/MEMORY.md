# 全局 / 项目记忆（确定性，不调用模型）

## 为什么

AI 在多轮生图里最容易忘：

- 目标是什么；
- 哪些约束是硬的（纯白底、同名同脸、名牌位置）；
- 上一次为什么退回；
- 哪个风格/模型/变量已经验证过；
- 哪些模范图属于哪个项目。

记忆不是聊天记录；它是**可检查、可删除、可导出**的结构化条目。

## 两层

| 层 | 文件 | 用途 |
|---|---|---|
| 全局 | `data/memory/global.json` | 跨项目约束/风格/偏好；产品级规则 |
| 项目 | `data/projects/<slug>/memory.json` | 目标、变量、退回原因、审计、模范图 |

条目：

```json
{"id":"mem-...","text":"所有图必须纯白背景","kind":"constraint","source":"user","created":"...","pinned":true}
```

`kind`: goal / constraint / style / preference / decision / reference / audit / note。

## 成本控制

- 单条最长 600 字；
- 全局最多 80 条，项目最多 160 条；
- 置顶条目保留；超限只淘汰未置顶的旧条目；
- 生成 prompt 只取 **6 条** 最相关的 goal/constraint/style/preference/reference；
- 审计/UI 只显示摘要，不把全部历史塞进上下文。

## 自动记录

- 创建项目：目标 + 风格；
- 退回：ID + 原因；
- 审计：WARN 摘要；
- 模范图：文件名；
- 生成：成功张数 + 模型（不含 key）。

## 安全

- 不存 API key、token、Bearer、cpk_/asp_；
- `MemoryStore` 在写入前做正则拒绝；
- 导出 JSON 不含凭据。

## Agent 接口

Host 工具：

- `stimulus_memory_get(project)`；
- `stimulus_remember(project, text, kind, scope)`；

系统提示要求生成/审核前先读记忆。  
UI 的“全局记忆”页可以手动加、置顶、删除。

## 边界

- 这是确定性记忆，不做语义向量检索；
- 不做跨用户共享/云同步；
- 记忆不是事实数据库，人工可删；
- 没有 LLM 也能工作。
