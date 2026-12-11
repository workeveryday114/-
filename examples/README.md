# Synthetic example — not an official case

`examples/case.json` and `examples/library/` are a **synthetic, non-sensitive**
nine-document library used to exercise the Skill. The numbers, names and
conclusions are invented for testing. They are **not** an official platform case
and must not be used as a prepared answer.

## What is in the example

| File | Role |
|---|---|
| `01_proposal_v1.md` | proposal v1 (sample size 48) |
| `02_proposal_v2.md` | proposal v2 (sample size 60) |
| `02_proposal_v2_copy.md` | exact duplicate of v2, different name |
| `03_protocol_v2.md` | current protocol (8-week follow-up; no 12-week visit) |
| `04_results_v1.md` | results v1 (p = 0.04) |
| `05_results_v2.md` | results v2 (p = 0.06; 6 exclusions) |
| `06_data_table.csv` | participant-level sample rows |
| `07_version_notes.md` | administrative version notes |
| `08_aliases.csv` | alias map |
| `09_metadata.csv` | metadata sidecar |
| `09_restricted/embargo_note.md` | restricted administrative note |
| `README.md` | scope/description |

The example intentionally contains:

- one exact duplicate (same SHA-256, different filename);
- two version chains (proposal, results);
- one restricted file;
- one missing older protocol (declared, not present);
- one question with no support in the library (12-week follow-up is explicitly
  absent, so a negative finding is supported; “quantum entanglement” is not
  supported at all).

## Run it

```bash
cd research-kb-qa
python3 scripts/run_case.py demo
# or
python3 scripts/run_case.py run \
  --case examples/case.json \
  --out examples/output \
  --work examples/work
```

Inspect:

```bash
python3 - <<'PY'
import json
r=json.load(open('examples/output/result.json'))
print(r['status'])
for a in r['answers']:
    print(a['question_id'], a['uncertainty']['level'], a['answer'][:180])
PY
cat examples/output/qa-report.md
cat examples/output/audit.json
cat examples/output/versions.json
cat examples/output/duplicates.json
```

`examples/EXPECTED.md` shows a short excerpt of the expected shape. It is an
example, not a formal result.

## Why the example is useful

- It exercises content-hash deduplication (the duplicate has a different name);
- it exercises version chains and current-version selection;
- it exercises a negative finding (no 12-week follow-up) that must not be
  confused with “no evidence at all”;
- it exercises a truly unsupported question (abstention + missing terms);
- it exercises permission_limited and restricted-note quoting;
- it exercises exact quote locators and the audit.
