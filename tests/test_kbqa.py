"""Offline regression tests for the source-linked KB QA Skill.

Run with:

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
TESTS = ROOT / "tests"
sys.path.insert(0, str(TESTS))

import fixtures  # noqa: E402


def run_case(case: Path, out: Path, work: Path, command: str = "run", extra: list[str] | None = None):
    args = [sys.executable, str(SCRIPTS / "run_case.py"), command,
            "--case", str(case), "--out", str(out), "--work", str(work)]
    if extra:
        args.extend(extra)
    completed = subprocess.run(args, capture_output=True, text=True, cwd=str(ROOT))
    return completed


class KbqaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="kbqa-tests-"))
        cls.case = fixtures.build_case(cls.tmp / "case")
        cls.out = cls.tmp / "out"
        cls.work = cls.tmp / "work"
        completed = run_case(cls.case, cls.out, cls.work)
        if completed.returncode not in (0, 1):
            raise AssertionError(f"run failed: {completed.stdout}\n{completed.stderr}")
        cls.result = json.loads((cls.out / "result.json").read_text(encoding="utf-8"))
        cls.audit = json.loads((cls.out / "audit.json").read_text(encoding="utf-8"))
        cls.library = json.loads((cls.out / "manifest.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        # Restore permissions so TemporaryDirectory can clean up.
        for path in (cls.tmp / "case" / "library").glob("*"):
            try:
                os.chmod(path, 0o644)
            except OSError:
                pass
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def answer(self, qid):
        return next(item for item in self.result["answers"] if item["question_id"] == qid)

    # ------------------------------------------------------------------

    def test_case_id_and_status(self):
        self.assertEqual(self.result["case_id"], "TEST-9DOC-001")
        self.assertIn(self.result.get("internal_status", self.result["status"]),
                      ("complete", "partial", "empty", "error"))
        self.assertIn(self.result["status"], ("success", "partial",
                                              "insufficient_input", "failed"))

    def test_contract_fields_present(self):
        for field in ("case_id", "status", "answers", "evidence", "inventory",
                      "documents", "metadata_fields", "directories", "duplicates",
                      "versions", "permissions", "search_log", "operations",
                      "failures", "uncertainty", "coverage", "quality_review"):
            self.assertIn(field, self.result, field)

    def test_audit_has_no_blocking(self):
        self.assertEqual(self.audit["blocking"], [], self.audit["blocking"])
        self.assertEqual(self.audit["recommended_status"],
                         self.result.get("internal_status", self.result["status"]))

    def test_six_dimensions(self):
        six = self.library["six_dimensions"]
        for name in ("file_types", "metadata_fields", "directory_hierarchy",
                     "duplicates", "version_differences", "permissions_sources"):
            self.assertTrue(six[name]["covered"], name)

    def test_inventory_hashes_and_unreadable(self):
        files = self.library["files"]
        readable = [item for item in files if item["readable"]]
        self.assertTrue(readable)
        for item in readable:
            self.assertRegex(item["sha256"] or "", r"^[0-9a-f]{64}$")
        locked = next((item for item in files if item["name"] == "locked_note.md"), None)
        self.assertIsNotNone(locked)
        if locked["role"] != "control":
            self.assertFalse(locked["readable"])

    def test_no_text_layer_reported(self):
        files = self.library["files"]
        blank = next((item for item in files if item["name"] == "blank_scan.pdf"), None)
        self.assertIsNotNone(blank)
        self.assertIn(blank.get("text_status"), ("no_text_layer", "ocr", "empty"))
        if blank.get("text_status") == "no_text_layer":
            self.assertTrue(blank.get("readable"))
            self.assertFalse(blank.get("text_available"))
        self.assertGreaterEqual(self.library["stats"]["no_text"], 1)

    def test_empty_directory_recorded(self):
        paths = [entry["path"] for entry in self.library["directories"]]
        self.assertTrue(any(path.endswith("empty_dir") for path in paths), paths)

    def test_duplicate_by_content_not_name(self):
        duplicates = self.result["duplicates"]
        self.assertTrue(duplicates, duplicates)
        names = set()
        for item in duplicates:
            names.add(Path(item["file"]).name)
            names.add(Path(item["duplicate_of"]).name)
        self.assertIn("02_proposal_v2.md", names)
        self.assertIn("proposal_copy_renamed.md", names)

    def test_version_chains(self):
        chains = self.result["versions"]
        self.assertGreaterEqual(len(chains), 2)

        def member_paths(chain):
            return [member.get("file") for member in chain.get("members", [])
                    if isinstance(member, dict)]

        proposal = next(chain for chain in chains
                        if any("02_proposal_v2.md" in (path or "")
                               for path in member_paths(chain)))
        self.assertTrue(str(proposal.get("current")).endswith("02_proposal_v2.md"))
        results = next(chain for chain in chains
                       if any("05_results_v2.md" in (path or "")
                              for path in member_paths(chain)))
        self.assertTrue(str(results.get("current")).endswith("05_results_v2.md"))

    def test_answer_q1(self):
        answer = self.answer("Q1")
        self.assertIn("60", answer["answer"])
        self.assertIn("v2", answer["answer"])
        self.assertNotIn("48", answer["answer"].replace("60", ""))

    def test_answer_abstains_honestly(self):
        answer = self.answer("Q10")
        self.assertEqual(answer["uncertainty"]["level"], "insufficient")
        self.assertTrue(answer["abstained"])
        self.assertFalse(answer["citations"])
        self.assertTrue(answer["uncertainty"]["missing"])
        self.assertIn("没有找到", answer["answer"])

    def test_negative_finding_is_not_abstention(self):
        answer = self.answer("Q3")
        self.assertEqual(answer["uncertainty"]["level"], "sufficient")
        self.assertIn("no 12-week", answer["answer"].lower())

    def test_permission_answer(self):
        answer = self.answer("Q4")
        self.assertEqual(answer["uncertainty"]["level"], "permission_limited")
        self.assertIn("embargo_note.md", answer["answer"])
        self.assertTrue(answer["citations"])

    def test_duplicate_answer(self):
        answer = self.answer("Q5")
        self.assertIn("SHA-256", answer["answer"])
        self.assertGreaterEqual(len(answer["citations"]), 2)

    def test_chinese_filename_and_question(self):
        answer = self.answer("Q11")
        self.assertIn("30", answer["answer"])
        paths = {record["path"] for record in answer["evidence"]}
        self.assertTrue(any("中文资料" in path for path in paths), paths)

    def test_office_and_pdf_extraction(self):
        q2 = self.answer("Q2")
        self.assertIn("randomized controlled trial", q2["answer"].lower())
        q6 = self.answer("Q6")
        self.assertIn("0.06", q6["answer"])

    def test_evidence_has_locators(self):
        self.assertTrue(self.result["evidence"])
        for record in self.result["evidence"]:
            self.assertTrue(record.get("path"))
            self.assertTrue(record.get("quote"))
            self.assertTrue(record.get("locator") is not None)

    def test_search_log_and_operations(self):
        self.assertTrue(self.result["search_log"])
        self.assertTrue(self.result["operations"])

    def test_index_and_report(self):
        index_lines = (self.out / "index.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertTrue(index_lines)
        report = (self.out / "qa-report.md").read_text(encoding="utf-8")
        self.assertIn("Evidence table", report)
        self.assertIn("[E", report)

    def test_prepare_and_finalize(self):
        prep_out = self.tmp / "prep-out"
        prep_work = self.tmp / "prep-work"
        prepared = run_case(self.case, prep_out, prep_work, "prepare")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        pack = (prep_work / "qa_pack.md").read_text(encoding="utf-8")
        self.assertIn("Q1", pack)
        self.assertIn("[E", pack)
        pool = json.loads((prep_work / "evidence_pool.json").read_text(encoding="utf-8"))
        first = next(item["evidence_id"] for item in pool if item.get("question_id") == "Q1")
        (prep_work / "answers.md").write_text(
            f"# Answers\n\n## Q1\nAnswer with evidence [{first}].\n", encoding="utf-8")
        final_out = self.tmp / "final-out"
        finalized = run_case(self.case, final_out, prep_work, "finalize")
        self.assertEqual(finalized.returncode, 0, finalized.stderr)
        result = json.loads((final_out / "result.json").read_text(encoding="utf-8"))
        answer = next(item for item in result["answers"] if item["question_id"] == "Q1")
        self.assertIn(f"[{first}]", answer["answer"])
        audit = json.loads((final_out / "audit.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["blocking"], [])

    def test_cross_document_conflict(self):
        root = self.tmp / "conflict"
        (root / "library").mkdir(parents=True)
        (root / "library" / "a.md").write_text(
            "# Site A\n\nThe primary outcome p = 0.04 in the intervention arm.\n",
            encoding="utf-8")
        (root / "library" / "b.md").write_text(
            "# Site B\n\nThe primary outcome p = 0.06 in the intervention arm.\n",
            encoding="utf-8")
        case = root / "case.json"
        case.write_text(json.dumps({
            "case_id": "CONFLICT-1", "library_root": "library",
            "questions": [{"id": "Q1",
                           "question": "What is the p-value for the primary outcome?"}],
        }), encoding="utf-8")
        out = self.tmp / "conflict-out"
        work = self.tmp / "conflict-work"
        completed = run_case(case, out, work)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        answer = result["answers"][0]
        self.assertEqual(answer["uncertainty"]["level"], "conflicting")
        self.assertTrue(answer["conflicts"])

    def test_compact_nine_key_contract(self):
        case_data = json.loads(self.case.read_text(encoding="utf-8"))
        case_data["case_id"] = "TEST-COMPACT-CONTRACT"
        case_data["output_contract"] = {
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
        # Keep library_root relative to the original fixture, outside generated outputs.
        compact_case = self.case.parent / "compact-case.json"
        compact_case.write_text(json.dumps(case_data, ensure_ascii=False), encoding="utf-8")
        out = self.tmp / "compact-out"
        work = self.tmp / "compact-work"
        completed = run_case(compact_case, out, work)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        for key in case_data["output_contract"]:
            self.assertIn(key, result)
        self.assertIn(result["status"],
                      ("success", "partial", "insufficient_input", "failed"))
        self.assertTrue(result["citations"])
        citation = result["citations"][0]
        for field in ("file", "quote", "quote_sha256"):
            self.assertIn(field, citation)
        self.assertTrue(result["index"])
        self.assertTrue(result["supporting_passages"])
        self.assertIsInstance(result["evidence_gaps"], list)
        self.assertIsInstance(result["conflicts"], list)
        self.assertIsInstance(result["duplicates"], list)
        self.assertEqual(result["contract_extras"]["unknown_fields"], [])

    def test_result_is_deterministic_and_relative(self):
        out_a = self.tmp / "det-a"
        work_a = self.tmp / "det-wa"
        out_b = self.tmp / "det-b"
        work_b = self.tmp / "det-wb"
        for out, work in ((out_a, work_a), (out_b, work_b)):
            completed = run_case(self.case, out, work)
            self.assertEqual(completed.returncode, 0, completed.stderr)
        raw_a = (out_a / "result.json").read_bytes()
        raw_b = (out_b / "result.json").read_bytes()
        self.assertEqual(raw_a, raw_b)
        text = raw_a.decode("utf-8")
        self.assertNotIn("/home/", text)
        self.assertNotIn("/tmp/", text)

    def test_symlink_is_not_followed(self):
        root = self.tmp / "symlink"
        (root / "library").mkdir(parents=True)
        outside = root / "outside.txt"
        outside.write_text("OUTSIDE_SECRET_SHOULD_NOT_BE_READ\n", encoding="utf-8")
        os.symlink(outside, root / "library" / "link.md")
        (root / "case.json").write_text(json.dumps({
            "case_id": "TEST-SYMLINK", "library_root": "library",
            "questions": [{"id": "q1", "question": "What is in link.md?"}],
            "output_contract": {"answers": "array", "citations": "array",
                                "index": "array", "status": "enum"},
        }), encoding="utf-8")
        out = self.tmp / "symlink-out"
        work = self.tmp / "symlink-work"
        completed = run_case(root / "case.json", out, work)
        self.assertIn(completed.returncode, (0, 1), completed.stderr)
        text = (out / "result.json").read_text(encoding="utf-8")
        self.assertNotIn("OUTSIDE_SECRET_SHOULD_NOT_BE_READ", text)
        result = json.loads(text)
        self.assertEqual(result["status"], "insufficient_input")
        self.assertTrue(any("link" in str(item.get("reason", "")).lower()
                            or "symlink" in str(item.get("file", "")).lower()
                            for item in result.get("skipped", [])))
        entry = next((item for item in result.get("index", []) if "link.md" in item.get("file", "")), None)
        self.assertIsNotNone(entry)
        self.assertIsNone(entry.get("sha256"))

    def test_no_documents_status(self):
        root = self.tmp / "nodocs"
        (root / "library").mkdir(parents=True)
        (root / "case.json").write_text(json.dumps({
            "case_id": "TEST-NODOCS", "library_root": "library",
            "questions": [{"id": "q1", "question": "What is X?"}],
        }), encoding="utf-8")
        out = self.tmp / "nodocs-out"
        work = self.tmp / "nodocs-work"
        completed = run_case(root / "case.json", out, work)
        self.assertEqual(completed.returncode, 1, completed.stderr)
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "insufficient_input")

    def test_file_type_and_directory_answers(self):
        root = self.tmp / "library-meta"
        (root / "library" / "sub").mkdir(parents=True)
        (root / "library" / "a.md").write_text("# A\n\nvalue one\n", encoding="utf-8")
        (root / "library" / "sub" / "b.csv").write_text("x,y\n1,2\n", encoding="utf-8")
        (root / "case.json").write_text(json.dumps({
            "case_id": "TEST-LIBMETA", "library_root": "library",
            "questions": [
                {"id": "q1", "question": "Which file types are in the library?"},
                {"id": "q2", "question": "What is the directory depth of the library?"},
            ],
            "output_contract": {"answers": "array", "citations": "array",
                                "status": "enum"},
        }), encoding="utf-8")
        out = self.tmp / "libmeta-out"
        work = self.tmp / "libmeta-work"
        completed = run_case(root / "case.json", out, work)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        answers = {item["question_id"]: item for item in result["answers"]}
        self.assertIn(".md", answers["q1"]["answer"])
        self.assertIn(".csv", answers["q1"]["answer"])
        self.assertNotEqual(answers["q2"]["uncertainty"]["level"], "insufficient")
        self.assertTrue(any(char.isdigit() for char in answers["q2"]["answer"]))

    def test_invalid_case_writes_failed(self):
        root = self.tmp / "invalid"
        root.mkdir()
        case = root / "case.json"
        case.write_text("{not valid", encoding="utf-8")
        out = self.tmp / "invalid-out"
        work = self.tmp / "invalid-work"
        completed = run_case(case, out, work)
        self.assertEqual(completed.returncode, 1)
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result.get("error"))

    def test_contract_field_list(self):
        case_data = json.loads(self.case.read_text(encoding="utf-8"))
        case_data["case_id"] = "TEST-CONTRACT-LIST"
        case_data["output_contract"] = ["case_id", "status", "answers", "evidence"]
        list_case = self.case.parent / "list-case.json"
        list_case.write_text(json.dumps(case_data, ensure_ascii=False), encoding="utf-8")
        out = self.tmp / "list-out"
        work = self.tmp / "list-work"
        completed = run_case(list_case, out, work)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        for field in ("case_id", "status", "answers", "evidence"):
            self.assertIn(field, result)


if __name__ == "__main__":
    unittest.main()
