#!/usr/bin/env python3
"""Source-linked KB QA Skill entry point.

Usage (inside the organizer sandbox):

    python3 scripts/run_case.py run --case /input/case.json \
        --out /app/output --work /app/work

Optional LLM improvement pass:

    python3 scripts/run_case.py prepare --case /input/case.json
    # read /app/work/qa_pack.md, write /app/work/answers.md
    python3 scripts/run_case.py finalize --case /input/case.json

The deterministic pass is complete on its own.  ``prepare``/``finalize`` only
allow the Harness model to improve the prose; every sentence must still cite an
existing evidence ID and pass the same audit.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

# Make sibling imports work both as `python3 scripts/run_case.py` and as a
# module imported from tests.
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from answer import (  # noqa: E402
    EvidencePool,
    _merge_search,
    _select_sentences,
    answer_all,
    detect_intent,
)
from casefile import CaseError, load_case  # noqa: E402
from common import (  # noqa: E402
    json_dumps,
    normalize_text,
    read_json,
    split_sentences,
    write_json,
    write_text,
)
from extract import extract_all  # noqa: E402
from index import build_index  # noqa: E402
from library import build_library  # noqa: E402
from render import SKILL_NAME, SKILL_VERSION, build_canonical, write_outputs  # noqa: E402
from validate import apply_status, audit_result  # noqa: E402

DEFAULT_CASE = "/input/case.json"
DEFAULT_OUT = "/app/output"
DEFAULT_WORK = "/app/work"


# ---------------------------------------------------------------------------
# Pipeline


def full_documents(library: dict) -> list[dict]:
    output = []
    text_map = library.get("document_text", {})
    for public in library.get("documents", []):
        doc = dict(public)
        payload = text_map.get(doc["doc_id"]) or {}
        doc["text"] = payload.get("text", "")
        doc["blocks"] = payload.get("blocks", [])
        output.append(doc)
    return output


def ingest(case):
    started = time.time()
    extractions = extract_all(case.material_files())
    library = build_library(case, extractions)
    documents = full_documents(library)
    index = build_index(documents)
    return {
        "started": started,
        "extractions": extractions,
        "library": library,
        "documents": documents,
        "index": index,
    }


def expand_evidence(case, library, documents, index, pool: EvidencePool,
                    per_question: int = 8) -> list[dict]:
    """Add candidate evidence beyond the baseline selection for the LLM pack.

    IDs are deterministic: the baseline rows are added first, then these
    candidates in question order.  ``finalize`` repeats the same sequence, so a
    citation written by the model resolves to the same source span.
    """
    added = []
    existing = {(record.get("doc_id"), record.get("quote_full")) for record in pool.records}
    docs = {doc["doc_id"]: doc for doc in documents}
    for question in case.questions:
        qid = question["question_id"]
        intent = detect_intent(question["question"])
        passages, _, _ = _merge_search(pool, question, index, documents, intent)
        selected, _ = _select_sentences(question["question"], index, passages, documents,
                                        max_evidence=per_question)
        count = 0
        for sentence in selected:
            doc = docs.get(sentence["doc_id"])
            if not doc:
                continue
            key = (doc["doc_id"], sentence["text"])
            if key in existing:
                continue
            existing.add(key)
            record = pool.add_text(doc, sentence, sentence["passage"], question_id=qid,
                                   confidence=min(0.85, 0.4 + sentence.get("score", 0) / 10))
            record["candidate_for"] = qid
            added.append(record)
            count += 1
            if count >= per_question:
                break
    return added


def pipeline(case, expand: bool = True) -> dict:
    state = ingest(case)
    answers_result = answer_all(case, state["library"], state["documents"], state["index"])
    pool = answers_result["pool"]
    if expand:
        expand_evidence(case, state["library"], state["documents"], state["index"], pool)
    state["answers_result"] = answers_result
    state["pool"] = pool
    state["seconds"] = time.time() - state["started"]
    return state


def canonical_from_state(case, state) -> dict:
    # Build the full canonical shape first so contract checks see every section;
    # then audit that shape and rebuild with the audit attached.
    empty_audit = {"blocking": [], "warnings": [], "checks": [], "ok": True,
                   "summary": {"blocking": 0, "warnings": 0, "checks": 0, "passed": 0}}
    provisional = build_canonical(case, state["library"], state["answers_result"],
                                  empty_audit, state["started"], state["seconds"])
    audit = audit_result(provisional, case, state["library"], state["documents"])
    canonical = build_canonical(case, state["library"], state["answers_result"], audit,
                                state["started"], state["seconds"])
    return canonical, audit


# ---------------------------------------------------------------------------
# Prepare / finalize


def qa_pack(case, state) -> str:
    library = state["library"]
    pool = state["pool"]
    by_question = defaultdict(list)
    for record in pool.records:
        by_question[record.get("question_id")].append(record)
    lines = [
        f"# QA pack — `{case.case_id}`",
        "",
        "This pack is generated from the real files.  Every `[E#]` below is a",
        "validated source span.  Write your answer to `/app/work/answers.md`",
        "using `## <question_id>` sections and cite the evidence ID after each",
        "factual sentence.  Do not add facts that are not in this pack.",
        "",
        "## Corpus summary",
        "",
        f"- Files: {library['stats']['files']} ({library['stats']['total_size']})",
        f"- Documents indexed: {library['stats']['documents']}",
        f"- Duplicate groups: {library['stats']['duplicate_groups']}",
        f"- Version chains: {library['stats']['version_chains']}",
        f"- Unreadable files: {library['stats']['unreadable']}",
        f"- File types: {json.dumps(library['six_dimensions']['file_types']['counts'], ensure_ascii=False)}",
        "",
    ]
    for question in case.questions:
        qid = question["question_id"]
        answer = next((item for item in state["answers_result"]["answers"]
                       if item["question_id"] == qid), None)
        lines.append(f"## {qid} · {question['question']}")
        lines.append("")
        lines.append(f"- Intent: `{detect_intent(question['question'])}`")
        if answer:
            lines.append(f"- Baseline uncertainty: `{(answer.get('uncertainty') or {}).get('level')}`")
            lines.append(f"- Baseline answer: {answer.get('answer_short') or answer.get('answer')}")
        lines.append("")
        lines.append("### Evidence candidates")
        lines.append("")
        records = by_question.get(qid, [])
        if not records:
            lines.append("_No evidence candidate was retrieved.  If the library truly has no support,_")
            lines.append("_say so explicitly and list what is missing; do not invent a citation._")
        for record in records[:18]:
            locator = record.get("locator") or {}
            location = ", ".join(
                f"{key}={locator[key]}" for key in
                ("page", "paragraph", "line_start", "sheet", "row", "slide", "section")
                if locator.get(key) not in (None, "")
            )
            lines.append(
                f"- **[{record['evidence_id']}]** `{record.get('path')}` "
                f"(version={record.get('version') or '—'}; {location or 'locator in JSON'})"
            )
            lines.append(f"  > {record.get('quote')}")
        lines.append("")
    lines.append("## Example of the expected answer file")
    lines.append("")
    lines.append("```markdown")
    lines.append("## Q1")
    lines.append("The current protocol uses 60 participants [E0003]. The earlier version used 48 [E0007].")
    lines.append("")
    lines.append("## Q2")
    lines.append("在本次检索范围内没有找到能支持该问题的依据。缺少：随访 12 周的记录 [no citation needed for an abstention].")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def answers_template(case) -> str:
    lines = ["# Answers", ""]
    for question in case.questions:
        lines.append(f"## {question['question_id']}")
        lines.append("")
        lines.append(f"<!-- {question['question']} -->")
        lines.append("")
    return "\n".join(lines) + "\n"


def parse_answers_markdown(text: str, case) -> dict[str, str]:
    sections: dict[str, str] = {}
    current = None
    buffer: list[str] = []
    known = {question["question_id"].casefold(): question["question_id"] for question in case.questions}
    for line in text.splitlines():
        heading = re.match(r"^\s*#{2,4}\s+(.+?)\s*$", line)
        if heading:
            if current is not None:
                sections[current] = "\n".join(buffer).strip()
            title = heading.group(1).strip()
            match = re.match(r"(?i)^(Q\d+)\b", title)
            qid = None
            if match:
                qid = match.group(1).upper()
            else:
                for key, value in known.items():
                    if key in title.casefold() or title.casefold() in key:
                        qid = value
                        break
            current = qid
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip()
    return sections


def merge_llm_answers(case, state, answers_text: str) -> dict:
    sections = parse_answers_markdown(answers_text, case)
    pool = state["pool"]
    baseline = {answer["question_id"]: answer for answer in state["answers_result"]["answers"]}
    merged = []
    warnings = []
    for question in case.questions:
        qid = question["question_id"]
        base = baseline.get(qid)
        section = sections.get(qid, "").strip()
        if not section:
            if base:
                merged.append(base)
            continue
        sentences = split_sentences(section)
        claims = []
        citations = []
        for sentence in sentences:
            markers = re.findall(r"\[(E\d{3,})\]", sentence["text"])
            clean_text = re.sub(r"\[(E\d{3,})\]", "", sentence["text"]).strip()
            valid = [marker for marker in markers if marker in pool.by_id]
            if not valid or not clean_text:
                continue
            # Keep one evidence row per sentence; the validator checks that no
            # single claim mixes versions.
            claim_id = pool.new_claim_id()
            for marker in valid:
                record = pool.by_id[marker]
                if claim_id not in record.setdefault("claim_ids", []):
                    record["claim_ids"].append(claim_id)
            claims.append({
                "claim_id": claim_id,
                "question_id": qid,
                "text": clean_text,
                "evidence_ids": valid,
                "support": "direct",
                "confidence": min(record.get("confidence", 0.7) for record in
                                  (pool.by_id[marker] for marker in valid)),
            })
            citations.extend(valid)
        if not claims:
            warnings.append({"question_id": qid, "issue": "no_valid_citation",
                             "action": "kept baseline answer"})
            if base:
                merged.append(base)
            continue
        # Preserve the model's wording but ensure every claim has a marker.
        answer_text = "\n".join(
            f"{claim['text']}{''.join(f'[{eid}]' for eid in claim['evidence_ids'])}"
            for claim in claims
        )
        level = (base or {}).get("uncertainty", {}).get("level", "sufficient")
        missing = (base or {}).get("uncertainty", {}).get("missing", [])
        # Only an explicit "not found" with no citation is an abstention.
        # "There is no 12-week follow-up" is a negative finding with evidence.
        abstained = False
        if re.search(r"(?i)知识库中(?:没有|未)找到|没有找到(?:能|任何)?(?:支持|依据)|"
                     r"insufficient evidence|no evidence", section) and not claims:
            level = "insufficient"
            abstained = True
            if not missing:
                missing = [{"kind": "model_abstention", "detail": "模型在答案中明确说明证据不足"}]
        if re.search(r"(?i)冲突|矛盾|conflict|disagree", section):
            level = "conflicting"
        evidence = [pool.by_id[eid] for eid in dict.fromkeys(citations) if eid in pool.by_id]
        merged.append({
            "question_id": qid,
            "question": question["question"],
            "intent": (base or {}).get("intent", "general"),
            "answer": answer_text,
            "answer_short": claims[0]["text"] if claims else "",
            "claims": claims,
            "citations": list(dict.fromkeys(citations)),
            "evidence": evidence,
            "uncertainty": {
                "level": level,
                "score": (base or {}).get("uncertainty", {}).get("score", 0.7),
                "reasons": (base or {}).get("uncertainty", {}).get("reasons", []),
                "missing": missing,
                "next_steps": (base or {}).get("uncertainty", {}).get("next_steps", []),
            },
            "conflicts": (base or {}).get("conflicts", []),
            "coverage": (base or {}).get("coverage", {}),
            "abstained": abstained,
            "historical_evidence": (base or {}).get("historical_evidence", []),
        })
    # Keep evidence referenced by the merged answers only.
    referenced = {eid for answer in merged for eid in answer.get("citations", [])}
    evidence = [record for record in pool.records if record.get("evidence_id") in referenced]
    for record in evidence:
        record["claim_ids"] = sorted(set(record.get("claim_ids", [])))
    return {"answers": merged, "evidence": evidence, "warnings": warnings}


# ---------------------------------------------------------------------------
# Commands


def cmd_run(args) -> int:
    case = load_case(args.case)
    state = pipeline(case, expand=args.expand)
    canonical, audit = canonical_from_state(case, state)
    work = Path(args.work)
    out = Path(args.out)
    case.dump_debug(work / "case-debug.json")
    write_json(work / "index-meta.json", state["index"].metadata())
    result = write_outputs(case, canonical, work, out, full_library=state["library"])
    if not args.quiet:
        print(json.dumps({
            "status": canonical.get("status"),
            "case_id": canonical.get("case_id"),
            "answers": len(canonical.get("answers", [])),
            "evidence": len(canonical.get("evidence", [])),
            "files": canonical.get("library", {}).get("stats", {}).get("files"),
            "duplicate_groups": len(canonical.get("duplicates", [])),
            "version_chains": len(canonical.get("versions", [])),
            "blocking": len(audit.get("blocking", [])),
            "warnings": len(audit.get("warnings", [])),
            "out": str(out),
            "work": str(work),
            "files_written": result["files"],
        }, ensure_ascii=False, indent=2))
    return 0 if canonical.get("status") in ("complete", "partial") else 1


def cmd_prepare(args) -> int:
    case = load_case(args.case)
    state = pipeline(case, expand=True)
    canonical, audit = canonical_from_state(case, state)
    work = Path(args.work)
    out = Path(args.out)
    write_outputs(case, canonical, work, out, full_library=state["library"])
    write_json(work / "evidence_pool.json", state["pool"].records)
    write_text(work / "qa_pack.md", qa_pack(case, state))
    write_text(work / "answers-template.md", answers_template(case))
    if not args.quiet:
        print(json.dumps({
            "status": "prepared",
            "case_id": case.case_id,
            "questions": len(case.questions),
            "evidence_pool": len(state["pool"].records),
            "qa_pack": str(work / "qa_pack.md"),
            "answers_template": str(work / "answers-template.md"),
            "next": "read qa_pack.md, write answers.md, run: kbqa.py finalize",
        }, ensure_ascii=False, indent=2))
    return 0


def cmd_finalize(args) -> int:
    case = load_case(args.case)
    answers_path = Path(args.answers or (Path(args.work) / "answers.md"))
    if not answers_path.is_file():
        print(f"answers file not found: {answers_path}; writing baseline result", file=sys.stderr)
        return cmd_run(args)
    state = pipeline(case, expand=True)
    merged = merge_llm_answers(case, state, answers_path.read_text(encoding="utf-8", errors="replace"))
    state["answers_result"]["answers"] = merged["answers"]
    state["answers_result"]["evidence"] = merged["evidence"]
    canonical, audit = canonical_from_state(case, state)
    canonical["llm_review"] = {
        "used": True,
        "answers_file": str(answers_path),
        "warnings": merged.get("warnings", []),
        "note": "model prose merged only where every claim cites a validated evidence ID",
    }
    work = Path(args.work)
    out = Path(args.out)
    result = write_outputs(case, canonical, work, out, full_library=state["library"])
    if not args.quiet:
        print(json.dumps({
            "status": canonical.get("status"),
            "case_id": canonical.get("case_id"),
            "answers": len(canonical.get("answers", [])),
            "llm_warnings": merged.get("warnings", []),
            "blocking": len(audit.get("blocking", [])),
            "out": str(out),
            "files_written": result["files"],
        }, ensure_ascii=False, indent=2))
    return 0 if canonical.get("status") in ("complete", "partial") else 1


def cmd_audit(args) -> int:
    case = load_case(args.case)
    state = pipeline(case, expand=False)
    canonical, audit = canonical_from_state(case, state)
    if args.out and Path(args.out).is_dir():
        write_json(Path(args.out) / "audit.json", audit)
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0 if audit.get("ok") else 1


def cmd_demo(args) -> int:
    demo_case = Path(args.case or (SCRIPT_DIR.parent / "examples" / "case.json"))
    args.case = str(demo_case)
    args.out = args.out or str(SCRIPT_DIR.parent / "examples" / "output")
    args.work = args.work or str(SCRIPT_DIR.parent / "examples" / "work")
    args.expand = True
    return cmd_run(args)


def cmd_ask(args) -> int:
    case = load_case(args.case)
    case.questions = [{
        "question_id": "Q1",
        "question": args.question,
        "answer_type": "",
        "scope": None,
        "must_cite": True,
        "pointer": "/cli",
        "raw": {},
    }]
    state = pipeline(case, expand=False)
    canonical, audit = canonical_from_state(case, state)
    answer = canonical["answers"][0] if canonical.get("answers") else {}
    print(json.dumps({
        "question": args.question,
        "answer": answer.get("answer"),
        "citations": answer.get("citations"),
        "uncertainty": answer.get("uncertainty"),
    }, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Source-linked question answering over a research library",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="command")
    common = {
        "--case": {"default": DEFAULT_CASE, "help": "path to case.json"},
        "--out": {"default": DEFAULT_OUT, "help": "output directory"},
        "--work": {"default": DEFAULT_WORK, "help": "work directory"},
    }
    for name, help_text in (("run", "ingest, answer, audit and write result"),
                            ("prepare", "run baseline and write the LLM QA pack"),
                            ("finalize", "merge answers.md and re-audit"),
                            ("audit", "run and print only the audit")):
        command = sub.add_parser(name, help=help_text)
        for flag, settings in common.items():
            command.add_argument(flag, **settings)
        command.add_argument("--quiet", action="store_true")
        command.add_argument("--expand", action="store_true", default=True,
                             help="add candidate evidence for the LLM pack")
    finalize = sub.choices["finalize"]
    finalize.add_argument("--answers", default=None, help="answers.md path")
    audit = sub.choices["audit"]
    audit.add_argument("--json", action="store_true")
    demo = sub.add_parser("demo", help="run the bundled example")
    demo.add_argument("--case", default=None)
    demo.add_argument("--out", default=None)
    demo.add_argument("--work", default=None)
    demo.add_argument("--quiet", action="store_true")
    ask = sub.add_parser("ask", help="answer one ad-hoc question")
    ask.add_argument("--case", default=DEFAULT_CASE)
    ask.add_argument("--out", default=DEFAULT_OUT)
    ask.add_argument("--work", default=DEFAULT_WORK)
    ask.add_argument("--question", required=True)
    ask.add_argument("--quiet", action="store_true")
    return parser


def write_error(out: str, case_path: str, exc: Exception) -> None:
    target = Path(out)
    target.mkdir(parents=True, exist_ok=True)
    case_id = Path(case_path).parent.name or "unknown"
    payload = {
        "schema_version": "source-linked-kb-qa/v1",
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
        "case_id": case_id,
        "status": "failed",
        "internal_status": "error",
        "error": f"{type(exc).__name__}: {exc}",
        "error_stage": "case_load_or_pipeline",
        "answers": [],
        "evidence": [],
        "quality_review": {
            "blocking": [{"code": "case_error", "detail": str(exc)}],
            "warnings": [],
            "checks": [],
            "ok": False,
            "recommended_status": "error",
        },
        "status_reason": "case could not be read or processed",
        "process": {"model_requests": 0, "network_requests": 0,
                    "note": "error result written before any answer was produced"},
    }
    write_json(target / "result.json", payload)
    write_json(target / "error.json", payload)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    try:
        if args.command == "run":
            return cmd_run(args)
        if args.command == "prepare":
            return cmd_prepare(args)
        if args.command == "finalize":
            return cmd_finalize(args)
        if args.command == "audit":
            return cmd_audit(args)
        if args.command == "demo":
            return cmd_demo(args)
        if args.command == "ask":
            return cmd_ask(args)
    except CaseError as exc:
        write_error(getattr(args, "out", DEFAULT_OUT), getattr(args, "case", DEFAULT_CASE), exc)
        print(f"case error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # keep an honest error result for the evaluator
        write_error(getattr(args, "out", DEFAULT_OUT), getattr(args, "case", DEFAULT_CASE), exc)
        print(f"run error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
