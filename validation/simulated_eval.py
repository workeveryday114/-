#!/usr/bin/env python3
"""Local evaluation harness that mimics the organizer's contract checks.

It runs the Skill on several synthetic cases, checks the compact 9-key
contract, verifies every citation against the real files, checks determinism
and path hygiene, and reports failures.  It is deliberately stricter than the
reference demo and is not an official score.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "validation"))
sys.path.insert(0, str(ROOT / "tests"))

import eval_cases  # noqa: E402
from casefile import load_case  # noqa: E402
from common import (normalize_text, sha256_file, sha256_text, content_terms,
                    split_sentences, tokenize)  # noqa: E402
from contract import contract_fields  # noqa: E402
from extract import extract_all  # noqa: E402

STATUSES = {"success", "partial", "insufficient_input", "failed"}
ABS_PATH = re.compile(r'(?<![:/\w])(?:/home/|/tmp/|/input/|/app/|[A-Za-z]:\\\\)[^\s"\']*')


def run_skill(case: Path, out: Path, work: Path) -> tuple[int, float, str]:
    start = time.time()
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run_case.py"), "run",
         "--case", str(case), "--out", str(out), "--work", str(work)],
        capture_output=True, text=True, timeout=180,
    )
    return completed.returncode, time.time() - start, completed.stderr


def source_texts(case) -> dict[str, str]:
    extracted = extract_all(case.material_files())
    output = {}
    for item in case.included_files():
        output[item["rel_path"]] = extracted.get(item["abs_path"], {}).get("full_text", "")
    return output


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", normalize_text(value)).strip()


def _quote_in_text(quote: str, text: str) -> bool:
    if not quote:
        return False
    return _norm(quote) in _norm(text)


class Grade:
    def __init__(self, name: str):
        self.name = name
        self.checks = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append({"check": name, "ok": bool(ok), "detail": detail})

    def failures(self):
        return [item for item in self.checks if not item["ok"]]


EXPECT = {
    "reference": {
        "q1": ["50 mM", "2021"],
        "q2": ["3000", "conflicting"],
    },
    "messy": {
        "q1": ["60"],
        "q2": ["v2", "V001"],
        "q3": ["0.06"],
        "q4": ["embargo", "permission_limited"],
        "q5": ["SHA-256", "copy"],
        "q6": ["30"],
        "q7": ["没有找到"],
        "q8": ["9"],
        "q9": [".md", ".csv"],
        "q10": ["4"],
        "q11": ["0.06", "0.04"],
    },
    "conflict": {"q1": ["0.04", "0.06", "conflicting"]},
    "deep": {"q1": ["7"]},
}


def grade_case(case_path: Path, out: Path, work: Path, result: dict,
               source: dict[str, str], elapsed: float, name: str = "") -> Grade:
    case = load_case(str(case_path))
    g = Grade(case.case_id)
    contract = case.contract if isinstance(case.contract, dict) else {}
    contract_keys = contract_fields(contract)[0]
    answers = result.get("answers", [])
    citations = result.get("citations", [])
    citation_by_label = {item.get("label") or item.get("evidence_id"): item for item in citations}
    questions = {q["question_id"]: q for q in case.questions}

    # Contract completeness
    missing = [key for key in contract_keys if key not in result]
    g.check("contract_keys_present", not missing, str(missing))
    g.check("status_enum", result.get("status") in STATUSES, str(result.get("status")))
    g.check("case_id_preserved", result.get("case_id") == case.case_id,
            f"{result.get('case_id')} vs {case.case_id}")
    g.check("contract_extras_unknown_empty",
            not (result.get("contract_extras") or {}).get("unknown_fields"),
            str((result.get("contract_extras") or {}).get("unknown_fields")))

    # Answers
    answered_ids = {answer.get("question_id") for answer in answers}
    g.check("answers_count", answered_ids == set(questions),
            f"{sorted(answered_ids)} vs {sorted(questions)}")
    for answer in answers:
        qid = answer.get("question_id")
        level = (answer.get("uncertainty") or {}).get("level")
        labels = answer.get("citations") or []
        if answer.get("abstained") or level in ("insufficient", "unreadable",
                                                "permission_limited"):
            g.check(f"{qid}:abstention_has_reason", bool(
                (answer.get("uncertainty") or {}).get("missing")), level or "")
            continue
        g.check(f"{qid}:has_citations", bool(labels), str(labels))
        for label in labels:
            record = citation_by_label.get(label)
            g.check(f"{qid}:citation_exists:{label}", record is not None, "")
            if not record:
                continue
            quote = record.get("quote") or ""
            text = source.get(record.get("file") or "", "")
            if record.get("source_type") not in ("generated_manifest", "case_manifest"):
                g.check(f"{qid}:quote_exact:{label}", _quote_in_text(quote, text),
                        quote[:120])
            if record.get("source_type") in ("document_text", "admin_note"):
                g.check(f"{qid}:locator:{label}",
                        record.get("line_start") is not None or record.get("char_start") is not None,
                        json.dumps(record.get("locator") or {}, ensure_ascii=False))
            g.check(f"{qid}:quote_sha:{label}",
                    record.get("quote_sha256") == sha256_text(quote), "")
        g.check(f"{qid}:supporting_passages", bool(answer.get("supporting_passages")),
                str(len(answer.get("supporting_passages") or [])))

    # Expected facts for this synthetic case
    for qid, needles in EXPECT.get(name, {}).items():
        answer = next((item for item in answers if item.get("question_id") == qid), {})
        text = (answer.get("answer") or "")
        level = (answer.get("uncertainty") or {}).get("level")
        for level_name in ("conflicting", "permission_limited", "insufficient",
                           "unreadable"):
            if level_name in needles:
                g.check(f"{qid}:expected_level:{level_name}", level == level_name,
                        text[:160])
                needles = [needle for needle in needles if needle != level_name]
        for needle in needles:
            g.check(f"{qid}:expected:{needle}", needle.casefold() in text.casefold(),
                    text[:200])

    # Gaps and conflicts
    gaps = result.get("evidence_gaps", [])
    gap_ids = {item.get("question_id") for item in gaps}
    for answer in answers:
        level = (answer.get("uncertainty") or {}).get("level")
        if level == "insufficient":
            g.check(f"{answer.get('question_id')}:gap_recorded",
                    answer.get("question_id") in gap_ids, str(gap_ids))
    for answer in answers:
        if (answer.get("uncertainty") or {}).get("level") == "conflicting":
            g.check(f"{answer.get('question_id')}:conflict_recorded",
                    bool(answer.get("conflicts")), "")
    for conflict in result.get("conflicts", []):
        g.check("conflict_shape", bool(conflict.get("left") and conflict.get("right")),
                json.dumps(conflict, ensure_ascii=False)[:200])

    # Index / hashes / duplicates
    files = result.get("index", [])
    expected_files = [item for item in case.files if item.get("role") in ("document", "admin")]
    index_contract = not contract_keys or "index" in contract_keys
    if index_contract:
        g.check("index_count", len(files) == len(expected_files),
                f"{len(files)} vs {len(expected_files)}")
        by_path = {item.get("file"): item for item in files}
        for item in expected_files:
            record = by_path.get(item["rel_path"])
            g.check(f"index_present:{item['rel_path']}", record is not None, "")
            if record and record.get("readable") is not False and not record.get("symlink"):
                try:
                    actual_hash = sha256_file(item["abs_path"])
                except OSError:
                    actual_hash = None
                g.check(f"index_hash:{item['rel_path']}", record.get("sha256") == actual_hash,
                        f"{record.get('sha256')} vs {actual_hash}")
    duplicates = result.get("duplicates", [])
    for item in duplicates:
        g.check("duplicate_shape", bool(item.get("file") and item.get("duplicate_of")),
                json.dumps(item, ensure_ascii=False)[:200])
        g.check("duplicate_hash", bool(re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256") or ""))),
                str(item.get("sha256")))

    # Versions
    versions = result.get("versions", [])
    for group in versions:
        members = [member.get("file") for member in group.get("members", [])
                   if isinstance(member, dict)]
        g.check("version_members", bool(members), str(group.get("group")))
        g.check("version_current_member", group.get("current") in members,
                f"{group.get('current')} not in {members}")

    # Six dimensions and skipped
    library = result.get("library") or {}
    six = library.get("six_dimensions") or result.get("six_dimensions") or {}
    has_docs = any(item.get("role") in ("document", "admin") for item in case.files)
    if has_docs:
        for key in ("file_types", "metadata_fields", "directory_hierarchy",
                    "duplicates", "version_differences", "permissions_sources"):
            g.check(f"six:{key}", bool((six.get(key) or {}).get("covered")), str(six.get(key)))
    skipped = result.get("skipped", [])
    result_files = (result.get("library") or {}).get("files", [])
    if any(item.get("symlink") for item in result_files):
        g.check("symlink_reported", any("link" in str(item.get("reason", "")).lower()
                                        or "symlink" in str(item.get("file", "")).lower()
                                        for item in skipped), str(skipped))
    if any(item.get("readable") is False for item in result_files):
        g.check("unreadable_reported", any("permission" in str(item.get("reason", "")).lower()
                                           or "denied" in str(item.get("reason", "")).lower()
                                           or "symlink" in str(item.get("reason", "")).lower()
                                           for item in skipped), str(skipped))

    # Status honesty
    levels = {(answer.get("uncertainty") or {}).get("level") for answer in answers}
    if result.get("status") == "success":
        g.check("success_no_gaps", not gaps, str(gaps))
        g.check("success_no_conflicts", not result.get("conflicts"), "")
        g.check("success_no_limitations",
                not (levels & {"insufficient", "conflicting", "unreadable", "permission_limited"}),
                str(levels))
        g.check("success_no_skipped", not skipped, str(skipped))

    # Determinism / path hygiene / secrets
    g.check("absolute_paths_in_result",
            not ABS_PATH.search(json.dumps(result, ensure_ascii=False)),
            str(ABS_PATH.findall(json.dumps(result, ensure_ascii=False))[:5]))
    serialized = json.dumps(result, ensure_ascii=False)
    token_prefixes = ("ey" + "J", "cp" + "k_", "s" + "k-")
    for pattern in (token_prefixes[0] + r"[A-Za-z0-9_-]{10,}\.",
                    token_prefixes[1] + r"[A-Za-z0-9_-]{8,}",
                    token_prefixes[2] + r"[A-Za-z0-9_-]{16,}",
                    "23000" + "18108", r"@stu\.pku\.edu\.cn"):
        g.check(f"no_secret:{pattern}", not re.search(pattern, serialized), "")
    g.check("runtime_under_900s", elapsed < 900, f"{elapsed:.1f}s")
    if questions and has_docs:
        rows_ok = bool(answers) and bool(citations) and (bool(files) or not index_contract)
        g.check("rows_present", rows_ok, "")
    return g


def baseline(case) -> dict:
    extracted = extract_all(case.material_files())
    docs = []
    for item in case.included_files():
        text = extracted.get(item["abs_path"], {}).get("full_text", "")
        if text:
            docs.append({"path": item["rel_path"], "text": text})
    answers = []
    for q in case.questions:
        terms = set(content_terms(q["question"]))
        best = None
        best_score = -1.0
        for doc in docs:
            for sentence in split_sentences(doc["text"]):
                score = len(terms & set(tokenize(sentence["text"]))) / max(1, len(terms))
                if score > best_score:
                    best_score = score
                    best = (doc, sentence)
        if best and best_score > 0:
            doc, sentence = best
            answers.append({"question_id": q["question_id"],
                            "answer": sentence["text"], "citations": [doc["path"]],
                            "supporting_passages": [{"file": doc["path"], "quote": sentence["text"]}],
                            "uncertainty": {"level": "sufficient"}, "abstained": False})
        else:
            answers.append({"question_id": q["question_id"], "answer": "",
                            "citations": [], "supporting_passages": [],
                            "uncertainty": {"level": "insufficient"}, "abstained": True})
    return {"case_id": case.case_id, "status": "success", "answers": answers,
            "citations": [], "supporting_passages": [],
            "evidence_gaps": [], "conflicts": [], "index": [], "versions": [],
            "duplicates": [], "skipped": []}


CASES = [
    ("reference", eval_cases.reference_case),
    ("messy", eval_cases.messy_case),
    ("contract_list", eval_cases.contract_list_case),
    ("contract_schema", eval_cases.contract_schema_case),
    ("nested", eval_cases.nested_case),
    ("no_questions", eval_cases.no_questions_case),
    ("no_docs", eval_cases.no_docs_case),
    ("deep", eval_cases.deep_case),
    ("conflict", eval_cases.conflict_case),
    ("invalid", eval_cases.invalid_case),
]


def main() -> int:
    base = ROOT / "validation" / "_eval"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True)
    report = []
    for name, builder in CASES:
        case_path = builder(base / name / "case")
        if name == "invalid":
            out = base / name / "out1"
            work = base / name / "work1"
            code, elapsed, stderr = run_skill(case_path, out, work)
            result = json.loads((out / "result.json").read_text(encoding="utf-8")) if (out / "result.json").exists() else {}
            failed = []
            if result.get("status") != "failed":
                failed.append({"check": "invalid_case_status", "detail": str(result.get("status"))})
            if not result.get("error"):
                failed.append({"check": "invalid_case_error", "detail": "no error message"})
            report.append({"case": name, "case_id": result.get("case_id"),
                           "status": result.get("status"), "internal_status": result.get("internal_status"),
                           "exit": code, "seconds": round(elapsed, 2), "checks": 2,
                           "failed": len(failed), "failures": failed,
                           "baseline": {"answers": 0, "status": "n/a", "with_citations": 0}})
            print(f"{name:16s} exit={code} status={result.get('status')} checks=2 failed={len(failed)}")
            continue
        out1 = base / name / "out1"
        work1 = base / name / "work1"
        code, elapsed, stderr = run_skill(case_path, out1, work1)
        result_path = out1 / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
        source = source_texts(load_case(str(case_path)))
        grade = grade_case(case_path, out1, work1, result, source, elapsed, name)
        # Determinism: second run must produce the same result bytes.
        out2 = base / name / "out2"
        work2 = base / name / "work2"
        code2, elapsed2, stderr2 = run_skill(case_path, out2, work2)
        same = (out1 / "result.json").read_bytes() == (out2 / "result.json").read_bytes() if (out1 / "result.json").exists() and (out2 / "result.json").exists() else False
        grade.check("deterministic_result", same,
                    "result.json differs between two identical runs")
        b = baseline(load_case(str(case_path)))
        if contract_fields(load_case(str(case_path)).contract)[0]:
            grade.check("baseline_contract_keys",
                        all(k in b for k in contract_fields(load_case(str(case_path)).contract)[0]),
                        "baseline is not contract-complete (expected)")
        failed = grade.failures()
        report.append({
            "case": name, "case_id": result.get("case_id"), "status": result.get("status"),
            "internal_status": result.get("internal_status"),
            "exit": code, "seconds": round(elapsed, 2),
            "checks": len(grade.checks), "failed": len(failed),
            "failures": failed,
            "baseline": {"answers": len(b["answers"]),
                         "status": b["status"],
                         "with_citations": sum(1 for a in b["answers"] if a["citations"])},
        })
        print(f"{name:16s} exit={code} status={result.get('status')} "
              f"checks={len(grade.checks)} failed={len(failed)}")
        for item in failed[:8]:
            print(f"  - {item['check']}: {item['detail'][:180]}")
    (ROOT / "validation" / "simulated-results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    total_checks = sum(item["checks"] for item in report)
    total_failed = sum(item["failed"] for item in report)
    lines = [
        "# Simulated evaluation — local adversarial suite",
        "",
        "This suite mimics the organizer's compact-contract checks on synthetic",
        "cases. It is not an official score and contains no official case answers.",
        "",
        f"- Cases: {len(report)}",
        f"- Checks: {total_checks}",
        f"- Failures: {total_failed}",
        "",
        "| case | status | checks | failures | key failures |",
        "|---|---:|---:|---:|---|",
    ]
    for item in report:
        keys = ", ".join(entry["check"] for entry in item["failures"][:4])
        lines.append(f"| {item['case']} | {item['status']} | {item['checks']} | "
                     f"{item['failed']} | {keys} |")
    lines.append("")
    for item in report:
        if not item["failures"]:
            continue
        lines.append(f"## {item['case']}")
        lines.append("")
        for entry in item["failures"]:
            lines.append(f"- `{entry['check']}`: {entry['detail']}")
        lines.append("")
    (ROOT / "validation" / "SIMULATED-EVAL.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"TOTAL checks={total_checks} failures={total_failed}")
    return 0 if total_failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
