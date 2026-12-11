# 提交前检查

> 本文件用于提交前自查。现有 GitHub 链接指向公开的 v100 快照，提交新版前核对链接与提交文件是否一致。

## 1. 题目与身份

- [ ] 确认目标题目是 `challenge-60a8202d`「引文追踪与关联文献发现」，不是第三题 `challenge-a2909a72`。
- [ ] 确认本包没有复制第三题固定案例、答案、白板或排名数据。
- [ ] 确认没有使用平台固定案例的预制答案；测试与示例全部是 `10.5555/...` 合成数据。
- [ ] `SKILL.md` 有合法的 YAML `name` / `description`。
- [ ] Skill 名称、描述与实际行为一致：从种子出发，不是关键词检索。

## 2. 运行时契约

- [ ] 默认读取 `/input/case.json`；也接受 `--case`。
- [ ] 默认在 `/app/output/` 写 `result.json`、`result.evidence.json` 和 `result.audit.json`。
- [ ] 默认工作目录 `/app/work`，写 `canonical-result.json`、`evidence-audit.json`、`review-queue.json`。
- [ ] 保留 `case_id`。
- [ ] 保留/投影 `output_contract` 字段；缺字段写 `null` 并降级 `partial`。
- [ ] 不依赖网络、模型调用、个人绝对路径或手工步骤。
- [ ] 纯标准库；PDF 仅可选依赖系统 `pdftotext`，缺失时诚实报错。

## 3. 证据与方向

- [ ] `from` 始终是引用方，`to` 始终是被引用方。
- [ ] 每条引用边有 `direction`、`source`、`locator`、`evidence`、`confidence`。
- [ ] `reference`（引用方书目）与 `citation`（被引方施引列表）不混用。
- [ ] `related` 边有 `relation_type` 和结构化 `basis`；没有无证据 related。
- [ ] 两跳路径逐跳有 `edge_id`、`source`、`locator`、`evidence`。
- [ ] `direct=true` 只在 `depth=1`。
- [ ] 不混合方向冒充引用链；共被引/耦合只出现在 `related_edges`。

## 4. 身份与版本

- [ ] DOI 归一（大小写、URL、`doi:`、尾标点）。
- [ ] PMID/PMCID/arXiv 冲突时保留 `identifier_conflict`，不强行合并。
- [ ] 预印本/会议版/期刊版/增补版按证据合并。
- [ ] 同名不同文不合并。
- [ ] 同文不同名只有 DOI 或显式版本关系才合并。
- [ ] 合并有 `merge_evidence`；字段差异在 `conflicts`。
- [ ] 撤稿/更正通知与被撤稿论文不合并；flags 与 `validity` 保留。

## 5. 状态诚实性

- [ ] `complete` 只在种子解析、方向覆盖有依据、无关键缺口/断边/部分窗口/审计 blocking 时使用。
- [ ] 有缺口、部分窗口、未解析端点、契约缺字段、审计 blocking 时写 `partial`。
- [ ] 没有可用引文边/关联时写 `empty`，不是 `complete`。
- [ ] 案例不可读/无有效种子时写 `error`，仍保留 `case_id` 与原因。
- [ ] `errors` 只放真实错误；`uncertainty` 放限制、冲突和缺口。
- [ ] 不把“没有前向材料”写成“0 引用”；用 `forward_direction_unavailable` 区分。

## 6. 审计与测试

- [ ] `python3 -m unittest discover -s tests -v` 全部通过（当前 42 个）。
- [ ] `python3 validation/simulate_citation_cases.py --out /tmp/citation-sim` 20 个模拟案例通过。
- [ ] 对示例运行 `run_case.py` 后 `evidence-audit.json` 无 blocking。
- [ ] 对成品运行 `run_case.py --verify-delivery`，阻断项为 0。重新检查原材料时，把 `result.evidence.json` 交给 `audit.py`。
- [ ] 故意破坏 locator 的审计测试能报 `edge_without_source_locator`。
- [ ] `complete + critical gap` 会被审计拦截为 blocking。
- [ ] 重复运行结果的核心字段（edges/candidates/paths/version_clusters）确定性一致。

## 7. 资源与打包

- [ ] 文本文件数 ≤50：

  ```bash
  find . -type f \( -name '*.md' -o -name '*.py' -o -name '*.json' -o -name '*.xml' \
    -o -name '*.html' -o -name '*.txt' -o -name '*.csv' -o -name '*.tsv' \) | wc -l
  ```

- [ ] 每个文本文件 ≤500KB。
- [ ] 文本总量 ≤2MB。
- [ ] 没有 symlink。
- [ ] 没有 `__pycache__`、临时结果、绝对路径日志、个人凭据。
- [ ] 没有 `.gitignore`、`.DS_Store` 等不受支持的隐藏文件（Playground 会按 Skill resource 预检拒绝）。
- [x] `GITHUB_URL.txt` 第一行是匿名可打开的公开仓库链接（当前为 `https://github.com/workeveryday114/-/tree/main/citation-tracker-v100`）。
- [ ] `examples/` 明确标注合成示例，不冒充正式案例。

## 8. GitHub 链接（提交前最后一步）

- [ ] 在公开 GitHub 仓库/目录中放入本包（或本题所在子目录）。
- [ ] 用未登录浏览器打开链接，确认无需登录可见。
- [x] 在提交目录根路径创建 `GITHUB_URL.txt`，**第一行**是公开可访问链接；如需指定文件，第二行写相对路径。
- [x] `GITHUB_URL.txt` 不写占位符、不写私有仓库、不写会失效的临时链接。

示例：

```text
https://github.com/<account>/<repo>/tree/main/citation-tracker
```

## 9. 提交节奏

- [ ] 先 `--dry-run` 看种子/材料/契约。
- [ ] 再本地跑一次，检查 `status`、`coverage.gaps`、`quality_review.audit`。
- [ ] 再决定是否提交 attempt；不要用预制答案替换实际运行。
