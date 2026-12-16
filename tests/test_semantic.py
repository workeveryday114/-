"""Semantic regression on public synthetic data. No official answers."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_case import load_case, pipeline, merge_llm_answers, canonical_from_state


class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.case = load_case(str(ROOT / "examples/case.json"))
        self.case.questions.extend([
            {"question_id": "an", "question": "实际纳入分析的被试人数是多少？"},
            {"question_id": "en", "question": "How many participants were enrolled?"},
            {"question_id": "old", "question": "What was the primary outcome p-value in results v1?"},
            {"question_id": "cn", "question": "主要结局的p值是多少？"},
        ])
        self.state = pipeline(self.case)
        self.a = {a["question_id"]: a for a in self.state["answers_result"]["answers"]}

    def test_current(self):
        for key in ("Q6", "cn"):
            a = self.a[key]
            self.assertEqual(a["uncertainty"]["level"], "sufficient")
            self.assertIn("0.06", a["answer"])
            self.assertNotIn("0.04", a["answer"])
            self.assertFalse(a["conflicts"])

    def test_historical(self):
        self.assertIn("0.04", self.a["old"]["answer"])
        self.assertNotIn("0.06", self.a["old"]["answer"])

    def test_diff(self):
        text = self.a["Q8"]["answer"]
        self.assertNotIn("proposal", text)
        for fact in ("0.04", "0.06", "24 minutes", "19 minutes", "Lin Chen", "2.1", "1.7"):
            self.assertIn(fact, text)

    def test_policy(self):
        text = self.a["Q4"]["answer"]
        self.assertEqual(text.count("2027-01-31"), 1)
        self.assertEqual(text.count("project owner"), 1)
        self.assertIn("文件系统", text)

    def test_denominators(self):
        self.assertIn("54", self.a["an"]["answer_short"])
        self.assertIn("60", self.a["en"]["answer_short"])

    def test_invalid_edits(self):
        eid = self.a["Q6"]["citations"][0]
        for edit in (f"p = 0.77 [{eid}]", f"p = 0.06 [{eid}]\nUncited",
                     f"wrong [{self.a['Q1']['citations'][0]}]", f"wrong [{eid}][E99999]"):
            merged = merge_llm_answers(self.case, self.state, "## Q6\n" + edit)
            self.assertTrue(merged["warnings"], edit)
            self.assertEqual(merged["answers"][5]["answer"], self.a["Q6"]["answer"])

    def test_good_edit(self):
        eid = self.a["Q6"]["citations"][0]
        merged = merge_llm_answers(self.case, self.state, f"## Q6\n主要结局 p = 0.06 [{eid}]")
        self.assertIn("主要结局", merged["answers"][5]["answer"])
        self.assertFalse(merged["warnings"])


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "case.json"
        self.lib = self.path.parent / "library"
        self.lib.mkdir()

    def run_fixture(self, **kwargs):
        data = dict(case_id="sandbox", library_root="library",
                    questions=["What is the primary outcome p-value?"])
        self.path.write_text(json.dumps({**data, **kwargs}))
        case = load_case(str(self.path))
        return pipeline(case)

    def test_planned_versus_actual(self):
        (self.lib / "notes.md").write_text("We proposed recruiting 250 volunteers. We actually enrolled 91 readers.")
        qs = ["最初计划招募多少人？", "How many people actually took part?"]
        a,b = self.run_fixture(questions=qs)["answers_result"]["answers"]
        self.assertIn("250", a["answer"])
        self.assertNotIn("91", a["answer"])
        self.assertIn("91", b["answer"])
        self.assertNotIn("250", b["answer"])

    def test_missing_recruitment(self):
        (self.lib / "paper.md").write_text("拟招募 135 名被试。实际未招募 135 名被试。")
        a = self.run_fixture(questions=["实际招募了多少人？"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_missing_planned_count(self):
        (self.lib / "paper.md").write_text("We actually enrolled 36 volunteers. We planned 8 weeks of visits.")
        a = self.run_fixture(questions=["What was the planned sample size?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_planned_staff_not_participants(self):
        (self.lib / "paper.md").write_text("计划聘请 8 名工作人员。计划招募 120 名学生。")
        a = self.run_fixture(questions=["计划招募多少人？"])["answers_result"]["answers"][0]
        self.assertIn("120", a["answer"])
        self.assertNotIn("8", a["answer"])

    def test_written_chinese_headcounts(self):
        (self.lib / "notes.md").write_text("拟招募一百二十名学生。实际招募了八十五名学生。")
        a,b = self.run_fixture(questions=["原本计划招募多少人？", "实际招募了多少人？"])["answers_result"]["answers"]
        self.assertIn("一百二十", a["answer"])
        self.assertIn("八十五", b["answer"])

    def test_enrollment_does_not_imply_recruited_count(self):
        (self.lib / "notes.md").write_text("We actually enrolled 56 adults.")
        a = self.run_fixture(questions=["How many people were actually recruited?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_restricted_content(self):
        (self.lib / "report.md").write_text("SecretData. Primary outcome p = 0.91.")
        (self.lib / "open.md").write_text("Primary outcome p = 0.13.")
        s = self.run_fixture(permissions={"report.md": "restricted"})
        self.assertNotIn("SecretData", str(s["library"]))
        self.assertNotIn("0.91", str(s["pool"].records))
        self.assertIn("0.13", s["answers_result"]["answers"][0]["answer"])
        self.assertNotIn(str(self.lib / "report.md"), s["extractions"])

    def test_alias_reindex(self):
        from render import _write_index
        (self.lib / "new.md").write_text("Primary outcome p = 0.13.")
        s = self.run_fixture(documents=[{"path": "old.md"}], aliases={"old.md": "new.md"})
        _write_index(self.path.parent / "idx", s["library"])
        row = json.loads((self.path.parent / "idx").read_text().splitlines()[0])
        self.assertIn("old.md", row["recovered_from"])
        self.assertEqual(s["library"]["recovery"][0]["method"], "explicit_alias")
        self.assertFalse((self.lib / "old.md").exists())

    def test_hash_recovery(self):
        import hashlib
        data = b"Primary outcome p = 0.13."
        (self.lib / "renamed.md").write_bytes(data)
        s = self.run_fixture(documents=[{"path": "missing.md", "sha256": hashlib.sha256(data).hexdigest()}])
        self.assertEqual(s["library"]["recovery"][0]["method"], "declared_sha256")

    def test_ambiguous(self):
        for folder in ("a", "b"):
            (self.lib / folder).mkdir()
            (self.lib / folder / "lost.md").write_text(folder)
        s = self.run_fixture(documents=[{"path":"old/lost.md"}])
        self.assertFalse(s["library"]["recovery"][0]["recovered"])

    def test_wrong_hash(self):
        (self.lib / "same.md").write_text("not the expected file")
        s = self.run_fixture(documents=[{"path":"old/same.md", "sha256":"a"*64}])
        self.assertFalse(s["library"]["recovery"][0]["recovered"])

    def test_negative_measurement(self):
        (self.lib / "report.md").write_text("Secondary outcome p = 0.01.")
        s = self.run_fixture()
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_review_and_delivery(self):
        import subprocess
        self.run_fixture()
        report = self.lib / "outcome.md"
        report.write_text("Primary outcome p = 0.17.")
        out = self.path.parent / "out"
        work = self.path.parent / "work"
        def execute(action):
            return subprocess.run([sys.executable, str(ROOT/"scripts/run_case.py"), action,
                                   "--case", str(self.path), "--out", str(out), "--work", str(work)],
                                  capture_output=True, text=True)
        self.assertEqual(execute("prepare").returncode, 0)
        row = json.loads((work/"evidence_pool.json").read_text())[0]
        (work/"answers.md").write_text(f"## {row['question_id']}\n主要结局 p = 0.17 [{row['evidence_id']}]")
        self.assertEqual(execute("finalize").returncode, 0)
        result = out/"result.json"
        saved = result.read_bytes()
        self.assertTrue(json.loads(saved)["llm_review"]["used"])
        self.assertEqual(execute("audit").returncode, 0)
        result.write_text("{}")
        self.assertNotEqual(execute("audit").returncode, 0)
        result.write_bytes(saved)
        report.write_text("Primary outcome p = 0.21.")
        self.assertEqual(execute("finalize").returncode, 2)
        self.assertEqual(result.read_bytes(), saved)

    def test_passage_link(self):
        (self.lib / "paper.md").write_text("The primary outcome p = 0.23.")
        s = self.run_fixture()
        canonical, _ = canonical_from_state(load_case(str(self.path)), s)
        passage = canonical["supporting_passages"][0]
        self.assertEqual(passage["file"], "library/paper.md")
        self.assertIn("0.23", passage["quote"])
        self.assertGreater(passage["score"], 0)

    def test_two_endpoints(self):
        (self.lib / "record.txt").write_text("Primary outcome p = 0.082; secondary outcome p = 0.019.")
        s = self.run_fixture()
        a = s["answers_result"]["answers"][0]
        self.assertEqual(a["uncertainty"]["level"], "sufficient")
        self.assertIn("0.082", a["answer"])
        self.assertNotIn("0.019", a["answer"])

    def test_week_absent(self):
        (self.lib / "record.txt").write_text("Week 11: p = 0.042.")
        s = self.run_fixture(questions=["What is the p-value at week 1?"])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_alias_inequality(self):
        (self.lib / "record.txt").write_text("Primary outcome p < 0.008.")
        s = self.run_fixture(questions=["What is the p-value in linked.txt?"], aliases={"linked.txt":"record.txt"})
        self.assertIn("< 0.008", s["answers_result"]["answers"][0]["answer"])

    def test_path_policy(self):
        for folder in ("shared", "restricted"):
            (self.lib/folder).mkdir()
            (self.lib/folder/"report.txt").write_text("Primary outcome p = 0.007.")
        s = self.run_fixture(questions=["What is the p-value in shared/report.txt?"],
                             permissions={"restricted/report.txt":"restricted"})
        self.assertEqual(s["answers_result"]["evidence"][0]["path"],"library/shared/report.txt")

    def test_plain_quote(self):
        text = "研究共招募９０人，其中入组82人。"
        (self.lib/"record.txt").write_text(text)
        s = self.run_fixture(questions=["入组人数是多少？"])
        quote = s["answers_result"]["evidence"][0]["quote"]
        self.assertIn(quote, text)
        self.assertIn("82", quote)

    def test_audit_damage(self):
        import copy
        from validate import audit_result
        (self.lib/"record.txt").write_text("The primary outcome p = 0.26.")
        s = self.run_fixture()
        case = load_case(str(self.path))
        canonical, audit = canonical_from_state(case,s)
        self.assertFalse(audit["blocking"])
        for key,value in (("char_start",999),("line_start",777),("doc_sha256","0"*64),("text_sha256","0"*64)):
            edited = copy.deepcopy(canonical)
            e = edited["evidence"][0]
            (e["locator"] if key.endswith("start") else e)[key] = value
            self.assertTrue(audit_result(edited,case,s["library"],s["documents"])["blocking"],key)

    def test_group_exclusion(self):
        (self.lib/"sample.txt").write_text("Control arm: 23 participants were enrolled.")
        s = self.run_fixture(questions=["How many were enrolled in the treatment arm?"])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_csv_group(self):
        (self.lib/"trial.csv").write_text("group,day,p_value\ncontrol,8,0.101\ntreatment,8,0.213\n")
        s = self.run_fixture(questions=["What is the p-value in the treatment group on day 8?"])
        self.assertEqual(s["answers_result"]["evidence"][0]["locator"]["row"],3)

    def test_cross_sentence(self):
        (self.lib/"paper.txt").write_text("The secondary outcome was speed. Its p-value was 0.04.")
        s = self.run_fixture(questions=["What is the secondary outcome p-value?"])
        self.assertIn("speed",s["answers_result"]["evidence"][0]["quote"])

    def test_assumption_is_not_result(self):
        (self.lib/"design.txt").write_text("We assumed p = 0.02 for planning.")
        s = self.run_fixture(questions=["What was the observed p-value?"])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_wide_csv(self):
        (self.lib/"table.csv").write_text("week,treatment_p,control_p\n4,0.038,0.101\n")
        s = self.run_fixture(questions=["What was the p-value in the treatment arm at week 4?"])
        a = s["answers_result"]["answers"][0]
        self.assertIn("0.038",a["answer"])
        self.assertNotIn("0.101",a["answer"])

    def test_unknown_campus(self):
        (self.lib/"count.md").write_text("Hill campus: 30 participants were enrolled.")
        s = self.run_fixture(questions=["How many were enrolled at River campus?"])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_short_conditional_chinese(self):
        text="在即时测验中，甲方案的准确率较高；在延迟测验中，乙方案的准确率较高。"
        (self.lib/"compare.md").write_text(text)
        s=self.run_fixture(questions=["延迟测验中哪个方案准确率较高？"])
        a=s["answers_result"]["answers"][0]
        self.assertIn("乙方案",a["answer"])
        self.assertTrue(all(e["quote"] in text for e in a["evidence"]))

    def test_deep_chunk_position(self):
        text="An ordinary background sentence. "*52+"The independent researcher measured fluorescence with a calibrated spectrometer."
        (self.lib/"deep.md").write_text(text)
        s=self.run_fixture(questions=["How was fluorescence measured by the independent researcher?"])
        a=s["answers_result"]["answers"][0]
        e=next(e for e in a['evidence'] if 'fluorescence' in e['quote'])
        l=e['locator']
        self.assertEqual(text[l["char_start"]:l["char_end"]],e["quote"])

    def test_qualitative_conditions(self):
        (self.lib/"notes.txt").write_text("口语任务没有观察到迁移。阅读任务观察到迁移。")
        s=self.run_fixture(questions=["口语任务是否观察到迁移？","阅读任务是否观察到迁移？"])
        a,b=s["answers_result"]["answers"]
        self.assertIn("没有观察",a["answer"])
        self.assertNotIn("阅读任务",a["answer"])
        self.assertIn("阅读任务观察",b["answer"])
        self.assertNotIn("没有观察",b["answer"])

    def test_condition_suffix(self):
        (self.lib/"notes.txt").write_text("非正式场合使用简短答语。正式场合使用完整答语。")
        s=self.run_fixture(questions=["正式场合使用哪种答语？"])
        self.assertEqual(s["answers_result"]["evidence"][0]["quote"],"正式场合使用完整答语。")

    def review_fixture(self, decision, question="What did readers prefer?", **kwargs):
        from review import make_sheet, apply_choices
        (self.lib/"paper.md").write_text("Readers preferred blue. Authors preferred green.")
        state=self.run_fixture(questions=[question], **kwargs)
        case=load_case(str(self.path))
        sheet,_=make_sheet(case,state)
        qid=next(iter(sheet["questions"]))
        return apply_choices(case,state,dict(signature=sheet["signature"],decisions={qid:decision}))

    def test_quote_draft_is_untrusted(self):
        r=self.review_fixture(dict(answer="Red is best.",evidence=[["paper.md","Readers preferred blue."]]))
        self.assertFalse(r["warnings"])
        self.assertNotIn("Red",r["answers"][0]["answer"])
        self.assertEqual(r["evidence"][0]["quote"],"Readers preferred blue.")

    def test_imaginary_quote(self):
        r=self.review_fixture([["paper.md","Authors preferred blue."]])
        self.assertEqual(r["warnings"][0]["issue"],"unknown_or_duplicate_span")

    def test_repeated_quote(self):
        (self.lib/"second.md").write_text("Warm. Warm.")
        self.assertTrue(self.review_fixture([["second.md","Warm."]])["warnings"])

    def test_denied_span(self):
        (self.lib/"closed.md").write_text("Restricted statement.")
        r=self.review_fixture([["closed.md","Restricted statement."]],permissions={"closed.md":"restricted"})
        self.assertTrue(r["warnings"])
        self.assertNotIn("Restricted statement.",str(r))

    def test_named_document(self):
        (self.lib/"second.md").write_text("People liked orange.")
        r=self.review_fixture(["paper.md","Readers preferred blue."],"What did readers prefer in second.md?")
        self.assertTrue(r["warnings"])

    def test_sheet_stale(self):
        from review import apply_choices
        (self.lib/"paper.md").write_text("Original text.")
        state=self.run_fixture()
        with self.assertRaises(ValueError):
            apply_choices(load_case(str(self.path)),state,dict(signature="stale",decisions={}))

    def test_no_evidence_for_depth(self):
        r=self.review_fixture([],"最终确定的生产候选深度是多少？")
        self.assertTrue(r["answers"][0]["abstained"])

    def test_prefix_preserved(self):
        (self.lib/"second.md").write_text("附录：读者更喜欢蓝色。")
        r=self.review_fixture([["second.md","读者更喜欢蓝色。"]])
        self.assertEqual(r["evidence"][0]["quote"],"附录：读者更喜欢蓝色。")

    def test_combined_quote(self):
        r=self.review_fixture([["paper.md","Readers preferred blue. Authors preferred green."]])
        self.assertFalse(r["warnings"])
        self.assertEqual([e["quote"] for e in r["answers"][0]["evidence"]],
                         ["Readers preferred blue.","Authors preferred green."])
        self.assertEqual(len(r["answers"][0]["claims"]),2)

    def test_nonadjacent_quote(self):
        (self.lib/"more.md").write_text("First sentence. Important qualification. Last sentence.")
        r=self.review_fixture([["more.md","First sentence. Last sentence."]])
        self.assertTrue(r["warnings"])

    def test_disambiguating_context(self):
        (self.lib/"more.md").write_text("Tea is good. Some liked tea. Tea is good. Others disagreed.")
        r=self.review_fixture([["more.md","Tea is good. Others disagreed."]])
        self.assertFalse(r["warnings"])
        self.assertGreater(r["answers"][0]["evidence"][0]["locator"]["char_start"],10)

    def test_timing_unit_vs_title(self):
        from common import split_sentences
        text="Ms. Lin measured 27.4 ms. The next test took 35 ms."
        seq=split_sentences(text)
        self.assertEqual([s["text"] for s in seq],["Ms. Lin measured 27.4 ms.","The next test took 35 ms."])
        for s in seq:
            self.assertEqual(text[s["start"]:s["end"]],s["text"])

    def test_quote_boundary(self):
        from common import split_sentences
        text="他写道：“不成立。”随后研究员公布了报告。"
        self.assertEqual([s["text"] for s in split_sentences(text)],["他写道：“不成立。”","随后研究员公布了报告。"])

    def test_change_since_baseline(self):
        (self.lib/"study.md").write_text(
            "The control group at week 8 had an unadjusted primary outcome change from baseline with p = 0.224. "
            "The control group at week 8 had an adjusted primary outcome change from baseline with p = 0.026.")
        s=self.run_fixture(questions=["What adjusted p-value resulted from the primary outcome change since baseline in the control group at week 8?"])
        a=s["answers_result"]["answers"][0]
        self.assertEqual(a["intent"],"measurement")
        self.assertIn("0.026",a["answer"])
        self.assertIn("control group",a["evidence"][0]["quote"])
        self.assertNotIn("0.224",a["answer"])

    def test_cross_language_adjustment(self):
        (self.lib/"study.md").write_text("对照组第4周未经校正的主要结局组内变化检验 p = 0.103。对照组第4周校正后的主要结局组内变化检验 p = 0.021。")
        s=self.run_fixture(questions=["What was the unadjusted primary outcome p-value in the control group at week 4?",
                                     "对照组第4周主要结局的校正后组内变化检验 p 值是多少？"])
        a,b=s["answers_result"]["answers"]
        self.assertIn("0.103",a["answer"])
        self.assertNotIn("0.021",a["answer"])
        self.assertIn("0.021",b["answer"])
        self.assertNotIn("0.103",b["answer"])

    def test_same_long_prefix(self):
        from answer import EvidencePool
        pool=EvidencePool([], {})
        prefix="The main report lists a primary outcome for participants attending the follow-up appointment at week four: "
        doc=dict(doc_id="D1",path="report.md",role="document",
                 blocks=[dict(text=prefix+"p = 0.086."),dict(text=prefix+"p = 0.199.")])
        self.assertEqual(pool.add_quote(doc,prefix+"p = 0.199.")["quote"],prefix+"p = 0.199.")
        self.assertIsNone(pool.add_quote(doc,prefix+"p = 0.345."))

    def test_version_comparison_preserved(self):
        from science import metric
        self.assertIsNone(metric("How did the p-value change from baseline in the revised version?"))
        self.assertIsNone(metric("两个版本中，主要结局相对基线变化的p值如何变化？"))

    def test_adjustment_columns(self):
        (self.lib/"table.csv").write_text("arm,week,adjusted_p,unadjusted_p\ncontrol,4,0.017,0.195\n")
        s=self.run_fixture(questions=["What p-value did the adjusted results show in the control group at week 4?",
                                      "What was the control arm p-value before adjustment at week 4?"])
        a,b=s["answers_result"]["answers"]
        self.assertIn("0.017",a["answer"])
        self.assertNotIn("0.195",a["answer"])
        self.assertIn("0.195",b["answer"])
        self.assertNotIn("0.017",b["answer"])
        self.assertEqual(b["evidence"][0]["locator"]["row"],2)

    def test_adjustment_negation(self):
        from science import adjustment
        for s in ("not adjusted","未校正","未经校正","without adjustment","校正前"):
            self.assertEqual(adjustment(s),{"unadjusted"})

    def test_named_project(self):
        meta=[]
        for project,p in [("Oak","0.013"),("Oakdale","0.131")]:
            path=project+".md"
            (self.lib/path).write_text(f"Primary outcome p = {p}.")
            meta.append(dict(path=path,project=project))
        s=self.run_fixture(documents=meta,questions=["What is the primary outcome p-value for Oakdale?",
                                                   "What is the primary outcome p-value?"])
        a,b=s["answers_result"]["answers"]
        self.assertIn("0.131",a["answer"])
        self.assertNotIn("0.013",a["answer"])
        self.assertTrue(b["conflicts"])

    def test_historical_version_chinese(self):
        from answer import mentioned_versions
        self.assertEqual(mentioned_versions("在星河项目的v1报告中，次要结局的p值是多少？"),["1"])
        self.assertFalse(mentioned_versions("模型参数AV1与v1.2"))

    def test_target_stimulus_not_target_sample(self):
        (self.lib/"log.md").write_text("During debriefing 18 participants recognised the prime-target relationship.")
        a=self.run_fixture(questions=["提案计划招募多少名被试？","What was the target sample size?"])["answers_result"]["answers"]
        self.assertTrue(all(item["abstained"] for item in a))

    def test_week_copula_and_result_description(self):
        (self.lib/"paper.md").write_text("第4周对照组主要结局 p = 0.58，第8周干预组主要结局 p = 0.12。")
        a,b=self.run_fixture(questions=["For the intervention arm what is the primary p-value if the week is 8?",
                              "第4周对照组主要结局的检验结果对应的p值是多少？"])["answers_result"]["answers"]
        self.assertIn("0.12",a["answer"])
        self.assertIn("0.58",b["answer"])

    def test_unspaced_project_label(self):
        from science import project_scope
        docs=[dict(metadata_flat=dict(project=n)) for n in ["远帆A","远帆AB"]]
        q="请在研究档案中查询项目远帆AC的对照组于第6周评估的主要结局p值记录为何？"
        self.assertEqual(project_scope(q,docs),[])
        self.assertEqual(project_scope(q.replace("远帆AC","远帆AB"),docs),[docs[1]])

    def test_postposed_outcomes(self):
        (self.lib/"study.md").write_text("At week 5 the control group had p = 0.214 for the secondary endpoint and p = 0.815 for the primary endpoint.")
        a,b=self.run_fixture(questions=["第5周对照组主要结局p值是多少？",
            "Week 5 control group secondary p-value?"])["answers_result"]["answers"]
        self.assertIn("0.815",a["answer"])
        self.assertIn("0.214",b["answer"])
        self.assertNotIn("0.214",a["answer"])

    def test_group_after_measurement(self):
        (self.lib/"study.md").write_text("At week 3, the primary outcome was p = 0.042 for the intervention arm and p = 0.603 in the control group.")
        a,b=self.run_fixture(questions=["第3周干预组主要结局p值是多少？",
            "Week 3 control group primary p-value?"])["answers_result"]["answers"]
        self.assertIn("0.042",a["answer"])
        self.assertIn("0.603",b["answer"])
        self.assertNotIn("0.042",b["answer"])

    def test_chinese_parenthesized_group(self):
        (self.lib/"study.md").write_text("第7周次要终点为p = 0.307（干预组）和p = 0.203（对照组）。")
        a,b=self.run_fixture(questions=["第7周干预组次要结局p值是多少？",
            "Week 7 control group secondary p-value?"])["answers_result"]["answers"]
        self.assertIn("0.307",a["answer"])
        self.assertIn("0.203",b["answer"])

    def test_missing_project_not_global_result(self):
        (self.lib/"note.md").write_text("At week 6 the primary outcome yielded p = 0.037.")
        a,b = self.run_fixture(documents=[dict(path="note.md",project="Elm")],questions=[
            "At week 6 what was the primary outcome p-value for project Elm-West?",
            "At week 6 what was the primary outcome p-value for project Elm?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"])
        self.assertFalse(a["evidence"])
        self.assertIn("项目",a["answer"])
        self.assertIn("0.037",b["answer"])

    def test_no_prefix_substitution(self):
        from science import project_scope
        docs=[dict(metadata_flat=dict(project=n)) for n in ["Cloud","Cloud West","海岸","海岸二期"]]
        self.assertEqual(project_scope('In project "Cloud East", what changed?',docs),[])
        self.assertEqual(project_scope('请问海岸三期项目的样本量是多少？',docs),[])
        self.assertEqual(project_scope('Cloud West project study design?',docs),[docs[1]])
        self.assertEqual(project_scope('海岸二期项目的测量方法？',docs),[docs[3]])

    def test_untagged_archive_still_searchable(self):
        from science import project_scope
        docs=[dict(metadata_flat=dict(project="Willow")),dict(metadata_flat={})]
        self.assertEqual(project_scope("What was the outcome for project Oak?",docs),docs)
        self.assertEqual(project_scope("Which project reported attrition?",docs),docs)

    def test_review_no_project_substitution(self):
        r=self.review_fixture([["paper.md","Readers preferred blue."]],
            'What did readers prefer in project "Oak Brook"?',
            documents=[dict(path="paper.md",project="Oak")])
        self.assertEqual(r["warnings"][0]["issue"],"outside_requested_scope")
        self.assertTrue(r["answers"][0]["abstained"])

    def test_enumerated_group_order(self):
        line = "At week 6, for the primary endpoint, the intervention arm and control arm had p-values of 0.783 and 0.032, respectively."
        (self.lib/"paper.md").write_text(line)
        a,b,c = self.run_fixture(questions=["Week 6 control group primary p-value?",
             "第6周干预组主要结局的p值是多少？","Week 8 control arm primary p-value?"])["answers_result"]["answers"]
        self.assertIn("0.032", a["answer"])
        self.assertIn("0.783", b["answer"])
        self.assertEqual(a["evidence"][0]["quote_full"],line)
        self.assertTrue(c["abstained"])

    def test_enumerated_endpoint_order(self):
        (self.lib/"study.md").write_text("第2周，干预组的次要结局和主要结局的p值分别为0.226和0.083。")
        a,b = self.run_fixture(questions=["第2周干预组主要结局p值是多少？",
                                         "Week 2 intervention group secondary p-value?"])["answers_result"]["answers"]
        self.assertIn("0.083",a["answer"])
        self.assertIn("0.226",b["answer"])

    def test_no_implied_pairing(self):
        (self.lib/"paper.md").write_text("第3周，干预组的次要终点和主要终点对应的p值为0.056和0.809。")
        for a in self.run_fixture(questions=["第3周干预组主要终点的p值是多少？",
                                             "第3周干预组次要终点的p值是多少？"])["answers_result"]["answers"]:
            self.assertTrue(a["abstained"])

    def test_shared_visit_in_list(self):
        (self.lib/"paper.md").write_text("The following outcomes were measured at week 3; the intervention arm primary endpoint yielded p = 0.032; the control arm primary endpoint yielded p = 0.482.")
        a,b=self.run_fixture(questions=["Week 3 control arm primary p-value?",
            "Week 5 control arm primary p-value?"])["answers_result"]["answers"]
        self.assertEqual(len(a["evidence"]),2)
        self.assertIn("week 3"," ".join(e["quote_full"] for e in a["evidence"]))
        self.assertIn("0.482",a["answer"])
        self.assertTrue(b["abstained"])

    def test_no_visit_copy_between_arms(self):
        (self.lib/"study.md").write_text("The control group at week 3 reported primary p = 0.048; the intervention group primary outcome yielded p = 0.883.")
        a=self.run_fixture(questions=["Week 3 intervention group primary p-value?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_visits_after_p_values(self):
        (self.lib/"report.md").write_text("In the intervention arm, the primary endpoint showed p = 0.391 at week 4 and p = 0.021 at week 8.")
        a,b=self.run_fixture(questions=["Week 4 intervention group primary p-value?",
                             "Week 8 intervention group primary p-value?"])["answers_result"]["answers"]
        self.assertIn("0.391",a["answer"])
        self.assertNotIn("0.021",a["answer"])
        self.assertIn("0.021",b["answer"])
        self.assertNotIn("0.391",b["answer"])

    def test_shared_endpoint_cites_definition(self):
        definition="The secondary outcome was delayed recall."
        finding="At wk 4 the control group had p = 0.031, at wk 8 p = 0.076."
        (self.lib/"analysis.md").write_text(definition+" "+finding)
        first,second=self.run_fixture(questions=["第8周对照组主要结局的p值是多少？",
            "第8周对照组次要结局的p值是多少？"])["answers_result"]["answers"]
        self.assertTrue(first["abstained"])
        self.assertIn("0.076",second["answer"])
        self.assertEqual({e["quote_full"] for e in second["evidence"]},{definition,finding})
        self.assertEqual(set(second["claims"][0]["evidence_ids"]),set(second["citations"]))

    def test_endpoint_context_does_not_cross_blocks(self):
        (self.lib/"analysis.md").write_text("次要结局为阅读理解。\n\n对照组在W8的p = 0.015。")
        a=self.run_fixture(questions=["第8周对照组次要结局p值是多少？"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_ambiguous_endpoint_context(self):
        (self.lib/"analysis.md").write_text("The primary outcome was listening. The secondary outcome was reading. At week 8 the control arm had p = 0.042.")
        for a in self.run_fixture(questions=["Week 8 control group primary p-value?",
            "Week 8 control group secondary p-value?"])["answers_result"]["answers"]:
            self.assertTrue(a["abstained"])

    def test_chinese_abbreviated_visit(self):
        (self.lib/"report.md").write_text("主要结局为回忆表现。干预组在W4的p = 0.182，在W8的p = 0.062。")
        a=self.run_fixture(questions=["第8周干预组主要结局p值是多少？"])["answers_result"]["answers"][0]
        self.assertIn("0.062",a["answer"])
        self.assertNotIn("0.182",a["answer"])
        self.assertEqual(len(a["evidence"]),2)

    def test_shared_visit_parallel_arms(self):
        line="At week 6 the primary outcome was control group p = 0.113, intervention group p = 0.028."
        (self.lib/"report.md").write_text(line)
        a,b=self.run_fixture(questions=["第6周干预臂主要终点的p值是多少？","Week 6 control arm primary p-value?"])["answers_result"]["answers"]
        self.assertIn("0.028",a["answer"])
        self.assertNotIn("0.113",a["answer"])
        self.assertIn("0.113",b["answer"])
        self.assertEqual([e["quote_full"] for e in a["evidence"]],[line])
        self.assertEqual([e["quote_full"] for e in b["evidence"]],[line])

    def test_shared_group_parallel_visits(self):
        line="第4周干预组次要结局 p = 0.58，第8周 p = 0.12。"
        (self.lib/"study.md").write_text(line)
        a,b,c=self.run_fixture(questions=["Week 8 intervention group secondary p-value?",
                "第4周干预组次要结局p值是多少？","第6周干预组次要结局p值是多少？"])["answers_result"]["answers"]
        self.assertIn("0.12",a["answer"])
        self.assertIn("0.58",b["answer"])
        self.assertTrue(c["abstained"])
        self.assertEqual(a["evidence"][0]["quote_full"],line)

    def test_parallel_visits_cross_group_gap(self):
        (self.lib/"study.md").write_text("第4周对照组主要结局 p = 0.58，第8周干预组主要结局 p = 0.12。")
        for a in self.run_fixture(questions=["第8周对照组主要结局p值是多少？",
                                "第4周干预组主要结局p值是多少？"])["answers_result"]["answers"]:
            self.assertTrue(a["abstained"])

    def test_dotted_revision_order(self):
        for n, v in enumerate(["v2.10", "v2.2", "v2.10.1"]):
            (self.lib/f"paper_{v}.md").write_text(f"Primary outcome p = 0.{n}53.")
        s=self.run_fixture(questions=["报告v2.10的主要结局p值是多少？",
                            "What was the latest primary outcome p-value?",
                            "What was the primary outcome p-value in v2.10.2?"])
        a,b,c=s["answers_result"]["answers"]
        self.assertEqual([e["version"] for e in a["evidence"]],["v2.10"])
        self.assertIn("0.053",a["answer"])
        self.assertEqual([e["version"] for e in b["evidence"]],["v2.10.1"])
        self.assertTrue(c["abstained"])

    def test_unversioned_review_cannot_fill_gap(self):
        r=self.review_fixture([["paper.md","Readers preferred blue."]],"What did readers prefer in report v2.4?")
        self.assertEqual(r["warnings"][0]["issue"],"outside_requested_scope")
        self.assertTrue(r["answers"][0]["abstained"])

    def test_distinct_same_version_kept(self):
        docs=[]
        for k in [1,2]:
            path=f"note{k}.md"
            (self.lib/path).write_text(f"Primary outcome p = 0.{k}41.")
            docs.append(dict(path=path,title="Revision study",version="v2.1"))
        s=self.run_fixture(documents=docs,questions=["What was the primary outcome p-value in v2.1?"])
        a=s["answers_result"]["answers"][0]
        self.assertFalse(any(d.get("duplicate_of") for d in s["documents"]))
        self.assertTrue(a["conflicts"])
        self.assertEqual(len(a["evidence"]),2)
        self.assertFalse(s["library"]["version_chains"][0]["relations"])

    def test_active_status_beats_inactive(self):
        docs=[]
        for j, status in enumerate(["active","inactive"]):
            path=f"paper_v{j+1}.md"
            (self.lib/path).write_text(f"Primary outcome p = 0.{j}21.")
            docs.append(dict(path=path,title="Status study",status=status))
        s=self.run_fixture(documents=docs,questions=["What is the current primary outcome p-value?"])
        self.assertIn("0.021",s["answers_result"]["answers"][0]["answer"])
        self.assertNotIn("0.121",s["answers_result"]["answers"][0]["answer"])

    def test_numeric_metadata_versions(self):
        docs=[]
        for j,v in enumerate(["1.10","1.2"]):
            path=f"part{j}.md"
            (self.lib/path).write_text(f"Primary outcome p = 0.{j}85.")
            docs.append(dict(path=path,title="Metadata report",version=v))
        s=self.run_fixture(documents=docs,questions=["Latest primary outcome p-value?"])
        self.assertEqual(s["library"]["version_chains"][0]["current_path"],"library/part0.md")

    def test_same_title_across_projects(self):
        docs=[]
        for j, project in enumerate(["Lake","Hill"]):
            path=f"paper_v{j+1}.md"
            (self.lib/path).write_text(f"Primary outcome p = 0.{j}31.")
            docs.append(dict(path=path,title="Methods paper",project=project))
        s=self.run_fixture(documents=docs)
        self.assertFalse(s["library"]["version_chains"])

    def test_supersession_over_numbers(self):
        for i in [1,2,3]:
            (self.lib/f"paper_v{i}.md").write_text(f"Primary outcome p = 0.{i}09.")
        s=self.run_fixture(version_notes=["paper_v1.md is superseded by paper_v3.md.",
                                          "paper_v3.md 已被 paper_v2.md 取代。"])
        a=s["answers_result"]["answers"][0]
        self.assertEqual(len(a["evidence"]),1)
        self.assertIn("0.209",a["answer"])
        self.assertEqual(s["library"]["version_chains"][0]["current_path"],"library/paper_v2.md")

    def test_circular_history(self):
        for i in [1,2]:
            (self.lib/f"paper_v{i}.md").write_text(f"Primary outcome p = 0.{i}07.")
        s=self.run_fixture(version_notes=["paper_v2.md replaces paper_v1.md.",
                                          "paper_v1.md replaces paper_v2.md."])
        self.assertFalse(s["library"]["version_chains"])
        self.assertTrue(s["answers_result"]["answers"][0]["conflicts"])

    def test_named_instrument_not_project(self):
        docs=[]
        for name,model in [("月华","Lin-90"),("新月","Kea-14")]:
            path=name+".md"
            (self.lib/path).write_text(f"{name}实验报告。研究使用的录音设备是{model}。")
            docs.append(dict(path=path,project=name))
        s=self.run_fixture(documents=docs,questions=["新月项目现行版本采用的录音设备是什么？"])
        a=s["answers_result"]["answers"][0]
        self.assertEqual([e["quote"] for e in a["evidence"]],["研究使用的录音设备是Kea-14。"])

    def test_task_not_table(self):
        (self.lib/"study.md").write_text("被试执行的语言任务是词汇判断。")
        s=self.run_fixture(questions=["参与者执行的语言任务是什么？"])
        self.assertIn("词汇判断",s["answers_result"]["answers"][0]["answer"])

    def test_scoring_missing(self):
        (self.lib/"study.md").write_text("The language task was picture naming.")
        s=self.run_fixture(questions=["Which scoring rubric was applied to the language task?"])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_rate_not_recording_device(self):
        (self.lib/"study.md").write_text("The recording device was a portable recorder. Signals were digitized at 44.1 kHz.")
        s=self.run_fixture(questions=["What was the audio sampling rate?"])
        a=s["answers_result"]["answers"][0]
        self.assertEqual([e["quote"] for e in a["evidence"]],["Signals were digitized at 44.1 kHz."])

    def test_inclusion_eligibility(self):
        (self.lib/"study.md").write_text("Only right-handed participants were enrolled. Six others were excluded because of hardware failure.")
        s=self.run_fixture(questions=["Who was eligible for the study?"])
        evidence=s["answers_result"]["answers"][0]["evidence"]
        self.assertEqual([e["quote"] for e in evidence],["Only right-handed participants were enrolled."])

    def test_language_task_missing_in_current(self):
        (self.lib/"paper_v1.md").write_text("Participants performed a picture-naming language task.")
        (self.lib/"paper_v2.md").write_text("The recording device was a portable recorder.")
        s=self.run_fixture(questions=["What language task did participants perform in the current report?"],
             version_notes=["paper_v2.md supersedes paper_v1.md"])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_chinese_weights(self):
        (self.lib/"study.md").write_text("评分标准中，内容占百分之六十，语言占百分之四十。")
        s=self.run_fixture(questions=["评分标准中内容占多少？"])
        self.assertIn("百分之六十",s["answers_result"]["answers"][0]["answer"])

    def test_transcription_not_annotation(self):
        (self.lib/"study.md").write_text("All recordings were transcribed using ELAN.")
        s=self.run_fixture(questions=["Which annotation software was used?","转录语音数据时使用了什么软件？"])
        a,b=s["answers_result"]["answers"]
        self.assertTrue(a["abstained"])
        self.assertIn("ELAN",b["answer"])

    def test_worksheet_names(self):
        from science import sheet_labels
        self.assertEqual(sheet_labels('In the “Cohort A” worksheet, which outcome?'),{"cohort a"})
        self.assertEqual(sheet_labels('工作表“实验二”中是哪一行？'),{"实验二"})
        self.assertFalse(sheet_labels('The paper titled "Sampling" includes a table.'))

    def test_xlsx_sparse_zip(self):
        from extract import _extract_xlsx_zip
        from zipfile import ZipFile
        path=self.lib/"sparse.xlsx"
        with ZipFile(path,"w") as f:
            f.writestr("xl/workbook.xml",'<workbook xmlns:r="rels"><sheets><sheet name="Main" r:id="rId7"/></sheets></workbook>')
            f.writestr("xl/_rels/workbook.xml.rels",'<Relationships><Relationship Id="rId7" Target="worksheets/sheet3.xml"/></Relationships>')
            f.writestr("xl/sharedStrings.xml","<sst><si><t>week</t></si><si><t>p_value</t></si></sst>")
            f.writestr("xl/worksheets/sheet3.xml",'<worksheet><sheetData><row r="2"><c r="A2" t="s"><v>0</v></c><c r="D2" t="s"><v>1</v></c></row><row r="7"><c r="A7"><v>1</v></c><c r="D7"><v>0.089</v></c></row></sheetData></worksheet>')
        result=dict(blocks=[],warnings=[],truncated=False)
        _extract_xlsx_zip(path,result,dict(max_blocks=60,max_rows=30))
        b=result["blocks"][-1]
        self.assertEqual(b["text"],"week: 1 | p_value: 0.089")
        self.assertEqual(b["locator"]["sheet"],"Main")
        self.assertEqual(b["locator"]["row"],7)

    def test_same_value_on_different_worksheets(self):
        from answer import EvidencePool
        from science import metric,measurements
        text="week: 4 | p_value: 0.094"
        doc=dict(doc_id="D1",name="study.xlsx",path="study.xlsx",role="document",
                 blocks=[dict(block_id=name,text=text,kind="table_row",locator=dict(sheet=name,row=3))
                         for name in ("Pilot","Main")])
        q='What is the p-value on sheet "Main" at week 4?'
        hits=measurements(q,[doc],metric(q),[],set())
        self.assertEqual(len(hits),1)
        _,source,quote,block=hits[0]
        e=EvidencePool([doc],{}).add_quote(source,quote,source_block=block)
        self.assertEqual(e["locator"]["sheet"],"Main")

    def test_absent_sheet(self):
        (self.lib/"summary.txt").write_text("Primary outcome p = 0.123.")
        s=self.run_fixture(questions=['What is the primary outcome p-value on sheet "Missing"?'])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_independent_corroboration(self):
        (self.lib/"first.md").write_text("Our primary outcome p = 0.056.")
        (self.lib/"second.md").write_text("For the primary outcome we observed p = 0.056.")
        (self.lib/"design.md").write_text("The anticipated primary outcome p = 0.032.")
        a=self.run_fixture(questions=["What was the observed primary outcome p-value?"])["answers_result"]["answers"][0]
        self.assertEqual({e["path"] for e in a["evidence"]},{"library/first.md","library/second.md"})
        self.assertEqual(a["uncertainty"]["level"],"sufficient")
        self.assertFalse(a["conflicts"])

    def test_independent_disagreement(self):
        (self.lib/"first.md").write_text("Our primary outcome p = 0.056.")
        (self.lib/"second.md").write_text("For the primary outcome we observed p = 0.025.")
        a=self.run_fixture()["answers_result"]["answers"][0]
        self.assertEqual(a["uncertainty"]["level"],"conflicting")
        self.assertEqual(len(a["conflicts"][0]["positions"]),2)

    def test_versioned_metadata(self):
        docs=[]
        for v in [1,2]:
            filename=f"study_v{v}.md"
            (self.lib/filename).write_text(f"Study report v{v}.")
            docs.append(dict(project="岚江",path=filename,version=f"v{v}",year=2010+v,authors=[f"Researcher {v}"]))
        s=self.run_fixture(documents=docs,version_notes=["study_v2.md supersedes study_v1.md"],
            questions=["岚江项目当前版本的作者和年份是什么？","Who authored the v1 report for the 岚江 project?"])
        a,b=s["answers_result"]["answers"]
        self.assertEqual({e["locator"]["json_pointer"] for e in a["evidence"]},{"/documents/1/year","/documents/1/authors"})
        self.assertEqual([e["locator"]["json_pointer"] for e in b["evidence"]],["/documents/0/authors"])

    def test_missing_metadata_version(self):
        (self.lib/"study_v1.md").write_text("Report v1.")
        s=self.run_fixture(documents=[dict(path="study_v1.md",version="v1",authors=["Alix"])],
                           questions=["Who authored the v9 report?"])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_two_catalog_sources(self):
        (self.lib/"paper.md").write_text("Descriptive study.")
        (self.lib/"metadata.csv").write_text("path,year,authors\npaper.md,2017,Ari\n")
        s=self.run_fixture(questions=["What year was paper.md published?"],documents=[dict(path="paper.md",year=2018)])
        a=s["answers_result"]["answers"][0]
        self.assertEqual(a["uncertainty"]["level"],"conflicting")
        self.assertIn("2017",a["answer"])
        self.assertIn("2018",a["answer"])
        self.assertEqual(a["evidence"][1]["locator"]["row"],2)
        self.assertEqual(a["evidence"][1]["locator"]["column"],"year")

    def test_partial_catalog_fields(self):
        (self.lib/"paper.md").write_text("Descriptive study.")
        (self.lib/"another.md").write_text("Other topic.")
        s=self.run_fixture(questions=["Who are the authors of paper.md and what year was it published?"],
                           documents=[dict(path="paper.md",year=2018),dict(path="another.md",authors=["Ari"])])
        a=s["answers_result"]["answers"][0]
        self.assertFalse(a["abstained"])
        self.assertEqual(a["uncertainty"]["level"],"insufficient")
        self.assertEqual(a["uncertainty"]["missing"][0]["field"],"authors")
        self.assertNotIn("Ari",a["answer"])

    def test_restricted_authorship(self):
        (self.lib/"closed.md").write_text("Restricted.")
        s=self.run_fixture(questions=["Who authored closed.md?"],permissions={"closed.md":"restricted"},
                           documents=[dict(path="closed.md",authors=["PrivateName"])])
        a=s["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])
        self.assertNotIn("PrivateName",a["answer"])

    def test_review_project_guard(self):
        (self.lib/"second.md").write_text("Readers preferred white.")
        r=self.review_fixture([["second.md","Readers preferred white."]],"What did readers prefer in the Orion project?",
            documents=[dict(path="paper.md",project="Orion"),dict(path="second.md",project="Mistral")])
        self.assertEqual(r["warnings"][0]["issue"],"outside_requested_scope")
        self.assertNotIn("preferred white",r["answers"][0]["answer"])

    def test_why_not_count(self):
        from science import metric
        self.assertIsNone(metric("Why were participants excluded from the study?"))
        self.assertIsNotNone(metric("How many participants were excluded?"))

    def test_review_missing_literal(self):
        (self.lib/"second.md").write_text("[missing]")
        r=self.review_fixture([["library/second.md","[missing]"]])
        self.assertFalse(r["answers"][0]["abstained"])
        self.assertEqual(r["evidence"][0]["quote"],"[missing]")

    def test_no_answer_draft(self):
        r=self.review_fixture(dict(answer=None,evidence=[]))
        self.assertTrue(r["answers"][0]["abstained"])
        self.assertFalse(r["answers"][0]["evidence"])

    def test_coding_term_not_extension(self):
        from answer import detect_intent
        self.assertNotEqual(detect_intent("How were figurative extensions marked?"),"file_types")
        self.assertEqual(detect_intent("Which extensions occur in the library?"),"file_types")
        self.assertNotEqual(detect_intent("How was semantic depth defined?"),"directory")
        self.assertNotEqual(detect_intent("检索模型使用的候选深度是多少？"),"directory")
        self.assertEqual(detect_intent("文件夹有多少层级？"),"directory")

    def test_coding_not_exclusion(self):
        (self.lib/"study.md").write_text("Coders must label indirect requests as tentative. One record was discarded due to noise.")
        s=self.run_fixture(questions=["How should coders classify indirect requests?","Why was one record discarded?"])
        a,b=s["answers_result"]["answers"]
        self.assertIn("tentative",a["answer"])
        self.assertNotIn("noise",a["answer"])
        self.assertIn("noise",b["answer"])
        self.assertNotIn("tentative",b["answer"])

    def test_project_name_is_not_a_request(self):
        (self.lib/"report.md").write_text("The recording device was a Merino 54.")
        s=self.run_fixture(documents=[dict(path="report.md",project="Meadow Directory")],
                           questions=['What recording device was used in "Meadow Directory"?'])
        a=s["answers_result"]["answers"][0]
        self.assertEqual(a["intent"],"method")
        self.assertIn("Merino 54",a["answer"])

    def test_qualified_catalog_request(self):
        from science import without_project_names
        from answer import detect_intent
        docs=[dict(metadata_flat=dict(project="Larkspur Inventory"))]
        s=without_project_names("Which file types are used by Larkspur Inventory?",docs)
        self.assertEqual(detect_intent(s),"file_types")

    def test_minhash_independent_slots(self):
        from common import minhash_signature,signature_similarity
        left=minhash_signature("Language acquisition and semantic change in a speech community.")
        right=minhash_signature("Rainfall observations from high altitude weather stations.")
        self.assertEqual(len(left),64)
        self.assertGreater(len(set(left)),56)
        self.assertLess(signature_similarity(left,right),0.25)
        self.assertEqual(signature_similarity(left,left),1)
        self.assertEqual(signature_similarity([0]*64,[0]*64),0)

    def test_minhash_repeated_run(self):
        from common import minhash_signature
        text="重复文档应当保留相同的检索签名。"
        for size in [8,17,64]:
            self.assertEqual(minhash_signature(text,size),minhash_signature(text,size))
            self.assertEqual(len(minhash_signature(text,size)),size)

    def _restricted_report(self, denied):
        entries=[]
        for j,folder in enumerate(["old","new"]):
            (self.lib/folder).mkdir()
            (self.lib/folder/"report.md").write_text(f"Primary outcome p = 0.{j}73.")
            entries.append(dict(path=f"{folder}/report.md",title="A study",project="Lake",version=f"v{j+1}"))
        return self.run_fixture(documents=entries,permissions={denied+"/report.md":"restricted"},
            questions=["What was the primary p-value reported for project Lake in v1?",
                       "项目Lake最新版本的主要结局p值是多少？",
                       "请核对项目Lake中路径new/report.md所记录的主要结局p值。",
                       "What is the primary p-value in project Lake v7?"])["answers_result"]["answers"]

    def test_latest_restricted(self):
        old,current,path,missing=self._restricted_report("new")
        self.assertIn("0.073",old["answer"])
        for a in [current,path]:
            self.assertTrue(a["abstained"])
            self.assertEqual(a["uncertainty"]["level"],"permission_limited")
            self.assertFalse(a["evidence"])
        self.assertEqual(missing["uncertainty"]["level"],"insufficient")

    def test_old_restricted(self):
        old,current,path,missing=self._restricted_report("old")
        self.assertEqual(old["uncertainty"]["level"],"permission_limited")
        for a in [current,path]:
            self.assertIn("0.173",a["answer"])
            self.assertEqual(a["evidence"][0]["path"],"library/new/report.md")
        self.assertTrue(missing["abstained"])

    def _method_study(self, add_reason):
        docs=[]
        for proj in ["River","Delta"]:
            for ver,method in [("v1","Researchers interviewed local readers."),("v2","Researchers collected diary entries.")]:
                name=f"{proj}_{ver}.md"
                if ver=="v2":
                    method+="\n\nThe interview files were moved to the archive room because the cabinet was full."
                    if add_reason or proj=="Delta":
                        method+="\n\nBecause travel was difficult, the team switched from interviews to diary entries."
                (self.lib/name).write_text(method)
                docs.append(dict(path=name,title="Shared title",version=ver,project=proj))
        return self.run_fixture(documents=docs,questions=[
            "Which version is current for River?",
            "What changed in data collection between v1 and v2 for River?",
            "Why did the data collection method change from v1 to v2 in project River?"
            ])["answers_result"]["answers"]

    def test_version_chain_respects_project(self):
        current,diff,why=self._method_study(False)
        self.assertIn("River_v2.md",current["answer"])
        self.assertNotIn("Delta",str(current["evidence"]))
        self.assertIn("diary entries",diff["answer"])
        self.assertIn("local readers",diff["answer"])
        self.assertNotIn("archive room",diff["answer"])
        self.assertTrue(why["abstained"])
        self.assertFalse(why["evidence"])

    def _version_endpoints(self, explanation=""):
        docs=[]
        for k, body in enumerate(["通过视频会议采集师生对话。","研究者采用随访日记。","改为录制线下面谈。","改为书面问卷。"],1):
            name=f"protocol_v{k}.md"
            (self.lib/name).write_text(body+("\n\n"+explanation if k==2 and explanation else ""))
            docs.append(dict(project="Orchid",title="Protocol",version=f"v{k}",path=name))
        return self.run_fixture(documents=docs,questions=[
            "项目Orchid从v1到v3的数据采集方式有什么变化？",
            "How did data collection change from v2 to v5 for project Orchid?",
            "For Orchid, what changed in data collection between v3 and v2?",
            "Why did the data collection method change from v1 to v2 in project Orchid?"
        ])["answers_result"]["answers"]

    def test_compare_non_adjacent_versions(self):
        first,_,reverse,_=self._version_endpoints()
        self.assertEqual([e["quote_full"] for e in first["evidence"]],
                         ["通过视频会议采集师生对话。","改为录制线下面谈。"])
        self.assertNotIn("v4",first["answer"])
        self.assertEqual({e["path"] for e in reverse["evidence"]},
                         {"library/protocol_v2.md","library/protocol_v3.md"})
        self.assertTrue(all(len(c["evidence_ids"])==1 for c in first["claims"]))

    def test_no_substitution_for_missing_endpoint(self):
        missing=self._version_endpoints()[1]
        self.assertTrue(missing["abstained"])
        self.assertFalse(missing["evidence"])

    def test_conjecture_is_not_documented_motivation(self):
        guess="A reviewer speculated that the team switched to diary entries because interviews were expensive."
        answer=self._version_endpoints(guess)[3]
        self.assertTrue(answer["abstained"])
        self.assertFalse(answer["evidence"])

    def test_distinguish_real_motive_from_conjecture(self):
        reason="Because video quality was poor, the team switched to diary entries."
        answer=self._version_endpoints(reason+"\n\nA reviewer speculated that the team switched to diary entries because interviews were expensive.")[3]
        self.assertEqual([e["quote_full"] for e in answer["evidence"]],[reason])

    def _mixed_revision(self, last):
        base=["Observers recorded classroom conversations.",
              "The team computed frequency counts.",
              "The study found that speakers favored direct requests."]
        docs=[]
        for ver,body in [("v1"," ".join(base)),("v2","Interview notes were collected."),
                         ("v3"," ".join(last))]:
            name=f"field_{ver}.md"
            (self.lib/name).write_text(body)
            docs.append(dict(project="Forest",title="Field report",version=ver,path=name))
        qs=[f"What changed in {aspect} from v1 to v3 for project Forest?"
            for aspect in ("data collection","statistical analysis","the reported findings")]
        return self.run_fixture(documents=docs,questions=qs)["answers_result"]["answers"],base

    def test_revision_topics_inside_one_paragraph(self):
        last=["Participants completed a short questionnaire.",
              "The team applied a mixed-effects model.",
              "The study reported that speakers favored indirect requests."]
        answers,base=self._mixed_revision(last[::-1])
        for a,old,new in zip(answers,base,last):
            self.assertEqual([e["quote_full"] for e in a["evidence"]],[old,new])
            self.assertEqual([e["path"] for e in a["evidence"]],
                             ["library/field_v1.md","library/field_v3.md"])

    def test_analysis_does_not_imply_collection(self):
        answers,_=self._mixed_revision(["The team applied a mixed-effects model."])
        self.assertTrue(answers[0]["abstained"])
        self.assertFalse(answers[0]["evidence"])
        self.assertFalse(answers[1]["abstained"])
        self.assertTrue(answers[2]["abstained"])

    def test_no_missing_analysis_substitution(self):
        answers,_=self._mixed_revision(["Researchers gathered data from interviews.",
                                      "The study reported that speakers favored indirect requests."])
        self.assertEqual([a["abstained"] for a in answers],[False,True,False])
        self.assertFalse(answers[1]["evidence"])

    def test_unchanged_sentence_is_not_a_revision(self):
        answers,_=self._mixed_revision(["Observers recorded classroom conversations.",
                                      "The team applied a mixed-effects model."])
        self.assertTrue(answers[0]["abstained"])
        self.assertFalse(answers[0]["evidence"])
        self.assertFalse(answers[1]["abstained"])

    def _review_revisions(self, selection, question):
        from review import make_sheet, apply_choices
        docs=[]
        for k,body in enumerate(["Observers recorded classroom conversations.",
                                 "The team adopted diary entries because travel was costly."],1):
            name=f"notes_v{k}.md"
            (self.lib/name).write_text(body)
            docs.append(dict(project="Forest",title="Field notes",version=f"v{k}",path=name))
        state=self.run_fixture(documents=docs,questions=[question])
        case=load_case(str(self.path))
        sheet,entries=make_sheet(case,state)
        keys=[k for k,(d,s,b) in entries.items() if d["name"] in selection]
        decision={case.questions[0]["question_id"]:keys}
        return apply_choices(case,state,dict(signature=sheet["signature"],decisions=decision))

    def test_reject_one_sided_review(self):
        r=self._review_revisions(["notes_v1.md"],"What changed in data collection from v1 to v2?")
        self.assertEqual(r["warnings"][0]["issue"],"missing_comparison_endpoint")
        self.assertNotEqual(r["answers"][0]["intent"],"reviewed_extraction")

    def test_accept_complete_review(self):
        r=self._review_revisions(["notes_v1.md","notes_v2.md"],"What changed in data collection from v1 to v2?")
        self.assertFalse(r["warnings"])
        self.assertEqual(len(r["answers"][0]["evidence"]),2)

    def test_review_reason_can_use_newer_version_alone(self):
        r=self._review_revisions(["notes_v2.md"],"Why did data collection change from v1 to v2?")
        self.assertFalse(r["warnings"])
        self.assertEqual(r["answers"][0]["intent"],"reviewed_extraction")

    def _parallel_families(self, missing=False):
        from review import make_sheet
        docs=[]
        for family in ("proposal","protocol","results"):
            for k in (1,2):
                if missing and family=="protocol" and k==2:
                    continue
                name=f"{family}_v{k}.md"
                (self.lib/name).write_text(f"Observers recorded {family} observations with device {k}.")
                docs.append(dict(project="Forest",title=family,version=f"v{k}",path=name))
        state=self.run_fixture(documents=docs,questions=[
            "How did data collection differ from v1 to v2 in the protocol for Forest?",
            "For Forest, what changed in the reported findings between v1 and v2?",
            "Which version of the proposal is current for Forest?"
        ])
        case=load_case(str(self.path))
        sheet,entries=make_sheet(case,state)
        return case,state,sheet,entries

    def test_comparison_suggestions_respect_document_family(self):
        case,state,sheet,entries=self._parallel_families()
        qid=case.questions[0]["question_id"]
        self.assertEqual(sheet["comparison_sources"],
                         {qid:["library/protocol_v1.md","library/protocol_v2.md"]})
        self.assertEqual(len(sheet["sources"]),6)

    def test_no_pair_for_incomplete_protocol(self):
        case,state,sheet,entries=self._parallel_families(True)
        self.assertNotIn(case.questions[0]["question_id"],sheet.get("comparison_sources",{}))
        self.assertTrue(state["answers_result"]["answers"][0]["abstained"])

    def test_reject_same_version_in_wrong_family(self):
        from review import apply_choices
        case,state,sheet,entries=self._parallel_families()
        qid=case.questions[0]["question_id"]
        keys=[k for k,(d,s,b) in entries.items() if d["name"] in ("protocol_v1.md","proposal_v2.md")]
        r=apply_choices(case,state,dict(signature=sheet["signature"],decisions={qid:keys}))
        self.assertEqual(r["warnings"][0]["issue"],"outside_requested_document_family")
        self.assertEqual({e["path"] for e in r["answers"][0]["evidence"]},
                         {"library/protocol_v1.md","library/protocol_v2.md"})

    def _compare_reports(self, left, right):
        (self.lib/"first.md").write_text("The primary outcome was reported as p "+left+".")
        (self.lib/"second.md").write_text("For the primary outcome the team found p "+right+".")
        a=self.run_fixture()["answers_result"]["answers"][0]
        self.assertEqual({e["path"] for e in a["evidence"]},{"library/first.md","library/second.md"})
        return a

    def test_equivalent_p_value_spellings(self):
        a=self._compare_reports("= .050","= 0.05")
        self.assertFalse(a["conflicts"])
        self.assertIn(".050",a["answer"])
        self.assertIn("0.05",a["answer"])

    def test_inclusive_thresholds_share_boundary(self):
        self.assertFalse(self._compare_reports(">= 0.05","<= 0.050")["conflicts"])
        self.assertFalse(self._compare_reports("≤ 0.05","= .05")["conflicts"])

    def test_strict_thresholds_exclude_boundary(self):
        a=self._compare_reports("> 0.050","≤ .05")
        self.assertEqual(a["uncertainty"]["level"],"conflicting")
        self.assertEqual(len(a["conflicts"][0]["positions"]),2)

    def test_nested_p_bounds(self):
        self.assertFalse(self._compare_reports("< .01","< 0.05")["conflicts"])
        self.assertTrue(self._compare_reports("= 0.05000000000000001","= .05")["conflicts"])

    def test_impossible_p_value_not_repeated(self):
        for v in ("= 1.7","> 1","< 0"):
            (self.lib/"source.md").write_text("Primary outcome p "+v+".")
            self.assertTrue(self.run_fixture()["answers_result"]["answers"][0]["abstained"])

    def _observed_p(self, body):
        (self.lib/"evidence.md").write_text(body)
        return self.run_fixture(questions=["What was the observed primary outcome p-value?"])["answers_result"]["answers"][0]

    def test_prespecified_measurement_is_not_planned_value(self):
        a=self._observed_p("The prespecified primary endpoint yielded p = .048 in the completed hypothesis test.")
        self.assertIn(".048",a["answer"])
        self.assertFalse(a["abstained"])

    def test_example_is_not_observed(self):
        for sentence in ["The training guide uses p = .01 as a worked example for the primary outcome.",
                         "The primary outcome p = .07 was a retracted typo.",
                         "功效分析中主要结局的模拟目标为 p = 0.04。"]:
            a=self._observed_p(sentence)
            self.assertTrue(a["abstained"])
            self.assertFalse(a["evidence"])

    def test_same_sentence_threshold_keeps_verbatim_context(self):
        body="The observed primary outcome yielded p = .077, above the prespecified threshold of p = .05."
        a=self._observed_p(body)
        self.assertIn(".077",a["answer"])
        self.assertNotIn(".05",a["answer"])
        self.assertFalse(a["conflicts"])
        self.assertEqual([e["quote_full"] for e in a["evidence"]],[body])

    def test_erratum_does_not_publish_withdrawn_value(self):
        a=self._observed_p("勘误已撤回主要结局的错误值 p = .084，实际观测的主要结局为 p = .048。")
        self.assertNotIn(".084",a["answer"])
        self.assertIn(".048",a["answer"])
        self.assertFalse(a["conflicts"])

    def test_typography_is_not_a_typo(self):
        a=self._observed_p("The historical typography study reported primary outcome p = .075.")
        self.assertIn(".075",a["answer"])

    def test_phase_by_section_before_file_name(self):
        (self.lib/"pilot_study.md").write_text(
            "# Pilot study\n\nPrimary outcome p = .071.\n\n# Main study\n\nPrimary outcome p = .031.")
        first,second=self.run_fixture(questions=["预实验的主要结局p值是多少？",
            "What was the primary outcome p-value in the main study?"])["answers_result"]["answers"]
        for a,value in [(first,".071"),(second,".031")]:
            self.assertFalse(a["conflicts"])
            self.assertEqual([e["quote_full"] for e in a["evidence"]],["Primary outcome p = "+value+"."])

    def test_missing_stage_not_filled_from_filename(self):
        (self.lib/"pilot_study.md").write_text("Primary outcome p = .062.")
        a,b=self.run_fixture(questions=["What was the primary outcome p-value for the main study?",
            "What was the pilot primary outcome p-value?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"])
        self.assertFalse(a["evidence"])
        self.assertIn(".062",b["answer"])

    def test_no_stage_inference_from_order(self):
        (self.lib/"note.md").write_text("Primary outcome p = .027.\n\nPrimary outcome p = .069.")
        for a in self.run_fixture(questions=["预实验主要结局的p值是多少？",
            "正式研究主要结局的p值是多少？"])["answers_result"]["answers"]:
            self.assertTrue(a["abstained"])
            self.assertFalse(a["evidence"])

    def test_pilot_and_main_share_a_sentence(self):
        (self.lib/"record.md").write_text(
            "For the primary endpoint, p = .012 in the pilot study and p = .077 in the main study.")
        a,b=self.run_fixture(questions=["What was the primary endpoint p-value in the pilot study?",
            "What was the primary endpoint p-value in the main study?"])["answers_result"]["answers"]
        self.assertIn(".012",a["answer"])
        self.assertNotIn(".077",a["answer"])
        self.assertIn(".077",b["answer"])
        self.assertNotIn(".012",b["answer"])

    def test_grant_prediction_and_result(self):
        a=self._observed_p("The grant application conjectured p = .019, but the observed primary outcome was p = .084.")
        self.assertIn(".084",a["answer"])
        self.assertNotIn(".019",a["answer"])

    def test_wrong_phase_cannot_override_missing_value(self):
        from review import make_sheet, apply_choices
        (self.lib/"pilot_study.md").write_text("Primary outcome p = .064.")
        state=self.run_fixture(questions=["What was the primary outcome p-value for the main study?"])
        case=load_case(str(self.path))
        sheet,entries=make_sheet(case,state)
        qid=case.questions[0]["question_id"]
        r=apply_choices(case,state,dict(signature=sheet["signature"],decisions={qid:list(entries)}))
        self.assertTrue(r["answers"][0]["abstained"])
        self.assertEqual(r["warnings"][0]["issue"],"outside_requested_study_stage")

    def test_version_change_explanation(self):
        reason=self._method_study(True)[2]
        self.assertIn("Because travel was difficult",reason["answer"])
        self.assertNotIn("cabinet",reason["answer"])
        self.assertEqual([e["path"] for e in reason["evidence"]],["library/River_v2.md"])

    def test_same_bytes_multiple_origins(self):
        docs=[]
        for j,(project,version) in enumerate([("River","v1"),("River","v2"),("Hills","v1")]):
            name=f"paper{j}.md"
            (self.lib/name).write_text("Primary endpoint p = 0.035.")
            docs.append(dict(path=name,title="Outcomes report",project=project,version=version))
        s=self.run_fixture(documents=docs,questions=[
                "What was the project River v2 primary p-value?",
                "What was the project Hills v1 primary p-value?",
                "Which files are duplicates?"])
        a,b,c=s["answers_result"]["answers"]
        self.assertEqual([e["path"] for e in a["evidence"]],["library/paper1.md"])
        self.assertEqual([e["path"] for e in b["evidence"]],["library/paper2.md"])
        self.assertEqual(len(c["claims"]),3)
        self.assertTrue(all(len(item["evidence_ids"])==1 for item in c["claims"]))
        self.assertIn("保留各自",c["answer"])
        self.assertFalse(any(x.get("duplicate_of") for x in s["documents"]))
        self.assertTrue(s["library"]["duplicates"]["groups"][0]["retained_for_provenance"])

    def test_distinct_operators_not_duplicates(self):
        base="The same protocol included " + " ".join(f"point{k}" for k in range(120))
        for name,op in [("one","="),("two","<")]:
            (self.lib/(name+".md")).write_text(base+"\\n\\nPrimary outcome p "+op+" 0.043.")
        s=self.run_fixture(questions=["What was the primary outcome p-value?", "Which files are duplicates?"])
        a,b=s["answers_result"]["answers"]
        self.assertTrue(a["conflicts"])
        self.assertEqual(len(a["evidence"]),2)
        self.assertFalse(s["library"]["version_chains"])
        self.assertFalse(any(x.get("duplicate_of") for x in s["documents"]))
        self.assertNotIn("SHA-256 相同",b["answer"])
        self.assertIn("未合并",b["answer"])

    def test_different_bytes_same_extracted_text(self):
        from compat import duplicate_files
        base="This is an accessible research record documenting baseline responses. " * 3
        for j,extra in enumerate(["","  "]):
            (self.lib/f"source{j}.md").write_text(base+extra)
        s=self.run_fixture(questions=["Which files are duplicates?"])
        a=s["answers_result"]["answers"][0]
        self.assertIn("规范化空白", a["answer"])
        self.assertNotIn("SHA-256 相同",a["answer"])
        rows=duplicate_files(s["library"])
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["scope"],"extracted_text")
        import hashlib
        self.assertEqual(rows[0]["sha256"],hashlib.sha256((self.lib/Path(rows[0]["file"]).name).read_bytes()).hexdigest())

    def test_near_copy_jaccard(self):
        from common import shingles,jaccard
        a=" ".join("term"+str(k) for k in range(360))
        b=a.replace("term32 ","changed ")
        (self.lib/"first.md").write_text(a)
        (self.lib/"second.md").write_text(b)
        s=self.run_fixture()
        pairs=[x for x in s["library"]["duplicates"]["groups"] if x["kind"]=="near_duplicate_unmerged"]
        self.assertEqual(len(pairs),1)
        self.assertEqual(pairs[0]["similarity"],round(jaccard(shingles(a),shingles(b)),4))
        self.assertFalse(any(d.get("duplicate_of") for d in s["documents"]))

    def test_project_sheet_fit(self):
        from review import make_sheet
        (self.lib/"small.md").write_text("The tool was Rivers.")
        (self.lib/"large.md").write_text("Long unrelated statement. "*290)
        meta=[dict(path="small.md",project="Rivulet"),dict(path="large.md",project="Plains")]
        s=self.run_fixture(documents=meta,questions=["Which tool was used in Rivulet?"])
        sheet,entries=make_sheet(load_case(str(self.path)),s)
        self.assertEqual(sheet["scope"]["included"],1)
        self.assertEqual(sheet["scope"]["available"],2)
        self.assertEqual(len(entries),1)
        s=self.run_fixture(documents=meta,questions=["Which tools were used?"])
        self.assertIsNone(make_sheet(load_case(str(self.path)),s)[0])

    def test_reason_not_implied(self):
        (self.lib/"study.md").write_text("The study recruited 42 translators from three universities.")
        s=self.run_fixture(documents=[dict(path="study.md",project="Ginkgo")],
                           questions=["Why did Ginkgo recruit 42 translators?"])
        self.assertTrue(s["answers_result"]["answers"][0]["abstained"])

    def test_excluding_gerund(self):
        (self.lib/"study.md").write_text("One recorded interview was excluded because the equipment failed.")
        s=self.run_fixture(questions=["What was the reason for excluding a recorded interview?"])
        self.assertIn("equipment failed",s["answers_result"]["answers"][0]["answer"])

    def test_table_phase_mixed_language(self):
        (self.lib/"visits.csv").write_text("Study_Phase,Study_Arm,Visit_Week,Primary_Outcome_p_value\nPilot,Control,6,0.018\nMain,Control,6,0.073\nMain,Treatment,6,0.038\n")
        s=self.run_fixture(questions=["在Main阶段，Control组第6周主要终点p值是多少？"])
        a=s["answers_result"]["answers"][0]
        self.assertIn("0.073",a["answer"])
        self.assertEqual(a["evidence"][0]["locator"]["row"],3)

    def test_table_missing_visit_review(self):
        from review import make_sheet,apply_choices
        (self.lib/"访视.csv").write_text("研究阶段,研究组,访视周,主要结局p值\n主试验,治疗组,6,0.017\n主试验,对照组,9,0.027\n")
        state=self.run_fixture(questions=["主阶段治疗组第9周的主要结局p值是多少？"])
        case=load_case(str(self.path))
        sheet,entries=make_sheet(case,state)
        qid=case.questions[0]["question_id"]
        self.assertEqual(sum(e[2]["kind"]=="table_row" for e in entries.values()),2)
        for key in entries:
            if entries[key][2]["kind"] != "table_row": continue
            r=apply_choices(case,state,dict(signature=sheet["signature"],decisions={qid:[key]}))
            self.assertTrue(r["answers"][0]["abstained"])
            self.assertNotIn("未命中的关键词",r["answers"][0]["answer"])
            self.assertEqual(r["warnings"][0]["issue"],"unverified_table_measurement")

    def test_visit_number_independent_of_week(self):
        (self.lib/"visits.csv").write_text("Visit_number,Study_week,Primary p-value\n2,4,0.072\n4,9,0.108\n")
        qs=["第4次访视的主要结局p值是多少？","第4周的主要结局p值是多少？",
            "What primary p-value was reported at visit 4 in week 4?","What was the primary p-value at visit 9?"]
        a=self.run_fixture(questions=qs)["answers_result"]["answers"]
        self.assertIn("0.108",a[0]["answer_short"])
        self.assertIn("0.072",a[1]["answer_short"])
        for missing in a[2:]:
            self.assertTrue(missing["abstained"])

    def test_adjustment_abbreviation_and_negation(self):
        (self.lib/"study.csv").write_text("Visit Week,Primary Adj. p,Primary Unadj. p\n5,0.056,0.024\n")
        qs=["第5周主要结局未做校正的p值是多少？","What is the primary p-value with adjustment at week 5?"]
        a=self.run_fixture(questions=qs)["answers_result"]["answers"]
        self.assertIn("0.024",a[0]["answer_short"])
        self.assertIn("0.056",a[1]["answer_short"])

    def test_outcome_qualifiers_after_p_value(self):
        (self.lib/"analysis.csv").write_text("访视周,p值_主要结局_已调整,p值_次要结局_未调整\n9,0.083,0.101\n")
        qs=["第9周主要结局调整后的p值是多少？","第9周次要结局调整后的p值是多少？"]
        a=self.run_fixture(questions=qs)["answers_result"]["answers"]
        self.assertIn("0.083",a[0]["answer_short"])
        self.assertTrue(a[1]["abstained"])

    def test_no_cross_column_inheritance(self):
        (self.lib/"report.csv").write_text("Week,Primary adjusted p,Secondary p-value,p-value threshold\n6,0.071,0.048,0.05\n")
        qs=["What was the primary adjusted p-value in week 6?","What was the secondary adjusted p-value in week 6?"]
        a=self.run_fixture(questions=qs)["answers_result"]["answers"]
        self.assertIn("0.071",a[0]["answer_short"])
        self.assertTrue(a[1]["abstained"])

    def test_flow_four_counts_and_missing_exclusions(self):
        (self.lib/"trial.md").write_text("180 people were screened for eligibility, 154 people enrolled, 129 participants completed follow-up and 117 were included in the final analysis.")
        qs=["How many people "+stage+"?" for stage in ("were screened for eligibility","enrolled","completed follow-up","were included in the final analysis","were excluded before enrollment")]
        answers=self.run_fixture(questions=qs)["answers_result"]["answers"]
        for n,a in zip(["180","154","129","117"],answers):
            self.assertIn(n,a["answer_short"])
            self.assertIn(n,a["evidence"][0]["quote_full"])
        self.assertTrue(answers[-1]["abstained"])

    def test_shared_final_analysis(self):
        (self.lib/"trial.md").write_text("In the final analysis, 63 participants in the control group and 47 participants in the treatment group were included.")
        qs=["How many participants were included in the final analysis in the "+g+" group?" for g in ("control","treatment")]
        a=self.run_fixture(questions=qs)["answers_result"]["answers"]
        self.assertIn("63",a[0]["answer_short"])
        self.assertIn("47",a[1]["answer_short"])

    def test_flow_withdrawn_and_planned(self):
        (self.lib/"study.md").write_text("The target was 190 participants enrolled. A claim that 114 participants enrolled was withdrawn. No evidence that 93 participants enrolled.")
        a=self.run_fixture(questions=["How many participants enrolled in the main study?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_flow_chinese_contrast(self):
        (self.lib/"study.md").write_text("计划有105人完成随访，但实际有83人完成随访。")
        a=self.run_fixture(questions=["实际完成随访的共有多少人？"])["answers_result"]["answers"][0]
        self.assertIn("83",a["answer_short"])
        self.assertNotIn("105",a["answer_short"])

    def test_topic_and_target_are_different(self):
        (self.lib/"study.md").write_text("In the target language study, 78 participants completed follow-up. The target was 92 participants completing follow-up.")
        a=self.run_fixture(questions=["How many participants completed follow-up?"])["answers_result"]["answers"][0]
        self.assertIn("78",a["answer_short"])
        self.assertFalse(a["conflicts"])

    def test_ordinal_flow_with_negated_count(self):
        (self.lib/"study.md").write_text("No evidence that 93 participants completed follow-up. The control group had 54 participants who did not reach follow-up.")
        a=self.run_fixture(questions=["How many participants completed follow-up?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_reason_matches_record_and_offsets(self):
        text = "K12 was excluded because of a clock fault, whereas K128 was excluded because its file was empty."
        (self.lib/"notes.md").write_text(text)
        a,b=self.run_fixture(questions=["Why was K12 excluded?", "Why was K128 excluded?"])["answers_result"]["answers"]
        for item,expected in zip((a,b),text.split(", whereas ")):
            self.assertEqual(len(item["evidence"]),1)
            e=item["evidence"][0]
            self.assertEqual(e["quote_full"],expected)
            loc=e["locator"]
            self.assertEqual(text[loc["char_start"]:loc["char_end"]],e["quote"])

    def test_reason_missing_does_not_imply_cause(self):
        (self.lib/"notes.md").write_text("记录R19被排除，原因未在项目日志中说明。有人猜测R19因样本不足而被排除。")
        a=self.run_fixture(questions=["为什么记录R19被排除？"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])
        self.assertFalse(a["evidence"])

    def test_record_retained_cannot_be_overridden(self):
        from review import make_sheet,apply_choices
        (self.lib/"notes.md").write_text("Only one field in SUBJ-52 was excluded because of a missing value. The full record was retained.")
        state=self.run_fixture(questions=["Why was record SUBJ-52 excluded as a whole?"])
        self.assertTrue(state["answers_result"]["answers"][0]["abstained"])
        case=load_case(str(self.path))
        sheet,entries=make_sheet(case,state)
        qid=case.questions[0]["question_id"]
        self.assertTrue(entries)
        for key in entries:
            r=apply_choices(case,state,dict(signature=sheet["signature"],decisions={qid:[key]}))
            self.assertTrue(r["answers"][0]["abstained"])
            self.assertEqual(r["warnings"][0]["issue"],"unsupported_exclusion_reason")

    def test_record_reason_in_requested_version(self):
        (self.lib/"audit_v1.md").write_text("记录S-31因音频截断而被排除。")
        (self.lib/"audit_v2.md").write_text("记录S-31因重复登记而被排除。")
        a,b=self.run_fixture(questions=["根据v1，记录S-31为什么被排除？","根据v2，记录S-31为什么被排除？"])["answers_result"]["answers"]
        self.assertIn("音频截断",a["answer"])
        self.assertIn("重复登记",b["answer"])
        self.assertNotIn("音频截断",b["answer"])

    def test_retained_in_final_analysis(self):
        (self.lib/"study.md").write_text("The team retained 67 participants in the final analysis after exclusions.")
        a=self.run_fixture(questions=["How many participants were included in the final analysis?"])["answers_result"]["answers"][0]
        self.assertIn("67",a["answer_short"])

    def test_exclusion_heading_scope(self):
        (self.lib/"audit.md").write_text("## Record M32\n\nThe record was excluded because its code was duplicated.\n\n## Record M33\n\nThe reason for exclusion is unknown.")
        a,b=self.run_fixture(questions=["Why was M32 excluded?","Why was M33 excluded?"])["answers_result"]["answers"]
        self.assertEqual(a["evidence"][0]["locator"]["section"],"Record M32")
        self.assertTrue(b["abstained"])

    def test_adjacent_reason_keeps_antecedent(self):
        text="记录H52被排除在最终数据之外。记录H53被排除在最终数据之外。该记录被排除的原因是采样时间错误。"
        (self.lib/"notes.md").write_text(text)
        a,b=self.run_fixture(questions=["为什么H52被排除？","为什么H53被排除？"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"])
        self.assertEqual(b["evidence"][0]["quote_full"],text[text.index("记录H53"):])

    def test_exclusion_csv_order_and_missing(self):
        (self.lib/"audit.csv").write_text("Exclusion Rationale,Record ID,Disposition\nBad timestamp,G51,Excluded\nNo exclusion reason given,G52,Excluded\nDuplicate,G53,Retained\n")
        a,b,c=self.run_fixture(questions=["Why was record G%d excluded?"%i for i in (51,52,53)])["answers_result"]["answers"]
        self.assertEqual(a["evidence"][0]["locator"]["row"],2)
        self.assertIn("Bad timestamp",a["answer"])
        self.assertTrue(b["abstained"] and c["abstained"])

    def test_sheet_scope_before_ranking(self):
        from index import SearchIndex
        (self.lib/"audit.csv").write_text("Record ID,Status,Reason\nU80,Excluded,Bad timestamp\n")
        state=self.run_fixture(questions=["Why was U80 excluded?"])
        doc=state["documents"][0]
        row=next(b for b in doc["blocks"] if b["kind"]=="table_row")
        doc["blocks"]=[dict(row,block_id="sheet"+str(i),locator=dict(row=2,sheet="Tab "+str(i))) for i in range(30)]
        index=SearchIndex([doc])
        found=index.search("U80",top_k=1,sheet_names={"tab 29"})
        self.assertEqual(found[0]["locator"]["sheet"],"Tab 29")
        self.assertFalse(index.search("U80",sheet_names={"missing"}))

    def test_json_decision_pointer_and_draft(self):
        data=[dict(record_id="RX313",proposal="设备未校准。",decision="Excluded",note="有人提出复查。",reason="文件截断")]
        (self.lib/"audit.json").write_text(json.dumps(data,ensure_ascii=False))
        a=self.run_fixture(questions=["为什么记录RX313被排除？"])["answers_result"]["answers"][0]
        self.assertIn("文件截断",a["answer"])
        self.assertNotIn("设备未校准",a["answer"])
        self.assertNotIn("复查",a["answer"])
        self.assertEqual(len(a["evidence"]),3)
        self.assertTrue(all(e["locator"]["json_pointer"]=="/0" for e in a["evidence"]))

    def test_json_linked_reason_is_not_evidence(self):
        item=dict(record_id="J207",decision="Excluded",linked=dict(record_id="J208",decision="Excluded",reason="Duplicate"))
        (self.lib/"audit.jsonl").write_text(json.dumps(item)+"\n")
        a=self.run_fixture(questions=["Why was J207 excluded?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_csv_noncontiguous_audit_fields(self):
        (self.lib/"audit.csv").write_text("Record ID,Notes,Decision,Draft,Reason\nK72,review later,Excluded,bad timing,Duplicate entry\n")
        a=self.run_fixture(questions=["Why was K72 excluded?"])["answers_result"]["answers"][0]
        self.assertIn("Duplicate entry",a["answer"])
        self.assertNotIn("bad timing",a["answer"])
        self.assertNotIn("review later",a["answer"])
        self.assertTrue(all(e["locator"]["row"]==2 for e in a["evidence"]))

    def test_uncertain_metadata_vs_uncertain_reason(self):
        (self.lib/"audit.csv").write_text("Record ID,Decision,Reason\nZ30,Excluded,Unverified location metadata\nZ31,Excluded,Actual cause unknown\n")
        a,b=self.run_fixture(questions=["Why was Z30 excluded?","Why was Z31 excluded?"])["answers_result"]["answers"]
        self.assertIn("Unverified location",a["answer"])
        self.assertTrue(b["abstained"])

    def test_reason_unknown_vs_unknown_provenance(self):
        (self.lib/"logs.csv").write_text("编号,决定,原因\nR325,排除,权属历史不明且未经核实\nR326,排除,排除原因不明且未经核实\n")
        a,b=self.run_fixture(questions=["为什么R325被排除？","为什么R326被排除？"])["answers_result"]["answers"]
        self.assertIn("权属历史不明",a["answer"])
        self.assertTrue(b["abstained"])

    def test_decision_conflict_short_answer(self):
        (self.lib/"one.md").write_text("Record R912 was never excluded from the final analysis.")
        (self.lib/"two.md").write_text("Record R912 was excluded from the final analysis.")
        a=self.run_fixture(questions=["Was record R912 kept in the final analysis?"])["answers_result"]["answers"][0]
        self.assertIn("冲突",a["answer_short"])
        self.assertEqual(a["uncertainty"]["level"],"conflicting")
        self.assertEqual({p["value"] for c in a["conflicts"] if c["kind"]=="record_disposition"
                          for p in c["positions"]},{"excluded","retained"})
        self.assertEqual(len(a["evidence"]),2)

    def test_decision_stage_and_other_record(self):
        (self.lib/"one.md").write_text("记录D51仅在预分析中被剔除。记录D52被排除在最终分析之外。记录D51没有被剔除出最终分析。")
        a=self.run_fixture(questions=["记录D51是否被排除在最终分析之外？"])["answers_result"]["answers"][0]
        self.assertFalse(a["conflicts"])
        self.assertEqual([e["quote_full"] for e in a["evidence"]],["记录D51没有被剔除出最终分析。"])

    def test_decision_review_pending(self):
        from review import make_sheet,apply_choices
        (self.lib/"note.md").write_text("A draft proposed that record K619 should be excluded from final analysis.")
        state=self.run_fixture(questions=["Was record K619 excluded from final analysis?"])
        self.assertTrue(state["answers_result"]["answers"][0]["abstained"])
        case=load_case(str(self.path))
        sheet,entries=make_sheet(case,state)
        qid=case.questions[0]["question_id"]
        self.assertTrue(entries)
        r=apply_choices(case,state,dict(signature=sheet["signature"],decisions={qid:[next(iter(entries))]}))
        self.assertTrue(r["answers"][0]["abstained"])
        self.assertEqual(r["warnings"][0]["issue"],"unsupported_record_decision")

    def test_field_decision_not_whole_record(self):
        (self.lib/"log.md").write_text("Only the location field of record P409 was removed from the final analysis.")
        a=self.run_fixture(questions=["Was record P409 excluded from final analysis?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_negated_dispositions(self):
        from answer import disposition
        for text,value in [("T12 was not actually removed","retained"),("T12 wasn’t retained","excluded"),
                           ("未将记录T12剔除","retained"),("T12并未从最终分析中剔除","retained"),
                           ("T12并未被剔除","retained"),("T12未被纳入","excluded"),
                           ("T12 was excluded and retained",None)]:
            self.assertEqual(disposition("T12",text,"Was record T12 excluded?"),value)

    def test_screening_question_cannot_use_final_record(self):
        (self.lib/"history.md").write_text("F916在最终分析中被剔除。F916在初筛中予以保留。")
        a=self.run_fixture(questions=["F916是否被排除在初筛之外？"])["answers_result"]["answers"][0]
        self.assertEqual([e["quote_full"] for e in a["evidence"]],["F916在初筛中予以保留。"])
        self.assertFalse(a["conflicts"])

    def test_absent_stage_mentioned_in_decision(self):
        (self.lib/"log.md").write_text("A401 was retained in the test set, with no mention of the training set. 记录A402在训练集中被排除，但未提及验证队列。")
        answers=self.run_fixture(questions=["Was record A401 retained in the training set?","记录A402是否被排除在验证队列之外？"])["answers_result"]["answers"]
        self.assertTrue(all(a["abstained"] and not a["evidence"] for a in answers))

    def test_decision_with_intervening_memo(self):
        row=dict(record_id="N203",memo="Earlier reviewers suggested dropping N203",audit=dict(stage="final analysis",decision="Retained"))
        (self.lib/"audit.json").write_text(json.dumps([row]))
        a=self.run_fixture(questions=["Was record N203 excluded from the final analysis?"])["answers_result"]["answers"][0]
        self.assertIn("Retained",a["answer"])
        self.assertNotIn("Earlier",a["answer"])
        self.assertTrue(all(e["locator"]["json_pointer"]=="/0" for e in a["evidence"]))

    def test_decision_status_ambiguous(self):
        row=dict(record_id="N204",status="Retained",audit=dict(stage="final analysis",decision="Excluded"))
        (self.lib/"audit.json").write_text(json.dumps([row]))
        a=self.run_fixture(questions=["Was record N204 retained in the final analysis?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_decision_csv_scope(self):
        (self.lib/"log.csv").write_text("Record ID,Stage,Decision,Draft\nA62,Training,Drop,Keep\nA62,Test,Keep,Drop\n")
        a=self.run_fixture(questions=["Was A62 retained in the test set?"])["answers_result"]["answers"][0]
        self.assertIn("Keep",a["answer"])
        self.assertNotIn("Drop",a["answer"])
        self.assertEqual(a["evidence"][0]["locator"]["row"],3)

    def test_decision_csv_conflict(self):
        (self.lib/"log.csv").write_text("记录编号,分析阶段,审核结果\nW90,初筛,保留\nW90,初筛,排除\n")
        a=self.run_fixture(questions=["W90是否被排除在初筛之外？"])["answers_result"]["answers"][0]
        self.assertEqual(a["uncertainty"]["level"],"conflicting")
        self.assertEqual({e["locator"]["row"] for e in a["evidence"]},{2,3})

    def test_unquoted_worksheet_at_end(self):
        from science import sheet_labels
        self.assertEqual(sheet_labels("Was A62 retained according to worksheet Results?"),{"results"})
        self.assertEqual(sheet_labels("记录A62是否根据工作表Results被排除？"),{"results"})
        self.assertFalse(sheet_labels("Was A62 included in the worksheet provided by the editor?"))

    def test_descriptive_sheet_selection(self):
        from science import sheet_labels
        self.assertEqual(sheet_labels('according to the worksheet named "Batch 11"'),{"batch 11"})
        self.assertEqual(sheet_labels('根据名为“Batch 11”的工作表'),{"batch 11"})

    def test_decision_retained_label(self):
        (self.lib/"log.csv").write_text("编号,阶段,决定\nW62,最终分析,留存\n")
        a=self.run_fixture(questions=["记录W62是否被排除在最终分析之外？"])["answers_result"]["answers"][0]
        self.assertIn("留存",a["answer"])

    def test_relation_observation_and_cause(self):
        (self.lib/"park.md").write_text("Dawnlight was positively associated with songrate across the observed parks.")
        c,r=self.run_fixture(questions=["Did dawnlight cause changes in songrate?","What association was observed between dawnlight and songrate?"])["answers_result"]["answers"]
        self.assertTrue(c["abstained"])
        self.assertIn("因果",c["answer"])
        self.assertFalse(r["abstained"])
        self.assertIn("positively associated",r["answer"])

    def test_relation_reverse_not_proof(self):
        (self.lib/"trial.md").write_text("Reading time caused changes in display brightness in the randomized trial.")
        a=self.run_fixture(questions=["Did display brightness cause changes in reading time?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_relation_passive_direction(self):
        (self.lib/"sample.md").write_text("在随机对照试验中，触键精度被证实由节奏训练所提升。")
        a,b=self.run_fixture(questions=["节奏训练是否提升了触键精度？","触键精度是否提升了节奏训练？"])["answers_result"]["answers"]
        self.assertFalse(a["abstained"])
        self.assertTrue(b["abstained"])

    def test_relation_negative_result(self):
        (self.lib/"trial.md").write_text("The randomized trial found that light exposure did not cause any change in call pitch.")
        (self.lib/"plan.md").write_text("Researchers plan to test whether light exposure causes changes in call pitch.")
        a=self.run_fixture(questions=["Did light exposure cause changes in call pitch?"])["answers_result"]["answers"][0]
        self.assertIn("did not cause",a["answer"])
        self.assertEqual([e["path"].split("/")[-1] for e in a["evidence"]],["trial.md"])

    def test_relation_qualified_mixed_evidence(self):
        (self.lib/"trial.md").write_text("A randomized experiment established that practice duration caused changes in timing accuracy.")
        (self.lib/"survey.md").write_text("The observational survey cannot establish that practice duration caused changes in timing accuracy.")
        a=self.run_fixture(questions=["Did practice duration cause changes in timing accuracy?"])["answers_result"]["answers"][0]
        self.assertEqual(len(a["evidence"]),2)
        self.assertIn("cannot establish",a["answer"])

    def test_relation_review_rejects_hypothesis(self):
        from review import make_sheet,apply_choices
        (self.lib/"plan.md").write_text("The hypothesis is that bench density may cause changes in park use.")
        state=self.run_fixture(questions=["Did bench density cause changes in park use?"])
        case=load_case(str(self.path))
        sheet,entries=make_sheet(case,state)
        qid=case.questions[0]["question_id"]
        r=apply_choices(case,state,dict(signature=sheet["signature"],decisions={qid:[next(iter(entries))]}))
        self.assertTrue(r["answers"][0]["abstained"])
        self.assertEqual(r["warnings"][0]["issue"],"unsupported_relation")

    def test_bilingual_decision_inclusion(self):
        (self.lib/"log.csv").write_text("Record ID,Analysis Phase,Final Decision\nY127,Training set,Retained\nY127,Test set,Excluded\n")
        a=self.run_fixture(questions=["记录Y127是否包含在训练集中？"])["answers_result"]["answers"][0]
        self.assertIn("Retained",a["answer"])
        self.assertNotIn("Excluded",a["answer"])

    def test_location_before_variable_context(self):
        (self.lib/"first.md").write_text("在银川镇的随机试验发现展览互动度导致重访意愿上升。")
        (self.lib/"second.md").write_text("在松溪镇的随机试验发现展览互动度导致重访意愿下降。")
        (self.lib/"third.md").write_text("展览互动度导致重访意愿变化。")
        a=self.run_fixture(questions=["在银川镇，展览互动度是否导致了重访意愿的变化？"])["answers_result"]["answers"][0]
        self.assertEqual([e["quote_full"] for e in a["evidence"]],["在银川镇的随机试验发现展览互动度导致重访意愿上升。"])

    def test_named_study_site(self):
        (self.lib/"first.md").write_text("A randomized study in Westport found that tour duration caused an increase in recall.")
        a,b=self.run_fixture(questions=["Did tour duration cause changes in recall in Westport?", "Did tour duration cause changes in recall in Eastport?"])["answers_result"]["answers"]
        self.assertIn("Westport",a["answer"])
        self.assertTrue(b["abstained"])

    def test_longer_place_is_not_the_target(self):
        from answer import mentions_site
        for place,other in (("白河镇","在小白河镇的研究"),("Milton","in East Milton"),("Lake Hill","在Lake Hill Park的试验")):
            self.assertFalse(mentions_site(place,other))

    def test_place_first_and_limited_evidence(self):
        (self.lib/"trial.md").write_text("A trial in East Milton found that sunlight caused changes in pigment fading.")
        (self.lib/"survey.md").write_text("Observational data in Milton cannot establish that sunlight caused changes in pigment fading.")
        a=self.run_fixture(questions=["Milton, did sunlight cause changes in pigment fading?"])["answers_result"]["answers"][0]
        self.assertNotIn("East Milton",a["answer"])
        self.assertIn("cannot establish",a["answer"])

    def test_dated_causality_question_needs_dated_evidence(self):
        (self.lib/"a.md").write_text("A randomized study in Rosewood found that letter width caused changes in reading speed.")
        a=self.run_fixture(questions=["Did letter width cause changes in reading speed among the readers of Rosewood between 1991 and 1993?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_causal_geographic_adjunct(self):
        (self.lib/"a.md").write_text("An experiment in Farport confirmed that stronger lighting caused more reflections.")
        (self.lib/"b.md").write_text("A randomized study in Westport found that stronger lighting caused fewer reflections.")
        a=self.run_fixture(questions=["Did stronger lighting cause changes in reflections across Westport?"])["answers_result"]["answers"][0]
        self.assertIn("fewer reflections",a["answer"])
        self.assertNotIn("Farport",a["answer"])

    def test_chinese_town_before_variable(self):
        (self.lib/"a.md").write_text("松岩镇的一项随机试验发现，提高亮度导致反光次数增加。")
        a,b=self.run_fixture(questions=["松岩镇的亮度是否引起了反光次数的变化？","星河镇的亮度是否引起了反光次数的变化？"])["answers_result"]["answers"]
        self.assertFalse(a["abstained"])
        self.assertTrue(b["abstained"])

    def test_cause_after_effect_question(self):
        (self.lib/"field.md").write_text("在松石镇的随机试验中，照明强度导致幼苗高度上升。")
        (self.lib/"other.md").write_text("在东松石镇的随机试验中，照明强度导致幼苗高度下降。")
        (self.lib/"reverse.md").write_text("松石镇的实验显示幼苗高度导致照明强度变化。")
        a=self.run_fixture(questions=["松石镇的幼苗高度是否因照明强度而发生变化？"])["answers_result"]["answers"][0]
        self.assertEqual([e["quote_full"] for e in a["evidence"]],["在松石镇的随机试验中，照明强度导致幼苗高度上升。"])

    def test_wrong_town_and_plan_not_causal_evidence(self):
        (self.lib/"foreign.md").write_text("银桥村的一项实验发现，灯光增强导致发芽率下降。")
        (self.lib/"proposal.md").write_text("拟在林港村开展随机试验，检验灯光增强是否导致发芽率变化。")
        a=self.run_fixture(questions=["林港村的发芽率是否因灯光增强而改变？"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])
        self.assertFalse(a["evidence"])

    def test_causal_population_from_same_site(self):
        (self.lib/"a.md").write_text("在东山镇早班乘客中随机试验发现遮阳棚面积导致候车满意度增加。")
        (self.lib/"b.md").write_text("在东山镇夜班乘客中实验发现遮阳棚面积导致候车满意度降低。")
        (self.lib/"c.md").write_text("在东山镇遮阳棚面积导致候车满意度变化。")
        a=self.run_fixture(questions=["东山镇早班乘客的候车满意度是否因遮阳棚面积而发生变化？"])["answers_result"]["answers"][0]
        self.assertEqual([e["path"].split("/")[-1] for e in a["evidence"]],["a.md"])

    def test_unqualified_trial_cannot_establish_subgroup_effect(self):
        (self.lib/"a.md").write_text("在东山镇的随机试验中遮阳棚面积导致候车满意度增加。")
        a=self.run_fixture(questions=["东山镇夜班乘客的候车满意度是否因遮阳棚面积而发生变化？"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_population_and_outcome_internal_possessives(self):
        (self.lib/"local.md").write_text("在星湖镇早班的公交司机中进行的随机试验发现，休息时长导致下午的反应速度增加。")
        (self.lib/"other.md").write_text("在星湖镇夜班的公交司机中进行的随机试验发现，休息时长导致下午的反应速度下降。")
        a=self.run_fixture(questions=["星湖镇早班的公交司机的下午的反应速度是否因休息时长而发生变化？"])["answers_result"]["answers"][0]
        self.assertEqual([e["path"].split("/")[-1] for e in a["evidence"]],["local.md"])

    def test_plan_as_part_of_causal_metric(self):
        (self.lib/"a.md").write_text("在松溪镇的随机试验中，车流密度导致实际与计划候车时间的偏差增加。")
        (self.lib/"b.md").write_text("松溪镇计划在未来检验车流密度是否导致实际与计划候车时间的偏差增加。")
        a=self.run_fixture(questions=["在松溪镇，车流密度是否导致实际与计划候车时间的偏差增加？"])["answers_result"]["answers"][0]
        self.assertEqual([e["path"].split("/")[-1] for e in a["evidence"]],["a.md"])
        self.assertIn("计划候车时间",a["answer"])

    def test_planned_study_is_not_measurement(self):
        (self.lib/"p.md").write_text("团队计划研究公交晚点导致候车时间计划偏差增加的可能机制。")
        a=self.run_fixture(questions=["公交晚点是否导致候车时间计划偏差的增加？"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def test_observational_limit_with_embedded_group_label(self):
        (self.lib/"a.md").write_text("在文河市的随机试验中，检修班组人员配置导致车辆到站计划偏差显著增加。")
        (self.lib/"b.md").write_text("在文河市的观察研究无法确定检修班组人员配置是否导致车辆到站计划偏差变化。")
        a=self.run_fixture(questions=["在文河市，检修班组人员配置是否导致车辆到站计划偏差增大？"])["answers_result"]["answers"][0]
        self.assertEqual({e["path"].split("/")[-1] for e in a["evidence"]},{"a.md","b.md"})
        self.assertIn("无法确定",a["answer"])

    def test_change_wording_cannot_override_causal_direction(self):
        (self.lib/"a.md").write_text("在南溪镇的随机试验中，候车偏差导致调度次数显著增加。")
        a=self.run_fixture(questions=["在南溪镇，调度次数是否导致候车偏差的扩大？"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"])

    def _revision_pair(self, old, new, questions, denied=None):
        entries=[]
        for i,body in enumerate((old,new),1):
            name=f"methods_v{i}.md"
            (self.lib/name).write_text(body)
            entries.append(dict(path=name,title="Methods",version=f"v{i}"))
        perms={f"methods_v{denied}.md":"restricted"} if denied else {}
        return self.run_fixture(documents=entries,permissions=perms,questions=questions)["answers_result"]["answers"]

    def test_method_restricted_current_no_project(self):
        a,b=self._revision_pair("The coding software was Alba.", "The coding software was Koru.",
                 ["Which coding software was used in the latest version?", "Which coding software was used in v1?"],2)
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertEqual(a["uncertainty"]["level"],"permission_limited")
        self.assertIn("Alba",b["answer"])

    def test_method_historical_access_no_project(self):
        a,b=self._revision_pair("采用松涛转录工具。","采用云雀转录工具。",
                 ["第一版使用哪种转录工具？","最新版本使用哪种转录工具？"],1)
        self.assertEqual(a["uncertainty"]["level"],"permission_limited")
        self.assertIn("云雀",b["answer"])

    def test_revision_chinese_duration(self):
        a,b=self._revision_pair("采样间隔为五分钟。","采样间隔为二十分钟。",
                 ["第二版采样间隔是多长时间？","最新版本的采样间隔是多少？"])
        for response in (a,b):
            self.assertEqual([e["quote_full"] for e in response["evidence"]],["采样间隔为二十分钟。"])

    def test_method_id_cannot_replace_instrument(self):
        a,=self._revision_pair("The instrument model was RX-245.","We recorded participant ID BC-448 in revision v2.",
                 ["Which instrument model was used in the latest version?"])
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_count_verb_is_not_version_inventory(self):
        a,=self._revision_pair("The observation site was Dock Square.","The observation site was Market Road.",
                 ["Which observation site was used to count commuters in the latest version?"])
        self.assertIn("Market Road",a["answer"])

    def test_undocumented_method_not_positive_evidence(self):
        a,=self._revision_pair("The sampling interval was five minutes.","The sampling interval was not documented.",
                 ["What was the sampling interval in the latest version?"])
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_recording_is_not_transcription(self):
        a,b=self._revision_pair("The sessions were captured using FlowMic.",
             "The team switched to WordPipe for transcribing each conversation.",
             ["Which transcription tool was used in v1?","Which transcription tool was used in v2?"])
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertIn("WordPipe",b["answer"])

    def test_sensor_model_access(self):
        a,=self._revision_pair("本次测量使用1290型传声器。","本次测量使用2400型传声器。",
             ["最新一版用的是哪款传声器？"],2)
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertEqual(a["uncertainty"]["level"],"permission_limited")

    def test_observation_not_writing_location(self):
        a,b=self._revision_pair("研究人员在金桥广场开展行人流量观察。","研究报告在档案馆撰写。",
             ["第一版研究的观察地点是哪里？","最新版本研究的观察地点是哪里？"])
        self.assertIn("金桥广场",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_specific_instrument_latest_restricted(self):
        a,=self._revision_pair("We used an S-101 outdoor loudspeaker.","We used an S-357 outdoor loudspeaker.",
             ["Which loudspeaker model was used in the latest version?"],2)
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertEqual(a["uncertainty"]["level"],"permission_limited")

    def test_file_only_dotted_versions_no_history_fallback(self):
        (self.lib/"methods_v1.9.md").write_text("The coding software was Cedar.")
        (self.lib/"methods_v1.10.md").write_text("The coding software was Alder.")
        s=self.run_fixture(permissions={"methods_v1.10.md":"restricted"},
             questions=["Which coding software was used in the latest version?",
                        "Which coding software was used in v1.9?"])
        a,b=s["answers_result"]["answers"]
        self.assertEqual(a["uncertainty"]["level"],"permission_limited")
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertIn("Cedar",b["answer"])
        denied=next(f for f in s["library"]["files"] if not f["readable"])
        self.assertIsNone(denied["sha256"])
        self.assertFalse(denied["included_in_index"])

    def test_restricted_older_file_does_not_block_current(self):
        (self.lib/"notes_v1.md").write_text("采样间隔为十分钟。")
        (self.lib/"notes_v2.md").write_text("采样间隔为二十分钟。")
        a,b=self.run_fixture(permissions={"notes_v1.md":"restricted"},
              questions=["第一版的采样间隔是多少？","最新版本的采样间隔是多少？"])["answers_result"]["answers"]
        self.assertEqual(a["uncertainty"]["level"],"permission_limited")
        self.assertIn("二十分钟",b["answer"])

    def test_chinese_ordinal_above_ten(self):
        (self.lib/"notes_v11.md").write_text("采样间隔为五分钟。")
        (self.lib/"notes_v12.md").write_text("采样间隔为十分钟。")
        a,b=self.run_fixture(permissions={"notes_v12.md":"restricted"},
              questions=["第十一版的采样间隔是多少？","第十二版的采样间隔是多少？"])["answers_result"]["answers"]
        self.assertIn("五分钟",a["answer"])
        self.assertEqual(b["uncertainty"]["level"],"permission_limited")

    def test_alphabetic_instrument_not_participant_number(self):
        a,b=self._revision_pair("测量使用SKY-AB-C型天空质量计完成。","注册参与者编号为J-102。",
             ["第一版使用哪款天空质量计型号？","最新版本使用哪款天空质量计型号？"])
        self.assertIn("SKY-AB-C",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_coding_not_playback(self):
        a,b=self._revision_pair("编码工作使用 AtlasCoder 完成。","录音回放使用 SoundPad 完成。",
             ["第一版使用哪款编码软件？","最新版本使用哪款编码软件？"])
        self.assertIn("AtlasCoder",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_omitted_person_does_not_negate_instrument(self):
        a,b=self._revision_pair("操作员姓名未记录，现场使用的仪器型号为HR-54。",
              "仪器型号未登记，但操作员姓名已记录为李宁。",
              ["第一版中使用的仪器型号是什么？","最新版中使用的仪器型号是什么？"])
        self.assertIn("HR-54",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_omission_after_interval_preserves_quote(self):
        quote="The sampling interval was ten minutes, but the observer was not named."
        a,b=self._revision_pair(quote,"The sampling interval, however, was not reported.",
              ["What was the sampling interval in v1?","What was the sampling interval in v2?"])
        self.assertEqual([e["quote_full"] for e in a["evidence"]],[quote])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_omitted_funding_not_omitted_site(self):
        a,b=self._revision_pair("未记录资助来源，观察地点为东岸广场。","观察地点未记录，但资助来源为市级基金。",
              ["第一版的观察地点是哪里？","最新版的观察地点是哪里？"])
        self.assertIn("东岸广场",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_method_future_is_not_used(self):
        (self.lib/"note.md").write_text("The authors plan to use a sampling interval of 12 minutes for a future study.")
        a,b=self.run_fixture(questions=["What sampling interval was used in this study?",
                  "What sampling interval is planned for the future study?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertIn("12 minutes",b["answer"])

    def test_chinese_planned_observation_and_actual(self):
        (self.lib/"note.md").write_text("作者计划在后续研究中将滨河路作为新的实地观察点。\n\n本研究采用实地观察法，在文昌路设置定点观察位。")
        a,b=self.run_fixture(questions=["本次研究实际使用的观察地点是什么？","未来研究计划使用的观察地点是什么？"])["answers_result"]["answers"]
        self.assertIn("文昌路",a["answer"])
        self.assertNotIn("滨河路",a["answer"])
        self.assertIn("滨河路",b["answer"])
        self.assertNotIn("文昌路",b["answer"])

    def test_rejected_method_instrument(self):
        (self.lib/"note.md").write_text("The instrument model KX-392 was not used.")
        a,=self.run_fixture(questions=["Which instrument model was used?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_future_year_vs_completed_measurement(self):
        (self.lib/"protocol.md").write_text("明年我们将在公交客流观测中采用每十五分钟一次的采样间隔。")
        a,b=self.run_fixture(questions=["本研究实际使用的采样间隔是多少？","明年的采样间隔是多少？"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertIn("十五分钟",b["answer"])

    def test_instrument_scheduled_next_season(self):
        (self.lib/"note.md").write_text("Next season the EchoArc H-312 analyzer will take all measurements.")
        a,b=self.run_fixture(questions=["Which instrument model was used?",
                  "Which instrument model is planned for the next season?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertIn("H-312",b["answer"])

    def test_candidate_instrument_set_aside(self):
        (self.lib/"note.md").write_text("The instrument model Q-220 was set aside before the trial.")
        a,=self.run_fixture(questions=["Which instrument model was used?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_sampling_interval_rejected(self):
        (self.lib/"note.md").write_text("五分钟采样间隔在会议中被排除，最终未予采用。")
        a,=self.run_fixture(questions=["实际使用的采样间隔是多少？"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_accessibility_topic_not_permission_intent(self):
        a,b=self._revision_pair("The transcription tool was Speakeasy.","The transcription tool was WaveInk.",
              ["Which transcription tool was used for the lecture accessibility study in v1?",
               "Which files have restricted access?"],2)
        self.assertIn("Speakeasy",a["answer"])
        self.assertIn("methods_v2.md",b["answer"])

    def test_archive_name_without_schema(self):
        (self.lib/"methods.md").write_text("本研究依据的是南桥登记数据档案所收录的货物入库与编号记录。")
        for a in self.run_fixture(questions=["南桥登记数据档案按什么口径界定入库年份？",
               "南桥登记数据档案中用于比对货物变更的字段是如何编排的？"])["answers_result"]["answers"]:
            self.assertTrue(a["abstained"] and not a["evidence"])

    def test_archive_schema_supported(self):
        (self.lib/"methods.md").write_text("南桥登记数据档案的字段依次为编号、入库年份和货物类型。")
        a,=self.run_fixture(questions=["南桥登记数据档案的字段是如何编排的？"])["answers_result"]["answers"]
        self.assertIn("编号、入库年份和货物类型",a["answer"])

    def test_coding_transcripts_not_transcription(self):
        (self.lib/"methods.md").write_text("转写工作使用了声迹转写器。\n\n本研究选用编码软件云桥对转写文本进行编码。")
        a,=self.run_fixture(questions=["用来给访谈转写文本做编码的软件是什么？"])["answers_result"]["answers"]
        self.assertIn("云桥",a["answer"])
        self.assertNotIn("声迹转写器",a["answer"])

    def test_archive_aperture_is_not_year_criterion(self):
        (self.lib/"archive.md").write_text("天文数据档案的字段顺序为设备、望远镜口径、登记年份。")
        a,=self.run_fixture(questions=["天文数据档案中登记年份的定义是什么？"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_archive_definition_and_missing_field_order(self):
        (self.lib/"archive.md").write_text("The field order in the data archive is not documented.\n\nThe registration year is the calendar year of first entry.")
        a,b=self.run_fixture(questions=["What is the field order in the data archive?",
                 "What is the definition of the registration year in the data archive?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertIn("first entry",b["answer"])

    def test_sampling_interval_considered_only(self):
        (self.lib/"note.md").write_text("A sampling interval of every ten minutes was considered but not used for this study.")
        a,=self.run_fixture(questions=["Which sampling interval was actually used?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_passive_trial_and_swapped_question(self):
        (self.lib/"report.md").write_text("A randomized trial in Pine Hill found that word recall was increased by dictionary access.")
        a,b,c=self.run_fixture(questions=["Was word recall in Pine Hill changed by dictionary access?",
                  "Was dictionary access in Pine Hill changed by word recall?",
                  "Did word recall in Pine Hill change because dictionary access increased?"])["answers_result"]["answers"]
        self.assertIn("increased",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])
        self.assertIn("increased",c["answer"])

    def test_site_given_night_market_is_variable(self):
        (self.lib/"report.md").write_text("绿洲镇开展的一项随机对照试验发现，增加夜市摊位密度使傍晚步行客流明显上升。")
        a,b=self.run_fixture(questions=["在绿洲镇，夜市摊位密度的提高是否导致傍晚步行客流发生变化？",
                  "在飞沙镇，夜市摊位密度的提高是否导致傍晚步行客流发生变化？"])["answers_result"]["answers"]
        self.assertIn("绿洲镇",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_causal_site_subset_requires_explicit_evidence(self):
        (self.lib/"report.md").write_text("远山镇的一项随机试验发现导览时长使停留时间增加。")
        a,=self.run_fixture(questions=["在远山镇的博物馆中，停留时间是否由导览时长改变？"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_passive_reversed_is_not_support(self):
        (self.lib/"report.md").write_text("林水镇的随机试验发现，步行时长的增加是由照明强度引起的。")
        a,b=self.run_fixture(questions=["在林水镇，照明强度是否被步行时长所改变？",
              "在林水镇，步行时长的变化是否由照明强度所引起？"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertIn("林水镇",b["answer"])

    def test_causal_found_to_and_due_to(self):
        (self.lib/"source.md").write_text("In Arden, turnout was found to increase due to bus frequency in a randomized trial.")
        a,b=self.run_fixture(questions=["Did changes in turnout in Arden result from bus frequency?",
              "Did changes in bus frequency in Arden result from turnout?"])["answers_result"]["answers"]
        self.assertIn("turnout",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_discovery_verb_does_not_reverse_direction(self):
        (self.lib/"source.md").write_text("在清原镇的一项随机试验中，客流量被发现使等待时长增加。")
        a,b=self.run_fixture(questions=["在清原镇，客流量是否导致等待时长变化？",
               "在清原镇，等待时长是否导致客流量变化？"])["answers_result"]["answers"]
        self.assertIn("客流量",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_embedded_town_after_cause_not_ignored(self):
        (self.lib/"foreign.md").write_text("镜湖镇的一项随机试验发现，车流量导致噪声值升高。")
        for a in self.run_fixture(questions=["噪声值是否因车流量而在云林镇发生变化？",
                "噪声值是否因车流量在云林镇发生了变化？",
                "噪声值在云林镇是否因车流量而变化？"])["answers_result"]["answers"]:
            self.assertTrue(a["abstained"] and not a["evidence"])

    def test_embedded_town_matches_direction(self):
        (self.lib/"trial.md").write_text("云林镇的一项随机试验发现，车流量导致噪声值升高。")
        a,b=self.run_fixture(questions=["噪声值是否因车流量而在云林镇发生变化？",
                "车流量是否因噪声值而在云林镇发生变化？"])["answers_result"]["answers"]
        self.assertIn("云林镇",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_because_trailing_location(self):
        (self.lib/"trial.md").write_text("A randomized trial in Fairford found that rainfall caused stream flow to increase.")
        a,b=self.run_fixture(questions=["Did stream flow change because rainfall changed in Fairford?",
                "Did stream flow change because rainfall changed in Highbank?"])["answers_result"]["answers"]
        self.assertIn("Fairford",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_trailing_site_in_causal_question(self):
        (self.lib/"local.md").write_text("松岭镇的一项随机实验发现，照明强度使客流增加。")
        a,b=self.run_fixture(questions=["客流的变化是由照明强度造成的吗，在松岭镇？",
                  "客流的变化是由照明强度造成的吗，在谷雨镇？"])["answers_result"]["answers"]
        self.assertIn("松岭镇",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_venue_not_inferred_from_town(self):
        (self.lib/"other.md").write_text("A randomized trial at Amber Hall in Redford found that music caused turnout to increase.")
        (self.lib/"broad.md").write_text("A randomized trial in Redford found that music caused turnout to increase.")
        a,b=self.run_fixture(questions=["Did music cause changes in turnout at Pine Hall in Redford?",
                "Did music cause changes in turnout at Amber Hall in Redford?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])
        self.assertEqual([e["path"] for e in b["evidence"]],["library/other.md"])

    def test_chinese_venue_and_direction(self):
        (self.lib/"report.md").write_text("在清溪镇晴雪书房开展的随机试验发现，活动时长导致借阅量增加。")
        a,b,c=self.run_fixture(questions=["在清溪镇的晴雪书房里，借阅量的上升是否由活动时长引起？",
                "在清溪镇的云峰书房，借阅量是否由活动时长引起？",
                "在清溪镇的晴雪书房，活动时长是否由借阅量引起？"])["answers_result"]["answers"]
        self.assertIn("晴雪书房",a["answer"])
        self.assertTrue(all(z["abstained"] and not z["evidence"] for z in (b,c)))

    def test_experiment_can_contradict_question(self):
        (self.lib/"source.md").write_text("A randomized experiment in Whitby found that raising shade density caused visitor count to increase.")
        a,=self.run_fixture(questions=["Did an increase in shade density cause a decrease in visitor count in Whitby?"])["answers_result"]["answers"]
        self.assertIn("方向与提问相反",a["answer"])
        self.assertIn("结果上升",a["answer"])
        self.assertFalse(a["conflicts"])

    def test_disagreement_between_trials_with_same_exposure_increase(self):
        for name,direction in [("one","上升"),("two","下降")]:
            (self.lib/(name+".md")).write_text(f"在松溪镇开展的随机试验发现，提高日照时长使访客人数{direction}。")
        a,=self.run_fixture(questions=["在松溪镇，日照时长的增加是否导致访客人数的下降？"])["answers_result"]["answers"]
        self.assertEqual("conflicting",a["uncertainty"]["level"])
        self.assertEqual(2,len(a["evidence"]))
        self.assertNotIn("方向与提问",a["answer"])

    def test_unmentioned_subgroup_cannot_support_direction(self):
        (self.lib/"trial.md").write_text("A randomized trial in Ashton found that raising light intensity caused reading time to increase.")
        a,=self.run_fixture(questions=["Did an increase in light intensity cause an increase in reading time among students in Ashton?"])["answers_result"]["answers"]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_venue_of_and_other_venue(self):
        (self.lib/"note.md").write_text("A randomized experiment at the House of Maps in Arden found that street signs caused visit duration to increase.")
        a,b=self.run_fixture(questions=["Did street signs cause changes in visit duration at the House of Maps in Arden?",
               "Did street signs cause changes in visit duration at the House of Clocks in Arden?"])["answers_result"]["answers"]
        self.assertIn("House of Maps",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_duration_direction(self):
        (self.lib/"note.md").write_text("在南溪镇开展的一项随机实验发现，延长游览时长使游客满意度上升。")
        a=self.run_fixture(questions=["在南溪镇，游览时长的增加是否导致了游客满意度的下降？"])["answers_result"]["answers"][0]
        self.assertIn("方向与提问相反",a["answer"])

    def test_article_and_population(self):
        (self.lib/"note.md").write_text("A randomized trial in Wade found that raising the fare caused walking time to increase among painters.")
        a,b=self.run_fixture(questions=["Did an increase in fare cause a decrease in walking time among "+g+" in Wade?" for g in ("painters","teachers")])["answers_result"]["answers"]
        self.assertIn("方向与提问相反",a["answer"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_lowercase_population_place(self):
        (self.lib/"note.md").write_text("A randomized trial in ashton found that raising light intensity caused reading time to increase among artists.")
        a,b,c=self.run_fixture(questions=["Did an increase in light intensity cause a decrease in reading time among "+g+"?" for g in ("artists in ashton","singers in ashton","artists in milton")])["answers_result"]["answers"]
        self.assertIn("方向与提问相反",a["answer"])
        self.assertTrue(all(x["abstained"] and not x["evidence"] for x in (b,c)))

    def test_population_first_travel(self):
        (self.lib/"note.md").write_text("A randomized experiment found that fare changes caused wait time to increase in Dale for painters.")
        a,b=self.run_fixture(questions=["Among "+s+" in Dale, did fare changes cause changes in wait time?" for s in ["painters","teachers"]])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_occupation_qualifier(self):
        (self.lib/"note.md").write_text("一项随机实验发现，增加站点使东云镇乡村教师的通勤时间下降。")
        a,b,c=self.run_fixture(questions=["在东云镇，增加站点是否使"+s+"的通勤时间发生变化？" for s in ["乡村教师","小学教师","教师"]])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(all(item["abstained"] and not item["evidence"] for item in [b,c]))

    def test_teacher_population_specificity(self):
        (self.lib/"note.md").write_text("A randomized trial in Dale found that fare changes caused wait time to increase for primary teachers.")
        a,b,c=self.run_fixture(questions=["Did fare changes cause changes in wait time among "+s+" in Dale?" for s in ["primary teachers","teachers","music teachers"]])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(all(x["abstained"] and not x["evidence"] for x in [b,c]))

    def test_population_prefix_zh(self):
        (self.lib/"note.md").write_text("随机实验表明，青竹市的音乐教师增加练习时长后，节奏评分上升。")
        a,b,c=self.run_fixture(questions=["在青竹市的"+s+"中，练习时长是否会让节奏评分发生变化？" for s in ["音乐教师","教师","舞蹈教师"]])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(all(x["abstained"] and not x["evidence"] for x in [b,c]))

    def test_role_count_is_a_metric(self):
        (self.lib/"note.md").write_text("一项在松林镇星河广场开展的随机实验发现，摄影师人数使平均停留时间上升。")
        a=self.run_fixture(questions=["在松林镇的星河广场，摄影师人数的增加是否导致了平均停留时间的变化？"])["answers_result"]["answers"][0]
        self.assertTrue(a["evidence"] and not a["abstained"])

    def test_extended_group_prefix(self):
        (self.lib/"note.md").write_text("在松林镇进行的一项随机实验发现，临帖时长使小学教师的书写评分上升。")
        a,b=self.run_fixture(questions=[f"松林镇的{s}中，临帖时长是否引起了书写评分的变化？" for s in ("小学教师","教师")])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_qualified_role_suffix(self):
        (self.lib/"note.md").write_text("西河镇的随机实验发现，练习时间使爵士鼓手的节奏评分增加。")
        a,b=self.run_fixture(questions=[f"在西河镇，练习时间是否导致{s}的节奏评分发生变化？" for s in ("爵士鼓手","鼓手")])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_population_before_training(self):
        (self.lib/"note.md").write_text("随机实验发现，雕塑家在云石镇接受绘画训练后，色彩评分提高了。")
        a,b=self.run_fixture(questions=[f"在云石镇，绘画训练是否让{s}的色彩评分发生变化？" for s in ("雕塑家","作家")])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_conducted_then_published(self):
        (self.lib/"note.md").write_text("A randomized trial conducted in March 2013 and published in 2015 found that fare changes caused wait time to increase.")
        a,b=self.run_fixture(questions=[f"Did fare changes cause changes in wait time during the year {y}?" for y in (2013,2015)])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_publication_not_experiment_year(self):
        (self.lib/"note.md").write_text("A randomized experiment published online in 2008 found that rehearsal time caused pitch accuracy to increase.")
        a=self.run_fixture(questions=["In 2008, did rehearsal time cause changes in pitch accuracy?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_study_year_zh(self):
        (self.lib/"note.md").write_text("一项于2017年开展并于2019年发表的随机实验发现，练习时间使节奏评分降低。")
        a,b=self.run_fixture(questions=[f"练习时间是否在{y}年导致节奏评分发生变化？" for y in (2017,2019)])["answers_result"]["answers"]
        self.assertTrue(a["evidence"] and not a["abstained"])
        self.assertTrue(b["abstained"] and not b["evidence"])

    def test_registration_not_conduct(self):
        (self.lib/"note.md").write_text("2021年注册的一项随机实验发现，练习时间使节奏评分提高。")
        a=self.run_fixture(questions=["在2021年，练习时间是否导致节奏评分发生变化？"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_fronted_year_protocol(self):
        (self.lib/"note.md").write_text("In 2006 the protocol of a randomized experiment was registered, and the experiment found that rehearsal time caused pitch accuracy to increase.")
        a=self.run_fixture(questions=["Did rehearsal time cause changes in pitch accuracy in 2006?"])["answers_result"]["answers"][0]
        self.assertTrue(a["abstained"] and not a["evidence"])

    def test_fronted_year_trial(self):
        (self.lib/"note.md").write_text("In 2006, a randomized experiment found that rehearsal time caused pitch accuracy to increase.")
        a=self.run_fixture(questions=["Did rehearsal time cause changes in pitch accuracy in 2006?"])["answers_result"]["answers"][0]
        self.assertTrue(a["evidence"] and not a["abstained"])
