#!/usr/bin/env python3
"""Run ten synthetic citation-tracking cases and assert the observable contract.

These cases are deliberately fictional (10.5555/...).  They are validation
fixtures, not official challenge cases and not precomputed answers.

Usage:

    python3 validation/simulate_citation_cases.py --out /tmp/citation-sim

Each case directory keeps the generated case.json, materials, result.json,
canonical-result.json and audit.json so the output can be inspected.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import case_input  # noqa: E402
import run_case  # noqa: E402


# ---------------------------------------------------------------------------
# Builders


def crossref(doi, title, authors, year, venue="Journal of Testing", references=None,
             reference_count=None, cited_by=None, relation=None, updated_by=None, pmid="",
             pmcid="", abstract=""):
    message = {
        "DOI": doi, "title": [title],
        "author": [{"family": name.split()[-1], "given": " ".join(name.split()[:-1])}
                   for name in authors],
        "issued": {"date-parts": [[year]]}, "container-title": [venue],
        "type": "journal-article",
    }
    if pmid:
        message["PMID"] = pmid
    if pmcid:
        message["PMCID"] = pmcid
    if abstract:
        message["abstract"] = abstract
    if references is not None:
        message["reference"] = references
        if reference_count is None:
            reference_count = len(references)
    if reference_count is not None:
        message["reference-count"] = reference_count
    if cited_by is not None:
        message["is-referenced-by-count"] = cited_by
    if relation is not None:
        message["relation"] = relation
    if updated_by is not None:
        message["updated-by"] = updated_by
    return {"status": "ok", "message": message}


def ref(doi=None, title="", authors="", year="", unstructured="", venue=""):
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


def epmc(request_id="12345678", source="MED", references=None, citations=None,
         hit_count=None, corrections=None):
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


def jats_seed(doi, title, authors, year, references, context=True):
    refs = []
    for index, item in enumerate(references, 1):
        if item.get("doi"):
            refs.append(
                f'<ref id="R{index}"><element-citation><person-group person-group-type="author">'
                f'<name><surname>{item.get("family", "Doe")}</surname>'
                f'<given-names>{item.get("given", "Ann")}</given-names></name></person-group>'
                f'<article-title>{item.get("title", "")}</article-title>'
                f'<source>{item.get("venue", "")}</source><year>{item.get("year", "")}</year>'
                f'<pub-id pub-id-type="doi">{item["doi"]}</pub-id></element-citation></ref>'
            )
        else:
            refs.append(f'<ref id="R{index}"><mixed-citation>{item.get("unstructured", "")}</mixed-citation></ref>')
    contrib = "".join(
        f'<contrib contrib-type="author"><name><surname>{name.split()[-1]}</surname>'
        f'<given-names>{" ".join(name.split()[:-1])}</given-names></name></contrib>'
        for name in authors
    )
    body = '<p>We build on prior work <xref ref-type="bibr" rid="R1">1</xref>.</p>' if context else "<p>Text.</p>"
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<article article-type="research-article"><front><journal-meta><journal-title>Journal of Testing</journal-title></journal-meta>
<article-meta><article-id pub-id-type="doi">{doi}</article-id>
<title-group><article-title>{title}</article-title></title-group>
<contrib-group>{contrib}</contrib-group>
<pub-date pub-type="ppub"><year>{year}</year></pub-date></article-meta></front>
<body>{body}</body><back><ref-list>{''.join(refs)}</ref-list></back></article>'''


def html_paper(doi, title, authors, year, references):
    metas = [
        f'<meta name="citation_title" content="{title}">',
        f'<meta name="citation_doi" content="{doi}">',
        f'<meta name="citation_publication_date" content="{year}">',
    ]
    metas += [f'<meta name="citation_author" content="{name}">' for name in authors]
    metas += [f'<meta name="citation_reference" content="{item}">' for item in references]
    return "<html><head>" + "".join(metas) + "</head><body></body></html>"


def simple_pdf(lines, path):
    def escape(text):
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = ["BT", "/F1 10 Tf", "72 740 Td"]
    for index, line in enumerate(lines):
        if index:
            content.append("0 -14 Td")
        content.append(f"({escape(line)}) Tj")
    content.append("ET")
    stream = "\n".join(content).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    Path(path).write_bytes(out)


def write(root, name, data):
    path = root / "materials" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return "materials/" + name


# ---------------------------------------------------------------------------
# Cases


def case_crossref_epmc(root):
    sources = [
        write(root, "seed.json", crossref(
            "10.5555/seed.1", "A seed study", ["Jane Smith"], 2020, pmid="12345678",
            cited_by=2,
            references=[
                ref(doi="10.5555/method.1", unstructured="Doe A. Method paper. 2018. doi:10.5555/method.1"),
                ref(unstructured="Lee C. A data release. 2019."),
                ref(doi="10.5555/theory.1", unstructured="Roe B. Theory note. 2017. doi:10.5555/theory.1"),
            ])),
        write(root, "epmc.json", epmc(
            references=[epmc_entry("10.5555/method.1", "Method paper", "Doe A.", 2018)],
            citations=[
                epmc_entry("10.5555/follow.1", "Follow-up study", "Lee C.", 2022),
                epmc_entry("10.5555/follow.2", "Preprint follow-up", "Kim D.", 2023, source="PPR"),
            ], hit_count=2)),
        write(root, "method.json", crossref("10.5555/method.1", "Method paper", ["Ann Doe"], 2018,
                                            references=[ref(doi="10.5555/theory.1")])),
        write(root, "theory.json", crossref("10.5555/theory.1", "Theory note", ["Bob Roe"], 2017)),
        write(root, "follow.json", crossref("10.5555/follow.1", "Follow-up study", ["Cara Lee"], 2022)),
        write(root, "follow2.json", crossref("10.5555/follow.2", "Preprint follow-up", ["Dana Kim"], 2023,
                                             venue="arXiv")),
    ]
    return {"case_id": "sim-01-crossref-epmc", "seeds": [{"doi": "10.5555/seed.1", "pmid": "12345678"}],
            "sources": sources, "direction": "both", "max_depth": 2}, {
        "status": "complete",
        "edge": ("doi:10.5555/seed.1", "doi:10.5555/method.1", "reference"),
        "forward": ("doi:10.5555/follow.1", "doi:10.5555/seed.1", "citation"),
        "path_to": "doi:10.5555/theory.1",
        "candidate": "doi:10.5555/follow.2",
    }


def case_jats_html_pdf(root):
    sources = [
        write(root, "seed.xml", jats_seed(
            "10.5555/seed.2", "JATS seed", ["Jane Smith"], 2020,
            [{"doi": "10.5555/method.2", "title": "Method two", "year": 2018,
              "family": "Doe", "given": "Ann"}]))
    ]
    sources.append(write(root, "follow.html", html_paper(
        "10.5555/follow.3", "HTML follow", ["Cara Lee"], 2022,
        ["Smith J. JATS seed. 2020. doi:10.5555/seed.2"])))
    pdf_path = root / "materials" / "pdf-follow.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    simple_pdf([
        "A Synthetic PDF Citing Paper", "Jane Doe", "doi:10.5555/pdf.4", "Abstract", "Test.",
        "References", "[1] Smith J. JATS seed. 2020. doi:10.5555/seed.2",
    ], pdf_path)
    sources.append("materials/pdf-follow.pdf")
    sources.append(write(root, "method.json", crossref("10.5555/method.2", "Method two", ["Ann Doe"], 2018)))
    return {"case_id": "sim-02-jats-html-pdf", "seeds": [{"doi": "10.5555/seed.2"}],
            "sources": sources, "direction": "both"}, {
        "status": "complete",
        "edge": ("doi:10.5555/seed.2", "doi:10.5555/method.2", "reference"),
        "forward_candidate": "doi:10.5555/follow.3",
        "pdf_candidate": "doi:10.5555/pdf.4",
        "context": True,
    }


def case_versions(root):
    sources = [
        write(root, "journal.json", crossref(
            "10.5555/journal.5", "Versioned study", ["Jane Smith"], 2025,
            relation={"is-preprint-of": [{"id": "10.5555/preprint.5", "id-type": "doi"}]},
            references=[ref(doi="10.5555/method.5")])),
        write(root, "preprint.json", crossref("10.5555/preprint.5", "Versioned study", ["Jane Smith"], 2024,
                                              venue="arXiv")),
        write(root, "method.json", crossref("10.5555/method.5", "Method five", ["Ann Doe"], 2018)),
    ]
    return {"case_id": "sim-03-versions", "seeds": [{"doi": "10.5555/journal.5"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "cluster_doi": "doi:10.5555/journal.5",
        "version_statuses": {"preprint", "published"},
        "candidate": "doi:10.5555/method.5",
    }


def case_ambiguous(root):
    sources = [
        write(root, "seed.json", crossref("10.5555/seed.6", "Seed six", ["Jane Smith"], 2020,
                                          references=[ref(doi="10.5555/a.6"), ref(doi="10.5555/b.6"),
                                                      ref(doi="10.5555/c.6")])),
        write(root, "a.json", crossref("10.5555/a.6", "Ambiguous title", ["Alice Alpha"], 2020)),
        write(root, "b.json", crossref("10.5555/b.6", "Ambiguous title", ["Bob Beta"], 2020)),
        write(root, "c1.json", crossref("10.5555/c.6", "Conflicted paper", ["Cara Gamma"], 2020, venue="Journal A")),
        write(root, "c2.json", crossref("10.5555/c.6", "Conflicted paper", ["Cara Gamma"], 2021, venue="Journal B")),
    ]
    return {"case_id": "sim-04-ambiguous", "seeds": [{"doi": "10.5555/seed.6"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "candidates": {"doi:10.5555/a.6", "doi:10.5555/b.6", "doi:10.5555/c.6"},
        "uncertainty": "possible_unmerged_version",
        "conflict_field": "year",
    }


def case_partial(root):
    sources = [
        write(root, "seed.json", crossref("10.5555/seed.7", "Seed seven", ["Jane Smith"], 2020,
                                          pmid="77777777",
                                          references=[ref(doi="10.5555/method.7"),
                                                      ref(unstructured="In press.")])),
        write(root, "epmc.json", epmc(request_id="77777777", citations=[
            epmc_entry("10.5555/follow.7", "Follow seven", "Lee C.", 2022),
        ], hit_count=10)),
        write(root, "method.json", crossref("10.5555/method.7", "Method seven", ["Ann Doe"], 2018)),
        write(root, "follow.json", crossref("10.5555/follow.7", "Follow seven", ["Cara Lee"], 2022)),
        write(root, "rate-limit.json", {"status": "error", "statusCode": 429,
                                        "message": "429 Too Many Requests: rate limit exceeded"}),
    ]
    return {"case_id": "sim-05-partial", "seeds": [{"doi": "10.5555/seed.7", "pmid": "77777777"}],
            "sources": sources, "direction": "both"}, {
        "status": "partial",
        "unresolved": 1,
        "incomplete": True,
        "error_kind": "source_error",
    }


def case_related(root):
    declared = {
        "works": [
            {"doi": "10.5555/seed.8", "title": "Seed eight", "authors": ["Jane Smith"], "year": 2020},
            {"doi": "10.5555/bridge.8", "title": "Bridge review", "authors": ["Mia Park"], "year": 2019},
            {"doi": "10.5555/bridge2.8", "title": "Second bridge review", "authors": ["Nia Park"], "year": 2019},
            {"doi": "10.5555/a.8", "title": "Alpha", "authors": ["Ann Doe"], "year": 2019,
             "datasets": ["dataset-x"], "methods": ["method-y"]},
            {"doi": "10.5555/b.8", "title": "Beta", "authors": ["Bob Roe"], "year": 2018,
             "datasets": ["dataset-x"], "methods": ["method-y"]},
            {"doi": "10.5555/c.8", "title": "Shared reference C", "authors": ["Cara Lee"], "year": 2017},
            {"doi": "10.5555/d.8", "title": "Topic only D", "authors": ["Dan Kim"], "year": 2016},
        ],
        "edges": [
            {"from": "10.5555/seed.8", "to": "10.5555/bridge.8", "direction": "reference",
             "locator": "/edges/0", "evidence": "seed cites the bridge review"},
            {"from": "10.5555/seed.8", "to": "10.5555/bridge2.8", "direction": "reference",
             "locator": "/edges/1", "evidence": "seed cites the second bridge review"},
            {"from": "10.5555/seed.8", "to": "10.5555/c.8", "direction": "reference",
             "locator": "/edges/2", "evidence": "seed cites C"},
            {"from": "10.5555/bridge.8", "to": "10.5555/a.8", "direction": "reference",
             "locator": "/edges/3", "evidence": "bridge cites A"},
            {"from": "10.5555/bridge.8", "to": "10.5555/b.8", "direction": "reference",
             "locator": "/edges/4", "evidence": "bridge cites B"},
            {"from": "10.5555/bridge2.8", "to": "10.5555/a.8", "direction": "reference",
             "locator": "/edges/5", "evidence": "second bridge cites A"},
            {"from": "10.5555/bridge2.8", "to": "10.5555/b.8", "direction": "reference",
             "locator": "/edges/6", "evidence": "second bridge cites B"},
            {"from": "10.5555/a.8", "to": "10.5555/c.8", "direction": "reference",
             "locator": "/edges/7", "evidence": "A cites C"},
            {"from": "10.5555/b.8", "to": "10.5555/c.8", "direction": "reference",
             "locator": "/edges/8", "evidence": "B cites C"},
        ],
    }
    return {"case_id": "sim-06-related", "seeds": [{"doi": "10.5555/seed.8"}],
            "reference_graph": declared, "direction": "backward"}, {
        "status": "complete",
        "related_types": {"co_citation", "bibliographic_coupling", "shared_dataset"},
        "absent_pair": {"doi:10.5555/a.8", "doi:10.5555/d.8"},
    }


def case_editorial(root):
    sources = [
        write(root, "seed.json", crossref("10.5555/seed.9", "Seed nine", ["Jane Smith"], 2020,
                                          updated_by=[{"DOI": "10.5555/notice.9", "type": "retraction"},
                                                      {"DOI": "10.5555/correction.9", "type": "correction"}],
                                          references=[ref(doi="10.5555/method.9")])),
        write(root, "notice.json", crossref("10.5555/notice.9", "Retraction: Seed nine", ["Editor One"], 2022)),
        write(root, "correction.json", crossref("10.5555/correction.9", "Correction: Seed nine", ["Editor Two"], 2021)),
        write(root, "method.json", crossref("10.5555/method.9", "Method nine", ["Ann Doe"], 2018)),
    ]
    return {"case_id": "sim-07-editorial", "seeds": [{"doi": "10.5555/seed.9"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "seed_flags": {"retracted", "corrected"},
        "editorial_links": 2,
        "works": 4,
    }


def case_empty(root):
    sources = [
        write(root, "seed.json", crossref("10.5555/seed.10", "Seed ten", ["Jane Smith"], 2020,
                                          pmid="10101010", references=[], reference_count=0,
                                          cited_by=0)),
        write(root, "epmc.json", epmc(citations=[], hit_count=0)),
    ]
    return {"case_id": "sim-08-empty", "seeds": [{"doi": "10.5555/seed.10", "pmid": "10101010"}],
            "sources": sources, "direction": "both"}, {
        "status": "empty",
        "edges": 0,
        "gap": "no_citation_edges",
    }


def case_contract(root):
    declared = {
        "seed": {"doi": "10.5555/seed.11", "title": "Seed eleven", "authors": ["Jane Smith"], "year": 2020},
        "references": [{"doi": "10.5555/method.11", "title": "Method eleven", "authors": ["Ann Doe"], "year": 2018}],
    }
    schema = {
        "type": "object", "additionalProperties": False,
        "required": ["case_id", "seeds", "edges", "candidates", "status"],
        "properties": {"case_id": {"type": "string"}, "seeds": {"type": "array"},
                       "edges": {"type": "array"}, "candidates": {"type": "array"},
                       "status": {"type": "string"}},
    }
    return {"case_id": "sim-09-contract", "seeds": [{"doi": "10.5555/seed.11"}],
            "reference_graph": declared, "direction": "backward",
            "output_contract": schema}, {
        "keys": {"case_id", "seeds", "edges", "candidates", "status"},
        "status": "complete",
    }


def case_openalex(root):
    sources = [
        write(root, "seed.json", {
            "id": "https://openalex.org/W111111111", "doi": "https://doi.org/10.5555/oa.seed",
            "title": "OpenAlex seed", "publication_year": 2020,
            "authorships": [{"author": {"display_name": "Jane Smith"}}],
            "referenced_works": ["https://openalex.org/W222222222"],
            "referenced_works_count": 1, "cited_by_count": 1,
            "citations": [{"id": "https://openalex.org/W333333333", "doi": "https://doi.org/10.5555/oa.follow",
                           "title": "OpenAlex follow", "publication_year": 2022,
                           "authorships": [{"author": {"display_name": "Cara Lee"}}]}],
        }),
        write(root, "method.json", {
            "id": "https://openalex.org/W222222222", "doi": "https://doi.org/10.5555/oa.method",
            "title": "OpenAlex method", "publication_year": 2018,
            "authorships": [{"author": {"display_name": "Ann Doe"}}],
        }),
        write(root, "follow.json", {
            "id": "https://openalex.org/W333333333", "doi": "https://doi.org/10.5555/oa.follow",
            "title": "OpenAlex follow", "publication_year": 2022,
            "authorships": [{"author": {"display_name": "Cara Lee"}}],
        }),
    ]
    return {"case_id": "sim-10-openalex", "seeds": [{"openalex": "W111111111"}],
            "sources": sources, "direction": "both"}, {
        "status": "complete",
        "edge": ("doi:10.5555/oa.seed", "doi:10.5555/oa.method", "reference"),
        "forward": ("doi:10.5555/oa.follow", "doi:10.5555/oa.seed", "citation"),
        "candidate": "doi:10.5555/oa.method",
    }


def case_pubmed(root):
    xml = '''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>11111111</PMID>
<Article><ArticleTitle>PubMed seed</ArticleTitle>
<AuthorList><Author><LastName>Smith</LastName><ForeName>Jane</ForeName></Author></AuthorList>
<Journal><Title>J Test</Title><JournalIssue><Volume>3</Volume><PubDate><Year>2020</Year></PubDate></JournalIssue></Journal>
<ELocationID EIdType="doi">10.5555/seed.pm11</ELocationID></Article></MedlineCitation>
<PubmedData><ArticleIdList><ArticleId IdType="pubmed">11111111</ArticleId></ArticleIdList>
<ReferenceList><Reference><Citation>Doe A. Method. 2018. doi:10.5555/method.pm11</Citation>
<ArticleIdList><ArticleId IdType="doi">10.5555/method.pm11</ArticleId></ArticleIdList></Reference></ReferenceList>
<CommentsCorrectionsList><CommentsCorrections RefType="Retraction In">
<RefSource>Retraction notice</RefSource><PMID>33333333</PMID></CommentsCorrections></CommentsCorrectionsList>
</PubmedData></PubmedArticle></PubmedArticleSet>'''
    sources = [
        write(root, "seed.xml", xml),
        write(root, "method.json", crossref("10.5555/method.pm11", "Method", ["Ann Doe"], 2018)),
        write(root, "notice.json", crossref("10.5555/notice.pm11", "Retraction notice", ["Editor One"], 2022,
                                            pmid="33333333")),
    ]
    return {"case_id": "sim-11-pubmed", "seeds": [{"pmid": "11111111", "doi": "10.5555/seed.pm11"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "edge": ("doi:10.5555/seed.pm11", "doi:10.5555/method.pm11", "reference"),
        "seed_flags": {"retracted"},
        "editorial_links": 1,
        "works": 3,
        "seed_pmid": "11111111",
    }


def case_inline_contract(root):
    seed = crossref("10.5555/seed.12", "Inline seed", ["Jane Smith"], 2020,
                    references=[ref("10.5555/method.12")])
    method = crossref("10.5555/method.12", "Inline method", ["Ann Doe"], 2018)
    case = {"case_id": "sim-12-inline", "seeds": [{"doi": "10.5555/seed.12"}],
            "materials": [{"name": "seed response", "content": seed},
                          {"name": "method response", "content": method}],
            "direction": "backward",
            "output_contract": {"papers": "ranked works", "citation_edges": "edges",
                                "status": "status", "case_id": "original"}}
    return case, {"status": "complete", "edge": ("doi:10.5555/seed.12", "doi:10.5555/method.12", "reference"),
                  "alias_keys": {"papers", "citation_edges", "case_id"}}


def case_html_anchor(root):
    html = '''<html><head><meta name="citation_title" content="HTML anchor seed">
<meta name="citation_doi" content="10.5555/seed.13"></head><body>
<p>We cite a method.</p><span><a href="https://doi.org/10.5555/method.13">Method thirteen (2018)</a></span>
</body></html>'''
    sources = [write(root, "seed.html", html),
               write(root, "method.json", crossref("10.5555/method.13", "Method thirteen", ["Ann Doe"], 2018))]
    return {"case_id": "sim-13-html-anchor", "seeds": [{"doi": "10.5555/seed.13"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "edge": ("doi:10.5555/seed.13", "doi:10.5555/method.13", "reference"),
        "candidate": "doi:10.5555/method.13",
    }


def case_unstructured_ids(root):
    sources = [
        write(root, "seed.json", crossref("10.5555/seed.14", "ID seed", ["Jane Smith"], 2020,
                                          references=[{"unstructured": "Doe A. Method PMID: 14141414."},
                                                      {"unstructured": "Roe B. Data PMCID: PMC1414141."}])),
        write(root, "method.json", crossref("10.5555/method.14", "PMID method", ["Ann Doe"], 2018,
                                            pmid="14141414")),
        write(root, "data.json", crossref("10.5555/data.14", "PMCID data", ["Bob Roe"], 2019,
                                          pmcid="PMC1414141")),
    ]
    return {"case_id": "sim-14-unstructured-ids", "seeds": [{"doi": "10.5555/seed.14"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "candidates": {"doi:10.5555/method.14", "doi:10.5555/data.14"},
    }


def case_ocr(root):
    try:
        from PIL import Image, ImageDraw
        ocr_ready = bool(shutil.which("pdftoppm"))
    except ImportError:
        Image = ImageDraw = None
        ocr_ready = False
    if ocr_ready:
        image = Image.new("RGB", (1200, 1600), "white")
        draw = ImageDraw.Draw(image)
        y = 80
        for line in ["A Scanned Citing Paper", "Jane Doe", "doi:10.5555/pdf.15", "References",
                     "[1] Smith J. OCR seed. 2020. doi:10.5555/seed.15"]:
            draw.text((80, y), line, fill="black")
            y += 40
        pdf_path = root / "materials" / "scanned.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(pdf_path, "PDF", resolution=180)
    else:
        pdf_path = root / "materials" / "scanned.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        simple_pdf(["A Text PDF", "doi:10.5555/pdf.15", "References",
                    "[1] Smith J. OCR seed. 2020. doi:10.5555/seed.15"], pdf_path)
    sources = ["materials/scanned.pdf",
               write(root, "seed.json", crossref("10.5555/seed.15", "OCR seed", ["Jane Smith"], 2020,
                                                  references=[ref("10.5555/method.15")])),
               write(root, "method.json", crossref("10.5555/method.15", "Method fifteen", ["Ann Doe"], 2018))]
    return {"case_id": "sim-15-ocr", "seeds": [{"doi": "10.5555/seed.15"}],
            "sources": sources, "direction": "both"}, {
        "status": "complete",
        "edge": ("doi:10.5555/seed.15", "doi:10.5555/method.15", "reference"),
        "candidate": "doi:10.5555/pdf.15",
        "ocr": ocr_ready,
    }


def case_jsonl(root):
    lines = [
        json.dumps(crossref("10.5555/seed.16", "JSONL seed", ["Jane Smith"], 2020,
                            references=[ref("10.5555/method.16")])),
        json.dumps(crossref("10.5555/method.16", "JSONL method", ["Ann Doe"], 2018)),
    ]
    return {"case_id": "sim-16-jsonl", "seeds": [{"doi": "10.5555/seed.16"}],
            "sources": [self_write_text(root, "responses.jsonl", "\n".join(lines))],
            "direction": "backward"}, {
        "status": "complete",
        "edge": ("doi:10.5555/seed.16", "doi:10.5555/method.16", "reference"),
    }


def self_write_text(root, name, text):
    path = root / "materials" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return "materials/" + name


def case_s2(root):
    s2 = {
        "paperId": "S1", "externalIds": {"DOI": "10.5555/seed.17"}, "title": "S2 seed",
        "year": 2020, "venue": "J", "authors": [{"name": "Jane Smith"}],
        "referenceCount": 1, "citationCount": 1,
        "references": [{"citedPaper": {"paperId": "S2",
                                       "externalIds": {"DOI": "10.5555/method.17"},
                                       "title": "S2 method", "year": 2018,
                                       "authors": [{"name": "Ann Doe"}]}}],
        "citations": [{"citingPaper": {"paperId": "S3",
                                       "externalIds": {"DOI": "10.5555/follow.17"},
                                       "title": "S2 follow", "year": 2022,
                                       "authors": [{"name": "Cara Lee"}]}}],
    }
    return {"case_id": "sim-17-s2", "seeds": [{"doi": "10.5555/seed.17"}],
            "sources": [write(root, "s2.json", s2)], "direction": "both"}, {
        "status": "complete",
        "edge": ("doi:10.5555/seed.17", "doi:10.5555/method.17", "reference"),
        "forward": ("doi:10.5555/follow.17", "doi:10.5555/seed.17", "citation"),
    }


def case_multiple_seeds(root):
    sources = [
        write(root, "seed1.json", crossref("10.5555/seed.18a", "Seed A", ["Jane Smith"], 2020,
                                           references=[ref("10.5555/method.18")])),
        write(root, "seed2.json", crossref("10.5555/seed.18b", "Seed B", ["John Brown"], 2021,
                                           references=[ref("10.5555/method.18")])),
        write(root, "method.json", crossref("10.5555/method.18", "Shared method", ["Ann Doe"], 2018)),
    ]
    return {"case_id": "sim-18-multiple-seeds",
            "seeds": [{"doi": "10.5555/seed.18a"}, {"doi": "10.5555/seed.18b"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "candidate": "doi:10.5555/method.18",
        "candidate_count": 1,
        "edge": ("doi:10.5555/seed.18a", "doi:10.5555/method.18", "reference"),
    }


def case_supplement(root):
    sources = [
        write(root, "journal.json", crossref("10.5555/journal.19", "Journal study", ["Jane Smith"], 2020,
            relation={"is-supplemented-by": [{"id": "10.5555/supp.19", "id-type": "doi"}]},
            references=[ref("10.5555/method.19")])),
        write(root, "supp.json", crossref("10.5555/supp.19", "Supplementary material", ["Jane Smith"], 2020,
                                          venue="Supplementary")),
        write(root, "method.json", crossref("10.5555/method.19", "Method nineteen", ["Ann Doe"], 2018)),
    ]
    return {"case_id": "sim-19-supplement", "seeds": [{"doi": "10.5555/journal.19"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "works": 3,
        "editorial_links": 1,
        "version_clusters": 0,
    }


def case_bioc(root):
    bioc = """<?xml version="1.0"?><collection><document><id>PMC1</id>
<passage><infon key="article-id_doi">10.5555/seed.bioc</infon>
<infon key="name_0">surname:Smith;given-names:Jane</infon>
<infon key="section_type">TITLE</infon><infon key="type">front</infon>
<text>BioC seed</text></passage>
<passage><infon key="section_type">REF</infon><infon key="type">ref</infon>
<infon key="pub-id_doi">10.5555/method.bioc</infon><infon key="year">2018</infon>
<infon key="source">J Test</infon><infon key="name_0">surname:Doe;given-names:Ann</infon>
<text>Doe A. Method. J Test. 2018. doi:10.5555/method.bioc</text></passage>
</document></collection>"""
    sources = [write(root, "seed.xml", bioc),
               write(root, "method.json", crossref("10.5555/method.bioc", "Method", ["Ann Doe"], 2018))]
    return {"case_id": "sim-20-bioc", "seeds": [{"doi": "10.5555/seed.bioc"}],
            "sources": sources, "direction": "backward"}, {
        "status": "complete",
        "edge": ("doi:10.5555/seed.bioc", "doi:10.5555/method.bioc", "reference"),
    }


CASES = [
    ("01-crossref-epmc", case_crossref_epmc),
    ("02-jats-html-pdf", case_jats_html_pdf),
    ("03-versions", case_versions),
    ("04-ambiguous", case_ambiguous),
    ("05-partial", case_partial),
    ("06-related", case_related),
    ("07-editorial", case_editorial),
    ("08-empty", case_empty),
    ("09-contract", case_contract),
    ("10-openalex", case_openalex),
    ("11-pubmed", case_pubmed),
    ("12-inline-contract", case_inline_contract),
    ("13-html-anchor", case_html_anchor),
    ("14-unstructured-ids", case_unstructured_ids),
    ("15-ocr", case_ocr),
    ("16-jsonl", case_jsonl),
    ("17-s2", case_s2),
    ("18-multiple-seeds", case_multiple_seeds),
    ("19-supplement", case_supplement),
    ("20-bioc", case_bioc),
]


# ---------------------------------------------------------------------------
# Runner


def edge_set(payload):
    return {(edge["from"], edge["to"], edge["direction"]) for edge in payload.get("edges", [])}


def candidate_ids(payload):
    return {candidate["id"] for candidate in payload.get("candidates", [])}


def check(name, payload, expected):
    problems = []
    if "status" in expected and payload.get("status") != expected["status"]:
        problems.append(f"status={payload.get('status')} expected {expected['status']}")
    edges = edge_set(payload)
    if expected.get("edge") and expected["edge"] not in edges:
        problems.append(f"missing edge {expected['edge']}")
    if expected.get("forward") and expected["forward"] not in edges:
        problems.append(f"missing forward edge {expected['forward']}")
    if expected.get("candidate") and expected["candidate"] not in candidate_ids(payload):
        problems.append(f"missing candidate {expected['candidate']}")
    if expected.get("path_to"):
        targets = {path["to"] for path in payload.get("paths", [])}
        if expected["path_to"] not in targets:
            problems.append(f"missing path target {expected['path_to']}")
    if expected.get("pdf_candidate") and expected["pdf_candidate"] not in candidate_ids(payload):
        problems.append(f"missing PDF candidate {expected['pdf_candidate']}")
    if expected.get("forward_candidate") and expected["forward_candidate"] not in candidate_ids(payload):
        problems.append(f"missing forward candidate {expected['forward_candidate']}")
    if expected.get("context") and not any(edge.get("context") for edge in payload.get("edges", [])):
        problems.append("no citation context extracted")
    if expected.get("cluster_doi"):
        clusters = [c for c in payload.get("version_clusters", [])
                    if c.get("canonical_work_id") == expected["cluster_doi"]]
        if not clusters:
            problems.append("missing version cluster")
        else:
            statuses = {member.get("version_status") for member in clusters[0].get("members", [])}
            if expected.get("version_statuses") and statuses != expected["version_statuses"]:
                problems.append(f"version statuses {statuses}")
    if expected.get("candidates"):
        missing = expected["candidates"] - candidate_ids(payload)
        if missing:
            problems.append(f"missing candidates {sorted(missing)}")
    if expected.get("uncertainty"):
        kinds = {item.get("kind") for item in payload.get("uncertainty", [])}
        if expected["uncertainty"] not in kinds:
            problems.append(f"missing uncertainty {expected['uncertainty']}")
    if expected.get("conflict_field"):
        fields = {conflict.get("field") for item in list(payload.get("seeds", []))
                  + list(payload.get("candidates", []))
                  for conflict in item.get("conflicts", [])}
        if expected["conflict_field"] not in fields:
            problems.append(f"missing conflict field {expected['conflict_field']}")
    if expected.get("unresolved") is not None:
        actual = payload.get("coverage", {}).get("unresolved_edges", 0)
        if actual < expected["unresolved"]:
            problems.append(f"unresolved_edges={actual}")
    if expected.get("incomplete") and not payload.get("coverage", {}).get("incomplete_windows"):
        problems.append("missing incomplete window")
    if expected.get("error_kind"):
        kinds = {item.get("kind") for item in payload.get("errors", [])}
        if expected["error_kind"] not in kinds:
            problems.append(f"missing error kind {expected['error_kind']}")
    if expected.get("related_types"):
        types = {edge.get("relation_type") for edge in payload.get("edges", [])
                 if edge.get("direction") == "related"}
        missing = expected["related_types"] - types
        if missing:
            problems.append(f"missing related types {sorted(missing)}")
    if expected.get("absent_pair"):
        pair = expected["absent_pair"]
        for edge in payload.get("edges", []):
            if edge.get("direction") == "related" and {edge.get("from"), edge.get("to")} == pair:
                problems.append(f"unexpected related edge {pair}")
    if expected.get("seed_flags"):
        actual = set(payload.get("seeds", [{}])[0].get("flags", []))
        missing = expected["seed_flags"] - actual
        if missing:
            problems.append(f"missing seed flags {sorted(missing)}")
    if expected.get("editorial_links") is not None:
        actual = len(payload.get("coverage", {}).get("editorial", {}).get("links", []))
        if actual < expected["editorial_links"]:
            problems.append(f"editorial links {actual}")
    if expected.get("works") is not None:
        actual = payload.get("coverage", {}).get("works")
        if actual != expected["works"]:
            problems.append(f"works={actual} expected {expected['works']}")
    if expected.get("edges") == 0 and payload.get("edges"):
        problems.append("expected no edges")
    if expected.get("gap"):
        gaps = {item.get("kind") for item in payload.get("coverage", {}).get("gaps", [])}
        if expected["gap"] not in gaps:
            problems.append(f"missing gap {expected['gap']}")
    if expected.get("keys") and set(payload.keys()) != expected["keys"]:
        problems.append(f"keys={sorted(payload.keys())}")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run ten synthetic citation-tracking cases")
    parser.add_argument("--out", type=Path, default=Path(tempfile.mkdtemp(prefix="citation-tracking-sim-")))
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    failures = []
    rows = []
    for name, builder in CASES:
        root = args.out / name
        if root.exists():
            shutil.rmtree(root)
        (root / "materials").mkdir(parents=True)
        case, expected = builder(root)
        case_file = root / "case.json"
        case_file.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
        loaded = case_input.read_case(case_file)
        config = {
            "out": root / "result.json",
            "work_dir": root / "work",
            "input_dir": root,
            "direction": case.get("direction", "both"),
            "max_depth": case.get("max_depth", 2),
            "k": None,
            "auto_discover": False,
        }
        try:
            payload, canonical, report = run_case.solve(loaded, case_file, config)
        except Exception as exc:  # noqa: BLE001 - report the case failure, then continue
            failures.append((name, [f"exception {type(exc).__name__}: {exc}"]))
            rows.append((name, "EXCEPTION", 0, 0, 0, 0, 0))
            continue
        (root / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / "canonical-result.json").write_text(json.dumps(canonical, ensure_ascii=False, indent=2),
                                                    encoding="utf-8")
        (root / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        problems = check(name, payload, expected)
        if report.get("blocking"):
            problems.append("audit blocking: " + ", ".join(item.get("kind", "?") for item in report["blocking"]))
        if problems:
            failures.append((name, problems))
        rows.append((name, payload.get("status"),
                     len([e for e in payload.get("edges", []) if e.get("direction") in ("reference", "citation")]),
                     len([e for e in payload.get("edges", []) if e.get("direction") == "related"]),
                     len(payload.get("candidates", [])), len(payload.get("paths", [])),
                     len(payload.get("version_clusters", []))))
    print(f"{'case':28} {'status':10} {'cite':>4} {'rel':>4} {'cand':>4} {'path':>4} {'ver':>4}")
    for row in rows:
        print(f"{row[0]:28} {str(row[1]):10} {row[2]:>4} {row[3]:>4} {row[4]:>4} {row[5]:>4} {row[6]:>4}")
    if failures:
        print("\nFAILURES")
        for name, problems in failures:
            print(f"- {name}")
            for problem in problems:
                print(f"  - {problem}")
        print(f"\n{len(failures)} case(s) failed; outputs in {args.out}")
        return 1
    print(f"\nall {len(CASES)} cases passed; outputs in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
