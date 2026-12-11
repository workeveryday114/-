"""Synthetic, non-sensitive fixtures for the regression tests.

All names, numbers and documents are invented.  The fixtures intentionally
contain the hard cases from the task statement: an unreadable file, an empty
directory, a Chinese filename, an exact duplicate with a different name, a
version chain, a DOCX table, an XLSX table, a text PDF, and a question with no
support in the library.
"""

from __future__ import annotations

import json
import os
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "library"


def make_pdf(path: Path, text: str) -> None:
    text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text) + 40} >>\nstream\nBT /F1 12 Tf 72 720 Td ({text}) Tj ET\nendstream".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(output)
    output += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n".encode()
    output += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
               f"startxref\n{xref}\n%%EOF\n").encode()
    path.write_bytes(output)


def make_docx(path: Path) -> None:
    document = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>
<w:p><w:r><w:t>Protocol DOCX</w:t></w:r></w:p>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Methods</w:t></w:r></w:p>
<w:p><w:r><w:t>We used a randomized controlled trial with 60 participants.</w:t></w:r></w:p>
<w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>Outcome</w:t></w:r></w:p></w:tc>
<w:tc><w:p><w:r><w:t>p-value</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>PSQI</w:t></w:r></w:p></w:tc>
<w:tc><w:p><w:r><w:t>0.06</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl>
</w:body></w:document>'''
    core = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
 xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>Protocol DOCX</dc:title><dc:creator>Lin Chen</dc:creator>
</cp:coreProperties>'''
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
        )
        archive.writestr("word/document.xml", document)
        archive.writestr("docProps/core.xml", core)


def make_xlsx(path: Path) -> bool:
    try:
        import openpyxl  # type: ignore
    except Exception:
        return False
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["subject", "arm", "psqi"])
    sheet.append(["S1", "intervention", 9])
    sheet.append(["S2", "control", 12])
    workbook.save(path)
    workbook.close()
    return True


def build_case(root: Path) -> Path:
    root = Path(root)
    library = root / "library"
    if library.exists():
        shutil.rmtree(library)
    shutil.copytree(EXAMPLES, library)
    # Chinese filename with a version marker.
    (library / "中文资料_v1.md").write_text(
        "# 中文资料 v1\n\n作者: 王慧\n年份: 2026\n\n样本量为 30 人。\n", encoding="utf-8")
    # Exact duplicate under a different name.
    shutil.copyfile(library / "02_proposal_v2.md", library / "proposal_copy_renamed.md")
    # Empty directory.
    (library / "empty_dir").mkdir()
    # Unreadable file (best effort; skipped on platforms where chmod is a no-op).
    locked = library / "locked_note.md"
    locked.write_text("# Locked\n\nThis is an unreadable administrative note.\n", encoding="utf-8")
    try:
        os.chmod(locked, 0)
    except OSError:
        pass
    # Office and PDF formats.
    make_docx(library / "protocol.docx")
    make_xlsx(library / "measurements.xlsx")
    make_pdf(library / "paper.pdf",
             "The PDF reports p = 0.06 for the primary outcome with 54 participants.")
    # A page with no text layer at all; the Skill must not invent text.
    make_pdf(library / "blank_scan.pdf", "")
    case = {
        "case_id": "TEST-9DOC-001",
        "library_root": "library",
        "questions": [
            {"id": "Q1", "question": "What is the final sample size, and which version of the proposal supersedes which?"},
            {"id": "Q2", "question": "Which method was used in the current protocol?"},
            {"id": "Q3", "question": "Is there evidence that the study included a 12-week follow-up?"},
            {"id": "Q4", "question": "Which files are access-restricted, and what does the version note say about them?"},
            {"id": "Q5", "question": "Which files are exact duplicates?"},
            {"id": "Q6", "question": "What is the p-value for the primary outcome?"},
            {"id": "Q7", "question": "Who are the authors and in which year was the protocol issued?"},
            {"id": "Q8", "question": "What changed between results v1 and results v2?"},
            {"id": "Q9", "question": "How many documents and version chains are in the library?"},
            {"id": "Q10", "question": "What is the quantum entanglement result in the Mars sample?"},
            {"id": "Q11", "question": "中文资料里的样本量是多少？"},
        ],
        "output_contract": {
            "required": ["case_id", "status", "answers", "evidence", "inventory",
                         "documents", "metadata_fields", "directories", "duplicates",
                         "versions", "permissions", "search_log", "operations",
                         "failures", "uncertainty", "coverage", "quality_review"],
        },
        "aliases": {
            "proposal-final.md": "02_proposal_v2.md",
            "protocol-current.md": "03_protocol_v2.md",
        },
        "permissions": [
            {"path": "09_restricted/embargo_note.md", "access": "restricted",
             "reason": "project-owner-only until 2027-01-31"},
        ],
        "documents": [
            {"id": "DOC-P1", "path": "01_proposal_v1.md", "version": "v1"},
            {"id": "DOC-P2", "path": "02_proposal_v2.md", "version": "v2"},
        ],
    }
    (root / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    return root / "case.json"
