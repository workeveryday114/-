# 自检记录（11 项，确定性优先）

| # | 检查 | 结果 |
|---:|---|---|
| 1 | `client.js` / `index.js` 语法 | 通过 |
| 2 | 示例项目读取 | 192 张 / 192 accepted / 163 assets |
| 3 | 陌生目标创建空项目 | 4 张 S1–S4 |
| 4 | Excel 预览 + sheet 选择 | 3 个工作表；222 行 / 21 列 |
| 5 | Excel 列映射建项目 | 210 行 spec，role/name/desc 映射成功 |
| 6 | 项目记忆 | 创建后自动写入 goal；读取正常 |
| 7 | 全局记忆 | 约束写入/读取；拒绝 key 模式 |
| 8 | 空项目审计 | 不崩溃；报缺图 |
| 9 | 192 张审计 | 188 PASS / 4 WARN / 0 FAIL |
| 10 | 内置模范图 | person/scene/object 三张，188/4 |
| 11 | API URL 校验 | 规范化 `/images/generations`；不可达时给出明确提示 |

## 客户体验修正

- **API 需要 URL**：`Base URL` 必填，UI 直接显示实际 endpoint：`Base URL + /images/generations`；
- 提供 Bohrium / OpenAI / 本地三个预设；
- “测试 URL / Key”不生成图片，只做格式/连通性检查；
- 允许 URL 带或不带 `/images/generations`，自动规范化；
- API key 只存 Host 内存，不写包、不写 memory；
- Excel 是可选路径，目标说明必填；
- 变量表可跳过，展开后才出现；
- 没有默认 VWP 项目；
- 记忆页支持新增/置顶/删除/导出/导入。

## 未完成

- 浏览器最终视觉/交互未截图验证；
- 无 OCR、同脸 embedding；
- 控制组/真实实验不在本链路工具范围。
