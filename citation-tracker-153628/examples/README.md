# 合成示例（不是平台固定案例答案）

本目录中的 `case.json`、`materials/*.json` 全部使用 `10.5555/...` **合成 DOI** 和虚构作者，仅用于演示接口和输出结构。它们不是 `challenge-60a8202d` 的固定案例，也不是任何平台答案。

## 示例内容

- `case.json`：一个种子 `10.5555/seed.2020.001`，声明后向 + 前向、2 跳；
- `materials/seed.json`：Crossref 形态的 seed，带 2 条参考文献；
- `materials/method.json`：seed 引用的方法论文，带 1 条理论出处；
- `materials/theory.json`：方法论文引用的理论；
- `materials/follow.json`：引用 seed 的后续工作。

## 调用

```bash
cd citation-tracker

# 1. 只看计划
python3 scripts/run_case.py --dry-run \
  --case examples/case.json \
  --out /tmp/citation-example/result.json \
  --work /tmp/citation-example/work \
  --input-dir examples

# 2. 实际运行
python3 scripts/run_case.py \
  --case examples/case.json \
  --out /tmp/citation-example/result.json \
  --work /tmp/citation-example/work \
  --input-dir examples
```

平台运行时使用默认路径：

```bash
cd /app/work
python3 -B /skills/weekly-skill/scripts/run_case.py
```

## 示意输出（节选，已标注为合成示例）

```json
{
  "case_id": "example-synthetic-001",
  "status": "complete",
  "seeds": [{"id": "doi:10.5555/seed.2020.001", "title": "A synthetic seed study"}],
  "edges": [
    {
      "from": "doi:10.5555/seed.2020.001",
      "to": "doi:10.5555/method.2018.002",
      "direction": "reference",
      "source": "Crossref",
      "locator": "/message/0/reference/0",
      "evidence": "Example A. A synthetic method paper. J Synth Methods. 2018. doi:10.5555/method.2018.002"
    },
    {
      "from": "doi:10.5555/follow.2022.004",
      "to": "doi:10.5555/seed.2020.001",
      "direction": "reference",
      "source": "Crossref",
      "locator": "/message/0/reference/0",
      "evidence": "Example J. A synthetic seed study. J Synth Ex. 2020. doi:10.5555/seed.2020.001"
    }
  ],
  "paths": [
    {
      "from": "doi:10.5555/seed.2020.001",
      "to": "doi:10.5555/theory.2017.003",
      "path_type": "reference_chain",
      "depth": 2,
      "direct": false
    }
  ],
  "candidates": [
    {"rank": 1, "id": "doi:10.5555/method.2018.002", "evidence_role": "cited_by_seed", "depth": 1},
    {"rank": 2, "id": "doi:10.5555/follow.2022.004", "evidence_role": "cites_seed", "depth": 1},
    {"rank": 3, "id": "doi:10.5555/theory.2017.003", "evidence_role": "cited_by_expanded", "depth": 2}
  ],
  "coverage": {
    "citation_edges": 4,
    "paths": 4,
    "gaps": []
  },
  "quality_review": {
    "audit": {"blocking_count": 0, "warning_count": 0}
  }
}
```

实际输出还会包含 `version_clusters`、`related_edges`、完整 `coverage`、`uncertainty`、`process` 和 `quality_review`。上面的节选省略了这些字段，**不是**正式案例结果。
