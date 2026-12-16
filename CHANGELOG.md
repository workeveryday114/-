# Changelog

## 4.28.1 — 2026-12-17

- Distinguish fronted protocol registration dates from study dates. Add two regression tests.

## 4.28.0 — 2026-12-17

- Separate experiment dates from publication and registration dates in causal questions. Add four tests.

## 4.27.2 — 2026-12-17

- Disambiguate Chinese role suffixes and training clauses. Add two tests.

## 4.27.1 — 2026-12-17

- Validate leading populations and distinguish occupations from counts. Add two tests.

## 4.27.0 — 2026-12-17

- Preserve occupational qualifications and separate nested venues from population phrases. Add two tests.

## 4.26.0 — 2026-12-16

- Check named populations in English and Chinese causal questions. Add two tests.

## 4.25.1 — 2026-12-16

- Validate lower-case towns and subgroup names. Add a regression test.

## 4.25.0 — 2026-12-16

- Retain nested locations and populations. Report explicit outcome direction and conflicting trial results. Add nine tests.

## 4.24.1 — 2026-12-16

- Validate internal or trailing place names in outcome-first questions. Add three regression tests.

## 4.24.0 — 2026-12-16

- Check passive and outcome-first causal statements against the requested site and direction. Preserve narrower location constraints. Add six regression tests.

## 4.23.0 — 2026-12-16

- Distinguish definitions and field order from archive names. Improve access and timing cues and avoid citing rejected options. Add eleven regression tests.

## 4.22.0 — 2026-12-16

- Separate future method proposals from observed practice. Filter explicit non-use and improve site, instrument and transcription evidence. Add three regression tests.

## 4.21.0 — 2026-12-16

- Check access to a single filename version series without reading restricted content. Scope omission cues to the requested method. Extend version and instrument parsing. Add eight regression tests.

## 4.20.1 — 2026-12-16

- Distinguish recording from transcription and observation from writing locations. Extend model and archive matching. Add four regression tests.

## 4.20.0 — 2026-12-16

- Resolve direct method questions by revision, including Chinese version labels and durations. Avoid replacing restricted or undocumented methods with old values or unrelated identifiers. Add six regression tests.

## 4.19.3 — 2026-12-16

- Keep observational qualifications when reporting verbs precede condition labels. Match outcome changes across common synonyms. Add two regression tests.

## 4.19.2 — 2026-12-16

- Recognize planned versus actual measurement labels while continuing to exclude proposed studies. Add two regression tests.

## 4.19.1 — 2026-12-16

- Preserve internal possessives in Chinese subgroup and outcome phrases. Add one regression test.

## 4.19.0 — 2026-12-16

- Match the specified population and outcome separately in effect-first Chinese questions. Reject other populations and unqualified local evidence. Two new tests.

## 4.18.2 — 2026-12-16

- Check direction and location when Chinese questions put the effect before the cause. Add two tests for reverse evidence, proposals and place-name collisions.

## 4.18.1 — 2026-12-16

- Synchronize the documented simulated contract count with the latest evaluation and rerun the nine-document synthetic comparison. No change to the answer logic.

## 4.18.0 — 2026-12-16

- Recognize geographic modifiers in causal questions and request-matched dates. Keep plans and out-of-scope studies out of causal evidence. Three new tests.

## 4.17.0 — 2026-12-16

- Keep causal evidence within explicitly named study sites. Reject partial place-name matches. Keep variable names such as interaction frequency out of condition labels. Four new tests.

## 4.16.0 — 2026-12-16

- Distinguish association, causal claims, explicit limitations, hypotheses and null findings. Check causal direction in common active and passive forms, including reviewed evidence. Improve bilingual inclusion questions. Seven new tests.

## 4.15.0 — 2026-12-16

- Bind structured decisions to the requested record and analysis stage. Preserve row, sheet and JSON pointers. Scope named worksheets before retrieval and omit unrelated notes. Seven new tests.

## 4.14.1 — 2026-12-16

- Ignore references to uncovered stages and decline ambiguous multi-stage decisions. Add one regression test.

## 4.14.0 — 2026-12-16

- Check record ID and analysis stage for direct disposition questions. Report contradictory decisions in both answer forms. Reject draft proposals and field-only exclusions. Six new tests.

## 4.13.0 — 2026-12-15

- Validate structured decisions within JSON records. Keep source slices for nonadjacent audit fields and exclude draft fields from citations. Distinguish unknown provenance from an unknown exclusion reason. Five new tests.

## 4.12.0 — 2026-12-15

- Link exclusions to record headings and directly adjacent explanations. Resolve structured audit rows and filter quoted worksheet names before ranking, including reviewer-selected evidence. Four new tests.

## 4.11.0 — 2026-12-15

- Bind exclusion reasons to record IDs and requested versions, keeping source offsets when two records share a sentence. Reject undocumented reasons and field-only exclusions during review. Restore counts retained in final analysis. Five new tests.

## 4.10.0 — 2026-12-15

- Separate screening, enrollment, follow-up and analysis counts by group. Check withdrawn, projected and negated counts within their own clauses. Preserve direct counts when the study topic resembles a planning cue. Six new tests.

## 4.9.0 — 2026-12-15

- Keep visit ordinals separate from study weeks. Read qualified p-value columns, including abbreviated adjustment labels. Avoid borrowing outcome or adjustment qualifiers from neighboring columns. Four new tests.

## 4.8.0 — 2026-12-15

- Match pilot and main study results to the requested stage, arm and visit. Separate measured values from numerical examples and withdrawn findings. Preserve missing results on incompatible table review. Nine new tests.

## 4.7.0 — 2026-12-15

- Distinguish observed p-values from thresholds, withdrawn values, power assumptions and examples. Keep the full sentence for short mixed-role citations. Four new regression tests.

## 4.6.0 — 2026-12-15

- Suggest unambiguous comparison paths by question and check the requested report family on review. Separate instruments, analysis and findings. Compare decimal p-value bounds by their common intersection and preserve both sources. Eight new tests.

## 4.5.0 — 2026-12-15

- Separate changes to data collection, statistical analysis and reported findings at sentence level. Reject one-sided sentence selections for explicit version comparisons while allowing a single source for documented reasons. Seven new regression tests.

## 4.4.0 — 2026-12-15

- Compare explicit data collection endpoints across non-adjacent revisions. Abstain when an endpoint is absent. Keep separate evidence for each version and filter speculative or rejected rationales. Four new regression tests.

## 4.3.0 — 2026-12-15

- Resolve access constraints using declared project and version metadata. Scope revision comparisons to the named project. Separate documented data collection changes from their stated causes and from administrative changes. Four new tests.

## 4.2.0 — 2026-12-15

- Keep version and project provenance for identical files. Distinguish binary hashes, whitespace-normalized text and near matches. Keep mathematical operators in fingerprints. Guard absent projects, align explicitly ordered pairs and cite shared visit labels. Sixteen new regression tests.

## 4.1.0 — 2026-12-15

- Cite a unique preceding outcome definition within the same paragraph, abstain on mixed definitions and recognize W4, wk 4 and postposed visit labels. Added five tests.

## 4.0.0 — 2026-12-15

- Bind parallel p-values to the stated visit and study arm while citing the complete short sentence. Distinguish target stimuli from enrollment targets. Five more tests.

## 3.9.0 — 2026-12-15

- Preserve dotted numeric versions and order their components numerically. Keep same-label variants available for conflict checks. Separate projects and distinguish active from inactive. Reject unversioned quotations when a numbered revision is requested. Six new tests.

## 3.8.0 — 2026-12-15

- Separate recruitment targets from actual headcounts, including Chinese numerals. Reject unsupported stages and distinguish explicit enrollment from recruitment. Added six tests.

## 3.7.0 — 2026-12-15

- Exclude project labels from passage ranking, trim weak secondary quotations on single-fact questions and guard causal answers. Two new regression tests.

## 3.6.0 — 2026-12-13

- Separate project names from requested operations. Narrow oversized source sheets only when project fields are complete and all questions resolve. Keep narrowing explicit in the sheet.
- Correct the 64-slot signature, cache each signature and verify near copies by exact token-shingle Jaccard. Six tests since 3.2.0.

## 3.2.0 — 2026-12-13

- Distinguish annotation and exclusion rules from incidental project vocabulary. Require file context before interpreting depth, formats and extensions as inventory questions. Two new tests.

## 3.0.0 — 2026-12-13

- Include project metadata in the signed source sheet. Apply project constraints to lexical retrieval and agent selections. Separate questions about reasons from requests for counts. Document the answer draft plus exact evidence workflow. Four new tests.

## 2.8.0 — 2026-12-13

- Preserve agreement between distinct evidence sources without inflating duplicate counts. Use field-level JSON pointers, identify bibliographic conflicts and mark partially missing metadata. Seven regression tests since 2.5.0.

## 2.5.0 — 2026-12-13

- Bind quoted worksheet names to primary measurements. Resolve sparse rows, explicit shared-string types and worksheet labels in the standard-library XLSX reader. Keep originating blocks for citations with repeated text. Four regression tests.

## 2.4.0 — 2026-12-13

- Filter method questions by project, version and requested experimental detail. Recognize paraphrases and distinguish collection, transcription, labeling and sampling. Include eight new regression tests.

## 2.1.0 — 2026-12-13

- Scope measurements by named project, group, analysis and time. Preserve exact long quotations and distinguish changes from baseline from version comparisons. Select analysis columns in wide tables.
- Resolve directed English and Chinese supersession notes, including passive voice. A cycle leaves the current version unresolved. Ten regression tests since 1.7.0.

## 1.7.0 — 2026-12-13

- Resolve verbatim consecutive sentences within a single block, reject gaps and rebuild claim links. Distinguish millisecond units from titles and preserve Chinese closing quotes. Five new tests.

## 1.6.0 — 2026-12-13

- Add an optional signed source sheet and extractive review for small libraries. Rebuild citations from original spans. Keep the baseline on ambiguous matches. Eight regression tests.

## 1.4.0 — 2026-12-13

- Preserve verbatim Chinese text through lexical retrieval, include short clauses and disambiguate parallel conditions. Apply the chunk offset only once. Four new regression tests.

## 1.3.0 — 2026-12-13

- Match group, site, adjustment, selected planning terms and short anaphoric references. Support explicit CSV arm and week fields and common wide p-value columns.
- Validate extracted block spans, source coordinates and hashes for text evidence. Add seven regression tests.

## 1.2.0 — 2026-12-13

- Scope measurements by outcome, time point, explicit path and resolved alias. Preserve punctuation in plain-text passages.
- Add five regression checks for scope, permissions, missing time points, inequalities and verbatim quotes.

## 1.1.0 — 2026-12-13

- Scoped measurements and version differences, policy checks before extraction, alias and hash recovery.
- Question-specific review with numeric checks, stale pack detection and delivery audit.
- Added 15 semantic and boundary tests.

## 1.0.1 — 2026-12-12

- Added a 10-case adversarial evaluation harness (552 checks) and fixed:
  non-deterministic timestamps/cwd, absolute paths in errors and symlink targets,
  symlink following, "60 participants" sample-size extraction, missing reasons
  for `permission_limited`, file-type/directory handlers, schema-shaped contracts,
  non-text citations in the compact `citations` array, path-vs-basename matching,
  and no-document/no-question/invalid-case status semantics.
- Added 5 regression tests (28 total).

## 1.0.0 — 2026-12-12

- First complete Skill package for source-linked research-library QA.
- Deterministic pipeline: inventory/SHA-256, format extraction with locators,
  metadata provenance, content-hash deduplication, version chains, permissions,
  BM25 retrieval, claim-level `[E#]` citations, five uncertainty levels, audit.
- Six-dimension manifest: file types, metadata fields, directory hierarchy,
  duplicates, version differences, permissions/sources.
- Artifacts: `result.json` (contract projection), `manifest.json`, `catalog.json`,
  `evidence.json`, `search-log.json`, `operations-log.json`, `duplicates.json`,
  `versions.json`, `permissions.json`, `inventory.csv`, `index.jsonl`,
  `qa-report.md`, `audit.json`, `six-dimensions.json`, `process.json`.
- Optional `prepare`/`finalize` LLM pass: only validated `E#` citations are kept.
- 21 offline regression tests and a synthetic baseline comparison.
- Honest handling of unreadable files, no-text-layer PDFs, empty directories,
  restricted files, missing material and contract gaps.
