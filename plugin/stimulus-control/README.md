# Stimulus Control（原生 DSH 插件）

原生右侧栏，不是本地网页。

## 安装

```bash
dsh plugin --profile web add $PWD/plugin/stimulus-control
```

重启 DSH web，右侧栏出现 **刺激控制台**。

## 节省的精力和 token

- 变量表**可选**：默认模板直接开始；
- Excel 解析、灰度审计 **0 LLM token**（Host 本地代码）；
- 旧 Qoder：20 条消息、138 Bash / 434 Read、768 PNG、650 MB、约 611K usage tokens；
- 新面板：约 6 个界面步骤，4 张 pilot，4 条 WARN 审核，不反复读文件。
详见 `SAVINGS.md`。

## 变量表可选

默认模板直接开始；展开后可逐项选择研究类型、性别、年龄、族裔、脸型、眼镜、发型、服装、表情、场景、物品占比、风格、背景、对比度、画幅、名牌位置、pilot 数。

## 模范图（两种来源）

- **内置模范图**：`assets/exemplars/` 自带 person/scene/object 各 1 张，无需 API key；
- **插件自己生成**：用使用者的 API 通道生成模范图，保存到 project/reference；
- 也可以上传外部 PNG。

## 功能

- 变量表（17 项，pilot 4 张）；
- Excel `.xlsx` 上传（Host 用 openpyxl 解析，返回 sheet/列/行预览）；
- API 通道：base_url / model / **使用者自己的 key**；key 只在 Host 内存，不写入包；
- 4 张 pilot；pilot 未通过时最多 4 张；
- 灰度/构图审计：复用 `audit.py`（无模型）；
- 192 张 v3 图 + manifest 在 `.scratch/p7studio/actual/`。

## 架构

```text
client.js  sidebar.right.pane.tab
index.js   StimulusService (TypertRemoteService)
Typert     getState / importExcel / audit / decide / setProvider / generate
```

## 边界

- 这是插件骨架；Excel 目前只解析预览，不自动映射 223 行到最终 spec（下一步做列映射向导）；
- 192 张图路径为当前工作区绝对路径；
- 未将控制组 72 张纳入；
- 安装后需重启 DSH web；首次加载可能需要在右侧栏手动打开“刺激控制台”。

## 全局记忆

跨项目的硬约束/风格/偏好写入 `data/memory/global.json`；项目目标、退回原因、审计、模范图写入 `data/projects/<slug>/memory.json`。生成 prompt 只注入最多 6 条相关记忆；不存 API key。详见 `MEMORY.md`。

## 变量删除

变量表的每一项都有启用/删除勾选；取消后不参与 spec、生成和审核。详见 `PRODUCT.md`。
