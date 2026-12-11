# Stimulus Control（刺激控制台）

> **作品名称**：Stimulus Control（刺激控制台）
> **赛题**：个人科研插件　｜　**Attempt**：第五期 **155067**（完整版，含 192 张图）· 155064（精简）· 第四期 141877　｜　**作者**：邢朕玮
> **一句话**：把成套实验刺激图的生产、审核、复现和记忆，从聊天上下文搬进一个可重复使用的工作台。

安装：`dsh plugin --profile web add "$PWD/plugin/stimulus-control"`（细节见下）
无客户端验证：`python3 scripts/audit.py --spec samples/spec-demo.json --images samples/images --out out/audit` → `{"PASS": 8}`

---

- 主入口：原生 **DSH 右侧栏插件**（`plugin/stimulus-control/`）
- 兜底入口：`scripts/` 下的 Python CLI（没有 DSH 也能跑审计与 Excel 映射）

## 1. 环境

| 用途 | 要求 |
|---|---|
| 插件入口 | DSH web profile（Node 随宿主） |
| 审计 | Python 3.9+、Pillow、numpy |
| Excel | openpyxl |
| 生成 | 使用者自备 Base URL + API key（Bohrium / OpenAI 兼容 `/images/generations`） |

```bash
pip install -r requirements.txt
```

`scripts/studio.py` 只用标准库，零第三方依赖。

## 2. 三分钟验证（不需要 key）

```bash
python3 scripts/audit.py --spec samples/spec-demo.json --images samples/images --out out/audit
cat out/audit/audit.json | head -40
```

期望：`{"PASS": 8}`，输出目录含 `audit.json`、`grayscale-audit.csv`、`GRAYSCALE-AUDIT.md`。
这一步不联网、不花 token，用来确认环境与判据是否正常。

## 3. 安装插件（DSH）

```bash
dsh plugin --profile web add "$PWD/plugin/stimulus-control"
# 重启 DSH web → 右侧栏「刺激控制台」
```

安装成功的标志：Host 日志出现

```text
[stimulus] typert registered: 24 methods
```

## 4. 手动跑一次生成（可选）

```bash
export BOHRIUM_API_KEY=...            # 或任何 OpenAI 兼容网关
export STUDIO_DATA=$PWD/data

python3 scripts/studio.py init --name demo --spec samples/spec-demo.json \
        --image-dir samples/images --accept-all
python3 scripts/studio.py generate --project demo --ids G1-1 G1-2 --workers 4
python3 scripts/studio.py qc --project demo
python3 scripts/studio.py export --project demo
```

> key 只从环境变量读取，不写进 project / manifest / 输出。

## 5. Excel

```bash
python3 scripts/excel_preview.py 题表.xlsx                 # 看所有 sheet 与列
python3 scripts/excel_to_spec.py --file 题表.xlsx \
        --sheet "implicit consequentiality" --out spec.json
```

映射字段：`id / item / role / name / desc / image`。这是**结构映射**，不做语义理解；目标说明仍需人工填写。

## 6. 目录

```text
SKILL.md                  Skill 入口（工作流、口径、边界）
README.md                 本文
requirements.txt
scripts/                  audit.py / excel_preview.py / excel_to_spec.py / studio.py
plugin/stimulus-control/  原生 DSH 插件（index.js / client.js / src/ / assets/）
samples/                  8 张真实产物 + spec-demo.json + qc/ 名牌裁剪
examples/audit-samples/   对 8 张样例真实跑出的审计结果
docs/                     报告、口径说明、真实 pilot 记录、已知问题
```

## 7. 已知问题（都遇到过并修了）

| 现象 | 原因 | 处理 |
|---|---|---|
| 界面白屏 / 404 | client 调 `createProject` 传了 7 个参数，声明只有 6 个 | 参数对齐 |
| Host 完全不注册 | 依赖 `zod`，profile 没装 | 内置 `src/zod-mini.js` |
| 读图报格式不符 | 网关返回 JPEG，被直接写成 `.png` | `normalizePng` 转真 PNG |
| `--port 3081` 不生效 | host profile 固定 3080 | patch overlay |
| 展开变量时整页白屏 | `selectRow` 只在调用处存在、定义处写成了 `sel`，渲染即抛 ReferenceError，且没有错误边界 | v0.1.1 补 `selectRow` + 加错误边界（渲染异常显示红字，不再白屏） |
| 变量不自动保存、刷新丢失 | 只有点「保存变量」才落盘，UI 也不读回 | v0.1.2 改动 700ms 防抖自动写回；草稿存本地；打开项目不写盘 |
| 12 张图被判「物品太小」 | 用暗像素比例判线稿 | 改 `bbox_fill` |
| 场景图被判「白底不足」 | 白底阈值不分角色 | 角色特定阈值 |

## 8. 边界

192 张最终材料主要来自作者的 Qoder 流程，插件负责 spec / QC / 复现 / 记忆；真实插件 pilot 只生成 8 张 API 图。
没有浏览器截图级验证、没有 OCR / 人脸 embedding、没有严格 A/B 计时。详见 `SKILL.md` 末节与 `docs/`。

## 9. 自动保存（v0.1.2）

- 变量：勾选/改值后 700ms 防抖写回 `project.json`，顶部显示「变量已自动保存 HH:MM:SS」；
- 目标说明 / 分镜 / 风格 / 张数 / 角色：存本地草稿，刷新后仍在；
- API Base URL / 模型：存本地草稿；**API key 永不保存**（只存 Host 内存）；
- 打开已有项目**不会**写盘（有「用户是否真的改过」的门槛）。
