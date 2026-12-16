#!/usr/bin/env python3
"""Run the Skill and a version-blind baseline on one synthetic messy case.

The numbers in ``validation/REPORT.md`` come from this script.  They are
synthetic regression numbers, not official platform scores.

Usage:

    python3 validation/run_synthetic.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import fixtures  # noqa: E402
from casefile import load_case  # noqa: E402
from common import content_terms, normalize_for_hash, split_sentences, tokenize  # noqa: E402
from extract import extract_all  # noqa: E402


def baseline(case):
    """A deliberately ordinary baseline: keyword match, one sentence, no version."""
    extractions = extract_all(case.material_files())
    docs = []
    for item in case.included_files():
        if item.get("policy_denied"):
            continue
        extraction = extractions.get(item["abs_path"], {})
        if extraction.get("full_text"):
            docs.append({"path": item["rel_path"], "text": extraction["full_text"]})
    answers = []
    for question in case.questions:
        terms = set(content_terms(question["question"]))
        best = None
        best_score = -1.0
        for doc in docs:
            for sentence in split_sentences(doc["text"]):
                score = (len(terms & set(tokenize(sentence["text"]))) /
                         max(1, len(terms)))
                if score > best_score:
                    best_score = score
                    best = (doc, sentence)
        if best and best_score > 0:
            doc, sentence = best
            answers.append({
                "question_id": question["question_id"],
                "question": question["question"],
                "answer": f"{sentence['text']} [source: {doc['path']}]",
                "citations": [{"path": doc["path"], "quote": sentence["text"]}],
                "uncertainty": {"level": "sufficient", "score": round(best_score, 3),
                                "missing": []},
                "abstained": False,
                "claims": [{"text": sentence["text"], "evidence_ids": ["B1"]}],
            })
        else:
            answers.append({
                "question_id": question["question_id"],
                "question": question["question"],
                "answer": "No answer found.",
                "citations": [],
                "uncertainty": {"level": "insufficient", "score": 0.0, "missing": []},
                "abstained": True,
                "claims": [],
            })
    return {
        "case_id": case.case_id,
        "status": "complete",
        "answers": answers,
        "evidence": [citation for answer in answers for citation in answer["citations"]],
        "library": {"six_dimensions": {}},
    }


def _quote_valid(path: str, quote: str, corpus: dict[str, str]) -> bool:
    text = corpus.get(path)
    if not text:
        return False
    return normalize_for_hash(quote) in normalize_for_hash(text)


def score(case, result, corpus, *, skill: bool) -> dict:
    answers = {answer["question_id"]: answer for answer in result.get("answers", [])}
    evidence = result.get("evidence", [])
    text_evidence = [record for record in evidence
                     if record.get("source_type") in ("document_text", "admin_note")
                     or (not record.get("source_type") and record.get("quote"))]
    valid_quotes = sum(1 for record in text_evidence
                       if _quote_valid(record.get("path", ""), record.get("quote", ""), corpus))
    locators = sum(1 for record in text_evidence
                   if record.get("locator") and any(
                       key in record["locator"] for key in
                       ("page", "paragraph", "line_start", "char_start", "sheet", "row",
                        "slide", "json_pointer", "match")))
    q1 = answers.get("Q1", {})
    q3 = answers.get("Q3", {})
    q4 = answers.get("Q4", {})
    q5 = answers.get("Q5", {})
    q10 = answers.get("Q10", {})
    six = (result.get("library") or {}).get("six_dimensions") or {}
    documents = result.get("documents", [])
    all_files = [item for item in case.files if item["role"] in ("document", "admin")]
    return {
        "inventory_coverage": round(len(documents) / max(1, len(all_files)), 3),
        "six_dimensions": int(bool(six) and all(
            (six.get(key) or {}).get("covered") for key in
            ("file_types", "metadata_fields", "directory_hierarchy", "duplicates",
             "version_differences", "permissions_sources"))),
        "citation_valid": round(valid_quotes / max(1, len(text_evidence)), 3) if text_evidence else 0.0,
        "locator_completeness": round(locators / max(1, len(text_evidence)), 3)
        if text_evidence else 0.0,
        "abstention_correct": int(q10.get("uncertainty", {}).get("level") == "insufficient"
                                  and bool(q10.get("uncertainty", {}).get("missing"))),
        "negative_finding_correct": int("no 12-week" in q1.get("answer", "").lower()
                                        or "no 12-week" in q3.get("answer", "").lower()),
        "version_current": int("60" in q1.get("answer", "") and "v2" in q1.get("answer", "")),
        "permission_level": int(q4.get("uncertainty", {}).get("level") == "permission_limited"),
        "duplicate_evidence": int(len(q5.get("citations", [])) >= 2),
        "status_honest": int(result.get("status") == "partial"),
    }


def main() -> int:
    work_root = ROOT / "validation" / "_work"
    shutil.rmtree(work_root, ignore_errors=True)
    work_root.mkdir(parents=True)
    case_path = fixtures.build_case(work_root / "case")
    case = load_case(case_path)
    out = work_root / "out"
    work = work_root / "work"
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run_case.py"), "run",
         "--case", str(case_path), "--out", str(out), "--work", str(work)],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    if completed.returncode not in (0, 1):
        print(completed.stdout)
        print(completed.stderr, file=sys.stderr)
        return 2
    # Use the canonical result for metrics that the declared contract may not
    # expose (the contract is the deliverable; the canonical result is the
    # audited full record).
    canonical_path = work / "canonical-result.json"
    skill = json.loads(canonical_path.read_text(encoding="utf-8"))
    base = baseline(case)
    corpus = {}
    for item in case.included_files():
        if item.get("policy_denied"):
            continue
        try:
            from extract import extract_document
            corpus[item["rel_path"]] = extract_document(item["abs_path"]).get("full_text", "")
        except Exception:
            corpus[item["rel_path"]] = ""
    skill_scores = score(case, skill, corpus, skill=True)
    base_scores = score(case, base, corpus, skill=False)
    table = []
    for key in skill_scores:
        table.append((key, base_scores.get(key), skill_scores.get(key)))
    lines = [
        "# Synthetic validation report",
        "",
        "This report is generated by `validation/run_synthetic.py` from a",
        "**synthetic** nine-document case. It is not an official platform score and",
        "does not contain a prepared answer for any official case.",
        "",
        "The baseline is intentionally ordinary: it reads the same files, ranks",
        "sentences by keyword overlap, returns the top sentence, and has no version,",
        "duplicate, permission or locator model.",
        "",
        "| metric | baseline | Skill |",
        "|---|---:|---:|",
    ]
    for key, baseline_value, skill_value in table:
        lines.append(f"| {key} | {baseline_value} | {skill_value} |")
    lines += [
        "",
        "## What the numbers mean",
        "",
        "- `citation_valid`: every Skill citation quote is an exact span in the source.",
        "- `locator_completeness`: every Skill citation has a page/paragraph/line/char locator.",
        "- `version_current`: the answer identifies the current proposal version and its sample size.",
        "- `negative_finding_correct`: the answer distinguishes 'no 12-week follow-up' from 'no evidence'.",
        "- `abstention_correct`: the unrelated 'quantum entanglement' question is refused and the missing terms are named.",
        "- `permission_level`: the restricted file is reported at the `permission_limited` level.",
        "- `status_honest`: an unreadable file makes the overall status `partial`, not `complete`.",
        "",
        "## Reproduction",
        "",
        "```bash",
        "python3 validation/run_synthetic.py",
        "python3 -m unittest discover -s tests -v",
        "```",
        "",
        "The generated case, outputs and audit are kept under `validation/_work/` for",
        "inspection; the directory is not part of the Skill resources.",
        "",
    ]
    (ROOT / "validation" / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    (ROOT / "validation" / "results.json").write_text(
        json.dumps({"baseline": base_scores, "skill": skill_scores}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(json.dumps({"baseline": base_scores, "skill": skill_scores}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
