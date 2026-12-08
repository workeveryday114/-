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

- 变量表（16 项可勾选，pilot 4 张）；角色/姓名在 spec 里，用来控制同名同脸；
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

## 自动保存（v0.1.2）

- **变量**：勾选或改值后 700ms 防抖写回 Host（`project.json`），顶部显示「变量已自动保存 HH:MM:SS」。
  打开一个已有项目**不会**触发写盘（有「用户是否真的改过」的门槛，避免把默认值写进别人的实验）。
- **目标说明 / 分镜 / 风格 / 张数 / 角色**：自动存本地草稿，刷新后仍在（`localStorage: stimulus:draft:v1`）。
- **API Base URL / 模型**：同样存本地草稿（`stimulus:provider:v1`）。
- **API key 永不保存**：只存在 Host 内存，刷新即失效，这是设计而不是缺陷。
- 仍保留「保存变量」按钮作为显式保存；创建项目成功后会清掉本地草稿。

回归测试：

```bash
node tests/render-test.cjs    # 13 条渲染路径 + 错误边界
node tests/autosave-test.cjs  # 防抖/只写一次/无循环/不污染/草稿
```

## 界面改动（v0.1.3）

- **记忆**：项目 / 全局分成两块，各自计数（/160、/80）；每条标「会注入 / 仅存档」；
  置顶按钮 ★ 的含义写在页头：生成时最多注入 6 条，顺序是「置顶优先 → 类型优先级 → 最新」；
  删除改两次确认；页脚预览本次真正会注入的条目。
- **生成**：pilot 未通过时只有「生成 4 张 pilot / 通过 pilot」；通过后出现
  「生成全部剩余 N 张」「生成下一批 8 张」「停止」，带进度条（成功/失败计数）。
- **审核表**：不再只显示前 24 行；支持 全部 / 待处理 / 已通过 / 已退回 筛选与计数，
  每行显示审计状态，退回可填原因（写进项目记忆）。

## 产物路径与附录（v0.1.4）

- **生成后显示产物位置**：输出目录（可一键复制）、本次写入的文件名列表、示例完整路径、失败项与原因。
  路径由 Host 返回（`generate()` 增加 `dir` 与每张的 `file`），不是前端猜的。
- **Excel 附录 / 备注**：Excel 页（以及目标页的 Excel 卡）下方有可选的备注框，可写「这张表是什么、多少行、哪列是什么」。
  内容随项目保存（`project.json` 的 `variables._appendix`），也会写进 `exportManifest()` 的 `appendix` 字段，便于事后追溯。
- 三个回归测试：`render-test`（13 条渲染路径）、`autosave-test`（防抖/不污染）、`generate-test`（路径回显/附录框）。

## 项目列表与删除（v0.1.5）

- 目标页「已有项目」改成列表：名称、张数、pilot 状态、样例标记；点名称打开。
- 删除为两步确认。Host 端校验：slug 不含路径分隔符/`..`，且 realpath 必须落在 `data/projects` 之下，才允许 `rm -rf`。
- 删除的是整个项目目录（含该项目已生成的图片）；删除当前打开的项目会回到未选中状态。
- 新增 `tests/contract-test.cjs`：client 声明的 24 个方法与 Host 注册的 25 个方法逐一对齐参数，防止再出现「6 vs 7 参数」那类 404。

## 安全性 / 正确性修复（v0.1.6，自查发现）

| 问题 | 影响 | 修复 |
|---|---|---|
| `_dir()` 直接拼接 project 参数 | `project='../../x'` 可读写 `data/projects` 之外的路径（所有按项目操作的 RPC 都受影响） | 拒绝含 `/ \\ ..` 的名字，并用 resolve 前缀校验必须落在项目根内 |
| `exportManifest()` 的 `sha256` 恒为空 | 声称"逐张 SHA-256"但导出文件里是空串 | 逐张读文件真算 SHA-256，同时给出绝对路径；文件不存在时留空 |
| `generate()` 不记录 attempts | 审核表/清单里的"重生成次数"永远是 0，无法追溯 | 每次生成追加一次 attempt（时间、模型、size、prompt 哈希、错误） |
| 没有"按 id 重生成"的入口 | 核心卖点（只修失败项、不重述 prompt）在 UI 上不可达 | 审核表每行加「重生成」；manifest 导出按钮补到生成卡与审核卡 |
| `approvePilot` 不检查有没有图 | 可以一张 pilot 都没出就解锁全量 | 没有图片时拒绝通过 |
| `decide` 接受任意 decision 字符串 | 脏数据进 reviews.json | 只允许 accepted / rejected / pending |
| 画幅变量不生效 | 请求里硬编码 `size: 1024x1024` | 按 aspect 映射 1024x1024 / 1152x864 / 1280x720 |
| 缺 Python 依赖时报错难懂 | 评审机器上审计/Excel 直接抛 exec 错误 | 翻译成「缺 Pillow/numpy/openpyxl，请 pip install」；缺 python3 单独提示 |

## 环境自检 / 续位 / 文案（v0.1.7）

- **环境自检**：生成页新增一张卡，一次报告 python3、Pillow、numpy、openpyxl 是否可用；
  缺依赖时明确写「生成不依赖 Python，可用 scripts/ 的 CLI 在外部跑审计与 Excel」。
- **下一批续位**：不再每次都从“第一张缺图”开始，而是接着上一批最后一张往下取；
  取到末尾仍未满 8 张才回绕。
- **文案对齐**：变量表由“17 项”改为实际的 **16 项**，并说明角色/姓名不在变量里——
  它们在 spec 中决定“同名同脸”，避免评审按文档找不存在的开关。

## 审计与审核（v0.1.8）

- **尺寸归一化**：生成后用 Pillow 把图等比缩放并用白底补边到请求尺寸（默认 1024×1024）。
  之前网关返回 512² 或 1792×1024 时，审计会逐张报 `not 1024x1024`；现在不再出现，且产物尺寸统一。
- **审计有进度和结果表**：运行时按钮变「审计中…」并显示说明；完成后显示 PASS/WARN 计数、
  需看的 id 列表，以及逐张表格（id / 尺寸 / 灰度 / 对比度 / 状态 / 发现），非 PASS 排前面。
- **审核表可看图**：每行左侧 44px 缩略图（无图显示虚线框）；每页 12 条，带上一页/下一页；
  审核页顶部直接有「生成全部剩余 N 张」。
- **批大小可选**：生成卡新增「每批 N 张（4/8/16/32）」。pilot 固定 4 张——先花 4 张的代价，
  避免整批返工；全量按每批张数循环，可随时停。

## 批次语义说清楚（v0.1.9）

之前「生成下一批 8 张」没解释，现在：

- 按钮改成 **「全部生成（剩余 N 张）」** 与 **「只跑一批：N 张（从 Sxx 起）」**，数量与起始 id 直接写在按钮上；
- 生成卡底部常驻一行：`游标：上次生成到 S12 · 下一批最多 8 张，首个 S13`；
- 说明：全部生成 = 一次跑完（内部仍按每批张数循环）；只跑一批 = 跑完就停，方便先看结果，下一批接着上次结束的位置。
