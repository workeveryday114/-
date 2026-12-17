import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from run_case import main


class TestPlan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"
        self.case = {"case_id": "A", "materials": [
            {"name": "P1234_2023_v2.txt", "content": "data"},
            {"name": "P1234_2023_note.txt", "content": "说明\n当前使用 P1234_2023_v2.txt"}]}
        self.task = "按项目及年份归档。\n找出缺作者文件。\n确定当前稿。\n查找2023年资料。"
        (self.root / "task.md").write_text(self.task, encoding="utf8")
        self.plan = {"case_id": "A", "tasks": []}
        self.add("layout", 0, levels=["project", "year"])
        self.add("missing", 1, field="authors")

    def add(self, op, line, **args):
        self.plan["tasks"].append(dict(id=op, op=op, source="task.md",
                                       quote=self.task.splitlines()[line], **args))

    def run_cli(self, *flags, use_plan=True):
        for name, data in [("case", self.case), ("plan", self.plan)]:
            (self.root / (name + ".json")).write_text(json.dumps(data), encoding="utf8")
        argv = ["--case", str(self.root/"case.json"), "--out", str(self.out),
                "--work", str(self.root/"work")]
        if use_plan:
            argv.extend(["--plan", str(self.root/"plan.json")])
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            code = main(argv + list(flags))
        self.log = stream.getvalue()
        return code

    def result(self):
        return json.loads((self.out/"result.json").read_text())

    def test_layout_and_query(self):
        self.case["output_contract"] = {"missing": "array", "status": "string"}
        self.add("find", 3, field="year", value="2023")
        self.assertEqual(self.run_cli("--dry-run"), 0)
        preview = json.loads(self.log)
        self.assertEqual(preview["planned"], 2)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.run_cli(), 0, self.log)
        r = self.result()
        self.assertEqual(r["status"], "complete", r["task_results"])
        self.assertEqual(len(r["output_contract"]["missing"]), 2)
        self.assertEqual(len(r["task_results"]["find"]["matches"]), 2)
        self.assertTrue((self.out/"library/P1234/2023/P1234_2023_v2.txt").exists())
        self.assertEqual(self.run_cli("--verify-delivery"), 0, self.log)

    def test_require(self):
        self.task += "\n所有文件必须有作者。"
        (self.root/"task.md").write_text(self.task)
        self.add("require", 4, field="authors")
        self.case["output_contract"] = ["status"]
        self.run_cli()
        self.assertFalse(self.result()["task_results"]["require"]["ok"])
        self.assertEqual(self.result()["output_contract"]["status"], "partial")

    def test_existing_rules_win(self):
        self.case["policy"] = {"library": {"levels": ["category"]}}
        self.run_cli("--dry-run")
        self.assertTrue(json.loads(self.log)["layout_conflict"])
        self.run_cli()
        self.assertEqual(self.result()["status"], "partial")
        self.assertFalse(self.result()["task_results"]["layout"]["ok"])

    def test_current(self):
        self.add("current", 2, path="P1234_2023_v2.txt", note="P1234_2023_note.txt",
                 evidence="当前使用 P1234_2023_v2.txt")
        self.run_cli()
        hit = self.result()["task_results"]["current"]
        self.assertTrue(hit["ok"], hit)
        self.assertEqual(hit["matches"][0]["line"], 2)
        self.plan["tasks"][-1]["evidence"] = "不存在 P1234_2023_v2.txt"
        self.run_cli()
        self.assertFalse(self.result()["task_results"]["current"]["ok"])

    def test_invalid_quote(self):
        self.plan["tasks"][0]["quote"] = "编造"
        self.assertEqual(self.run_cli(), 2)
        self.assertFalse(self.out.exists())

    def test_no_plan(self):
        self.run_cli(use_plan=False)
        r = self.result()
        self.assertEqual(r["status"], "complete")
        self.assertTrue(any(u["kind"] == "task_plan_absent" for u in r["uncertainty"]))

    def test_unknown_and_duplicate(self):
        for key, value in [("op", "shell"), ("id", "layout"), ("field", "")]:
            orig = self.plan["tasks"][1][key]
            self.plan["tasks"][1][key] = value
            self.assertEqual(self.run_cli(), 2)
            self.plan["tasks"][1][key] = orig

    def test_replay(self):
        self.run_cli()
        r = self.result()
        r["task_results"]["missing"]["matches"] = []
        (self.out/"result.json").write_text(json.dumps(r))
        self.assertEqual(self.run_cli("--verify-delivery"), 1)

    def test_pending(self):
        self.add("pending", 2, reason="存在两份矛盾说明")
        self.run_cli()
        self.assertEqual(self.result()["status"], "partial")

    def review_case(self):
        self.case["output_contract"] = ["review", "status"]
        self.add("review", 2, verdict="supported", conclusion="当前稿为 v2",
                 citations=[{"path": "P1234_2023_note.txt", "line": 2,
                             "text": "当前使用 P1234_2023_v2.txt"}])

    def test_review_and_revision(self):
        self.review_case()
        self.plan["tasks"][-1]["citations"][0]["line"] = 1
        self.run_cli()
        self.assertEqual(self.result()["status"], "partial")
        self.plan["tasks"][-1]["citations"][0]["line"] = 2
        self.run_cli()
        self.assertEqual(self.result()["review"]["verdict"], "supported")
        self.assertEqual(self.result()["status"], "complete")
        self.assertEqual(self.run_cli("--verify-delivery"), 0, self.log)

    def test_review_without_source(self):
        self.review_case()
        self.plan["tasks"][-1]["citations"] = []
        self.assertEqual(self.run_cli(), 2)

    def test_unknown_is_answer(self):
        self.review_case()
        self.task += "\n能否确认作者？"
        (self.root/"task.md").write_text(self.task)
        self.plan["tasks"][-1].update(quote="能否确认作者？", verdict="insufficient",
                                     conclusion="只有稿件说明，缺署名。")
        self.run_cli()
        self.assertEqual(self.result()["status"], "complete")
        self.assertEqual(self.result()["review"]["verdict"], "insufficient")

    def test_top_and_contract_tampering(self):
        self.case["output_contract"] = ["current"]
        self.add("current", 2, path="P1234_2023_v2.txt", note="P1234_2023_note.txt",
                 evidence="当前使用 P1234_2023_v2.txt")
        self.run_cli()
        r = self.result()
        self.assertEqual(self.run_cli("--verify-delivery"), 0)
        for key in ("top", "contract", "both"):
            changed = json.loads(json.dumps(r))
            if key != "contract":
                changed["current"] = ["fake"]
            if key != "top":
                changed["output_contract"]["current"] = ["fake"]
            (self.out/"result.json").write_text(json.dumps(changed))
            self.assertEqual(self.run_cli("--verify-delivery"), 1, key)

    def test_table_tampering(self):
        self.review_case()
        self.run_cli()
        with (self.out/"version-relations.csv").open("a") as fp:
            fp.write("fake")
        self.assertEqual(self.run_cli("--verify-delivery"), 1)

    def test_final_not_ordered(self):
        self.case["materials"].extend([{"name":"P1234_2023_v1.txt","content":"draft"},
                                      {"name":"P1234_2023_final.txt","content":"withdrawn"}])
        self.run_cli()
        self.assertNotIn("_final.txt", (self.out/"version-relations.csv").read_text())

    def test_sqlite_recovery(self):
        import library_index
        self.task += "\n重建索引。\n旧名定位 P1234_2023_note.txt。"
        (self.root/"task.md").write_text(self.task)
        self.add("index",4)
        self.add("alias",5,value="P1234_2023_note.txt")
        self.add("query",3,field="year",value="2023")
        self.case["output_contract"]=["alias","query","index"]
        self.assertEqual(self.run_cli(),0,self.log)
        r=self.result()
        self.assertEqual(r["status"],"complete")
        self.assertEqual(len(r["query"]),2)
        self.assertEqual(r["alias"][0]["file"],"P1234_2023_note.txt")
        db=self.out/"library.sqlite"
        db.write_bytes(b"corrupt")
        self.assertEqual(self.run_cli("--verify-delivery"),1)
        self.assertEqual(self.run_cli(),0,self.log)
        self.assertEqual(self.run_cli("--verify-delivery"),0,self.log)

    def test_ambiguous_index_lookup(self):
        self.case.pop("materials")
        self.case["input_root"]="in"
        for name in ["A","B"]:
            (self.root/"in"/name).mkdir(parents=True)
            (self.root/"in"/name/"P1234_2023_doc.txt").write_text(name)
        self.task += "\n找 P1234_2023_doc.txt。"
        (self.root/"task.md").write_text(self.task)
        self.add("alias",4,value="P1234_2023_doc.txt")
        self.assertEqual(self.run_cli(),0)
        self.assertEqual(self.result()["status"],"partial")
        self.assertEqual(len(self.result()["task_results"]["alias"]["matches"]),2)

    def test_project_level_alias(self):
        self.plan["tasks"][0]["levels"][0]="project_id"
        self.assertEqual(self.run_cli(),0)
        self.assertEqual(self.result()["status"],"complete")
        self.assertTrue((self.out/"library/P1234/2023").is_dir())

    def test_wrong_line_hint_not_id(self):
        self.review_case()
        self.plan["tasks"][-1]["citations"][0]["line"]=11
        self.assertEqual(self.run_cli(),0)
        r=self.result()
        self.assertEqual(r["status"],"partial")
        self.assertIn("唯一命中第 2 行",r["status_reason"])
        self.assertNotIn("id 改为",r["status_reason"])

    def test_relocated_copy_checks_destination(self):
        import shutil
        self.assertEqual(self.run_cli(),0)
        original=self.out
        self.out=self.root/"relocated"
        shutil.copytree(original,self.out)
        self.assertEqual(self.run_cli("--verify-delivery"),0,self.log)
        dest=next((self.out/"library").rglob("*.txt"))
        dest.chmod(0o600)
        dest.write_text('different')
        self.assertEqual(self.run_cli("--verify-delivery"),1)
        self.assertIn("hash_match_all",self.log)
        self.out=original
        self.assertEqual(self.run_cli("--verify-delivery"),0)

    def test_full_manifest_when_inline_truncated(self):
        from unittest.mock import patch
        import run_case
        cap=run_case._cap
        with patch.object(run_case,'_cap',lambda rows, notes: cap(rows,notes,1)):
            self.assertEqual(self.run_cli(),0)
        self.assertEqual(len(self.result()['archive_manifest']),1)
        self.assertEqual(self.run_cli("--verify-delivery"),0,self.log)

    def test_resolve_unique_line(self):
        self.review_case()
        self.plan["tasks"][-1]["citations"][0]["line"]="auto"
        self.assertEqual(self.run_cli(),0)
        ref=self.result()["review"]["citations"][0]
        self.assertEqual((ref["line"],ref["method"]),(2,"unique_line"))
        self.assertEqual(self.run_cli("--verify-delivery"),0)

    def test_repeated_quote_requires_explicit_line(self):
        self.review_case()
        self.case["materials"][1]["content"]+="\n当前使用 P1234_2023_v2.txt"
        ref=self.plan["tasks"][-1]["citations"][0]
        ref["line"]="auto"
        self.assertEqual(self.run_cli(),0)
        self.assertEqual(self.result()["status"],"partial")
        ref["line"]=3
        self.assertEqual(self.run_cli(),0)
        self.assertEqual(self.result()["review"]["citations"][0]["line"],3)

    def test_auto_cannot_invent(self):
        self.review_case()
        self.plan["tasks"][-1]["citations"][0].update(line="auto",text="无此原文")
        self.assertEqual(self.run_cli(),0)
        self.assertEqual(self.result()["status"],"partial")

    def test_skeleton_requires_evidence(self):
        from plan_template import template
        self.plan=template(self.case,['catalog=index','approved=current','finding=review'])
        self.assertEqual([x["id"] for x in self.plan["tasks"]],["catalog","approved","finding"])
        self.assertEqual(self.run_cli(),2)
        with self.assertRaises(ValueError):
            template(self.case,['a=query','a=alias'])
        with self.assertRaises(ValueError):
            template(self.case,['a=shell'])

    def test_filled_skeleton(self):
        from plan_template import template
        self.plan=template(self.case,['folders=layout','absent=missing'])
        self.plan['tasks'][0].update(quote=self.task.splitlines()[0],levels=['project','year'])
        self.plan['tasks'][1].update(quote=self.task.splitlines()[1],field='authors')
        self.case['output_contract']=['absent','status']
        self.assertEqual(self.run_cli(),0)
        self.assertEqual(len(self.result()['absent']),2)
        self.assertEqual(self.run_cli('--verify-delivery'),0)

    def test_template_coverage(self):
        from plan_template import template
        with self.assertRaisesRegex(ValueError, "approved"):
            template(self.case, ["folders=layout"], required=["approved"])
        with self.assertRaisesRegex(ValueError, "layout"):
            template(self.case, ["where=lookup"], require_layout=True)
        with self.assertRaisesRegex(ValueError, "layout"):
            template(self.case, ["one=layout", "two=layout"])
        plan = template(self.case, ["a=layout", "b=current"], ["b"], True)
        self.assertEqual(len(plan["tasks"]), 2)
