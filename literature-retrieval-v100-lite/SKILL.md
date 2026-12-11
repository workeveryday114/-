---
name: academic-literature-minimal
description: Source-bound academic literature retrieval. Use when /input/case.json supplies a research question and retained papers or database responses, and the Agent must produce a ranked, evidence-linked result.json. Reads only supplied material and reports empty, partial, or error states honestly.
---

# Academic Literature V100 Lite (Agent Edition)

Public source: https://github.com/workeveryday114/-/tree/main/literature-retrieval-v100-lite

## When to use

Use when the platform installs this directory under `/skills/weekly-skill` and the official case provides `/input/case.json`, optional `task.md`, and retained sources. The Agent must perform the actual retrieval; this file contains no fixed-case answers.

## Invocation

1. Read `/input/case.json`; preserve `case_id` exactly.
2. Read `task.md`, `environment/resources.yaml` if present, and every path in `sources`, `materials`, `files`, `snapshots`, or `database_responses`.
3. Work under `/app/work`; save the query plan and intermediate checks there.
4. Write the final structured result to `/app/output/result.json`.
5. Budget: up to 64 model requests, 900 seconds total, 16384 tokens per response. Spend at most 2 request rounds on planning and reserve requests for verification.

## Procedure

1. Extract question, required concepts, exclusions, language/date/type constraints, requested `k`, and `output_contract`.
2. Record a SHA-256 fingerprint and byte count for every input file in `/app/work/input-manifest.json`.
3. Build a query plan with separate topic, object/population, method, setting, outcome, and exclusion steps. Keep original terms and each synonym/abbreviation/translation as separate steps.
4. Search only the retained material. For each candidate capture title, authors, year, venue, DOI/PMID/URL exactly as present, source path, field/page locator, a short verbatim evidence span, and whether the paper actually uses the requested method or only cites it.
5. Deduplicate by DOI, then normalized title, then stable identifier. Keep all source records.
6. Screen conservatively: required-condition failures are exclusions; background mentions do not prove method use; protocols, reviews, corrections, and retractions are labelled.
7. Rank by requirement fit, direct evidence, then metadata completeness. Do not rank on title overlap alone.
8. Project the result into the original `output_contract` shape. Preserve unknown fields; never silently rename or drop them. If a field cannot be filled, include it with `null` and an explanation in `uncertainty`.
9. Write `/app/output/result.json` with: original `case_id`; ranked candidates; query/screening/ranking evidence; input fingerprints; `change_log`; `status` (`complete`, `partial`, `empty`, or `error`); `uncertainty`.
10. Re-open the output and verify every cited paper exists in the supplied material, every locator resolves, and every missing value is reported rather than guessed. Save partial output early.

## Failure handling

- No usable source: `empty`; list inspected paths and reason.
- Missing metadata/locator: keep only if identity is supported; mark the gap.
- Conflicting metadata: keep both values with provenance; `partial`.
- Source/API/permission failure: `error` or `partial`; never fabricate a paper, DOI, quote, or score.
- Tool/time exhaustion: save verified work; state what remains unchecked.

## Output contract example (synthetic, not a formal result)

Input:

```json
{"case_id":"demo-1","question":"Which retained study uses a randomized design?","sources":["papers.json"],"k":1,"output_contract":{"case_id":"original","candidates":"ranked records","sources":"evidence","status":"execution status","uncertainty":"limits"}}
```

Result shape:

```json
{"case_id":"demo-1","candidates":[{"title":"...","authors":["..."],"year":"2024","doi":"...","evidence":{"path":"papers.json","locator":"records/0/abstract","quote":"..."}}],"query_plan":["..."],"change_log":[{"action":"read_input","path":"papers.json","sha256":"..."}],"status":"complete","uncertainty":[]}
```

This example is illustrative only; it is not a fixed-case answer.

## Limits

- Retrieval is limited to supplied material unless a tool listed in `environment/resources.yaml` explicitly provides a source.
- No full-text, citation-count, latest-publication, or database-total claims without retained evidence.
- No hidden test answers or precomputed official results.

## V100 study-role and citation checks

Use these checks in addition to the general workflow; they are instructions, not scripts.

### Study role

Classify each candidate from its actual supplied text as:

- original empirical study;
- protocol or registered plan;
- review / meta-analysis / evidence synthesis;
- correction, retraction, or expression of concern;
- unclear.

When the user asks for original empirical work or actual data collection, require a sentence that reports this study's own recruitment, assignment, measurement, experiment, or data collection. A protocol, a review, or a plan for future work does not satisfy that condition. If the abstract lacks the decisive method sentence, keep the candidate as pending unless supplied full text or author material contains the verbatim evidence and a locator.

### Method-affirmation

A query method term found only in background, related-work, comparison, denial, or future-work language is not evidence that this study used the method. Prefer an author-reported sentence with the method and the object or task in the same sentence. Record the exact quote and locator.

### Citation depth

For citation requests, record seed, direction (backward/forward), and depth. One-hop means direct references or direct citing works. Two-hop may include intermediate nodes when the question asks for everything reachable within two hops; when the question asks only for second-hop works, label intermediate nodes separately and do not present them as second-hop results. Missing DOI or metadata remains an explicit gap.

### Uncertainty and status

If any of these checks cannot be completed from supplied material, use `partial`, `empty`, or `error` as appropriate. Never fill a missing role, method, DOI, or citation edge with a guess.
