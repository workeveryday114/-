# 公开真实论文回放（非官方固定案例）

这些回放用于泛化验证，**不是**组织方固定案例、不是平台评分、也不是预制答案。材料来自公开论文/公开 API 的留存响应；只保留引用图所需的元数据与引用段落。

## 基线与当前版本

下表是同一批公开留存材料上的可核对差异，**不是**官方固定案例分数，也不是对照实验的统计结论。

| 语料 | 原版可观察结果 | 当前版本 |
|---|---|---|
| LIGO | 416 边、155 路径、140 候选；15 个已有直接路径目标未进入候选 | 416 边、155 路径、156 候选；直接目标漏失 0 |
| ACL | 四份 PDF 超过 7 分 40 秒未产出；诊断运行 11 边、0 路径、0 候选、0/3 | 约 1.1 秒；143 边、52 路径、78 候选、3/3 |
| PRISMA | 132 边、66 路径、66 候选、1/3；BioC 未解析 | 140 边、70 路径、71 候选、3/3；BioC 已解析，complete |
| AlphaFold | 新增公开回放 | 101 边、85 路径、85 候选、6/6；前向样本 partial |

效率差异来自解析路径和 PDF 伪页/OCR 修复；质量差异来自直接路径候选、DOI/超链接修复和 BioC/身份规则。详细证据在 `real-replay/`，不包含平台固定案例或答案。

## 结果总览

| 领域 | 材料 | 引用边 | 路径 | 候选 | 抽查 | 状态 |
|---|---|---:|---:|---:|---:|---|
| LIGO 引力波 | 4 份原始 Crossref 记录（100/72/180/66 条参考文献） | 416 | 155 | 156 | 10/10 | partial |
| ACL 文学证据 | 4 份 ACL Anthology born-digital PDF | 143 | 52 | 78 | 3/3 | complete |
| PRISMA 系统综述 | 2 份 PubMed XML + 1 份 NCBI BioC XML | 140 | 70 | 71 | 3/3 | complete |
| AlphaFold 生物 | Europe PMC 65 条 reference + 20 条 citation 留存响应 | 101 | 85 | 85 | 6/6 | partial |
| AlphaFold JATS | Europe PMC `PMC8371605` fullTextXML（JATS 1.4） | 84 | 84 | 84 | 5/5 | complete |
| PLOS HTML | PLOS ONE 出版方 HTML，Highwire reference meta | 30 | 30 | 30 | 4/4 | complete |
| arXiv RAG | arXiv 2005.11401 born-digital PDF，无标题旁 DOI | 67 | 67 | 67 | 4/4 | complete |

原始 16/16 抽查仍通过；新增 AlphaFold EPMC 6/6、JATS 5/5、PLOS HTML 4/4、arXiv 4/4，共 35/35。所有回放 audit blocking = 0；当前版本七组 audit warning 均为 0。

## 各案例要点

### LIGO

- 种子：GW150914，`10.1103/PhysRevLett.116.061102`。
- 直接后向：Advanced LIGO `10.1088/0264-9381/32/7/074001`。
- 两跳：review `10.1088/0034-4885/72/7/076901` 只能经 Advanced LIGO 到达，不冒充种子直接引用。
- 前向：留存施引书目给出两条一轮入边；没有完整全局前向列表，因此不声称完整覆盖，状态 partial。
- 原版候选表漏掉 15 篇已有直接路径论文；当前版本全部找回，直接路径目标漏失 0。
- Crossref 引用计数只作上下文，不当作 retained citing items。

来源：[GW150914](https://doi.org/10.1103/PhysRevLett.116.061102)、[GW151226](https://doi.org/10.1103/PhysRevLett.116.241103)、[GW170817](https://doi.org/10.1103/PhysRevLett.119.161101)。

### ACL 文学证据

- 种子：Reading Subtext（ACL Anthology 2024.tacl-1.71），标题跨两行，无标题旁 DOI；按标题/作者/年份解析回留存 PDF。
- 施引：Literary Evidence Retrieval（2025.acl-short.29）在 p.7 layout lines 35–40 引用种子；`References` 标题在 p.6 line 52 同物理行有另一列文本。
- 修复 Poppler 末尾 form feed 产生的空伪页导致的错误 OCR；同一批四份 PDF 从超过 7 分 40 秒降到约 1–18 秒。
- 通过 PDF 原有超链接补全 7 个被换行截断的 DOI；页码与布局行保持可回指。
- 状态 complete；直接路径目标漏失 0。

来源：[Reading Subtext](https://aclanthology.org/2024.tacl-1.71/)、[Literary Evidence Retrieval](https://aclanthology.org/2025.acl-short.29/)。

### PRISMA

- 种子：BMJ PRISMA 2020 `10.1136/bmj.n71`；PubMed 记录与 BioC XML 是不同表示，不是可随意合并的版本。
- 必须保留直接引用 `10.1136/bmj.b2535` 和 `10.1136/bmj.n160`；不能用一个弱标题桥把不同 DOI 集群合并。
- 新增 NCBI BioC XML 解析后，BioC 不再记为 `jats_article_missing` 覆盖缺口；状态 complete，抽查 3/3。
- 原版 1/3；当前 3/3；无 title-only bridge 合并错误。

来源：[BMJ PRISMA 2020](https://www.bmj.com/content/372/bmj.n71)、[PubMed 33782057](https://pubmed.ncbi.nlm.nih.gov/33782057/)。

### AlphaFold

- 种子：`10.1038/s41586-021-03819-2`，Europe PMC PMID 34265844。
- 65 条 references 完整捕获；36,277 条 citations 只留存 20 条，如实标 `partial` / `incomplete_window`，不补造。
- 引用列表大多只有 PMID，不强行要求 DOI；按 accession 建边并在候选里保留。
- 65/65 后向窗口、20 条前向样本、直接目标候选覆盖 6/6。

来源：[AlphaFold Nature](https://doi.org/10.1038/s41586-021-03819-2)、[Europe PMC 34265844](https://europepmc.org/article/MED/34265844)。

### AlphaFold JATS

- 同一论文的 Europe PMC `PMC8371605` fullTextXML，JATS 1.4，84 条 reference edges、84 条一跳路径、84 个候选；状态 complete，audit 0。
- 验证种子、直接 F1000Research 引用和全部直接目标候选覆盖。
- 来源：[Europe PMC JATS](https://europepmc.org/articles/PMC8371605)。

### PLOS HTML

- PLOS ONE 文章 `10.1371/journal.pone.0281234` 的留存 HTML。
- `citation_reference` 的 Highwire 字段被正确拆分为 title/author/venue/year/DOI，修复 `citation_title=` 前缀污染。
- 30 条引用边、30 条路径、30 个候选；complete；audit 0。
- 来源：[PLOS ONE](https://doi.org/10.1371/journal.pone.0281234)。

### arXiv RAG

- arXiv 2005.11401，出生数字化 PDF；标题旁无 DOI。
- PDF 首部 arXiv id 解析为 seed；标题/作者/年份核对；67 条引用边、67 条路径、67 个候选；complete；audit 0。
- 来源：[arXiv 2005.11401](https://arxiv.org/abs/2005.11401)。

## 复现

回放材料与验证脚本在工作区：

```text
.scratch/season5/citation-tracker-80/real-replay/
```

单个案例：

```bash
python3 -B citation-tracker/scripts/run_case.py \
  --case <case>.json --out <out>/result.json --work <out>/work --no-auto-discovery
python3 <replay>/verify.py <out>/work/canonical-result.json
```

这些结果只证明选定的可观察事实，不度量总 precision/recall，也不代表平台固定案例得分。
