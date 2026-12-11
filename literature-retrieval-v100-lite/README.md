# Academic Literature V100 Lite (Agent Edition)

Public source: https://github.com/workeveryday114/-/tree/main/literature-retrieval-v100-lite

Public source: https://github.com/workeveryday114/-/tree/main/literature-retrieval-v100-lite

A minimal, script-free Skill for the Bohrium academic-literature-retrieval challenge.

## Install and invoke

The platform installs this directory under `/skills/weekly-skill`. The Agent reads `/input/case.json` and writes `/app/output/result.json`. No package install, API key, environment variable, or network access is required.

## Inputs

- `/input/case.json` — required; contains `case_id`, question, sources, k, and optional `output_contract`.
- `task.md` — optional task notes.
- Source files named in the case — JSON/JSONL/CSV/TSV/XML/HTML/PDF.
- `environment/resources.yaml` — optional list of preinstalled tools and resources; read it before assuming a tool exists.

## Outputs

- `/app/work/input-manifest.json` — input paths, sizes, SHA-256 fingerprints.
- `/app/work/query-plan.json` — query steps and screening/ranking notes.
- `/app/output/result.json` — case_id, candidates, evidence, sources, query_plan, change_log, status, uncertainty, projected output_contract.

## Status values

`complete`, `partial`, `empty`, `error`.

## Limits

- No network search by default.
- No full-text or citation-count claims without retained evidence.
- No invented metadata.
- No prepared answers.

## Example

See the synthetic interface example in `SKILL.md`; it is not a formal case result.


## Compression note

This is the V100 Agent-edition compression: the study-role, method-affirmation, citation-depth and evidence rules are supplied as instructions, with no executable scripts. It is intended to keep the successful minimal-package execution path while retaining V100 screening semantics. It is not a full runtime copy of V100.
