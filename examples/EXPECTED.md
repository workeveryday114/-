# Example output excerpt (SYNTHETIC — not an official result)

Run `python3 scripts/run_case.py demo` to generate the full output. The snippet
below is from the synthetic `SYNTH-9DOC-001` case and is marked as an example.
It must not be used as an answer for any official case.

```json
{
  "case_id": "SYNTH-9DOC-001",
  "status": "success",
  "internal_status": "complete",
  "answers": [
    {
      "question_id": "Q1",
      "question": "What is the final sample size, and which version of the proposal supersedes which?",
      "answer": "《Project P-2026-17 Proposal v2》的 sample_size 为 60（来源：09_metadata.csv）[E0001]；版本链 V001 的当前版本是 02_proposal_v2.md（v2）[E0002]；02_proposal_v2.md 取代 01_proposal_v1.md [E0003]",
      "citations": ["E0001", "E0002", "E0003"],
      "uncertainty": {"level": "sufficient", "score": 0.9}
    },
    {
      "question_id": "Q10",
      "question": "What is the quantum entanglement result in the Mars sample?",
      "answer": "在本次检索范围内没有找到能支持该问题的依据。未命中的关键词：quantum, entanglement, mars。这不等于该说法不成立；需要补充相应文件、可读文本或访问权限后才能判断。",
      "citations": [],
      "uncertainty": {"level": "insufficient", "score": 0.0,
                      "missing": [{"kind": "terms_not_found",
                                   "terms": ["quantum", "entanglement", "mars"]}]},
      "abstained": true
    }
  ],
  "evidence": [
    {
      "evidence_id": "E0001",
      "path": "library/09_metadata.csv",
      "source_type": "metadata_sidecar",
      "locator": {"field": "sample_size", "method": "sidecar"},
      "quote": "sample_size: 60",
      "quote_full": "sample_size: 60"
    }
  ],
  "library": {
    "stats": {"files": 12, "documents": 12, "duplicate_groups": 1, "version_chains": 2},
    "six_dimensions": {
      "file_types": {"covered": true},
      "metadata_fields": {"covered": true},
      "directory_hierarchy": {"covered": true},
      "duplicates": {"covered": true},
      "version_differences": {"covered": true},
      "permissions_sources": {"covered": true}
    }
  },
  "quality_review": {"blocking": [], "warnings": []}
}
```

Note: in a real run the answer text, evidence IDs, counts and uncertainty
scores depend on the actual case files. The example demonstrates the *shape*
and the *honesty rules*, not the content.
