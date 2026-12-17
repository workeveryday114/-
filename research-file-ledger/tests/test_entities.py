import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import aliases
import notices


class TestAliases(unittest.TestCase):
    def test_same_hash_and_title_groups(self):
        records = [
            {"relpath": "a.txt", "kind": "file", "accepted": True, "sha256": "h1",
             "bytes": 1},
            {"relpath": "b.txt", "kind": "file", "accepted": True, "sha256": "h1",
             "bytes": 1},
            {"relpath": "c.docx", "kind": "file", "accepted": True, "sha256": "h2",
             "bytes": 2},
            {"relpath": "d.docx", "kind": "file", "accepted": True, "sha256": "h3",
             "bytes": 3},
        ]
        ingested = [{"source_relpath": item["relpath"],
                     "target_relpath": item["relpath"]} for item in records]
        metadata = {
            "c.docx": {"title": {"value": "Research Paper on File Systems"}},
            "d.docx": {"title": {"value": "Research paper on file-systems"}},
        }
        bundle = aliases.analyse(records, ingested, metadata)
        bases = {group["basis"] for group in bundle["groups"]}
        self.assertIn("same_sha256", bases)
        self.assertIn("title_similarity", bases)
        same = next(g for g in bundle["groups"] if g["basis"] == "same_sha256")
        self.assertEqual({m["relpath"] for m in same["members"]}, {"a.txt", "b.txt"})


class TestNotices(unittest.TestCase):
    def test_current_and_retired(self):
        rows = [{
            "source": "交接说明.md", "status": "extracted",
            "text": "第一行\nfinal 是旧稿。当前使用 P1234_2023_v2.txt。\n",
        }]
        ingested = [{"source_relpath": name, "target_relpath": name} for name in (
            "P1234_2023_v1.txt", "P1234_2023_v2.txt", "P1234_2023_final.txt")]
        bundle = notices.analyse(rows, ingested)
        self.assertEqual(bundle["current"]["path"], "P1234_2023_v2.txt")
        self.assertEqual(bundle["current"]["line"], 2)
        self.assertIn("P1234_2023_final.txt", bundle["retired"])
        self.assertFalse(bundle["conflict"])

    def test_conflicting_current_notes(self):
        rows = [{"source": "note.md", "status": "extracted",
                 "text": "当前使用 a.txt。当前使用 b.txt。\n"}]
        ingested = [{"source_relpath": "a.txt"}, {"source_relpath": "b.txt"}]
        bundle = notices.analyse(rows, ingested)
        self.assertTrue(bundle["conflict"])
        self.assertIsNone(bundle["current"])


if __name__ == "__main__":
    unittest.main()
