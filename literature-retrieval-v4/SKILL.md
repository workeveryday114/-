---
name: academic-literature-minimal
description: Source-bound academic literature retrieval. Use when a case provides a research question and retained papers or database responses and asks for a ranked, evidence-linked candidate set. Reads only the provided materials, preserves real identifiers and source locations, and reports empty or partial results honestly.
---

Public source: https://github.com/workeveryday114/-/tree/main/literature-retrieval-v4


# Academic Literature Minimal

## Use

Use this Skill when `/input/case.json` contains a research question and one or more retained sources (JSON, JSONL, CSV, TSV, XML, HTML, PDF, or publisher/database responses). The task is retrieval and screening, not writing a review or inventing citations.

## Workflow

1. Read `/input/case.json`, `task.md` if present, and every file named by `sources`, `materials`, `files`, `snapshots`, or `database_responses`. Preserve `case_id` exactly.
2. Record the research question, required concepts, exclusions, language/date/type limits, requested `k`, and every `output_contract` field.
3. Build a short query plan:
   - split the question into topic, object/population, method, setting, and outcome;
   - add only justified synonyms, abbreviations, spelling variants, and translations;
   - keep the original query and each expansion as separate traceable steps.
4. Search only the retained material. For each candidate, capture:
   - exact title, authors, year, venue, DOI/PMID/URL as present;
   - source file plus field or page locator;
   - a short verbatim evidence span;
   - whether the paper actually uses the requested method or only mentions it.
5. Screen conservatively:
   - exclude papers that fail a required condition;
   - mark background mentions, protocols, reviews, corrections, and retractions appropriately;
   - do not convert a mention into proof of use;
   - deduplicate by DOI, then normalized title, then identifiers, retaining all source records.
6. Rank by requirement fit first, then direct evidence, then metadata completeness. Do not rank by title keyword overlap alone.
7. Write `/app/output/result.json` with:
   - original `case_id` and all contract fields;
   - ranked candidates with real metadata and evidence locators;
   - query/screening/ranking records;
   - `status` (`complete`, `partial`, `empty`, or `error`) and explicit uncertainty.
8. Before finishing, re-open the output and check that every cited paper exists in the retained material, every locator resolves, and every missing field is reported rather than filled with a guess. Save partial results early.

## Failure handling

- No usable source: return `empty` with the inspected paths and the reason.
- Missing metadata or locator: keep the candidate only if its identity is supported; mark the gap.
- Conflicting metadata: keep both values with provenance and mark `partial`.
- Source/API/permission failure: return `error` or `partial`; never fabricate a paper, DOI, quote, or score.
- Tool or time failure: save what is verified and state what was not checked.

## Minimal example (synthetic, not a formal result)

Input:

```json
{"case_id":"demo-1","question":"Which retained study uses a randomized design to test a reading intervention?","sources":["papers.json"],"k":1,"output_contract":{"case_id":"original","candidates":"ranked records","sources":"evidence","status":"execution status","uncertainty":"limits"}}
```

Expected shape:

```json
{"case_id":"demo-1","candidates":[{"title":"...","authors":["..."],"year":"2024","doi":"...","evidence":{"path":"papers.json","locator":"records/0/abstract","quote":"..."},"relevance":"randomized reading-intervention study"}],"query_plan":["..."],"status":"complete","uncertainty":[]}
```

This is an interface example only; it is not a fixed-case answer.

## Limits

- Retrieval is limited to supplied material unless a tool available in the runtime explicitly provides a source.
- No full-text claims, citation counts, or latest-publication claims unless the retained material supports them.
- No hidden test answers or precomputed official results.