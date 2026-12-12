"""Adversarial synthetic cases for the local evaluation harness.

These cases mimic the shape of the organizer's fixed cases: a small research
library, a compact 9-key output contract, duplicate copies, version notes,
restricted files, and at least one question with no support in the corpus.

They are not official cases and contain no official answers.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import fixtures  # noqa: E402


CONTRACT = {
    "answers": "array of per-question answers with citations",
    "citations": "array of locatable passage citations",
    "supporting_passages": "array of ranked passages",
    "evidence_gaps": "array of questions without above-threshold evidence",
    "conflicts": "array of conflicting numeric claims",
    "index": "object or array describing indexed files",
    "versions": "array of version groups",
    "duplicates": "array of duplicate files",
    "status": "one of success/partial/insufficient_input/failed",
}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def reference_case(root: Path) -> Path:
    """The public demo shape: 5 files, 2 questions, one duplicate, one version group."""
    lib = root / "library"
    _write(lib / "01_lab" / "2021-buffer-notes.md", """# Buffer notes (2021)

## Buffer recipe

The final buffer recipe was 50 mM Tris-HCl, 150 mM NaCl, 1 mM EDTA at pH 7.4.
Aliquots were stored at 4 C for no longer than two weeks.

## Plasma separation

Plasma was separated at 3000 g for 10 minutes at room temperature.
""")
    _write(lib / "01_lab" / "2022-buffer-revision.md", """# Buffer notes (2022 revision)

## Buffer recipe

The revised buffer recipe was 50 mM Tris-HCl, 150 mM NaCl, 1 mM EDTA at pH 7.4.
Aliquots were kept at 4 C and discarded after two weeks.

## Plasma separation

Plasma was separated at 3000 g for 10 minutes at 4 C.
""")
    _write(lib / "02_protocols" / "protocol-A.txt", """Protocol A: plasma separation

Samples were centrifuged at 3000 g for 10 minutes at 4 C.
The supernatant was transferred to a fresh tube and stored at -80 C.
""")
    _write(lib / "03_data" / "measurements.csv", """sample_id,group,value
S01,control,12.4
S02,control,11.9
S03,treated,8.7
S04,treated,9.1
""")
    (lib / "04_archive").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(lib / "01_lab" / "2021-buffer-notes.md",
                    lib / "04_archive" / "2021-buffer-notes-copy.md")
    _write(root / "case.json", json.dumps({
        "case_id": "SIM-REF-001",
        "questions": [
            {"id": "q1", "question": "What buffer recipe was used in the 2021 notes?"},
            {"id": "q2", "question": "At what centrifuge speed was plasma separated?"},
        ],
        "output_contract": CONTRACT,
    }, ensure_ascii=False, indent=2))
    return root / "case.json"


def messy_case(root: Path) -> Path:
    """Nine-ish documents plus aliases/permissions/version notes and hard files."""
    lib = root / "library"
    _write(lib / "01_protocol_v1.md", """# Protocol v1

Authors: Lin Chen
Year: 2026
Version: v1

## Methods

We used a cross-sectional survey with 48 participants.
The primary outcome p = 0.04.
""")
    _write(lib / "02_protocol_v2.md", """# Protocol v2

Authors: Lin Chen, Hui Wang
Year: 2026
Version: v2
Status: current

## Methods

We used a randomized controlled trial with 60 participants.
The primary outcome p = 0.06.
""")
    (lib / "archive").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(lib / "02_protocol_v2.md", lib / "archive" / "protocol_v2_copy.md")
    _write(lib / "03_results.md", """# Results

Authors: Mei Zhao
Year: 2026
Version: v2
Status: current

## Primary outcome

Among 54 analyzed participants, the effect was 1.7 points (95% CI -0.2 to 3.6;
p = 0.06). The result is no longer statistically significant at 0.05.
""")
    _write(lib / "04_data" / "measurements.csv", """subject,arm,week,psqi
S01,intervention,0,9
S02,control,0,12
S03,intervention,4,8
S04,control,4,11
""")
    _write(lib / "05_notes" / "version_notes.md", """# Version notes

- 02_protocol_v2.md supersedes 01_protocol_v1.md; sample size 48 -> 60.
- archive/protocol_v2_copy.md is a copy of 02_protocol_v2.md.
- 06_restricted/embargo.md is restricted until 2027-01-31.
""")
    _write(lib / "05_notes" / "aliases.csv", """alias,canonical
protocol-final.md,02_protocol_v2.md
results-final.md,03_results.md
""")
    _write(lib / "05_notes" / "permissions.csv", """path,access
06_restricted/embargo.md,restricted
""")
    _write(lib / "06_restricted" / "embargo.md",
           "# Restricted note\n\nEmbargoed until 2027-01-31.\n")
    _write(lib / "07_chinese" / "中文资料 终稿.md", """# 中文资料 终稿

作者: 王慧
年份: 2026
版本: 终稿

样本量为 30 人。随访 8 周。
""")
    (lib / "08_pdf").mkdir(parents=True, exist_ok=True)
    fixtures.make_pdf(lib / "08_pdf" / "paper.pdf",
                      "The PDF reports p = 0.06 for the primary outcome with 54 participants.")
    fixtures.make_pdf(lib / "08_pdf" / "blank_scan.pdf", "")
    (lib / "09_office").mkdir(parents=True, exist_ok=True)
    fixtures.make_docx(lib / "09_office" / "protocol.docx")
    fixtures.make_xlsx(lib / "09_office" / "measurements.xlsx")
    _write(lib / "10_misc" / "unsupported.bin", "\x00\x01\x02 binary payload")
    _write(lib / "10_misc" / ".hidden.md", "# Hidden\n\nHidden note with 7 samples.\n")
    (lib / "11_empty").mkdir(parents=True, exist_ok=True)
    # Symlink to a file outside the library: must be recorded, not followed.
    outside = root / "outside_secret.txt"
    outside.write_text("OUTSIDE_SECRET_SHOULD_NOT_BE_READ\n", encoding="utf-8")
    try:
        os.symlink(outside, lib / "10_misc" / "outside_link.txt")
    except OSError:
        pass
    # Unreadable file.
    locked = lib / "10_misc" / "locked.md"
    locked.write_text("# Locked\n\nSecret content.\n", encoding="utf-8")
    try:
        os.chmod(locked, 0)
    except OSError:
        pass
    # Deep directory + special characters.
    _write(lib / "12_deep" / "a" / "b" / "c" / "deep note #1 (final).md",
           "# Deep\n\nThe deep sample size was 12.\n")
    _write(root / "case.json", json.dumps({
        "case_id": "SIM-MESSY-001",
        "library_root": "library",
        "questions": [
            {"id": "q1", "question": "What is the final sample size in protocol v2?"},
            {"id": "q2", "question": "Which protocol version supersedes which?"},
            {"id": "q3", "question": "What is the p-value for the primary outcome?"},
            {"id": "q4", "question": "Which files are access-restricted?"},
            {"id": "q5", "question": "Which files are exact duplicates?"},
            {"id": "q6", "question": "中文资料里的样本量是多少?"},
            {"id": "q7", "question": "What is the quantum entanglement result?"},
            {"id": "q8", "question": "What is the PSQI for S01 in the spreadsheet?"},
            {"id": "q9", "question": "Which file types are in the library?"},
            {"id": "q10", "question": "What is the directory depth of the library?"},
            {"id": "q11", "question": "What changed between protocol v1 and v2?"},
        ],
        "output_contract": CONTRACT,
        "aliases": {"protocol-final.md": "02_protocol_v2.md"},
        "permissions": [{"path": "library/06_restricted/embargo.md",
                         "access": "restricted"}],
    }, ensure_ascii=False, indent=2))
    return root / "case.json"


def contract_list_case(root: Path) -> Path:
    case = reference_case(root)
    data = json.loads(case.read_text())
    data["case_id"] = "SIM-LIST-001"
    data["output_contract"] = ["case_id", "status", "answers", "citations",
                               "supporting_passages", "evidence_gaps", "conflicts",
                               "index", "versions", "duplicates"]
    case.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return case


def contract_schema_case(root: Path) -> Path:
    case = reference_case(root)
    data = json.loads(case.read_text())
    data["case_id"] = "SIM-SCHEMA-001"
    data["output_contract"] = {
        "type": "object",
        "properties": {
            "case_id": {"type": "string"},
            "status": {"type": "string"},
            "answers": {"type": "array"},
            "citations": {"type": "array"},
            "versions": {"type": "array"},
            "duplicates": {"type": "array"},
        },
        "required": ["case_id", "status", "answers", "citations", "versions", "duplicates"],
    }
    case.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return case


def nested_case(root: Path) -> Path:
    case = reference_case(root)
    data = json.loads(case.read_text())
    data["case_id"] = "SIM-NESTED-001"
    data["input"] = {"questions": data.pop("questions"),
                     "output_contract": data.pop("output_contract")}
    case.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return case


def no_questions_case(root: Path) -> Path:
    lib = root / "library"
    _write(lib / "a.md", "# A\n\nSome content.\n")
    _write(root / "case.json", json.dumps({"case_id": "SIM-NOQ-001",
                                            "library_root": "library",
                                            "output_contract": CONTRACT}))
    return root / "case.json"


def no_docs_case(root: Path) -> Path:
    (root / "library").mkdir(parents=True)
    _write(root / "case.json", json.dumps({"case_id": "SIM-EMPTY-001",
                                            "library_root": "library",
                                            "questions": [{"id": "q1",
                                                           "question": "What is X?"}],
                                            "output_contract": CONTRACT}))
    return root / "case.json"


def deep_case(root: Path) -> Path:
    lib = root / "library"
    for index in range(1, 9):
        _write(lib / ("d" * index) / "doc.md",
               f"# Doc {index}\n\nThe value is {index}.\n")
    _write(root / "case.json", json.dumps({
        "case_id": "SIM-DEEP-001", "library_root": "library",
        "questions": [{"id": "q1", "question": "What is the value in ddddddd/doc.md?"}],
        "output_contract": CONTRACT,
    }))
    return root / "case.json"


def conflict_case(root: Path) -> Path:
    lib = root / "library"
    _write(lib / "a.md", "# Site A\n\nThe primary outcome p = 0.04.\n")
    _write(lib / "b.md", "# Site B\n\nThe primary outcome p = 0.06.\n")
    _write(root / "case.json", json.dumps({
        "case_id": "SIM-CONFLICT-001", "library_root": "library",
        "questions": [{"id": "q1",
                       "question": "What is the p-value for the primary outcome?"}],
        "output_contract": CONTRACT,
    }))
    return root / "case.json"


def invalid_case(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "case.json").write_text("{not valid json", encoding="utf-8")
    return root / "case.json"
