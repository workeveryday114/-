import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE.parent / "examples"))

import library_index
import run_case
from make_demo_case import docx_bytes, pdf_bytes, xlsx_bytes


def write(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode) as handle:
        handle.write(data)


def quiet(argv):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return run_case.main(argv)


class TestContent(unittest.TestCase):
    def build(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        inbox = root / "inbox"
        write(inbox / "a.txt", "alpha beta 正文关键词\n")
        write(inbox / "b.docx", docx_bytes("标题", "作者", "2023-01-01T00:00:00Z",
                                           "报告正文 UNIQUEWORD"))
        write(inbox / "c.xlsx", xlsx_bytes([["列", "值"], ["X1", "CELLVALUE"]]))
        write(inbox / "d.pdf", pdf_bytes("Paper Title", "Author", "2023"))
        case = {
            "case_id": "content",
            "input_root": "inbox",
            "searches": ["UNIQUEWORD", "正文关键词", "不存在的词"],
            "output_contract": ["status", "searches"],
        }
        case_path = root / "case.json"
        case_path.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
        out = root / "out"
        work = root / "work"
        code = quiet(["--case", str(case_path), "--out", str(out), "--work", str(work)])
        self.assertEqual(code, 0)
        return root, out, work, json.loads((out / "result.json").read_text())

    def test_extract_docx_xlsx_pdf_and_search(self):
        _, out, _, result = self.build()
        self.assertTrue((out / "library.sqlite").is_file())
        self.assertGreaterEqual(result["content"]["stats"]["extracted"], 2)
        hits = library_index.search_content(str(out), "UNIQUEWORD")
        self.assertTrue(any(hit["source"] == "b.docx" for hit in hits), hits)
        hits = library_index.search_content(str(out), "正文关键词")
        self.assertTrue(any(hit["source"] == "a.txt" for hit in hits), hits)
        hits = library_index.search_content(str(out), "CELLVALUE")
        self.assertTrue(any(hit["source"] == "c.xlsx" for hit in hits), hits)
        if shutil.which("pdftotext"):
            hits = library_index.search_content(str(out), "Synthetic demo PDF")
            self.assertTrue(any(hit["source"] == "d.pdf" for hit in hits), hits)

    def test_auto_queries_from_case(self):
        _, _, _, result = self.build()
        queries = {item["query"]: item for item in result["auto_queries"]}
        self.assertEqual(queries["UNIQUEWORD"]["count"], 1)
        self.assertEqual(queries["正文关键词"]["count"], 1)
        self.assertEqual(queries["不存在的词"]["count"], 0)
        self.assertTrue(any(item["kind"] == "auto_query_no_hit"
                            for item in result["uncertainty"]))

    def test_search_plan_op(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        write(root / "inbox" / "b.docx",
              docx_bytes("标题", "作者", "2023-01-01T00:00:00Z", "正文 PLANTOKEN"))
        (root / "task.md").write_text("检索正文中的 PLANTOKEN。\n", encoding="utf-8")
        (root / "case.json").write_text(json.dumps({
            "case_id": "search-plan", "input_root": "inbox",
            "output_contract": ["search", "status"]}, ensure_ascii=False),
            encoding="utf-8")
        (root / "plan.json").write_text(json.dumps({
            "case_id": "search-plan",
            "tasks": [{"id": "search", "op": "search", "source": "task.md",
                       "quote": "检索正文中的 PLANTOKEN。",
                       "value": "PLANTOKEN"}]}, ensure_ascii=False),
            encoding="utf-8")
        out = root / "out"
        code = quiet(["--case", str(root / "case.json"), "--plan",
                      str(root / "plan.json"), "--out", str(out),
                      "--work", str(root / "work")])
        self.assertEqual(code, 0)
        result = json.loads((out / "result.json").read_text())
        self.assertTrue(result["task_results"]["search"]["ok"])
        self.assertEqual(result["task_results"]["search"]["matches"][0]["source"],
                         "b.docx")

    def test_early_placeholder_has_contract_keys(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        case = {"case_id": "early", "output_contract": {"a": "string", "b": "array"}}
        path = run_case._early_result(case, "early", str(root), {"source": "test"},
                                      "hash", "run")
        self.assertTrue(path and os.path.isfile(path))
        data = json.loads(Path(path).read_text())
        self.assertEqual(data["status"], "partial")
        self.assertEqual(set(data["output_contract"]), {"a", "b"})
        self.assertTrue(all(value is None for value in data["output_contract"].values()))


    def test_nine_document_task_profile(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        inbox = root / "inbox"
        write(inbox / "P1234_2023_v1.txt", "draft alpha\n")
        write(inbox / "P1234_2023_v2.txt", "final alpha current\n")
        write(inbox / "P1234_2023_final.txt", "withdrawn alpha\n")
        write(inbox / "交接说明.md", "final 是旧稿。\n当前使用 P1234_2023_v2.txt。\n")
        write(inbox / "paper.pdf", pdf_bytes("Alpha Spectrum", "Zhang", "2023"))
        write(inbox / "paper.docx", docx_bytes("Alpha Spectrum", "Zhang",
                                              "2023-01-01T00:00:00Z", "alpha evidence"))
        write(inbox / "paper_copy.pdf", pdf_bytes("Alpha Spectrum", "Zhang", "2023"))
        write(inbox / "metadata.csv", "文件名,项目编号,年份\nP1234_2023_v1.txt,P1234,2023\n")
        write(inbox / "data.csv", "year,value\n2023,1\n")
        (root / "task.md").write_text("确认当前稿。\n检索 alpha 的正文。\n",
                                      encoding="utf-8")
        (root / "case.json").write_text(json.dumps({
            "case_id": "nine", "input_root": "inbox", "searches": ["alpha"],
            "output_contract": ["status", "current_version"]},
            ensure_ascii=False), encoding="utf-8")
        out = root / "out"
        self.assertEqual(quiet(["--case", str(root / "case.json"), "--out",
                                str(out), "--work", str(root / "work")]), 0)
        result = json.loads((out / "result.json").read_text())
        self.assertEqual(result["content"]["stats"]["extracted"], 9)
        self.assertEqual(result["current_version"]["path"], "P1234_2023_v2.txt")
        self.assertTrue(result["auto_queries"][0]["hits"])
        self.assertTrue(any(group["basis"] == "same_sha256"
                            for group in result["alias_groups"]))
        self.assertTrue(any(item["kind"] == "task_plan_absent"
                            for item in result["uncertainty"]))


if __name__ == "__main__":
    unittest.main()
