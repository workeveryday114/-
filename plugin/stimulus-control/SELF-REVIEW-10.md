# 10 轮自检：发现与修复

不是把 `verify.py` 跑 10 次；是从 10 个产品/工程角度检查这个 DSH 插件。

| # | 自检角度 | 发现 | 修复 |
|---:|---|---|---|
| 1 | 示例项目列表 | `listProjects` 的 total 读 `spec_count`，示例项目显示 0 | 改为读取 `spec.json` 实际行数 |
| 2 | 新建同名项目 | 同名项目会覆盖旧目录 | `uniqueSlug` 自动生成 `-2/-3` |
| 3 | API 调用地址 | 只有 key，没有明确的 URL/endpoint | 增加 Base URL、endpoint 预览、Bohrium/OpenAI/本地预设 |
| 4 | API URL 形态 | 用户可能把完整 `/images/generations` 贴进来 | `_normalizeBase` 自动去掉并规范化 |
| 5 | Excel 导入 | 只有预览，没有建项目 | 增加列映射 + 工作表选择 + `createProjectFromExcel` |
| 6 | 示例项目图片 | 通用 Host 忽略 `image_dir`，示例项目无图 | `getState/getImage/audit` 支持项目 `image_dir` |
| 7 | 空项目审计 | 没有图片时 `min()` 崩溃 | 空项目输出 0 条 finding，不崩溃 |
| 8 | 全局记忆入口 | 有 store，但 UI 无法导出/导入 | 记忆页增加导出/导入 JSON；Host 有对应方法 |
| 9 | 记忆上下文 | 记忆写了，但用户看不到“会注入什么” | 记忆页显示最多 4 条生成上下文预览 |
| 10 | 交付与下载 | 没有 manifest 导出按钮；项目风格写死 | 增加“导出 manifest”；目标页增加风格输入 |

## 额外发现

- Excel 现在支持工作表选择（`client.js` + `excel_preview.py tables`）；
- 原生 UI 的浏览器最终视觉未截图验证，只做语法/Host/包级验证；
- 没有 OCR/同脸 embedding；它们是独立工具，不应由 LLM 猜。
