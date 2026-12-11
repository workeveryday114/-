"""Offline regression tests for the citation-tracking Skill.

Run with:

    python3 -m unittest discover -s tests -v

Every test uses synthetic, clearly fictional identifiers and materials.  No
network access is used and no official case answer is embedded.
"""

from __future__ import annotations

import copy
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
sys.path.insert(0, str(SCRIPTS))

import audit  # noqa: E402
import case_input  # noqa: E402
import graph as graph_module  # noqa: E402
import run_case  # noqa: E402
import sources  # noqa: E402


def crossref(doi, title, authors, year, venue="Journal of Testing", references=None,
             relation=None, updated_by=None, reference_count=None, pmid=None, cited_by=None):
    message = {
        "DOI": doi,
        "title": [title],
        "author": [{"family": name.split()[-1], "given": " ".join(name.split()[:-1])} for name in authors],
        "issued": {"date-parts": [[year]]},
        "container-title": [venue],
        "type": "journal-article",
    }
    if references is not None:
        message["reference"] = references
        if reference_count is None:
            reference_count = len(references)
    if reference_count is not None:
        message["reference-count"] = reference_count
    if relation is not None:
        message["relation"] = relation
    if updated_by is not None:
        message["updated-by"] = updated_by
    if pmid is not None:
        message["PMID"] = pmid
    if cited_by is not None:
        message["is-referenced-by-count"] = cited_by
    return {"status": "ok", "message": message}


def reference(doi=None, title="", authors="", year="", unstructured="", venue=""):
    item = {}
    if doi:
        item["DOI"] = doi
    if title:
        item["article-title"] = title
    if authors:
        item["author"] = authors
    if year:
        item["year"] = year
    if unstructured:
        item["unstructured"] = unstructured
    if venue:
        item["journal-title"] = venue
    return item


def epmc(request_id="12345678", source="MED", references=None, citations=None, hit_count=None,
         corrections=None):
    payload = {"version": "6.9", "request": {"id": request_id, "source": source}}
    if references is not None:
        payload["referenceList"] = {"reference": references}
    if citations is not None:
        payload["citationList"] = {"citation": citations}
    if hit_count is not None:
        payload["hitCount"] = hit_count
    if corrections is not None:
        payload["commentCorrectionList"] = {"commentCorrection": corrections}
    return payload


def epmc_entry(doi, title, authors, year, source="MED", ident="111"):
    return {"id": ident, "source": source, "title": title, "authorString": authors,
            "pubYear": str(year), "doi": doi}


class CitationCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.materials = self.tmp / "materials"
        self.materials.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, data):
        path = self.materials / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return "materials/" + name

    def run_case(self, case, sources, direction="both", max_depth=2, auto_discover=False, k=None):
        case = {"case_id": case.get("case_id", "test-case"), **case}
        case["sources"] = sources
        case.setdefault("direction", direction)
        case.setdefault("max_depth", max_depth)
        case_path = self.tmp / "case.json"
        case_path.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
        loaded = case_input.read_case(case_path)
        config = {
            "out": self.tmp / "out" / "result.json",
            "work_dir": self.tmp / "work",
            "input_dir": self.tmp,
            "direction": direction,
            "max_depth": max_depth,
            "k": k,
            "auto_discover": auto_discover,
        }
        payload, canonical, report = run_case.solve(loaded, case_path, config)
        return payload, canonical, report

    def edges(self, payload):
        return {(edge["from"], edge["to"], edge["direction"]): edge for edge in payload["edges"]}

    def candidates(self, payload):
        return {candidate["id"]: candidate for candidate in payload["candidates"]}

    def seed_id(self, payload):
        return payload["seeds"][0]["id"]


class DirectionAndPathTests(CitationCase):
    def test_reference_and_citation_direction(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed study", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/method.1",
                                                                   unstructured="Doe A. Method paper. 2018. doi:10.5555/method.1")])),
            self.write("epmc.json", epmc(citations=[epmc_entry("10.5555/follow.1", "Follow-up", "Lee C.", 2022)])),
            self.write("method.json", crossref("10.5555/method.1", "Method paper", ["Ann Doe"], 2018)),
            self.write("follow.json", crossref("10.5555/follow.1", "Follow-up", ["Cara Lee"], 2022)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1", "pmid": "12345678"}]}, paths)
        edges = self.edges(payload)
        self.assertIn(("doi:10.5555/seed.1", "doi:10.5555/method.1", "reference"), edges)
        self.assertIn(("doi:10.5555/follow.1", "doi:10.5555/seed.1", "citation"), edges)
        self.assertNotIn(("doi:10.5555/method.1", "doi:10.5555/seed.1", "citation"), edges)
        self.assertTrue(report["ok"], report["blocking"])

    def test_two_hop_path_is_not_reported_as_direct(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed study", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/method.1")])),
            self.write("method.json", crossref("10.5555/method.1", "Method paper", ["Ann Doe"], 2018,
                                               references=[reference("10.5555/theory.1")])),
            self.write("theory.json", crossref("10.5555/theory.1", "Theory", ["Bob Roe"], 2017)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        by_target = {path["to"]: path for path in payload["paths"]}
        theory = by_target["doi:10.5555/theory.1"]
        self.assertEqual(theory["depth"], 2)
        self.assertFalse(theory["direct"])
        self.assertEqual(len(theory["hops"]), 2)
        for hop in theory["hops"]:
            self.assertTrue(hop["locator"])
            self.assertTrue(hop["evidence"])
            self.assertTrue(hop["edge_id"])
        self.assertTrue(report["ok"], report["blocking"])

    def test_broken_edge_is_reported_and_not_invented(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed study", ["Jane Smith"], 2020,
                                             references=[{"unstructured": "In press."}])),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        self.assertEqual(payload["edges"], [])
        self.assertEqual(payload["coverage"]["unresolved_edges"], 1)
        self.assertIn("unresolved_citation_edges", [gap["kind"] for gap in payload["coverage"]["gaps"]])
        self.assertIn(payload["status"], ("empty", "partial"))
        self.assertTrue(report["ok"], report["blocking"])

    def test_path_avoids_cycle_and_prefers_direct(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/a.1"), reference("10.5555/b.1")])),
            self.write("a.json", crossref("10.5555/a.1", "A", ["Ann Doe"], 2019,
                                          references=[reference("10.5555/b.1")])),
            self.write("b.json", crossref("10.5555/b.1", "B", ["Bob Roe"], 2018,
                                          references=[reference("10.5555/a.1")])),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        by_target = {path["to"]: path for path in payload["paths"]}
        self.assertEqual(by_target["doi:10.5555/b.1"]["depth"], 1)
        self.assertTrue(by_target["doi:10.5555/b.1"]["direct"])
        self.assertTrue(report["ok"], report["blocking"])


class IdentityTests(CitationCase):
    def test_same_title_different_author_not_merged(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/a.1"), reference("10.5555/b.1")])),
            self.write("a.json", crossref("10.5555/a.1", "Shared title", ["Alice Alpha"], 2020)),
            self.write("b.json", crossref("10.5555/b.1", "Shared title", ["Bob Beta"], 2020)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        candidates = self.candidates(payload)
        self.assertIn("doi:10.5555/a.1", candidates)
        self.assertIn("doi:10.5555/b.1", candidates)
        duplicates = [item for item in payload["uncertainty"] if item["kind"] == "possible_unmerged_version"]
        self.assertTrue(any(item.get("reason") == "same_title_different_first_author" for item in duplicates))

    def test_same_work_different_title_requires_relation(self):
        paths = [
            self.write("paper.json", crossref("10.5555/journal.1", "Published title", ["Jane Smith"], 2021,
                                              relation={"is-preprint-of": [
                                                  {"id": "10.5555/preprint.1", "id-type": "doi",
                                                   "asserted-by": "subject"}]})),
            self.write("preprint.json", crossref("10.5555/preprint.1", "A different preprint title",
                                                 ["Jane Smith"], 2020, venue="arXiv")),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/journal.1"}]}, paths)
        self.assertEqual(len(payload["seeds"]), 1)
        clusters = [cluster for cluster in payload["version_clusters"]
                    if cluster["canonical_work_id"] == "doi:10.5555/journal.1"]
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0]["members"]), 2)
        self.assertTrue(clusters[0]["merge_evidence"])

    def test_preprint_and_journal_versions_merge_with_evidence(self):
        paths = [
            self.write("paper.json", crossref("10.5555/journal.1", "A study", ["Jane Smith"], 2021,
                                              relation={"is-preprint-of": [
                                                  {"id": "10.5555/preprint.1", "id-type": "doi"}]})),
            self.write("preprint.json", crossref("10.5555/preprint.1", "A study", ["Jane Smith"], 2020,
                                                 venue="arXiv")),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/journal.1"}]}, paths)
        seed = payload["seeds"][0]
        self.assertEqual(seed["version_status"], "published")
        cluster = payload["version_clusters"][0]
        self.assertEqual({member["version_status"] for member in cluster["members"]},
                         {"preprint", "published"})
        self.assertTrue(cluster["merge_evidence"])
        self.assertTrue(cluster["conflicts"])

    def test_conflicting_metadata_is_preserved(self):
        paths = [
            self.write("a.json", crossref("10.5555/paper.1", "A study", ["Jane Smith"], 2020, venue="Journal A")),
            self.write("b.json", crossref("10.5555/paper.1", "A study", ["Jane Smith"], 2021, venue="Journal B")),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/paper.1"}]}, paths)
        self.assertEqual(payload["coverage"]["works"], 1)
        # A single-version work with conflicting metadata is not a version
        # cluster; the conflict stays on the candidate and identity record.
        candidate = payload["seeds"][0]
        fields = {conflict["field"] for conflict in candidate["conflicts"]}
        self.assertIn("year", fields)
        self.assertIn("venue", fields)
        values = [item["value"] for conflict in candidate["conflicts"]
                  for item in conflict["values"] if conflict["field"] == "year"]
        self.assertEqual(set(values), {2020, 2021})
        self.assertTrue(candidate["conflicts"])
        conflict_clusters = payload.get("metadata_conflict_clusters", [])
        self.assertTrue(any("doi:10.5555/paper.1" in cluster.get("work_id", "")
                            for cluster in conflict_clusters))

    def test_duplicate_edge_is_deduplicated(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/method.1"),
                                                         reference("10.5555/method.1")])),
            self.write("epmc.json", epmc(references=[epmc_entry("10.5555/method.1", "Method", "Doe A.", 2018)])),
            self.write("method.json", crossref("10.5555/method.1", "Method", ["Ann Doe"], 2018)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1", "pmid": "12345678"}]}, paths)
        matching = [edge for edge in payload["edges"]
                    if edge["from"] == "doi:10.5555/seed.1" and edge["to"] == "doi:10.5555/method.1"]
        self.assertEqual(len(matching), 1)
        self.assertGreaterEqual(len(matching[0]["locations"]), 2)



class ProviderFormatTests(CitationCase):
    def test_jsonl_provider_responses_are_merged(self):
        lines = [
            json.dumps(crossref("10.5555/seed.jl", "Seed", ["Jane Smith"], 2020,
                                references=[reference("10.5555/method.jl")])),
            json.dumps(crossref("10.5555/method.jl", "Method", ["Ann Doe"], 2018)),
        ]
        paths = [self.write("responses.jsonl", "\n".join(lines))]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.jl"}]}, paths,
                                                   direction="backward")
        self.assertEqual(payload["status"], "complete")
        self.assertEqual(len(payload["edges"]), 1)
        self.assertEqual(payload["edges"][0]["to"], "doi:10.5555/method.jl")

    def test_semantic_scholar_references_and_citations(self):
        s2 = {
            "paperId": "S1", "externalIds": {"DOI": "10.5555/seed.s2"}, "title": "S2 Seed",
            "year": 2020, "venue": "J", "authors": [{"name": "Jane Smith"}],
            "referenceCount": 1, "citationCount": 1,
            "references": [{"citedPaper": {"paperId": "S2", "externalIds": {"DOI": "10.5555/method.s2"},
                                           "title": "S2 Method", "year": 2018,
                                           "authors": [{"name": "Ann Doe"}]}}],
            "citations": [{"citingPaper": {"paperId": "S3", "externalIds": {"DOI": "10.5555/follow.s2"},
                                           "title": "S2 Follow", "year": 2022,
                                           "authors": [{"name": "Cara Lee"}]}}],
        }
        paths = [self.write("s2.json", s2)]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.s2"}]}, paths)
        self.assertEqual(payload["status"], "complete")
        edges = {(edge["from"], edge["to"], edge["direction"]) for edge in payload["edges"]}
        self.assertIn(("doi:10.5555/seed.s2", "doi:10.5555/method.s2", "reference"), edges)
        self.assertIn(("doi:10.5555/follow.s2", "doi:10.5555/seed.s2", "citation"), edges)

class StatusAndContractTests(CitationCase):
    def test_empty_graph_returns_empty_status(self):
        paths = [self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                                  references=[], reference_count=0))]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths,
                                                   direction="backward")
        self.assertEqual(payload["status"], "empty")
        self.assertEqual(payload["candidates"], [])
        self.assertTrue(any(gap["kind"] in ("no_reference_list", "backward_direction_unavailable",
                                            "no_citation_edges")
                            for gap in payload["coverage"]["gaps"]))
        self.assertTrue(report["ok"], report["blocking"])

    def test_partial_window_sets_partial_status(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020)),
            self.write("epmc.json", epmc(citations=[epmc_entry("10.5555/follow.1", "Follow", "Lee C.", 2022)],
                                         hit_count=10)),
            self.write("follow.json", crossref("10.5555/follow.1", "Follow", ["Cara Lee"], 2022)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1", "pmid": "12345678"}]}, paths)
        self.assertEqual(payload["status"], "partial")
        self.assertTrue(payload["coverage"]["incomplete_windows"])
        self.assertIn("incomplete_window", [gap["kind"] for gap in payload["coverage"]["gaps"]])

    def test_contract_aliases_keep_case_id(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/method.1")])),
            self.write("method.json", crossref("10.5555/method.1", "Method", ["Ann Doe"], 2018)),
        ]
        output_contract = {
            "case_id": "original",
            "seeds": "seed papers",
            "citation_edges": "evidence edges",
            "papers": "ranked works",
            "citation_paths": "routes",
            "versions": "clusters",
            "status": "status",
            "uncertainty": "limits",
        }
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}],
                                                    "output_contract": output_contract}, paths)
        self.assertEqual(payload["case_id"], "test-case")
        self.assertIn("seeds", payload)
        self.assertIn("edges", payload)
        self.assertIn("candidates", payload)
        self.assertIn("paths", payload)
        self.assertIn("version_clusters", payload)
        self.assertTrue(report["ok"], report["blocking"])

    def test_contract_unknown_required_field_marks_partial(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/method.1")])),
            self.write("method.json", crossref("10.5555/method.1", "Method", ["Ann Doe"], 2018)),
        ]
        contract = {"required_fields": ["case_id", "candidates", "mystery_field"]}
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}],
                                                    "output_contract": contract}, paths)
        self.assertIn("mystery_field", payload)
        self.assertIsNone(payload["mystery_field"])
        self.assertEqual(payload["status"], "partial")
        self.assertIn("unresolved_contract_fields",
                      [item["kind"] for item in payload.get("uncertainty", [])])


class RelatedDiscoveryTests(CitationCase):
    def test_co_citation_has_structured_basis(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/bridge1.1"),
                                                         reference("10.5555/bridge2.1")])),
            self.write("bridge1.json", crossref("10.5555/bridge1.1", "Bridge one", ["Mia Park"], 2019,
                                                references=[reference("10.5555/a.1"),
                                                            reference("10.5555/b.1")])),
            self.write("bridge2.json", crossref("10.5555/bridge2.1", "Bridge two", ["Nia Park"], 2019,
                                                references=[reference("10.5555/a.1"),
                                                            reference("10.5555/b.1")])),
            self.write("a.json", crossref("10.5555/a.1", "Alpha", ["Ann Doe"], 2019)),
            self.write("b.json", crossref("10.5555/b.1", "Beta", ["Bob Roe"], 2018)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        related = [edge for edge in payload["edges"] if edge["direction"] == "related"
                   and edge["relation_type"] == "co_citation"]
        self.assertTrue(related)
        self.assertTrue(related[0]["basis"])
        self.assertIn("Co-cited", related[0]["evidence"])
        self.assertIn(related[0]["source"], {"Crossref", "Local material"})

    def test_topic_overlap_alone_does_not_create_related_edge(self):
        paths = [
            self.write("seed1.json", crossref("10.5555/seed.1", "Seed one", ["Jane Smith"], 2020,
                                              references=[reference("10.5555/a.1")])),
            self.write("seed2.json", crossref("10.5555/seed.2", "Seed two", ["John Brown"], 2021,
                                              references=[reference("10.5555/b.1")])),
            self.write("a.json", crossref("10.5555/a.1", "Deep learning for citation graphs",
                                          ["Ann Doe"], 2019)),
            self.write("b.json", crossref("10.5555/b.1", "Deep learning for citation networks",
                                          ["Bob Roe"], 2018)),
        ]
        payload, canonical, report = self.run_case(
            {"seeds": [{"doi": "10.5555/seed.1"}, {"doi": "10.5555/seed.2"}]}, paths)
        pair = {"doi:10.5555/a.1", "doi:10.5555/b.1"}
        related = [edge for edge in payload["edges"] if edge["direction"] == "related"
                   and {edge["from"], edge["to"]} == pair]
        self.assertEqual(related, [])

    def test_related_edge_without_relation_type_is_rejected(self):
        declared = {"edges": [
            {"from": "10.5555/a.1", "to": "10.5555/b.1", "direction": "related",
             "source": "declared", "locator": "/edges/0", "evidence": "looks related"},
        ]}
        paths = [
            self.write("graph.json", declared),
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/a.1")])),
            self.write("a.json", crossref("10.5555/a.1", "Alpha", ["Ann Doe"], 2019,
                                          references=[reference("10.5555/b.1")])),
            self.write("b.json", crossref("10.5555/b.1", "Beta", ["Bob Roe"], 2018)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        related = [edge for edge in payload["edges"] if edge["direction"] == "related"]
        self.assertEqual(related, [])
        self.assertTrue(any(fault["kind"] == "related_edge_without_relation_type"
                            for material in (canonical.get("coverage", {}).get("source_assessment") or [])
                            for fault in material.get("faults", [])))


class EditorialAndAuditTests(CitationCase):
    def test_retraction_flags_and_not_merged(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             updated_by=[{"DOI": "10.5555/notice.1", "type": "retraction"}],
                                             references=[reference("10.5555/method.1")])),
            self.write("notice.json", crossref("10.5555/notice.1", "Retraction: Seed", ["Editor One"], 2022)),
            self.write("method.json", crossref("10.5555/method.1", "Method", ["Ann Doe"], 2018)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        seed = payload["seeds"][0]
        self.assertIn("retracted", seed["flags"])
        self.assertEqual(seed["validity"], "retracted")
        self.assertEqual(payload["coverage"]["works"], 3)
        link = payload["coverage"]["editorial"]["links"][0]
        self.assertEqual(link["relation"], "updated_by_retraction")
        self.assertEqual({link["from"], link["to"]},
                         {"doi:10.5555/seed.1", "doi:10.5555/notice.1"})

    def test_audit_catches_missing_locator(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/method.1")])),
            self.write("method.json", crossref("10.5555/method.1", "Method", ["Ann Doe"], 2018)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        broken = copy.deepcopy(payload)
        broken["edges"][0]["locator"] = ""
        result = audit.audit_result(broken, {"case_id": "test-case"}, self.tmp / "case.json",
                                    materials=[], work_ids=set())
        self.assertIn("edge_without_source_locator", [item["kind"] for item in result["blocking"]])

    def test_audit_detects_complete_with_critical_gaps(self):
        result = {
            "case_id": "test-case", "seeds": [{"id": "doi:x"}], "edges": [], "candidates": [],
            "paths": [], "version_clusters": [], "status": "complete",
            "coverage": {"gaps": [{"kind": "forward_direction_unavailable"}]},
            "uncertainty": [], "errors": [],
        }
        case_path = self.tmp / "case.json"
        case_path.write_text(json.dumps({"case_id": "test-case"}), encoding="utf-8")
        report = audit.audit_result(result, {"case_id": "test-case"}, case_path,
                                    materials=[], work_ids=set())
        self.assertIn("complete_with_critical_gaps", [item["kind"] for item in report["blocking"]])

    def test_deterministic_core_output(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/method.1")])),
            self.write("method.json", crossref("10.5555/method.1", "Method", ["Ann Doe"], 2018,
                                               references=[reference("10.5555/theory.1")])),
            self.write("theory.json", crossref("10.5555/theory.1", "Theory", ["Bob Roe"], 2017)),
        ]
        first, first_canonical, _ = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        second, second_canonical, _ = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        for key in ("edges", "candidates", "version_clusters", "paths", "related_edges"):
            self.assertEqual(json.dumps(first.get(key), sort_keys=True),
                             json.dumps(second.get(key), sort_keys=True), key)



class RegressionTests(CitationCase):
    def test_provider_labels_use_filename_not_directory(self):
        paths = [
            self.write("jats-dir/seed.json", crossref(
                "10.5555/seed.reg1", "Seed", ["Jane Smith"], 2020,
                references=[reference("10.5555/method.reg1")])),
            self.write("method.json", crossref("10.5555/method.reg1", "Method", ["Ann Doe"], 2018)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.reg1"}]}, paths,
                                                   direction="backward")
        providers = {material["path"].split("/")[-1]: material["provider"]
                     for material in payload["coverage"]["source_assessment"]}
        self.assertEqual(providers["seed.json"], "Crossref")
        self.assertEqual(providers["method.json"], "Crossref")

    def test_crossref_count_is_superseded_by_complete_epmc_list(self):
        paths = [
            self.write("seed.json", crossref(
                "10.5555/seed.reg2", "Seed", ["Jane Smith"], 2020, pmid="22222222", cited_by=2,
                references=[reference("10.5555/method.reg2")])),
            self.write("epmc.json", epmc(request_id="22222222", citations=[
                epmc_entry("10.5555/follow.reg2", "Follow", "Lee C.", 2022),
                epmc_entry("10.5555/follow2.reg2", "Follow two", "Kim D.", 2023),
            ], hit_count=2)),
            self.write("method.json", crossref("10.5555/method.reg2", "Method", ["Ann Doe"], 2018)),
            self.write("follow.json", crossref("10.5555/follow.reg2", "Follow", ["Cara Lee"], 2022)),
            self.write("follow2.json", crossref("10.5555/follow2.reg2", "Follow two", ["Dana Kim"], 2023)),
        ]
        payload, canonical, report = self.run_case(
            {"seeds": [{"doi": "10.5555/seed.reg2", "pmid": "22222222"}]}, paths)
        self.assertEqual(payload["status"], "complete")
        self.assertEqual(payload["coverage"]["gaps"], [])
        self.assertTrue(payload["coverage"]["superseded_windows"])
        self.assertEqual(payload["coverage"]["incomplete_windows"], [])

    def test_reference_only_stub_does_not_create_version_cluster(self):
        jats = """<article><front><journal-meta><journal-title>J Test</journal-title></journal-meta>
<article-meta><article-id pub-id-type="doi">10.5555/seed.reg3</article-id>
<title-group><article-title>Seed</article-title></title-group>
<contrib-group><contrib contrib-type="author"><name><surname>Smith</surname><given-names>Jane</given-names></name></contrib></contrib-group>
<pub-date><year>2020</year></pub-date></article-meta></front><body><p>Text.</p></body>
<back><ref-list><ref><element-citation><article-title>Method</article-title>
<pub-id pub-id-type="doi">10.5555/method.reg3</pub-id></element-citation></ref></ref-list></back></article>"""
        html = """<html><head><meta name="citation_title" content="Citing paper">
<meta name="citation_doi" content="10.5555/citing.reg3">
<meta name="citation_reference" content="Smith J. Seed. 2020. doi:10.5555/seed.reg3">
</head></html>"""
        paths = [self.write("seed.xml", jats), self.write("citing.html", html),
                 self.write("method.json", crossref("10.5555/method.reg3", "Method", ["Ann Doe"], 2018))]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.reg3"}]}, paths)
        self.assertEqual(payload["version_clusters"], [])
        self.assertEqual(payload["seeds"][0]["conflicts"], [])
        self.assertTrue(any(edge["from"] == "doi:10.5555/citing.reg3" for edge in payload["edges"]))



class PubMedXmlTests(CitationCase):
    def test_pubmed_xml_reference_and_ids(self):
        xml = """<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>11111111</PMID>
<Article><ArticleTitle>Seed PubMed</ArticleTitle>
<AuthorList><Author><LastName>Smith</LastName><ForeName>Jane</ForeName></Author></AuthorList>
<Journal><Title>J Test</Title><JournalIssue><Volume>3</Volume>
<PubDate><Year>2020</Year></PubDate></JournalIssue></Journal>
<ELocationID EIdType="doi">10.5555/seed.pm</ELocationID></Article></MedlineCitation>
<PubmedData><ArticleIdList><ArticleId IdType="pubmed">11111111</ArticleId></ArticleIdList>
<ReferenceList><Reference><Citation>Doe A. Method. 2018. doi:10.5555/method.pm</Citation>
<ArticleIdList><ArticleId IdType="doi">10.5555/method.pm</ArticleId>
<ArticleId IdType="pubmed">22222222</ArticleId></ArticleIdList></Reference></ReferenceList>
</PubmedData></PubmedArticle></PubmedArticleSet>"""
        paths = [self.write("seed.xml", xml),
                 self.write("method.json", crossref("10.5555/method.pm", "Method", ["Ann Doe"], 2018))]
        payload, canonical, report = self.run_case({"seeds": [{"pmid": "11111111", "doi": "10.5555/seed.pm"}]},
                                                   paths, direction="backward")
        self.assertEqual(payload["seeds"][0]["pmid"], "11111111")
        self.assertEqual(payload["seeds"][0]["doi"], "10.5555/seed.pm")
        self.assertTrue(any(edge["to"] == "doi:10.5555/method.pm" for edge in payload["edges"]))
        self.assertEqual(payload["status"], "complete")

class ScannedPdfTests(CitationCase):
    def test_scanned_pdf_uses_ocr_when_backend_available(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("PIL not available")
        try:
            from rapidocr_onnxruntime import RapidOCR  # noqa: F401
            ocr_available = True
        except ImportError:
            ocr_available = bool(shutil.which("tesseract"))
        if not ocr_available or not shutil.which("pdftoppm"):
            self.skipTest("no local OCR backend")
        image = Image.new("RGB", (1200, 1600), "white")
        draw = ImageDraw.Draw(image)
        y = 80
        for line in ["A Scanned Paper", "Jane Doe", "doi:10.5555/scan.1", "References",
                     "[1] Smith J. A seed study. 2020. doi:10.5555/seed.1"]:
            draw.text((80, y), line, fill="black")
            y += 40
        path = self.tmp / "scanned.pdf"
        image.save(path, "PDF", resolution=180)
        material = sources.read_source(path)
        self.assertIn(material.get("ocr", {}).get("engine"), {"rapidocr", "pytesseract", "tesseract"})
        records = {(record["doi"], record["title"]) for record in material["records"]}
        self.assertTrue(any(doi == "10.5555/scan.1" for doi, _ in records))
        edges = [edge for edge in material["edges"] if edge.get("to_raw") == "10.5555/seed.1"]
        self.assertTrue(edges)
        self.assertEqual(edges[0]["extraction"], "ocr_heuristic")
        self.assertLess(edges[0]["confidence"], 0.7)


class BioCTests(CitationCase):

    def test_bioc_json_reference_and_ids(self):
        payload = {"documents": [{"id": "D1", "infons": {"article-id_doi": "10.5555/seed.bj"},
                                  "passages": [
                                      {"infons": {"section_type": "TITLE", "type": "front"},
                                       "text": "BioC JSON seed"},
                                      {"infons": {"section_type": "REF", "type": "ref",
                                                  "pub-id_doi": "10.5555/method.bj", "year": "2018",
                                                  "source": "J Test"},
                                       "text": "Doe A. Method. 2018. doi:10.5555/method.bj"}]}]}
        self.write("bioc.json", payload)
        matter = sources.read_source(self.materials / "bioc.json")
        self.assertEqual(matter["records"][0]["doi"], "10.5555/seed.bj")
        self.assertEqual(matter["records"][1]["doi"], "10.5555/method.bj")
        self.assertEqual(matter["edges"][0]["to_raw"], "10.5555/method.bj")

    def test_bioc_xml_reference_and_ids(self):
        bioc = """<?xml version="1.0"?><collection><document><id>PMC1</id>
<passage><infon key="article-id_doi">10.5555/seed.bioc</infon>
<infon key="article-id_pmid">44444444</infon><infon key="name_0">surname:Smith;given-names:Jane</infon>
<infon key="section_type">TITLE</infon><infon key="type">front</infon>
<text>BioC seed</text></passage>
<passage><infon key="section_type">REF</infon><infon key="type">ref</infon>
<infon key="pub-id_doi">10.5555/method.bioc</infon><infon key="pub-id_pmid">55555555</infon>
<infon key="year">2018</infon><infon key="source">J Test</infon>
<infon key="name_0">surname:Doe;given-names:Ann</infon>
<text>Doe A. Method. J Test. 2018. doi:10.5555/method.bioc</text></passage>
</document></collection>"""
        paths = [self.write("bioc.xml", bioc),
                 self.write("method.json", crossref("10.5555/method.bioc", "Method", ["Ann Doe"], 2018))]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.bioc"}]}, paths,
                                                   direction="backward")
        self.assertEqual(payload["status"], "complete")
        self.assertTrue(any(edge["to"] == "doi:10.5555/method.bioc" for edge in payload["edges"]))
        self.assertEqual(payload["coverage"]["source_assessment"][0]["provider"], "NCBI BioC")


class EuropePmcWindowTests(CitationCase):
    def test_epmc_backward_hit_count_creates_complete_window(self):
        paths = [self.write("refs.json", epmc(
            request_id="55555555", references=[
                epmc_entry("10.5555/ref.a", "Ref A", "Doe A.", 2018, ident="1"),
                epmc_entry("10.5555/ref.b", "Ref B", "Roe B.", 2019, ident="2"),
            ], hit_count=2))]
        payload, canonical, report = self.run_case({"seeds": [{"pmid": "55555555"}]}, paths,
                                                   direction="backward")
        windows = [window for window in payload["coverage"]["windows"]
                   if window["direction"] == "backward"]
        self.assertTrue(windows)
        self.assertEqual((windows[0]["reported_total"], windows[0]["captured"],
                          windows[0]["status"]), (2, 2, "complete"))
        self.assertEqual(payload["status"], "complete")



    def test_highwire_citation_reference_metadata_is_split(self):
        html = """<html><head>
<meta name="citation_title" content="Seed">
<meta name="citation_doi" content="10.5555/seed.hw">
<meta name="citation_reference" content="citation_title=Referenced study.;citation_author=Doe A.;citation_journal_title=J Test;citation_publication_date=2018;citation_doi=10.5555/ref.hw">
</head></html>"""
        self.write("seed.html", html)
        material = sources.read_source(self.materials / "seed.html")
        self.assertEqual(material["records"][1]["title"], "Referenced study.")
        self.assertEqual(material["records"][1]["doi"], "10.5555/ref.hw")
        self.assertEqual(material["records"][1]["authors"], ["Doe A."])

class InputAndResourceTests(CitationCase):
    def test_no_seed_auto_selection_is_flagged(self):
        paths = [
            self.write("seed.json", crossref("10.5555/seed.1", "Seed", ["Jane Smith"], 2020,
                                             references=[reference("10.5555/method.1")])),
            self.write("method.json", crossref("10.5555/method.1", "Method", ["Ann Doe"], 2018)),
        ]
        payload, canonical, report = self.run_case({}, paths)
        self.assertTrue(payload["seeds"])
        self.assertIn("seed_auto_selected", [item["kind"] for item in payload["uncertainty"]])
        self.assertEqual(payload["status"], "partial")

    def test_jats_context_and_html_forward_path(self):
        jats = """<article><front><journal-meta><journal-title>J Test</journal-title></journal-meta>
<article-meta><article-id pub-id-type="doi">10.5555/seed.1</article-id>
<title-group><article-title>Seed</article-title></title-group>
<contrib-group><contrib contrib-type="author"><name><surname>Smith</surname><given-names>Jane</given-names></name></contrib></contrib-group>
<pub-date><year>2020</year></pub-date></article-meta></front>
<body><p>We build on <xref ref-type="bibr" rid="R1">1</xref>.</p></body>
<back><ref-list><ref id="R1"><element-citation><article-title>Method</article-title>
<pub-id pub-id-type="doi">10.5555/method.1</pub-id></element-citation></ref></ref-list></back></article>"""
        html = """<html><head><meta name="citation_title" content="Follow">
<meta name="citation_doi" content="10.5555/follow.1">
<meta name="citation_reference" content="Smith J. Seed. J Test. 2020. doi:10.5555/seed.1">
</head></html>"""
        paths = [
            self.write("seed.xml", jats),
            self.write("follow.html", html),
            self.write("method.json", crossref("10.5555/method.1", "Method", ["Ann Doe"], 2018)),
        ]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        edges = self.edges(payload)
        self.assertIn(("doi:10.5555/seed.1", "doi:10.5555/method.1", "reference"), edges)
        self.assertIn(("doi:10.5555/follow.1", "doi:10.5555/seed.1", "reference"), edges)
        self.assertTrue(any(edge.get("context") for edge in payload["edges"]))
        by_target = {path["to"]: path for path in payload["paths"]}
        self.assertEqual(by_target["doi:10.5555/follow.1"]["path_type"], "citation_chain")
        self.assertTrue(report["ok"], report["blocking"])

    def test_json_declared_graph_direction_and_related(self):
        declared = {
            "works": [
                {"doi": "10.5555/seed.1", "title": "Seed", "authors": ["Jane Smith"], "year": 2020},
                {"doi": "10.5555/a.1", "title": "Alpha", "authors": ["Ann Doe"], "year": 2019},
                {"doi": "10.5555/b.1", "title": "Beta", "authors": ["Bob Roe"], "year": 2018},
            ],
            "edges": [
                {"from": "10.5555/seed.1", "to": "10.5555/a.1", "direction": "reference",
                 "locator": "/edges/0", "evidence": "seed cites alpha"},
                {"from": "10.5555/b.1", "to": "10.5555/a.1", "direction": "related",
                 "relation_type": "co_citation", "locator": "/edges/1", "evidence": "co-cited"},
            ],
        }
        paths = [self.write("graph.json", declared)]
        payload, canonical, report = self.run_case({"seeds": [{"doi": "10.5555/seed.1"}]}, paths)
        edges = self.edges(payload)
        self.assertIn(("doi:10.5555/seed.1", "doi:10.5555/a.1", "reference"), edges)
        related = [edge for edge in payload["edges"] if edge["direction"] == "related"]
        self.assertEqual(len(related), 1)
        self.assertEqual(related[0]["relation_type"], "co_citation")

    def test_resource_limits(self):
        files = []
        for path in ROOT.rglob("*"):
            relative = path.relative_to(ROOT)
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            if path.is_file() and not path.is_symlink():
                files.append(path)
            if path.is_symlink():
                self.fail(f"symlink found: {path}")
        text_files = [path for path in files if path.suffix.casefold() in
                      (".md", ".py", ".json", ".xml", ".html", ".txt", ".csv", ".tsv")]
        self.assertLessEqual(len(text_files), 50)
        for path in text_files:
            self.assertLessEqual(path.stat().st_size, 500 * 1024, str(path))
        self.assertLessEqual(sum(path.stat().st_size for path in text_files), 2 * 1024 * 1024)


class EvidenceRecoveryTests(CitationCase):
    def test_nested_title_seed_manifest_and_typed_contract(self):
        title = "A retained seed identified by its publication title"
        target = "10.5555/target.80"
        seed_doi = "10.5555/seed.80"
        seed_file = self.write("seed.json", crossref(
            seed_doi, title, ["Jane Smith"], 2020, references=[reference(doi=target)]))
        schema = {
            "type": "object", "additionalProperties": False,
            "required": ["case_id", "seed", "seed_dois", "citation_edges"],
            "properties": {
                "case_id": {"type": "string"},
                "seed": {"type": "object", "properties": {"title": {"type": "string"}},
                         "additionalProperties": False},
                "seed_dois": {"type": "array", "items": {"type": "string"}},
                "citation_edges": {"type": "array", "items": {
                    "type": "object", "required": ["cited_id"], "additionalProperties": False,
                    "properties": {"cited_id": {"type": "string"}}}},
            },
        }
        payload, canonical, _ = self.run_case({
            "input": {"seed": title, "documents": [{"title": title, "path": seed_file}]},
            "direction": "backward", "output_contract": schema,
        }, [])
        self.assertEqual(canonical["seeds"][0]["requested"]["pointer"], "/input/seed")
        self.assertEqual(payload["seed"], {"title": title})
        self.assertEqual(payload["seed_dois"], [seed_doi])
        self.assertEqual(payload["citation_edges"], [{"cited_id": "doi:" + target}])
        self.assertTrue(canonical["quality_review"]["contract"]["compatible"])

    def test_separate_dois_survive_anonymous_title_bridge(self):
        title = "An identical title with distinct DOI records"
        first = self.write("first.json", crossref("10.5555/first.80", title, ["Jane Smith"], 2020))
        second = self.write("second.json", crossref("10.5555/second.80", title, ["Jane Smith"], 2020))
        stub = self.write("stub.json", {"works": [{"title": title, "year": 2020, "authors": ["Jane Smith"]}]})
        seed = self.write("hub.json", crossref(
            "10.5555/seed.80", "Hub", ["Ann Roe"], 2021,
            references=[reference(doi="10.5555/first.80"), reference(doi="10.5555/second.80")]))
        payload, _, _ = self.run_case({"seed": "10.5555/seed.80", "direction": "backward"},
                                      [first, second, stub, seed])
        self.assertEqual({item["doi"] for item in payload["candidates"]},
                         {"10.5555/first.80", "10.5555/second.80"})

    def test_every_direct_target_remains_ranking_eligible(self):
        seed_doi = "10.5555/seed.80"
        references = [reference(doi=f"10.5555/target.{i}") for i in range(90)]
        seed = self.write("seed.json", crossref(seed_doi, "Hub", ["Ann Roe"], 2021, references=references))
        payload, _, _ = self.run_case({"seed": seed_doi, "direction": "backward"}, [seed])
        self.assertEqual(len(payload["candidates"]), 90)
        self.assertEqual(len(payload["paths"]), 90)
        self.assertTrue(all(path["direct"] for path in payload["paths"]))

    def test_pdf_doi_annotation_restores_printed_prefix_with_spaces(self):
        text = "https://doi .org/10.5555/long a 12345"
        expected = ("10.5555/long_a_12345", "https://doi.org/10.5555/long_a_12345")
        self.assertEqual(sources._pdf_reference_doi(text, {expected[0]: expected[1]}), expected)
        self.assertEqual(sources._pdf_reference_doi(text, {}), ("", ""))


class DeliveryTests(CitationCase):
    def setUp(self):
        super().setUp()
        seed = self.write("seed.json", crossref(
            "10.5555/seed.delivery", "Seed", ["Jane Smith"], 2020,
            references=[reference(doi="10.5555/target.delivery", title="Target")]))
        self.case = {
            "case_id": "delivery", "seed": "10.5555/seed.delivery", "direction": "backward",
            "sources": [seed],
            "output_contract": {
                "type": "object", "additionalProperties": False, "required": ["case_id", "papers"],
                "properties": {
                    "case_id": {"type": "string"},
                    "papers": {"type": "array", "items": {
                        "type": "object", "additionalProperties": False, "required": ["paper_id"],
                        "properties": {"paper_id": {"type": "string"}}}},
                },
            },
        }
        self.case_path = self.tmp / "case.json"
        self.case_path.write_text(json.dumps(self.case), encoding="utf-8")
        self.out = self.tmp / "result.json"
        self.work = self.tmp / "work"
        self.evidence = self.tmp / "result.evidence.json"
        self.receipt = self.tmp / "result.audit.json"

    def invoke(self, *options):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "run_case.py"),
             "--case", str(self.case_path), "--out", str(self.out),
             "--work", str(self.work), "--input-dir", str(self.tmp), *options],
            capture_output=True, text=True, timeout=30,
        )

    def test_strict_contract_delivery_verifies_with_no_work_directory(self):
        run = self.invoke()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(self.out.read_bytes()), {
            "case_id": "delivery", "papers": [{"paper_id": "doi:10.5555/target.delivery"}],
        })
        evidence = json.loads(self.evidence.read_bytes())
        candidate = evidence["candidates"][0]
        path = evidence["paths"][0]
        self.assertEqual(candidate["path"]["path_id"], path["path_id"])
        self.assertEqual(path["hops"][0]["edge_id"], evidence["edges"][0]["edge_id"])
        self.assertTrue(evidence["coverage"])
        receipt = json.loads(self.receipt.read_bytes())
        self.assertTrue(receipt["source_audit"]["ok"])
        self.assertTrue(receipt["delivery"]["ok"])
        shutil.rmtree(self.work)
        verify = self.invoke("--verify-delivery")
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)

    def test_verification_rejects_changed_output_and_untraceable_evidence(self):
        run = self.invoke()
        self.assertEqual(run.returncode, 0, run.stderr)
        original = self.out.read_bytes()
        changed = json.loads(original)
        changed["papers"][0]["paper_id"] = "doi:10.5555/wrong"
        self.out.write_text(json.dumps(changed), encoding="utf-8")
        verify = self.invoke("--verify-delivery")
        self.assertEqual(verify.returncode, 1)
        self.assertIn("delivery_projection_mismatch", {
            item["kind"] for item in json.loads(verify.stdout)["blocking"]
        })
        self.out.write_bytes(original)
        changed_evidence = json.loads(self.evidence.read_bytes())
        changed_evidence["paths"][0]["hops"][0]["locator"] = "/wrong"
        self.evidence.write_text(json.dumps(changed_evidence), encoding="utf-8")
        verify = self.invoke("--verify-delivery")
        self.assertEqual(verify.returncode, 1)
        self.assertIn("delivery_unverified_hop", {
            item["kind"] for item in json.loads(verify.stdout)["blocking"]
        })

    def test_result_only_and_rerun_exclude_previous_outputs(self):
        self.case.pop("sources")
        self.case_path.write_text(json.dumps(self.case), encoding="utf-8")
        for _ in range(2):
            run = self.invoke("--result-only")
            self.assertEqual(run.returncode, 0, run.stderr)
        canonical = json.loads((self.work / "canonical-result.json").read_bytes())
        self.assertEqual(len(canonical["coverage"]["source_fingerprints"]), 1)
        self.assertFalse(self.evidence.exists())
        self.assertFalse(self.receipt.exists())
        verify = self.invoke("--result-only", "--verify-delivery")
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
