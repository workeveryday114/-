# Changelog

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
