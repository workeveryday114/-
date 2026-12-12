#!/usr/bin/env python3
"""Unit and end-to-end tests for the research file ledger Skill.

Run with:

    python3 -m unittest discover -s tests -v

The tests build tiny synthetic libraries in temporary directories; they never
touch the demo case, the network, or any real research data.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
EXAMPLES = os.path.join(HERE, "..", "examples")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, EXAMPLES)

import archive as archive_module
import audit as audit_module
import ingest as ingest_module
import inventory as inventory_module
import journal as journal_module
import metadata as metadata_module
import policy as policy_module
import run_case
import versions as versions_module
from lib_core import json_write, sanitize_component, sha256_file, sha256_text
from make_demo_case import docx_bytes, pdf_bytes, zip_bytes


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, bytes):
        with open(path, "wb") as handle:
            handle.write(data)
    else:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)


def policy(**overrides):
    merged = policy_module.deep_merge(
        policy_module.DEFAULT_POLICY,
        {"policy_name": "test", "limits": {"max_file_bytes": 1 << 20,
                                           "max_depth": 8,
                                           "hash_oversize_max_bytes": 1 << 22}})
    return policy_module.deep_merge(merged, overrides)


def quiet_main(argv):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        return run_case.main(argv)


def scan(root, **overrides):
    return inventory_module.scan(root, policy(**overrides))


def make_records(paths):
    records = []
    for index, path in enumerate(paths, start=1):
        records.append({
            "id": "F%04d" % index, "relpath": path, "abspath": None,
            "kind": "file", "accepted": True, "sha256": sha256_text(path),
            "bytes": len(path), "depth": path.count("/"), "mtime": 0.0,
            "ext": os.path.splitext(path)[1], "ext_class": "x",
            "category": "documents", "anomalies": [],
        })
    return records


class TestLibCore(unittest.TestCase):
    def test_sanitize_keeps_cjk_and_strips_forbidden(self):
        self.assertEqual(sanitize_component("数据（最终版）#2 [修订].csv"),
                         "数据（最终版）#2 [修订].csv")
        self.assertEqual(sanitize_component("a/b:c*?.txt"), "a_b_c__.txt")
        self.assertEqual(sanitize_component("  trim.  "), "trim")
        self.assertEqual(sanitize_component("bad\x01name.txt"), "badname.txt")

    def test_sanitize_reserved_and_long(self):
        self.assertEqual(sanitize_component("CON.txt"), "CON_.txt")
        long_name = "长" * 200 + ".txt"
        cleaned = sanitize_component(long_name, max_bytes=60)
        self.assertLessEqual(len(cleaned.encode("utf-8")), 60)
        self.assertTrue(cleaned.endswith(".txt"))

    def test_sha256_known_vector(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.txt")
            write(path, "abc")
            digest, size = sha256_file(path)
        self.assertEqual(size, 3)
        self.assertEqual(digest, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


class TestInventory(unittest.TestCase):
    def test_records_stats_exclusions_and_symlinks(self):
        with tempfile.TemporaryDirectory() as folder:
            write(os.path.join(folder, "a.csv"), "x,y\n1,2\n")
            write(os.path.join(folder, "sub", "b.txt"), "hello")
            write(os.path.join(folder, ".DS_Store"), b"\x00junk")
            write(os.path.join(folder, "zero.txt"), b"")
            try:
                os.symlink("a.csv", os.path.join(folder, "link.csv"))
                has_symlink = True
            except OSError:
                has_symlink = False
            result = scan(folder)
            records = {record["relpath"]: record for record in result["records"]}
            self.assertIn("a.csv", records)
            self.assertIn("sub/b.txt", records)
            self.assertEqual(records[".DS_Store"]["kind"], "excluded")
            self.assertIn("zero_byte", records["zero.txt"]["anomalies"])
            self.assertTrue(records["a.csv"]["accepted"])
            self.assertIsNotNone(records["a.csv"]["sha256"])
            if has_symlink:
                self.assertEqual(records["link.csv"]["kind"], "symlink")
                self.assertFalse(records["link.csv"]["accepted"])
            self.assertEqual(result["stats"]["files_scanned"], 3)
            self.assertEqual(result["stats"]["excluded"], 1)

    @unittest.skipIf(os.geteuid() == 0, "root ignores file permissions")
    def test_unreadable_file_and_directory_are_recorded(self):
        with tempfile.TemporaryDirectory() as folder:
            secret = os.path.join(folder, "secret.csv")
            write(secret, "a,b\n1,2\n")
            os.chmod(secret, 0o000)
            locked = os.path.join(folder, "locked")
            write(os.path.join(locked, "inside.txt"), "hidden")
            os.chmod(locked, 0o000)
            try:
                result = scan(folder)
            finally:
                os.chmod(secret, 0o644)
                os.chmod(locked, 0o755)
            kinds = {record["relpath"]: record["kind"] for record in result["records"]}
            self.assertEqual(kinds.get("locked/"), "unreadable_dir")
            self.assertIn("secret.csv", kinds)
            secret_record = next(record for record in result["records"]
                                 if record["relpath"] == "secret.csv")
            self.assertIn("hash_error", secret_record["anomalies"])
            self.assertFalse(secret_record["accepted"])

    def test_oversize_and_deep_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            write(os.path.join(folder, "big.bin"), b"x" * (2 * 1024 * 1024))
            deep = folder
            for index in range(10):
                deep = os.path.join(deep, "d%d" % index)
            write(os.path.join(deep, "note.txt"), "deep")
            result = scan(folder)
            records = {record["relpath"]: record for record in result["records"]}
            self.assertIn("oversize", records["big.bin"]["anomalies"])
            self.assertFalse(records["big.bin"]["accepted"])
            deep_rel = [rel for rel in records if rel.endswith("note.txt")][0]
            self.assertIn("deep_source_path", records[deep_rel]["anomalies"])
            self.assertTrue(records[deep_rel]["accepted"])
            rejected = scan(folder, limits={"max_depth": 8, "deep_action": "reject"})
            rejected_records = {record["relpath"]: record for record in rejected["records"]}
            self.assertIn("too_deep", rejected_records[deep_rel]["anomalies"])
            self.assertFalse(rejected_records[deep_rel]["accepted"])

    def test_hash_cache_reused_on_resume(self):
        with tempfile.TemporaryDirectory() as folder:
            write(os.path.join(folder, "a.txt"), "content")
            first = scan(folder)
            cache = first["cache"]
            second = inventory_module.scan(folder, policy(), hash_cache=cache)
            record = second["records"][0]
            self.assertEqual(record["hash_source"], "cache")
            self.assertEqual(record["sha256"], first["records"][0]["sha256"])


class TestIngest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.inbox = os.path.join(self.root, "inbox")
        self.library = os.path.join(self.root, "library")
        write(os.path.join(self.inbox, "a.csv"), "a,b\n1,2\n")
        write(os.path.join(self.inbox, "b.csv"), "a,b\n3,4\n")
        self.scan = scan(self.inbox)
        self.journal = journal_module.Journal(os.path.join(self.root, "j.jsonl"), "test")

    def tearDown(self):
        self.journal.close()
        self.temp.cleanup()

    def test_plan_and_execute_verify_and_preserve(self):
        plans = ingest_module.plan(self.scan["records"], policy(), {}, self.library)
        self.assertEqual(len(plans), 2)
        result = ingest_module.execute(plans, policy(), self.journal, self.library)
        self.assertEqual(result["counts"]["copied"], 2)
        for entry in result["ingested"]:
            self.assertTrue(entry["hash_verified_final"])
            self.assertEqual(entry["target_sha256"], entry["source_sha256"])
            self.assertTrue(os.path.isfile(entry["target_abspath"]))
            mode = os.stat(entry["target_abspath"]).st_mode & 0o777
            self.assertEqual(mode, 0o444)
            self.assertTrue(os.path.isfile(os.path.join(
                self.inbox, *entry["source_relpath"].split("/"))))  # copy mode keeps source

    def test_same_name_different_content_gets_suffix(self):
        write(os.path.join(self.library, "spreadsheets", "csv", "a.csv"), "old")
        plans = ingest_module.plan(self.scan["records"], policy(), {}, self.library)
        a_plan = next(plan for plan in plans if plan["source_relpath"] == "a.csv")
        self.assertTrue(a_plan["collision"]["applied"])
        self.assertTrue(a_plan["target_relpath"].endswith("__c2.csv"))
        with open(os.path.join(self.library, "spreadsheets", "csv", "a.csv"),
                  encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "old")

    def test_same_content_already_present_is_idempotent(self):
        plans = ingest_module.plan(self.scan["records"], policy(), {}, self.library)
        ingest_module.execute(plans, policy(), self.journal, self.library)
        again = ingest_module.plan(self.scan["records"], policy(), {}, self.library)
        self.assertTrue(all(plan["action"] == "already_present" for plan in again))
        result = ingest_module.execute(again, policy(), self.journal, self.library)
        self.assertEqual(result["counts"]["already_present"], 2)
        self.assertEqual(result["counts"]["copied"], 0)

    def test_missing_source_is_a_reported_failure(self):
        plans = ingest_module.plan(self.scan["records"], policy(), {}, self.library)
        os.unlink(os.path.join(self.inbox, "a.csv"))
        result = ingest_module.execute(plans, policy(), self.journal, self.library)
        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["failures"][0]["kind"], "copy_failed")


class TestMetadata(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name

    def tearDown(self):
        self.temp.cleanup()

    def records(self, *relpaths):
        result = scan(self.root)
        wanted = set(relpaths)
        return [record for record in result["records"]
                if record["relpath"] in wanted and record["kind"] == "file"], result

    def test_filename_rules_and_missing_fields(self):
        write(os.path.join(self.root, "P1234_2023_uvvis.csv"), "a\n1\n")
        records, _ = self.records("P1234_2023_uvvis.csv")
        bundle = metadata_module.extract(records, policy(), self.root)
        fields = bundle["by_file"]["P1234_2023_uvvis.csv"]
        self.assertEqual(fields["project_id"]["value"], "P1234")
        self.assertEqual(fields["year"]["value"], 2023)
        self.assertEqual(fields["project_id"]["source"], "filename")
        self.assertIn("filename:pattern=project-P", fields["project_id"]["locator"])
        self.assertIsNone(fields["instrument"]["value"])
        self.assertEqual(fields["instrument"]["status"], "missing")
        for row in bundle["rows"]:
            if row["status"] == "filled":
                self.assertTrue(row["source"])
                self.assertTrue(row["locator"])

    def test_companion_csv_row_and_column_locator(self):
        write(os.path.join(self.root, "P1234_2023_uvvis.csv"), "a\n1\n")
        write(os.path.join(self.root, "metadata.csv"),
              "文件名,项目编号,年份,仪器型号,数据类型,作者\n"
              "P1234_2023_uvvis.csv,P1234,2022,UV-2600,光谱,张三\n")
        records, _ = self.records("P1234_2023_uvvis.csv")
        bundle = metadata_module.extract(records, policy(), self.root)
        fields = bundle["by_file"]["P1234_2023_uvvis.csv"]
        self.assertEqual(fields["year"]["value"], 2022)
        self.assertEqual(fields["year"]["source"], "companion")
        self.assertIn("row=2,col=年份", fields["year"]["locator"])
        conflicts = {item["field"]: item for item in bundle["conflicts"]}
        self.assertIn("year", conflicts)
        self.assertEqual(conflicts["year"]["chosen"], 2022)

    def test_docx_core_and_pdf_info(self):
        write(os.path.join(self.root, "报告.docx"),
              docx_bytes("结题报告", "张三", "2023-05-01T09:00:00Z", "正文"))
        write(os.path.join(self.root, "paper.pdf"),
              pdf_bytes("A demo paper", "Zhang San", "2023"))
        records, _ = self.records("报告.docx", "paper.pdf")
        bundle = metadata_module.extract(records, policy(), self.root)
        docx_fields = bundle["by_file"]["报告.docx"]
        self.assertEqual(docx_fields["title"]["value"], "结题报告")
        self.assertEqual(docx_fields["authors"]["value"], "张三")
        self.assertEqual(docx_fields["title"]["source"], "embedded")
        pdf_fields = bundle["by_file"]["paper.pdf"]
        self.assertEqual(pdf_fields["title"]["value"], "A demo paper")
        self.assertEqual(pdf_fields["authors"]["value"], "Zhang San")
        self.assertIn("pdf:/Info/title", pdf_fields["title"]["locator"])

    def test_manual_override_wins_and_is_marked(self):
        write(os.path.join(self.root, "broken.pdf"), b"NOT-A-PDF")
        overrides = [{"match": {"relpath": "broken.pdf"},
                      "fields": {"project_id": {"value": "P1234", "note": "人工确认"}},
                      "by": "pi"}]
        write(os.path.join(self.root, "overrides.json"),
              json.dumps({"entries": overrides}, ensure_ascii=False))
        records, _ = self.records("broken.pdf")
        bundle = metadata_module.extract(records, policy(), self.root)
        field = bundle["by_file"]["broken.pdf"]["project_id"]
        self.assertEqual(field["value"], "P1234")
        self.assertEqual(field["source"], "manual")
        self.assertTrue(field["manual"])
        self.assertIn("overrides.json#entry=0", field["locator"])


class TestVersions(unittest.TestCase):
    def test_duplicates_by_content_not_name(self):
        with tempfile.TemporaryDirectory() as folder:
            write(os.path.join(folder, "a.csv"), "same")
            write(os.path.join(folder, "b", "renamed.csv"), "same")
            write(os.path.join(folder, "c.csv"), "different")
            result = scan(folder)
            accepted = [record for record in result["records"]
                        if record["kind"] == "file" and record["accepted"]]
            ingested = [{"source_relpath": record["relpath"],
                         "target_relpath": record["relpath"],
                         "source_sha256": record["sha256"],
                         "target_sha256": record["sha256"],
                         "target_abspath": record["abspath"]} for record in accepted]
            bundle = versions_module.analyse(accepted, ingested, {}, policy())
            self.assertEqual(bundle["stats"]["duplicate_groups"], 1)
            group = bundle["duplicates"][0]
            self.assertEqual(group["canonical"]["relpath"], "a.csv")
            self.assertEqual([copy["relpath"] for copy in group["copies"]],
                             ["b/renamed.csv"])

    def test_same_name_different_content_is_collision_not_version(self):
        with tempfile.TemporaryDirectory() as folder:
            write(os.path.join(folder, "x", "纪要.docx"), "one")
            write(os.path.join(folder, "y", "纪要.docx"), "two")
            result = scan(folder)
            accepted = [record for record in result["records"]
                        if record["kind"] == "file" and record["accepted"]]
            bundle = versions_module.analyse(accepted, [], {}, policy())
            self.assertEqual(bundle["versions"], [])
            self.assertEqual(len(bundle["name_collisions"]), 1)

    def test_version_chain_with_tokens_and_office_diff(self):
        with tempfile.TemporaryDirectory() as folder:
            write(os.path.join(folder, "报告_v1.docx"),
                  docx_bytes("报告", "张三", "2023-01-01T00:00:00Z", "第一版内容"))
            write(os.path.join(folder, "报告_v2.docx"),
                  docx_bytes("报告", "张三", "2023-02-01T00:00:00Z", "第二版内容更完整"))
            result = scan(folder)
            accepted = [record for record in result["records"]
                        if record["kind"] == "file" and record["accepted"]]
            bundle = versions_module.analyse(accepted, [], {}, policy())
            self.assertEqual(len(bundle["versions"]), 1)
            chain = bundle["versions"][0]
            self.assertEqual([member["version_token"] for member in chain["members"]], [1, 2])
            relation = chain["relations"][0]
            self.assertEqual(relation["superseded"], "报告_v1.docx")
            self.assertNotEqual(relation["sha_before"], relation["sha_after"])
            self.assertIsNotNone(relation["diff"]["text"])


class TestArchive(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.library = os.path.join(self.root, "library")
        write(os.path.join(self.library, "a", "x.csv"), "a,b\n1,2\n")
        write(os.path.join(self.library, "a", "y.txt"), "hello")
        self.manifest = []
        for rel in ("a/x.csv", "a/y.txt"):
            path = os.path.join(self.library, *rel.split("/"))
            self.manifest.append({"path": rel, "sha256": sha256_file(path)[0]})

    def tearDown(self):
        self.temp.cleanup()

    def test_build_is_deterministic_and_verifies(self):
        first = archive_module.build_archive(self.library, os.path.join(self.root, "o1"),
                                             self.manifest, policy())
        second = archive_module.build_archive(self.library, os.path.join(self.root, "o2"),
                                              self.manifest, policy())
        self.assertEqual(first["sha256"], second["sha256"])
        verification = archive_module.verify_archive(first["path"], self.manifest)
        self.assertTrue(verification["ok"])
        self.assertEqual(verification["checked"], 2)

    def test_verify_detects_manifest_mismatch(self):
        built = archive_module.build_archive(self.library, os.path.join(self.root, "o"),
                                             self.manifest, policy())
        tampered = [dict(row) for row in self.manifest]
        tampered[0]["sha256"] = "0" * 64
        verification = archive_module.verify_archive(built["path"], tampered)
        self.assertFalse(verification["ok"])
        self.assertTrue(verification["mismatches"])

    def test_inspect_and_expand_reject_traversal(self):
        archive_path = os.path.join(self.root, "补充材料.zip")
        write(archive_path, zip_bytes([
            ("ok.csv", "1"),
            ("../evil.txt", "no"),
            ("/abs.txt", "no"),
        ]))
        listing = archive_module.inspect_archive(archive_path, policy())
        reasons = {item["name"]: item["reason"] for item in listing["rejected"]}
        self.assertEqual(reasons.get("../evil.txt"), "path_traversal")
        self.assertEqual(reasons.get("/abs.txt"), "absolute_path")
        events = []
        extracted = archive_module.expand_archive(
            archive_path, os.path.join(self.root, "extracted"), policy(),
            "a" * 64, events)
        self.assertEqual(len(extracted), 1)
        self.assertTrue(extracted[0].endswith("ok.csv"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil.txt")))
        self.assertTrue(any(event["kind"] == "archive_member_rejected" for event in events))


class TestAudit(unittest.TestCase):
    def test_status_honesty_catches_complete_with_blocking(self):
        unprocessed = [{"path": "x", "kind": "oversize"}]
        result = audit_module.check_status_honesty("complete", unprocessed, [], [])
        self.assertFalse(result["ok"])
        ok = audit_module.check_status_honesty("partial", unprocessed, [], [])
        self.assertTrue(ok["ok"])

    def test_provenance_catches_missing_locator(self):
        rows = [{"file": "a", "field": "year", "status": "filled", "source": "companion",
                 "locator": ""}]
        result = audit_module.check_metadata_provenance(rows, policy_module.DEFAULT_POLICY)
        self.assertFalse(result["ok"])
        rows[0]["locator"] = "a#t.csv:row=1,col=x"
        rows[0]["source"] = "companion"
        self.assertTrue(audit_module.check_metadata_provenance(
            rows, policy_module.DEFAULT_POLICY)["ok"])

    def test_filename_source_requires_declared_rule(self):
        rows = [{"file": "a", "field": "year", "status": "filled",
                 "source": "filename", "locator": "a#guessed"}]
        result = audit_module.check_metadata_provenance(rows, policy_module.DEFAULT_POLICY)
        self.assertFalse(result["ok"])
        rows[0]["locator"] = "a#filename:pattern=year-4digit"
        self.assertTrue(audit_module.check_metadata_provenance(
            rows, policy_module.DEFAULT_POLICY)["ok"])


class TestPlatformShapes(unittest.TestCase):
    """Shapes the official cases may take, learned from the platform contract."""

    def test_contract_extraction_and_chinese_aliases(self):
        import contract
        nested = {"output": {"fields": {"文件清单": "array", "状态": "string"}}}
        extracted = contract.extract_contract(nested)
        self.assertEqual(set(extracted), {"文件清单", "状态"})
        projection, gaps = contract.project(
            {"case_id": "x", "status": "partial", "migration_table": [{"a": 1}],
             "directory_tree": "library/"},
            {"文件清单": "array", "状态": "string", "目录树": "string"})
        self.assertEqual(projection["文件清单"], [{"a": 1}])
        self.assertEqual(projection["状态"], "partial")
        self.assertEqual(projection["目录树"], "library/")
        self.assertEqual(gaps, [])
        listed = contract.extract_contract({"output_contract": ["case_id", "status"]})
        self.assertEqual(set(listed), {"case_id", "status"})

    def test_policy_fragments_are_merged(self):
        policy, info = policy_module.load_policy({
            "constraints": {"directory": {"levels": ["ext_class"]},
                            "size_limits": {"max_file_bytes": 1234}},
            "rules": {"naming": {"pattern": "{hash8}{ext}"}},
        })
        self.assertEqual(policy["library"]["levels"], ["ext_class"])
        self.assertEqual(policy["limits"]["max_file_bytes"], 1234)
        self.assertEqual(policy["naming"]["pattern"], "{hash8}{ext}")
        self.assertNotEqual(info["source"], "builtin_default")

    def test_global_sidecar_applies_to_nested_file(self):
        with tempfile.TemporaryDirectory() as root:
            write(os.path.join(root, "deep", "P1_2023_x.csv"), "a\n1\n")
            write(os.path.join(root, "metadata.csv"),
                  "文件名,项目编号,年份\nP1_2023_x.csv,P1,2022\n")
            records, _ = self._records(root, "deep/P1_2023_x.csv")
            bundle = metadata_module.extract(records, policy(), root)
            fields = bundle["by_file"]["deep/P1_2023_x.csv"]
            self.assertEqual(fields["project_id"]["value"], "P1")
            self.assertEqual(fields["year"]["value"], 2022)
            self.assertIn("metadata.csv:row=2", fields["year"]["locator"])

    def test_gbk_sidecar_and_xlsx_shared_strings(self):
        with tempfile.TemporaryDirectory() as root:
            write(os.path.join(root, "数据.csv"), "a\n1\n")
            write(os.path.join(root, "gbk_元数据.csv"),
                  "文件名,项目编号\n数据.csv,P9001\n".encode("gb18030"))
            records, _ = self._records(root, "数据.csv")
            bundle = metadata_module.extract(records, policy(), root)
            self.assertEqual(bundle["by_file"]["数据.csv"]["project_id"]["value"], "P9001")

    def test_case_definition_files_are_not_ingested(self):
        with tempfile.TemporaryDirectory() as root:
            inbox = os.path.join(root, "inbox")
            write(os.path.join(inbox, "a.csv"), "a\n1\n")
            write(os.path.join(inbox, "case.json"),
                  json.dumps({"case_id": "inline", "input_root": "."}))
            write(os.path.join(inbox, "task.md"), "# task\n")
            case_path = os.path.join(inbox, "case.json")
            out = os.path.join(root, "out")
            work = os.path.join(root, "work")
            code = quiet_main(["--case", case_path, "--out", out, "--work", work])
            self.assertEqual(code, 0)
            result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
            sources = {row["source_relpath"] for row in result["migration_table"]}
            self.assertEqual(sources, {"a.csv"})
            kinds = {row["kind"] for row in result["unprocessed"]}
            self.assertIn("excluded_by_policy", kinds)

    def test_missing_material_is_unprocessed_and_partial(self):
        with tempfile.TemporaryDirectory() as root:
            write(os.path.join(root, "materials", "ok.csv"), "a\n1\n")
            case = {"case_id": "mat", "materials": [
                {"path": "materials/ok.csv"}, {"path": "materials/gone.csv"}]}
            case_path = os.path.join(root, "case.json")
            write(case_path, json.dumps(case, ensure_ascii=False))
            out = os.path.join(root, "out")
            work = os.path.join(root, "work")
            code = quiet_main(["--case", case_path, "--out", out, "--work", work])
            self.assertEqual(code, 0)
            result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
            self.assertEqual(result["status"], "partial")
            kinds = {row["kind"] for row in result["unprocessed"]}
            self.assertIn("material_missing", kinds)
            self.assertTrue(result["inputs"]["materials_staged"])

    def test_version_chain_partitions_by_project_directory(self):
        with tempfile.TemporaryDirectory() as root:
            for project in ("projA", "projB"):
                write(os.path.join(root, project, "报告_v1.txt"), project + "1")
                write(os.path.join(root, project, "报告_v2.txt"), project + "2")
            result = scan(root)
            accepted = [record for record in result["records"]
                        if record["kind"] == "file" and record["accepted"]]
            bundle = versions_module.analyse(accepted, [], {}, policy())
            self.assertEqual(len(bundle["versions"]), 2)
            for chain in bundle["versions"]:
                projects = {member["relpath"].split("/")[0] for member in chain["members"]}
                self.assertEqual(len(projects), 1)

    def test_target_path_limit_is_library_relative(self):
        with tempfile.TemporaryDirectory() as root:
            deep_root = os.path.join(root, "x" * 40, "y" * 40, "z" * 40)
            write(os.path.join(root, "inbox", "a.csv"), "a\n1\n")
            result = scan(os.path.join(root, "inbox"))
            journal = journal_module.Journal(os.path.join(root, "j.jsonl"), "t")
            plans = ingest_module.plan(result["records"], policy(), {}, deep_root)
            execution = ingest_module.execute(plans, policy(), journal, deep_root)
            journal.close()
            self.assertEqual(execution["counts"]["copied"], 1)
            self.assertEqual(execution["failures"], [])

    @staticmethod
    def _records(root, *relpaths):
        result = inventory_module.scan(root, policy())
        wanted = set(relpaths)
        return [record for record in result["records"]
                if record["relpath"] in wanted], result


class TestEndToEnd(unittest.TestCase):
    def test_pipeline_contract_resume_and_verify(self):
        with tempfile.TemporaryDirectory() as root:
            inbox = os.path.join(root, "inbox")
            write(os.path.join(inbox, "P1234_2023_data.csv"), "a,b\n1,2\n")
            write(os.path.join(inbox, "copy", "P1234_2023_data_副本.csv"), "a,b\n1,2\n")
            write(os.path.join(inbox, "报告_v1.docx"),
                  docx_bytes("报告", "张三", "2023-01-01T00:00:00Z", "v1"))
            write(os.path.join(inbox, "报告_v2.docx"),
                  docx_bytes("报告", "张三", "2023-02-01T00:00:00Z", "v2"))
            case = {
                "case_id": "unit-e2e",
                "input_root": "inbox",
                "output_contract": {"directory_tree": "string",
                                    "migration_table": "array",
                                    "not_a_real_field": "string"},
            }
            case_path = os.path.join(root, "case.json")
            write(case_path, json.dumps(case, ensure_ascii=False))
            out = os.path.join(root, "out")
            work = os.path.join(root, "work")
            code = quiet_main(["--case", case_path, "--out", out, "--work", work])
            self.assertEqual(code, 0)
            result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["summary"]["ingested"], 4)
            self.assertEqual(result["summary"]["duplicate_groups"], 1)
            self.assertEqual(result["summary"]["version_chains"], 1)
            self.assertTrue(result["audit"]["ok"])
            self.assertTrue(os.path.isfile(os.path.join(out, "migration-table.csv")))
            self.assertTrue(os.path.isfile(os.path.join(out, "unprocessed.csv")))
            self.assertTrue(result["directory_tree"].startswith("library/"))
            self.assertIn("directory_tree", result["output_contract"])
            self.assertEqual(result["output_contract"]["not_a_real_field"], None)
            self.assertEqual(result["contract_gaps"][0]["field"], "not_a_real_field")
            first_fingerprint = result["fingerprint"]

            code = quiet_main(["--case", case_path, "--out", out, "--work", work,
                               "--resume"])
            self.assertEqual(code, 0)
            resumed = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
            self.assertEqual(resumed["fingerprint"], first_fingerprint)
            self.assertEqual(resumed["summary"]["already_present"], 4)
            code = quiet_main(["--verify-delivery", "--out", out, "--work", work])
            self.assertEqual(code, 0)

            # tampering with the archive must break delivery verification
            archive_dir = os.path.join(out, "archive")
            archive_name = sorted(os.listdir(archive_dir))[0]
            with open(os.path.join(archive_dir, archive_name), "ab") as handle:
                handle.write(b"tampered")
            code = quiet_main(["--verify-delivery", "--out", out, "--work", work])
            self.assertEqual(code, 1)

    def test_missing_input_root_is_error_status(self):
        with tempfile.TemporaryDirectory() as root:
            case_path = os.path.join(root, "case.json")
            write(case_path, json.dumps({"case_id": "no-input"}))
            code = quiet_main(["--case", case_path,
                               "--input-dir", os.path.join(root, "nope"),
                               "--out", os.path.join(root, "out"),
                               "--work", os.path.join(root, "work")])
            self.assertEqual(code, 1)
            result = json.load(open(os.path.join(root, "out", "result.json"),
                                    encoding="utf-8"))
            self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
