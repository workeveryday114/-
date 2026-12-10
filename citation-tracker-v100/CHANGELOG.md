# Changelog

## 2026-12-11 — v100 development checkpoint

- 新增 NCBI BioC XML 解析（`collection/document/passage`，REF passages、DOI/PMID/作者/年份）。
- 修复 Europe PMC `referenceList` 的 backward window：使用 `hitCount`，完整 65/65 不再漏窗口。
- related 去噪：直接邻居之间的所有 related 关系不再重复进入边表；共享作者超过 5 人的“大团队重叠”按重复/版本信号抑制，不冒充平行工作。
- 修复 related basis 的 evidence 使用实际作者/字段值，真实回放 audit warning 从 29/14/262 降为 0/0/0。
- 真实回放：PRISMA 的 BioC 覆盖缺口关闭，状态由 partial 变为 complete；LIGO/ACL 抽查保持 10/10、3/3。
- 新增 AlphaFold/Europe PMC 公开回放 6/6（65 refs 完整、36,277 citations 样本明确 partial）、JATS 5/5（84 refs，complete）、PLOS HTML 4/4（30 refs，complete）与 arXiv 4/4（67 refs，complete）。
- 回归：39 个单测、20 个模拟案例、35 条真实抽查通过。
- 公开只读仓库：`https://github.com/workeveryday114/-/tree/main/citation-tracker-v100`（`GITHUB_URL.txt` 第一行）。

## 2026-12-10 — scored baseline

- attempt 153294：59.3333 partial。
- attempt 153628：65.6667 partial，trace_factor 1.0，harbor_errors 0。
- attempt 154535（v35 包，gpt-6/codex）：65.3333 partial，trace_factor 1.0，harbor_errors 0；未超过 153628。
- 之后新增 PubMed XML、JSONL、Semantic Scholar、OCR、内联 materials、HTML DOI anchor、可直接扩展的 partial seed metadata。
- 当前最好正式分数仍是 65.6667；v100 改动尚未提交。
