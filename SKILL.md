---
name: stimulus-control
description: 成套实验刺激图的生产线：目标确认 → 变量/Excel（可选）→ 4 张 pilot → 确定性审计 → 只修失败项 → 记忆与 manifest。适用于眼动、阅读、句子理解、语音与心理学行为实验；原生 DSH 右侧栏插件为主入口，scripts/ 下的 CLI 可在没有 DSH 时独立跑审计与 Excel 映射。
whenToUse: 需要几十到几百张统一风格（如黑白铅笔、纯白底、带名牌）的刺激图；要逐张可追溯（SHA-256 + 决策）；要避免「聊天里一版一版改、失败项只能成批重跑」；要把「什么算合格」沉淀成可复跑的审计规则时。
compatibility: 插件入口需 DSH web profile；CLI 入口只要 Python 3.9+。审计需 Pillow + numpy，Excel 解析需 openpyxl；studio.py 只用标准库，零第三方依赖。图片生成调用使用者自备的 Base URL + API key（Bohrium / OpenAI 兼容的 /images/generations），key 不落盘。
---

# Stimulus Control（刺激控制台）

把「聊天式生图」改成一条**可重复跑、可验收、可交接**的生产线：

```text
目标确认 → 变量/Excel（可选） → 用户自己的图片 API → 4 张 pilot
        → 审核 + 确定性审计 → 只修失败项 → 记忆 / manifest
```

## 什么时候用

- 实验需要几十到几百张统一风格的刺激图（本作品：48 题 × 4 图 = 192 张，1024×1024 PNG）；
- 需要「同一名字 = 同一张脸」的资产级复用，而不是每张重新描述；
- 需要逐张 SHA-256、接受/退回决策、可复跑的审计结论；
- 需要把一个实验的判断沉淀下来，换实验时能复用。

## 两条入口

### A. 原生 DSH 插件（主入口，推荐）

右侧栏 UI，Host 走 Typert RPC。安装：

```bash
dsh plugin --profile web add "$PWD/plugin/stimulus-control"
# 重启 DSH web，右侧栏出现「刺激控制台」
```

Host 注册 26 个方法，覆盖 `createProject` / `createProjectFromExcel` / `saveVariables` /
`approvePilot` / `decide` / `importExcel` / `audit` / `setReference` /
`generateReference` / `useBuiltinReference` / `getImage` / `setProvider` /
`testProvider` / `generate` / `exportManifest` / 记忆五件套等。

> 已知坑：host profile 把 webserver 固定在 **3080**，`dsh web --port 3081` 会被忽略；需要换端口时用 patch overlay（见 `docs/`）。

### B. 没有 DSH：`scripts/` 下的 CLI

| 脚本 | 作用 | 典型命令 |
|---|---|---|
| `scripts/audit.py` | 确定性灰度/构图/重复审计，**0 LLM token** | `python3 scripts/audit.py --spec samples/spec-demo.json --images samples/images --out out/audit` |
| `scripts/excel_preview.py` | 解析 xlsx 的所有 sheet、列名、行数、前几行 | `python3 scripts/excel_preview.py 题表.xlsx` |
| `scripts/excel_to_spec.py` | Excel → spec（结构映射，非语义理解） | `python3 scripts/excel_to_spec.py --file 题表.xlsx --sheet S1 --out spec.json` |
| `scripts/studio.py` | 无依赖的 init / generate / qc / export 兜底链路 | `STUDIO_DATA=$PWD/data python3 scripts/studio.py qc --project demo` |

审计输出目录包含 `audit.json`（逐张判定）、`grayscale-audit.csv`（指标表）、`GRAYSCALE-AUDIT.md`（摘要）。

## 六步工作流

1. **目标确认（必填）**：研究问题、图给谁看、每张表达什么、张数与风格。不预设任何实验范式。
2. **变量表（可选）**：16 项，逐项可启用/删除；删掉的项不进 spec、不参与生成与审核。角色/姓名不在变量里，它们在 spec 中决定同名同脸。
3. **Excel（可选）**：选 sheet，映射 `id / item / role / name / desc / image`。是结构映射，不是语义理解。
4. **API 通道**：Base URL + model + key；endpoint = `Base URL + /images/generations`，可点测试。key 只在 Host 内存。
5. **4 张 pilot gate**：不过不解锁全量；通过后才生成全量。
6. **审核 + 审计 + manifest**：表格看白底/底部/物品 bbox/灰度/同名/状态，批量通过或退回；导出逐张 SHA-256 与决策。

## 自动保存与回归测试

变量改动 700ms 防抖写回 Host；目标说明/分镜/风格/张数/角色与 API 地址存本地草稿；API key 永不落盘；打开已有项目不写盘。

```bash
node plugin/stimulus-control/tests/render-test.cjs    # 13 条渲染路径 + 错误边界
node plugin/stimulus-control/tests/autosave-test.cjs  # 防抖/只写一次/无循环/不污染/草稿
```

## 界面能力（v0.1.9）

- **项目**：列表显示名称/张数/pilot 状态/样例标记；打开、两步确认删除。
- **生成**：「全部生成（剩余 N 张）」与「只跑一批：N 张（从 Sxx 起）」；每批 4/8/16/32；进度条与停止；失败 20 张自动停。
- **产物**：生成后显示输出目录（可复制）、文件名列表、示例完整路径、失败原因。
- **审核**：每行 44px 缩略图、按状态筛选、每页 12 条、退回原因、按 id 重生成、导出 manifest。
- **审计**：运行时有进度与说明；完成后显示 PASS/WARN 计数、需看的 id、逐张表（尺寸/灰度/对比度/状态/发现）。
- **记忆**：项目/全局分区，每条标「会注入 / 仅存档」，置顶 = 生成时优先选中（最多 6 条），删除两步确认。
- **环境自检**：一次报告 python3 / Pillow / numpy / openpyxl；缺依赖时指路 CLI。
- **自动保存**：变量 700ms 防抖写回；目标/分镜/风格/附录存本地草稿；API key 永不保存。

## 数据契约

```text
data/
├── memory/global.json              跨项目硬约束（纯白底、无水印…）
├── projects/<slug>/
│   ├── project.json                项目元数据、provider 配置
│   ├── spec.json                   images[]: id, role, name, desc, tags, reference, crop
│   ├── reviews.json                decision(accepted/rejected/review/pending), reason, attempts[]
│   ├── memory.json                 项目目标、退回原因、审计结论、模范图
│   ├── outputs/<id>.png            生成图
│   ├── manifest.json               SHA-256 + 决策
│   └── audit/audit.json            192 行判定
```

**记忆**：global cap 80、project cap 160，生成时最多注入 **6 条**；写入前拒绝 `cpk_` / `asp_` / `Bearer …` / `api_key=`，不存 key。

## 审计口径（重要）

指标全部本地算：`mean / std / contrast / p5 / p50 / p95 / dark`、`edge_density`、`border_white`、
`badge_white / badge_dark`、`bbox_fill / width_fill`、`bottom`（底部墨量）、`ahash`（近重复）。

- 灰度异常用 **role-specific robust z**（median / MAD），不同角色不互相拉偏；
- 物品大小用 `bbox_fill` 而不是暗像素比例——线稿内部大量留白，用暗像素会把 12 张正常图判成「太小」；
- 白底阈值按角色分开——场景图本来就会画满画面，套人物阈值会误判（实测 G47-3）；
- **同名同脸是资产，不是缺陷**：同一 name + 同一 hash 允许；不同名同图、同名不同图才报 WARN。

本作品的真实运行结果是 **188 PASS / 4 WARN / 0 FAIL**（192 行）。另有一份更早的
`AUDIT.md` 记录 **190 / 2**，属于不同时间与不同规则，**两者不合并、不互相替代**。

## 样例（可先跑这个）

```bash
python3 scripts/audit.py --spec samples/spec-demo.json --images samples/images --out out/audit
# 期望输出：{"PASS": 8}
```

`samples/` 含 8 张真实产物（G1-1…G10-4）与 `qc/` 里的名牌裁剪样例。

## 回归测试

```bash
node plugin/stimulus-control/tests/render-test.cjs
# 6 个页签 × 有无项目 × 变量展开 = 13 条渲染路径，全绿
```

## 边界（不能声称）

- 插件**没有重新生成**那 192 张图：最终材料主要来自作者原有的 Qoder 流程，插件承担 spec / QC / 复现 / 记忆；
- 真实插件 pilot 只生成 **8 张 API 图**（4+4，7 接受 1 退回）；
- **没有浏览器截图级 UI 验证**，界面正确性只有代码级验证；
- **没有 OCR，没有人脸 embedding**：名牌文字靠人工复核，同一人物仍需 reference / asset anchor；
- Excel 是结构映射，不是语义理解；
- 控制组 72 张未纳入；
- 没有严格 A/B 计时，不报告节时百分比。
