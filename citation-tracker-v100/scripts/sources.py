"""Read retained citation material and turn it into observations.

Every parser returns a ``Material`` dictionary containing normalised records,
raw citation edges, version/editorial relations, coverage windows and an
evidence index.  The parser never calls the network: it only reads files that
the case explicitly supplied (or that were found in the case input directory).

Design rules:

* ``from`` is always the citing work and ``to`` the cited work.
* ``direction`` records how the edge was observed:
    - ``reference``: the citing work's reference list contained the cited work;
    - ``citation``: the cited work's citing-article list contained the citing work;
    - ``related``: a non-citation relation with an explicit ``relation_type``.
* A title-only match may create a *stub* record, but it never by itself proves
  that two works are the same.  Identity decisions are made in ``identity.py``.
* Missing identifiers stay missing: an unparsable reference is reported as an
  unresolved edge, not silently dropped and not invented.
"""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

from core import (
    DOI_TEXT,
    arxiv_id,
    as_list,
    author_given_initial,
    author_family,
    clamp,
    doi,
    extract_year,
    folded,
    json_pointer,
    names,
    normalized_title,
    openalex_id,
    plain,
    pmcid,
    pmid,
    sha1_short,
    stable_key,
    strip_tags,
    unique,
)

SUPPORTED_SUFFIXES = {".json", ".jsonl", ".xml", ".jats", ".nxml", ".html", ".htm", ".pdf",
                      ".csv", ".tsv", ".txt", ".md"}

VERSION_RELATIONS = {
    "is-preprint-of", "is_preprint_of", "has-preprint", "has_preprint",
    "is-version-of", "is_version_of", "is-same-as", "is_same_as",
    "published-as", "published_as", "is-published-as", "is_published_as",
    "preprint", "preprint-of", "preprint_of", "version-of", "version_of",
}

SUPPLEMENT_RELATIONS = {
    "is-supplemented-by", "is_supplemented_by", "is-supplement-to", "is_supplement_to",
    "supplement", "supplementary-material", "supplementary_material",
}

CITATION_FORWARD = {"references", "cites", "is-reference-to", "is_reference_to", "has-reference"}
CITATION_REVERSE = {"is-referenced-by", "is_referenced_by", "is-cited-by", "is_cited_by", "cited-by", "cited_by"}
RELATED_RELATIONS = {"related", "related-to", "related_to", "see-also", "see_also"}

EDITORIAL_RELATIONS = {
    "retraction in": ("retraction_in", "retracted"),
    "retraction of": ("retraction_of", "retraction_notice"),
    "partial retraction in": ("partial_retraction_in", "partially_retracted"),
    "partial retraction of": ("partial_retraction_of", "partial_retraction_notice"),
    "expression of concern in": ("expression_of_concern_in", "expression_of_concern"),
    "expression of concern for": ("expression_of_concern_for", "expression_of_concern_notice"),
    "erratum in": ("erratum_in", "corrected"),
    "erratum for": ("erratum_for", "correction_notice"),
    "correction in": ("correction_in", "corrected"),
    "correction of": ("correction_of", "correction_notice"),
    "retracted publication": ("retracted_publication", "retracted"),
    "retraction notice": ("retraction_notice", "retraction_notice"),
}

RELATED_TYPE_ALIASES = {
    "co-citation": "co_citation", "co_citation": "co_citation", "cocitation": "co_citation",
    "bibliographic-coupling": "bibliographic_coupling", "bibliographic_coupling": "bibliographic_coupling",
    "coupling": "bibliographic_coupling",
    "shared-author": "shared_author", "shared_author": "shared_author",
    "shared-institution": "shared_institution", "shared_institution": "shared_institution",
    "shared-dataset": "shared_dataset", "shared_dataset": "shared_dataset",
    "shared-method": "shared_method", "shared_method": "shared_method",
    "version": "version_relation", "version_relation": "version_relation",
    "editorial": "editorial_relation", "editorial_relation": "editorial_relation",
    "supplement": "supplement_relation", "supplement_relation": "supplement_relation",
}


# ---------------------------------------------------------------------------
# Constructors


def new_material(path, provider="", kind="", raw=None, base_pointer=""):
    return {
        "path": str(path),
        "provider": provider,
        "kind": kind,
        "raw": raw,
        "base_pointer": base_pointer,
        "text": "",
        "pages": [],
        "records": [],
        "edges": [],
        "relations": [],
        "windows": [],
        "faults": [],
        "notes": [],
        "index": {},
        "observed": [],
        "fingerprint": {},
        "page_count": 0,
        "directions": {"backward": False, "forward": False},
    }


def _label_provider(material, label):
    if plain(material.get("provider")) in ("", "Local material", "retained material"):
        material["provider"] = label


def _join_pointer(base, suffix):
    return (base.rstrip("/") if base else "") + "/" + suffix.lstrip("/")


def _source(path, provider, locator, kind, pointer="", **extra):
    return {
        "path": str(path),
        "provider": provider,
        "locator": locator,
        "locator_kind": kind,
        "pointer": pointer or locator,
        **extra,
    }


def _record(material, *, title="", authors=None, year=None, venue="", doi_value="", pmid_value="",
            pmcid_value="", arxiv_value="", openalex_value="", volume="", issue="", pages="", type_value="",
            abstract="", version_status="unknown", locator="", pointer="", locator_kind="json_pointer",
            field_pointers=None, evidence="", affiliations=None, keywords=None,
            datasets=None, methods=None, extra=None):
    identifier = doi(doi_value)
    if not arxiv_value and identifier.startswith("10.48550/arxiv."):
        arxiv_value = identifier.split("arxiv.", 1)[1]
    record = {
        "title": plain(title),
        "authors": names(authors),
        "year": extract_year(year),
        "venue": plain(venue),
        "volume": plain(volume),
        "issue": plain(issue),
        "pages": plain(pages),
        "doi": identifier,
        "pmid": pmid(pmid_value),
        "pmcid": pmcid(pmcid_value),
        "arxiv": (arxiv_value or "").strip(),
        "openalex": openalex_value or "",
        "type": plain(type_value),
        "abstract": plain(abstract),
        "version_status": version_status or "unknown",
        "affiliations": unique(plain(item) for item in as_list(affiliations) if plain(item)),
        "keywords": unique(plain(item) for item in as_list(keywords) if plain(item)),
        "datasets": unique(plain(item) for item in as_list(datasets) if plain(item)),
        "methods": unique(plain(item) for item in as_list(methods) if plain(item)),
        "source": _source(material["path"], material["provider"], locator, locator_kind,
                          pointer=pointer or locator, field_pointers=field_pointers or {}),
        "evidence": plain(evidence),
        "material": material,
        "extra": extra or {},
    }
    record["local_index"] = len(material["records"])
    material["records"].append(record)
    if locator and evidence:
        material["index"][locator] = plain(evidence)
    for kind, value in (("doi", identifier), ("pmid", record["pmid"]), ("pmcid", record["pmcid"]),
                        ("arxiv", record["arxiv"]), ("openalex", record["openalex"])):
        if value:
            material["observed"].append({"kind": kind, "value": value, "locator": locator,
                                         "evidence": plain(evidence) or value})
    return record["local_index"]


def _edge(material, *, from_ref=None, to_ref=None, from_raw="", to_raw="", direction="reference",
          relation_type="bibliographic_reference", locator="", pointer="", locator_kind="json_pointer",
          evidence="", context="", confidence=0.8, extraction="structured", target_hint=None,
          status="resolved", relation=""):
    edge = {
        "from_ref": from_ref,
        "to_ref": to_ref,
        "from_raw": plain(from_raw),
        "to_raw": plain(to_raw),
        "direction": direction,
        "relation_type": relation_type,
        "source": _source(material["path"], material["provider"], locator, locator_kind,
                          pointer=pointer or locator),
        "evidence": plain(evidence),
        "context": plain(context),
        "confidence": clamp(confidence),
        "extraction": extraction,
        "target_hint": target_hint or {},
        "status": status,
        "relation": relation,
    }
    edge["local_index"] = len(material["edges"])
    material["edges"].append(edge)
    if locator and evidence:
        material["index"][locator] = plain(evidence)
    return edge["local_index"]


def _relation(material, *, kind="version_relation", relation="", from_ref=None, to_ref=None,
              from_raw="", to_raw="", merge=False, locator="", pointer="", locator_kind="json_pointer",
              evidence="", confidence=0.9, target_hint=None, flags_from=None, flags_to=None):
    entry = {
        "kind": kind,
        "relation": relation or kind,
        "from_ref": from_ref,
        "to_ref": to_ref,
        "from_raw": plain(from_raw),
        "to_raw": plain(to_raw),
        "merge": bool(merge),
        "source": _source(material["path"], material["provider"], locator, locator_kind,
                          pointer=pointer or locator),
        "evidence": plain(evidence),
        "confidence": clamp(confidence),
        "target_hint": target_hint or {},
        "flags_from": flags_from or [],
        "flags_to": flags_to or [],
    }
    entry["local_index"] = len(material["relations"])
    material["relations"].append(entry)
    if locator and evidence:
        material["index"][locator] = plain(evidence)
    return entry["local_index"]


def _window(material, *, direction, requested_id, reported_total, captured, locator, evidence=""):
    material["windows"].append({
        "direction": direction,
        "requested_id": plain(requested_id),
        "reported_total": int(reported_total),
        "captured": int(captured),
        "status": "complete" if captured >= reported_total else "partial",
        "source": _source(material["path"], material["provider"], locator, "json_pointer",
                          pointer=locator),
        "evidence": plain(evidence),
    })


def _fault(material, kind, detail="", locator="", status=None):
    material["faults"].append({"kind": kind, "detail": plain(detail), "locator": locator,
                               "status": status, "path": material["path"]})


def infer_provider(path, raw=None):
    # Inspect only the file name: parent directory names such as "jats-case"
    # must not relabel every material as JATS.
    name = Path(path).name.casefold()
    if "crossref" in name:
        return "Crossref"
    if "europepmc" in name or "europe-pmc" in name or "epmc" in name:
        return "Europe PMC"
    if "jats" in name:
        return "JATS"
    if name.endswith((".html", ".htm")):
        return "Publisher HTML"
    if name.endswith(".pdf"):
        return "Publisher PDF"
    if isinstance(raw, dict):
        if "referenceList" in raw or "citationList" in raw or "commentCorrectionList" in raw:
            return "Europe PMC"
        message = raw.get("message")
        if isinstance(message, dict) and ("DOI" in message or "reference" in message):
            return "Crossref"
    return "Local material"


def classify_version(record):
    """Classify one observation, never the merged work."""
    identifier = record.get("doi", "")
    venue = folded(record.get("venue"))
    title = folded(record.get("title"))
    type_value = folded(record.get("type"))
    provider = folded((record.get("source") or {}).get("provider"))
    if record.get("version_status") in ("preprint", "conference", "published", "supplement"):
        return record["version_status"]
    if identifier.startswith(("10.48550/arxiv.", "10.1101/", "10.21203/", "10.2139/")):
        return "preprint"
    if record.get("arxiv"):
        return "preprint"
    if any(token in venue for token in ("arxiv", "biorxiv", "medrxiv", "ssrn", "research square",
                                        "preprints", "preprint archive")):
        return "preprint"
    if any(token in provider for token in ("arxiv", "biorxiv", "medrxiv", "ssrn", "preprint")):
        return "preprint"
    if type_value in ("posted-content", "preprint"):
        return "preprint"
    if any(token in type_value for token in ("proceedings", "conference")):
        return "conference"
    if any(token in venue for token in ("proceedings", "conference", "workshop", "symposium", "congress")):
        return "conference"
    if any(token in type_value for token in ("supplement",)) or "supplementary" in title:
        return "supplement"
    if any(token in type_value for token in ("journal-article", "article", "review")) and record.get("venue"):
        return "published"
    return "unknown"


# ---------------------------------------------------------------------------
# Generic helpers


def _author_names(value):
    if isinstance(value, dict) and "author" in value:
        value = value["author"]
    if isinstance(value, dict):
        return names([value])
    if isinstance(value, list):
        output = []
        for item in value:
            if isinstance(item, dict):
                family = plain(item.get("family") or item.get("surname") or item.get("lastName"))
                given = plain(item.get("given") or item.get("firstName"))
                if family:
                    output.append((given + " " + family).strip())
                elif isinstance(item.get("name"), str):
                    output.append(plain(item["name"]))
            else:
                output.append(plain(item))
        return unique(name for name in output if name)
    return names(value)


def _first_author(record):
    authors = record.get("authors") or []
    return authors[0] if authors else ""


def _ref_label(material, index):
    if index is None:
        return ""
    try:
        record = material["records"][index]
    except (IndexError, TypeError):
        return ""
    return (record.get("doi") or record.get("pmid") or record.get("pmcid")
            or record.get("arxiv") or record.get("title") or f"record:{index}")


def _stub_from_hint(material, hint, *, locator, pointer, provider, evidence):
    """Create a reference-only record from whatever the source actually says."""
    title = plain(hint.get("title"))
    doi_value = doi(hint.get("doi") or hint.get("DOI"))
    pmid_value = pmid(hint.get("pmid") or hint.get("PMID"))
    pmcid_value = pmcid(hint.get("pmcid") or hint.get("PMCID"))
    openalex_value = openalex_id(hint.get("openalex") or hint.get("openalex_id") or hint.get("paperId"))
    for raw in (hint.get("pmid"), hint.get("PMID"), hint.get("pmcid"), hint.get("PMCID"),
                hint.get("id"), hint.get("accession")):
        text = plain(raw).upper()
        if not pmid_value and text.startswith("MED:"):
            pmid_value = pmid(text.split(":", 1)[1])
        if not pmcid_value and text.startswith("PMC:"):
            pmcid_value = pmcid(text.split(":", 1)[1])
    if not doi_value and folded(hint.get("source")) in ("med", "pmc") and plain(hint.get("id")):
        identifier = plain(hint["id"])
        if folded(hint["source"]) == "med":
            pmid_value = pmid(identifier)
        else:
            pmcid_value = pmcid(identifier)
    authors = names(hint.get("authors") or hint.get("author") or "")
    year = extract_year(hint.get("year") or hint.get("pubYear") or hint.get("date"))
    venue = plain(hint.get("venue") or hint.get("journal") or hint.get("journal-title"))
    arxiv_value = arxiv_id(hint.get("arxiv") or hint.get("arxiv_id"))
    if not any((title, doi_value, pmid_value, pmcid_value, arxiv_value, openalex_value, authors, year)):
        return None
    index = _record(
        material, title=title, authors=authors, year=year, venue=venue, doi_value=doi_value,
        pmid_value=pmid_value, pmcid_value=pmcid_value, arxiv_value=arxiv_value, openalex_value=openalex_value,
        volume=hint.get("volume", ""),
        issue=hint.get("issue", ""), pages=hint.get("pages") or hint.get("page", ""),
        type_value=hint.get("type", ""), locator=locator, pointer=pointer,
        locator_kind="json_pointer", evidence=evidence,
        extra={"role": "reference_stub", "unstructured": plain(hint.get("unstructured"))},
    )
    material["records"][index]["version_status"] = classify_version(material["records"][index])
    material["records"][index]["metadata_completeness"] = "reference_only"
    return index


def _citation_meta_hint(text):
    """Parse Highwire/PRISM `citation_title=...;citation_author=...` content."""
    values = {}
    for part in re.split(r"[;]\s*", plain(text)):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = plain(key).casefold()
        if key.startswith("citation_"):
            key = key[len("citation_"):]
        values.setdefault(key, []).append(plain(value))
    if not values:
        return {}
    hint = {
        "doi": doi(_first_value(values, "doi")),
        "pmid": pmid(_first_value(values, "pmid")),
        "pmcid": pmcid(_first_value(values, "pmcid")),
        "title": _first_value(values, "title"),
        "authors": [item for item in values.get("author", []) if item],
        "year": extract_year(_first_value(values, "publication_date", "year", "date")),
        "venue": _first_value(values, "journal_title", "journal", "conference_title"),
        "volume": _first_value(values, "volume"),
        "issue": _first_value(values, "issue", "number"),
        "pages": _first_value(values, "firstpage", "first_page"),
    }
    last_page = _first_value(values, "lastpage", "last_page")
    if last_page and hint["pages"] and last_page != hint["pages"]:
        hint["pages"] += "-" + last_page
    return hint


def _first_value(values, *keys):
    for key in keys:
        raw = values.get(key, [])
        items = [raw] if isinstance(raw, (str, int, float)) else raw
        for value in items:
            if plain(value):
                return plain(value)
    return ""


def _parse_reference_hint(entry):
    """Extract identifiers from a mixed/unstructured reference string.

    This is deliberately conservative.  A wrong title is worse than an empty
    one because identity merging and evidence checks both rely on it.
    """
    text = plain(entry)
    hint = {"unstructured": text}
    if identifier := doi(text):
        hint["doi"] = identifier
    if match := re.search(r"\bPMID\s*:?\s*(\d{4,9})", text, re.I):
        hint["pmid"] = match.group(1)
    if match := re.search(r"\bPMCID\s*:?\s*(PMC\d{3,9})", text, re.I):
        hint["pmcid"] = match.group(1)
    if match := re.search(r"\barXiv\s*:?\s*(\d{4}\.\d{4,5})(?:v\d+)?", text, re.I):
        hint["arxiv"] = match.group(1)
    years = re.findall(r"(?<![\w/])(?:19|20)\d{2}(?!\d|[./]\d)", text)
    if years:
        hint["year"] = years[0]
    quoted = re.search(r'(?:"([^"]{8,300})"|“([^”]{8,300})”)', text)
    if quoted:
        hint["title"] = plain(quoted.group(1) or quoted.group(2))
        return hint
    # Author–year bibliographies commonly use "Author. 2020. Title. Venue".
    author_year = re.match(r"^(.{2,180}?)\s*(?:\.\s*|\(\s*)((?:19|20)\d{2})[a-z]?\)?[.,]\s+(.+)$", text)
    if author_year:
        author_text, year, remainder = author_year.groups()
        title = re.split(r"\. (?=[A-Z])", remainder, maxsplit=1)[0].strip(" .")
        if not re.match(r"(?i)^(?:in |https?://|doi:)", title) and len(title) >= 8:
            hint.update({"title": title[:300], "authors": names(author_text), "year": year})
            return hint
    title_text = re.sub(r"\b(?:PMID|PMCID|arXiv)\s*:?\s*[A-Za-z0-9./-]+", " ", text, flags=re.I)
    parts = [part.strip(" ,;:") for part in re.split(r"[.;]", title_text)]
    candidates = []
    for position, part in enumerate(parts):
        if not (3 <= len(part) <= 300):
            continue
        if DOI_TEXT.search(part):
            continue
        if re.fullmatch(r"\W*\d{4}\W*", part):
            continue
        if re.match(r"(?i)^(?:doi|https?|www\.|retrieved|available|in press|forthcoming)\b", part):
            continue
        tokens = part.replace(",", " ").split()
        if not tokens:
            continue
        authorish = ("," in part or bool(re.search(r"\bet al\.?$", part, re.I)) or
                     (len(tokens) <= 3 and any(len(token) <= 2 for token in tokens)
                      and tokens[0][:1].isupper() and tokens[0][1:].islower()))
        if authorish and position == 0 and "authors" not in hint:
            extracted = [re.sub(r"\s*,?\s*et al\.?$", "", item.strip(), flags=re.I)
                         for item in re.split(r",|\band\b", part) if item.strip()]
            extracted = [item for item in extracted if item]
            if extracted:
                hint["authors"] = extracted
        elif not authorish and (len(tokens) >= 2 or len(part) >= 12):
            candidates.append(part)
    if candidates:
        title = re.sub(r"\s+\b(?:19|20)\d{2}\b\s*$", "", candidates[0]).strip()
        if title:
            hint["title"] = title[:300]
    return hint


def _looks_like_work(value):
    if not isinstance(value, dict):
        return False
    keys = set(value)
    return bool(keys & {"DOI", "doi", "title", "reference", "references", "author", "authors",
                        "container-title", "issued", "pubYear", "pmid", "pmcid", "fullTextUrlList",
                        "resultList", "message", "id"})


# ---------------------------------------------------------------------------
# Crossref


def _crossref_date(value):
    if isinstance(value, dict):
        parts = value.get("date-parts")
        if isinstance(parts, list) and parts:
            return extract_year(parts[0])
        return extract_year(value)
    return extract_year(value)


def _crossref_record(material, item, pointer, provider_override=""):
    title = item.get("title")
    if isinstance(title, list):
        title = title[0] if title else ""
    if not plain(title):
        title = item.get("short-title") or item.get("original-title") or ""
    authors = []
    affiliations = []
    for author in as_list(item.get("author")):
        if not isinstance(author, dict):
            authors.append(author)
            continue
        family = plain(author.get("family"))
        given = plain(author.get("given"))
        name = (given + " " + family).strip() if family else plain(author.get("name"))
        if name:
            authors.append(name)
        for affiliation in as_list(author.get("affiliation")):
            if isinstance(affiliation, dict) and plain(affiliation.get("name")):
                affiliations.append(plain(affiliation["name"]))
    year = (_crossref_date(item.get("issued")) or _crossref_date(item.get("published"))
            or _crossref_date(item.get("published-print")) or _crossref_date(item.get("published-online"))
            or _crossref_date(item.get("created")))
    venue = item.get("container-title")
    if isinstance(venue, list):
        venue = venue[0] if venue else ""
    if not plain(venue):
        venue = item.get("event", {}).get("name") if isinstance(item.get("event"), dict) else ""
    identifier = doi(item.get("DOI"))
    subtype = plain(item.get("subtype"))
    type_value = plain(item.get("type"))
    if subtype == "preprint":
        type_value = "posted-content"
    if not type_value and subtype:
        type_value = subtype
    version = classify_version({"doi": identifier, "venue": plain(venue), "type": type_value,
                                "title": plain(title), "source": {"provider": material["provider"]}})
    index = _record(
        material, title=title, authors=authors, year=year, venue=venue, doi_value=identifier,
        pmid_value=item.get("PMID") or item.get("pmid") or "",
        pmcid_value=item.get("PMCID") or item.get("pmcid") or "",
        volume=item.get("volume", ""), issue=item.get("issue", ""), pages=item.get("page", ""),
        type_value=type_value, abstract=item.get("abstract", ""), version_status=version,
        locator=pointer, pointer=pointer, evidence=(plain(title) or identifier),
        field_pointers={
            "title": pointer + "/title", "authors": pointer + "/author", "year": pointer + "/issued",
            "venue": pointer + "/container-title", "doi": pointer + "/DOI",
            "volume": pointer + "/volume", "issue": pointer + "/issue", "pages": pointer + "/page",
        },
        affiliations=affiliations, keywords=item.get("subject"),
        extra={"cited_by_count": item.get("is-referenced-by-count"),
               "reference_count": item.get("reference-count")},
    )
    record = material["records"][index]
    record["version_status"] = version
    return index


def _crossref_relations(material, item, owner_index, pointer):
    for field, reverse in (("relation", False), ("update-to", False), ("updated-by", True)):
        container = item.get(field)
        if field == "relation":
            if not isinstance(container, dict):
                continue
            for relation, entries in container.items():
                relation_key = plain(relation).casefold().replace(" ", "_")
                for position, entry in enumerate(as_list(entries)):
                    if not isinstance(entry, dict):
                        continue
                    target = doi(entry.get("id") if plain(entry.get("id-type")).casefold() == "doi"
                                 else entry.get("DOI") or entry.get("id"))
                    if not target:
                        continue
                    location = pointer + "/relation/" + relation.replace("/", "~1") + "/" + str(position)
                    _declared_relation(material, relation_key, owner_index, target, location,
                                       plain(entry.get("id")) or target, entry.get("asserted-by", ""))
            continue
        entries = as_list(container)
        for position, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            target = doi(entry.get("DOI") or entry.get("doi") or entry.get("id"))
            if not target:
                continue
            update_type = plain(entry.get("type")).casefold().replace(" ", "_").replace("-", "_")
            location = pointer + "/" + field + "/" + str(position)
            if field == "update-to":
                if update_type in ("retraction", "correction", "expression_of_concern", "withdrawal"):
                    kind = "editorial_relation"
                    flag_from, flag_to = {
                        "retraction": ("retraction_notice", "retracted"),
                        "correction": ("correction_notice", "corrected"),
                        "expression_of_concern": ("expression_of_concern_notice", "expression_of_concern"),
                        "withdrawal": ("withdrawal_notice", "withdrawn"),
                    }[update_type]
                    _relation(material, kind=kind, relation="update_to_" + update_type,
                              from_ref=owner_index, to_ref=None, from_raw=_ref_label(material, owner_index), to_raw=target,
                              merge=False, locator=location,
                              evidence=plain(entry) or update_type,
                              flags_from=[flag_from], flags_to=[flag_to],
                              confidence=0.9, target_hint={"doi": target})
            else:
                if update_type in ("retraction", "correction", "expression_of_concern", "withdrawal"):
                    kind = "editorial_relation"
                    flag_from, flag_to = {
                        "retraction": ("retracted", "retraction_notice"),
                        "correction": ("corrected", "correction_notice"),
                        "expression_of_concern": ("expression_of_concern", "expression_of_concern_notice"),
                        "withdrawal": ("withdrawn", "withdrawal_notice"),
                    }[update_type]
                    _relation(material, kind=kind, relation="updated_by_" + update_type,
                              from_ref=owner_index, to_ref=None, from_raw=_ref_label(material, owner_index), to_raw=target,
                              merge=False, locator=location,
                              evidence=plain(entry) or update_type,
                              flags_from=[flag_from], flags_to=[flag_to],
                              confidence=0.9, target_hint={"doi": target})


def _declared_relation(material, relation_key, owner_index, target, locator, evidence, asserted_by=""):
    target_hint = {"doi": target}
    if relation_key in {item.replace(" ", "_") for item in VERSION_RELATIONS} or relation_key in VERSION_RELATIONS:
        _relation(material, kind="version_relation", relation=relation_key,
                  from_ref=owner_index, to_ref=None, from_raw=_ref_label(material, owner_index), to_raw=target,
                  merge=True, locator=locator, evidence=evidence, target_hint=target_hint,
                  confidence=0.95 if folded(asserted_by) in ("subject", "publisher") else 0.85)
    elif relation_key in CITATION_FORWARD or relation_key in CITATION_REVERSE:
        reverse = relation_key in CITATION_REVERSE
        _edge(material, from_ref=None if reverse else owner_index,
              to_ref=owner_index if reverse else None,
              from_raw=target if reverse else _ref_label(material, owner_index), to_raw=_ref_label(material, owner_index) if reverse else target,
              direction="reference" if not reverse else "citation",
              relation_type="declared_relation", locator=locator, evidence=evidence,
              confidence=0.85, target_hint=target_hint)
    elif relation_key in SUPPLEMENT_RELATIONS:
        _relation(material, kind="supplement_relation", relation=relation_key,
                  from_ref=owner_index, to_ref=None, from_raw=_ref_label(material, owner_index), to_raw=target,
                  merge=False, locator=locator, evidence=evidence, target_hint=target_hint,
                  confidence=0.85)
    elif relation_key in EDITORIAL_RELATIONS:
        relation, flag = EDITORIAL_RELATIONS[relation_key]
        _relation(material, kind="editorial_relation", relation=relation, from_ref=owner_index,
                  to_ref=None, from_raw=_ref_label(material, owner_index), to_raw=target, merge=False,
                  locator=locator, evidence=evidence, target_hint=target_hint, flags_from=[flag],
                  confidence=0.85)


def parse_crossref(material):
    _label_provider(material, "Crossref")
    data = material["raw"]
    base = material["base_pointer"]
    message = data.get("message") if isinstance(data, dict) else None
    per_item = True
    if isinstance(message, dict) and isinstance(message.get("items"), list):
        items = message["items"]
        item_pointer = base + "/message/items"
    elif isinstance(message, dict):
        items = [message]
        item_pointer = base + "/message"
        per_item = False
    elif isinstance(data, dict) and isinstance(data.get("items"), list):
        items = data["items"]
        item_pointer = base + "/items"
    elif isinstance(data, list):
        items = data
        item_pointer = base
    elif isinstance(message, list):
        items = message
        item_pointer = base + "/message"
    else:
        _fault(material, "crossref_shape_unrecognised", "No message/items object")
        return
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        location = (f"{item_pointer}/{index}" if per_item else item_pointer) if item_pointer else f"/{index}"
        if not _looks_like_work(item):
            continue
        owner = _crossref_record(material, item, location)
        references = item.get("reference")
        if isinstance(references, list):
            material["directions"]["backward"] = True
            if not references:
                _window(material, direction="backward", requested_id=item.get("DOI", ""),
                        reported_total=0, captured=0, locator=location,
                        evidence="explicit empty reference list")
            reported = item.get("reference-count")
            if isinstance(reported, int):
                _window(material, direction="backward", requested_id=item.get("DOI", ""),
                        reported_total=reported, captured=len(references), locator=location,
                        evidence="Crossref reference-count and captured reference entries")
                if reported > len(references):
                    material["notes"].append({"kind": "references_not_retained",
                                              "work": item.get("DOI", ""),
                                              "reported_total": reported, "locator": location})
            for position, reference in enumerate(references):
                if not isinstance(reference, dict):
                    continue
                ref_location = location + "/reference/" + str(position)
                hint = {
                    "doi": doi(reference.get("DOI") or reference.get("doi")),
                    "title": reference.get("article-title") or reference.get("volume-title")
                    or reference.get("unstructured-title") or "",
                    "authors": reference.get("author") or "",
                    "year": reference.get("year") or "",
                    "venue": reference.get("journal-title") or "",
                    "volume": reference.get("volume", ""),
                    "issue": reference.get("issue", ""),
                    "pages": reference.get("first-page", ""),
                    "unstructured": reference.get("unstructured", ""),
                }
                if plain(reference.get("unstructured")):
                    parsed = _parse_reference_hint(reference["unstructured"])
                    for key in ("doi", "pmid", "pmcid", "arxiv", "year", "title"):
                        if not plain(hint.get(key)) and plain(parsed.get(key)):
                            hint[key] = parsed[key]
                if not any(plain(value) for value in hint.values()):
                    _fault(material, "empty_reference_entry", locator=ref_location)
                    continue
                evidence = (plain(reference.get("unstructured"))
                            or " ".join(plain(part) for part in (
                                reference.get("author"), reference.get("year"), reference.get("article-title"),
                                reference.get("journal-title"), reference.get("DOI")) if plain(part)))
                target = _stub_from_hint(material, hint, locator=ref_location, pointer=ref_location,
                                         provider=material["provider"], evidence=evidence)
                if target is None:
                    _edge(material, from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner), to_raw="",
                          direction="reference", relation_type="bibliographic_reference",
                          locator=ref_location, evidence=evidence or "unstructured reference",
                          confidence=0.3, extraction="heuristic", status="unresolved",
                          target_hint=hint)
                else:
                    confidence = 0.96 if hint["doi"] else 0.72
                    _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                          to_raw=hint["doi"] or hint["title"], direction="reference",
                          relation_type="bibliographic_reference", locator=ref_location,
                          evidence=evidence, confidence=confidence,
                          extraction="structured" if hint["doi"] else "heuristic",
                          target_hint=hint)
        elif "reference-count" in item:
            material["directions"]["backward"] = True
            reported = int(item["reference-count"] or 0)
            _window(material, direction="backward", requested_id=item.get("DOI", ""),
                    reported_total=reported, captured=0, locator=location,
                    evidence="explicit reference-count without a captured list" if reported == 0
                    else "reference-count reported without a captured reference list")
            if reported:
                material["notes"].append({"kind": "references_not_retained", "work": item.get("DOI", ""),
                                          "reported_total": reported, "locator": location})
        cited_by = item.get("is-referenced-by-count")
        if isinstance(cited_by, int):
            material["directions"]["forward"] = True
            if cited_by == 0:
                _window(material, direction="forward", requested_id=item.get("DOI", ""),
                        reported_total=0, captured=0, locator=location,
                        evidence="explicit is-referenced-by-count = 0")
            else:
                _window(material, direction="forward", requested_id=item.get("DOI", ""),
                        reported_total=cited_by, captured=0, locator=location,
                        evidence="is-referenced-by-count reported without a captured citing list")
                material["notes"].append({"kind": "forward_citations_not_retained",
                                          "work": item.get("DOI", ""),
                                          "reported_total": cited_by, "locator": location})
        _crossref_relations(material, item, owner, location)


# ---------------------------------------------------------------------------
# Europe PMC


def _epmc_accession(entry):
    if not isinstance(entry, dict):
        return "", ""
    source = plain(entry.get("source")).upper()
    identifier = plain(entry.get("id"))
    if source in ("MED", "PMC", "AGR", "CBA", "PPR", "PAT") and identifier:
        return source + ":" + identifier, source
    if source == "DOI":
        return doi(identifier), "DOI"
    if identifier:
        return identifier, source
    return "", ""


def _epmc_record_from_entry(material, entry, pointer, *, default_source=""):
    if not isinstance(entry, dict):
        return None
    accession, source = _epmc_accession(entry)
    identifier = doi(entry.get("doi") or entry.get("DOI"))
    if not identifier and source == "DOI":
        identifier = doi(accession)
    pmid_value = ""
    pmcid_value = ""
    if source == "MED":
        pmid_value = accession.split(":", 1)[1] if ":" in accession else accession
    elif source == "PMC":
        pmcid_value = accession.split(":", 1)[1] if ":" in accession else accession
    title = entry.get("title") or entry.get("article-title") or ""
    raw_authors = entry.get("authorString") or ""
    if isinstance(entry.get("authorList"), dict) and entry["authorList"].get("author"):
        raw_authors = names(entry["authorList"]["author"])
    if isinstance(raw_authors, str):
        authors = [part.strip() for part in re.split(r"\s*(?:,|;|\band\b)\s*", raw_authors) if part.strip()]
        if authors and authors[-1].casefold().startswith("et al"):
            authors = authors[:-1]
    else:
        authors = names(raw_authors)
    journal_info = entry.get("journalInfo") if isinstance(entry.get("journalInfo"), dict) else {}
    journal_container = journal_info.get("journal") if isinstance(journal_info.get("journal"), dict) else {}
    journal = (entry.get("journalTitle") or journal_container.get("title")
               or journal_container.get("medlineAbbreviation") or entry.get("journalAbbreviation")
               or entry.get("journal"))
    if isinstance(journal, dict):
        journal = journal.get("title") or journal.get("medlineAbbreviation") or ""
    year = (entry.get("pubYear") or journal_info.get("yearOfPublication")
            or entry.get("year"))
    type_value = entry.get("pubType") or ""
    if isinstance(entry.get("pubTypeList"), dict):
        type_value = " ".join(plain(item) for item in as_list(entry["pubTypeList"].get("pubType")))
    if source == "PPR" and not type_value:
        type_value = "preprint"
    version = classify_version({"doi": identifier, "venue": plain(journal), "type": plain(type_value),
                                "title": plain(title), "source": {"provider": material["provider"]}})
    affiliations = []
    author_list = entry.get("authorList")
    if isinstance(author_list, dict):
        for author in as_list(author_list.get("author")):
            if isinstance(author, dict):
                for affiliation in as_list(author.get("authorAffiliationDetailsList", {}).get("authorAffiliation")
                                          if isinstance(author.get("authorAffiliationDetailsList"), dict) else None):
                    if isinstance(affiliation, dict) and plain(affiliation.get("affiliation")):
                        affiliations.append(plain(affiliation["affiliation"]))
    index = _record(
        material, title=title, authors=authors, year=year, venue=journal, doi_value=identifier,
        pmid_value=pmid_value, pmcid_value=pmcid_value,
        volume=entry.get("journalVolume") or journal_info.get("volume") or "",
        issue=entry.get("issue") or journal_info.get("issue") or "",
        pages=entry.get("pageInfo", ""), type_value=type_value,
        abstract=entry.get("abstractText", ""), version_status=version, locator=pointer, pointer=pointer,
        evidence=plain(title) or accession or identifier,
        field_pointers={"title": pointer + "/title", "authors": pointer + "/authorString",
                        "year": pointer + "/pubYear", "venue": pointer + "/journalTitle",
                        "doi": pointer + "/doi", "pmid": pointer + "/id"},
        affiliations=affiliations, keywords=entry.get("keywordList", {}).get("keyword")
        if isinstance(entry.get("keywordList"), dict) else None,
    )
    record = material["records"][index]
    record["version_status"] = version
    record["accession"] = accession
    return index


def _epmc_owner(material):
    data = material["raw"]
    base = material["base_pointer"]
    for container, pointer in ((data.get("seed"), base + "/seed"), (data.get("request"), base + "/request")):
        if isinstance(container, dict):
            owner = _epmc_record_from_entry(material, container, pointer)
            if owner is not None:
                return owner
    request = data.get("request") if isinstance(data, dict) else None
    if isinstance(request, dict):
        identifier = plain(request.get("id"))
        source = plain(request.get("source")).upper()
        if identifier:
            hint = {"pmid": identifier if source == "MED" else "", "pmcid": identifier if source == "PMC" else "",
                    "doi": identifier if source == "DOI" else ""}
            return _stub_from_hint(material, hint, locator=base + "/request/id", pointer=base + "/request/id",
                                   provider=material["provider"], evidence=identifier)
    return None


def _epmc_list(material, name, key, owner, direction):
    data = material["raw"]
    base = material["base_pointer"]
    container = data.get(name)
    if not isinstance(container, dict):
        return False
    entries = container.get(key)
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, list):
        return False
    requested = ""
    if owner is not None:
        owner_record = material["records"][owner]
        requested = (owner_record.get("doi") or owner_record.get("pmid")
                     or owner_record.get("pmcid") or "")
    total = None
    if direction == "backward":
        total = container.get("count") or data.get("referenceCount") or data.get("hitCount")
    else:
        total = container.get("count") or data.get("hitCount") or data.get("citedByCount")
    if isinstance(total, int) and total > len(entries):
        _window(material, direction=direction, requested_id=requested,
                reported_total=total, captured=len(entries), locator=base + "/" + name,
                evidence=f"reported total {total} exceeds captured {key} entries")
    if isinstance(total, int) and total == len(entries):
        _window(material, direction=direction, requested_id=requested,
                reported_total=total, captured=len(entries), locator=base + "/" + name,
                evidence=f"reported total {total} equals captured {key} entries")
    if not entries:
        _window(material, direction=direction, requested_id=(requested or ""),
                reported_total=0, captured=0, locator=base + "/" + name,
                evidence="explicit empty " + key + " list")
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        location = base + "/" + name + "/" + key + "/" + str(position)
        target = _epmc_record_from_entry(material, entry, location)
        evidence = " ".join(plain(part) for part in (
            entry.get("authorString"), entry.get("pubYear"), entry.get("title"),
            entry.get("journalAbbreviation"), entry.get("doi")) if plain(part))
        if direction == "backward":
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=doi(entry.get("doi")) or _epmc_accession(entry)[0], direction="reference",
                  relation_type="bibliographic_reference", locator=location, evidence=evidence,
                  confidence=0.9 if target is not None else 0.35,
                  extraction="structured" if target is not None else "heuristic",
                  status="resolved" if target is not None else "unresolved",
                  target_hint={"doi": doi(entry.get("doi"))})
        else:
            _edge(material, from_ref=target, to_ref=owner,
                  from_raw=doi(entry.get("doi")) or _epmc_accession(entry)[0],
                  to_raw="" if owner is not None else "", direction="citation",
                  relation_type="citing_list", locator=location, evidence=evidence,
                  confidence=0.9 if target is not None else 0.35,
                  extraction="structured" if target is not None else "heuristic",
                  status="resolved" if target is not None else "unresolved",
                  target_hint={"doi": doi(entry.get("doi"))})
    return True


def parse_europepmc(material):
    _label_provider(material, "Europe PMC")
    data = material["raw"]
    base = material["base_pointer"]
    if not isinstance(data, dict):
        _fault(material, "epmc_shape_unrecognised", "Top level is not an object")
        return
    if data.get("error") or data.get("status") in ("error", "failed"):
        _fault(material, "source_error", plain(data.get("error") or data.get("message")),
               status=data.get("statusCode") or data.get("status"))
        return
    # Search result list
    results = data.get("resultList")
    if isinstance(results, dict) and isinstance(results.get("result"), list):
        for index, entry in enumerate(results["result"]):
            if isinstance(entry, dict):
                _epmc_record_from_entry(material, entry, base + "/resultList/result/" + str(index))
    elif isinstance(data.get("result"), dict):
        _epmc_record_from_entry(material, data["result"], base + "/result")
    owner = _epmc_owner(material)
    has_backward = _epmc_list(material, "referenceList", "reference", owner, "backward")
    has_forward = _epmc_list(material, "citationList", "citation", owner, "forward")
    if has_backward:
        material["directions"]["backward"] = True
    if has_forward:
        material["directions"]["forward"] = True
    if not has_backward and not has_forward and not material["records"]:
        _fault(material, "epmc_no_records", "No resultList, referenceList or citationList")
    if not has_forward:
        count = data.get("citedByCount")
        if isinstance(count, int) and count > 0:
            material["notes"].append({"kind": "forward_citations_not_retained", "reported_total": count,
                                      "locator": base})
    corrections = data.get("commentCorrectionList")
    if isinstance(corrections, dict) and isinstance(corrections.get("commentCorrection"), list):
        for index, entry in enumerate(corrections["commentCorrection"]):
            if not isinstance(entry, dict):
                continue
            relation_label = folded(entry.get("type"))
            location = base + "/commentCorrectionList/commentCorrection/" + str(index)
            mapping = EDITORIAL_RELATIONS.get(relation_label)
            if not mapping:
                _fault(material, "unmapped_editorial_relation", relation_label, locator=location)
                continue
            relation, flag = mapping
            target_flag = {
                "retraction_in": "retraction_notice",
                "retraction_of": "retracted",
                "partial_retraction_in": "partial_retraction_notice",
                "partial_retraction_of": "partially_retracted",
                "expression_of_concern_in": "expression_of_concern_notice",
                "expression_of_concern_for": "expression_of_concern",
                "erratum_in": "correction_notice",
                "erratum_for": "corrected",
                "correction_in": "correction_notice",
                "correction_of": "corrected",
                "retracted_publication": "retraction_notice",
                "retraction_notice": "retracted",
            }.get(relation)
            target_raw, _ = _epmc_accession(entry)
            if not target_raw:
                continue
            _relation(material, kind="editorial_relation", relation=relation,
                      from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner), to_raw=target_raw,
                      merge=False,
                      locator=location, evidence=plain(entry), flags_from=[flag],
                      flags_to=[target_flag] if target_flag else [], confidence=0.9,
                      target_hint={"doi": doi(entry.get("doi")) or "",
                                   "pmid": entry.get("id") if folded(entry.get("source")) == "med" else ""})
    # A three-way response may carry the seed as `seed` plus both lists.
    for field in ("references", "citations"):
        entries = data.get(field)
        if isinstance(entries, list) and owner is not None:
            direction = "backward" if field == "references" else "forward"
            for index, entry in enumerate(entries):
                if not isinstance(entry, dict):
                    continue
                location = base + "/" + field + "/" + str(index)
                target = _epmc_record_from_entry(material, entry, location)
                if direction == "backward":
                    _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                          to_raw=doi(entry.get("doi")) or "", direction="reference",
                          relation_type="bibliographic_reference", locator=location,
                          evidence=plain(entry.get("title")), confidence=0.85)
                else:
                    _edge(material, from_ref=target, to_ref=owner,
                          from_raw=doi(entry.get("doi")) or "", to_raw="",
                          direction="citation", relation_type="citing_list", locator=location,
                          evidence=plain(entry.get("title")), confidence=0.85)


# ---------------------------------------------------------------------------
# OpenAlex


def _openalex_record(material, entry, pointer):
    ids = entry.get("ids") if isinstance(entry.get("ids"), dict) else {}
    identifier = openalex_id(entry.get("id") or ids.get("openalex"))
    doi_value = doi(entry.get("doi") or ids.get("doi"))
    pmid_value = pmid(ids.get("pmid") or "")
    pmcid_value = pmcid(ids.get("pmcid") or "")
    title = entry.get("title") or entry.get("display_name") or ""
    authors, affiliations = [], []
    for authorship in as_list(entry.get("authorships")):
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author") if isinstance(authorship.get("author"), dict) else {}
        name = plain(author.get("display_name") or authorship.get("raw_author_name"))
        if name:
            authors.append(name)
        for institution in as_list(authorship.get("institutions")):
            if isinstance(institution, dict) and plain(institution.get("display_name")):
                affiliations.append(plain(institution["display_name"]))
    location = entry.get("primary_location") if isinstance(entry.get("primary_location"), dict) else {}
    source = location.get("source") if isinstance(location.get("source"), dict) else {}
    venue = plain(source.get("display_name") or entry.get("venue"))
    biblio = entry.get("biblio") if isinstance(entry.get("biblio"), dict) else {}
    year = extract_year(entry.get("publication_year") or entry.get("publication_date"))
    type_value = plain(entry.get("type"))
    version = classify_version({"doi": doi_value, "venue": venue, "type": type_value,
                                "title": plain(title), "source": {"provider": material["provider"]},
                                "arxiv": ""})
    keywords = [plain(item.get("display_name")) for item in as_list(entry.get("keywords"))
                if isinstance(item, dict) and plain(item.get("display_name"))]
    index = _record(
        material, title=title, authors=authors, year=year, venue=venue, doi_value=doi_value,
        pmid_value=pmid_value, pmcid_value=pmcid_value, openalex_value=identifier,
        volume=biblio.get("volume", ""), issue=biblio.get("issue", ""),
        pages="-".join(part for part in (plain(biblio.get("first_page")), plain(biblio.get("last_page")))
                       if part),
        type_value=type_value, abstract=_openalex_abstract(entry), version_status=version,
        locator=pointer, pointer=pointer, evidence=plain(title) or identifier or doi_value,
        field_pointers={"title": _join_pointer(pointer, "title"),
                        "authors": _join_pointer(pointer, "authorships"),
                        "year": _join_pointer(pointer, "publication_year"),
                        "doi": _join_pointer(pointer, "doi"),
                        "openalex": _join_pointer(pointer, "id")},
        affiliations=affiliations, keywords=keywords,
        extra={"cited_by_count": entry.get("cited_by_count"),
               "reference_count": entry.get("referenced_works_count")},
    )
    return index


def _openalex_abstract(entry):
    inverted = entry.get("abstract_inverted_index")
    if not isinstance(inverted, dict):
        return ""
    positions = []
    for word, indexes in inverted.items():
        for index in as_list(indexes):
            if isinstance(index, int):
                positions.append((index, word))
    return " ".join(word for _, word in sorted(positions))


def parse_openalex(material):
    _label_provider(material, "OpenAlex")
    data = material["raw"]
    base = material["base_pointer"]
    entries = data.get("results") if isinstance(data, dict) and isinstance(data.get("results"), list) else [data]
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        pointer = (_join_pointer(base, "results/" + str(position)) if isinstance(data.get("results"), list)
                   else (base or "/"))
        owner = _openalex_record(material, entry, pointer)
        references = entry.get("referenced_works")
        if isinstance(references, list):
            material["directions"]["backward"] = True
            for index, reference in enumerate(references):
                target_id = openalex_id(reference)
                if not target_id:
                    continue
                locator = _join_pointer(pointer, "referenced_works/" + str(index))
                target = _stub_from_hint(material, {"openalex": target_id}, locator=locator,
                                         pointer=locator, provider=material["provider"],
                                         evidence="OpenAlex referenced_work " + target_id)
                _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                      to_raw=target_id, direction="reference", relation_type="bibliographic_reference",
                      locator=locator, locator_kind="json_pointer", evidence="OpenAlex referenced_work " + target_id,
                      confidence=0.82, extraction="structured", target_hint={"openalex": target_id})
            reported = entry.get("referenced_works_count")
            if isinstance(reported, int):
                _window(material, direction="backward", requested_id=openalex_id(entry.get("id")),
                        reported_total=reported, captured=len(references),
                        locator=_join_pointer(pointer, "referenced_works"),
                        evidence="referenced_works_count and captured IDs")
                if reported > len(references):
                    material["notes"].append({"kind": "references_not_retained",
                                              "work": openalex_id(entry.get("id")),
                                              "reported_total": reported,
                                              "locator": _join_pointer(pointer, "referenced_works")})
        elif isinstance(entry.get("referenced_works_count"), int):
            material["directions"]["backward"] = True
            reported = entry.get("referenced_works_count")
            _window(material, direction="backward", requested_id=openalex_id(entry.get("id")),
                    reported_total=reported, captured=0, locator=pointer,
                    evidence="referenced_works_count without a captured list")
            if reported:
                material["notes"].append({"kind": "references_not_retained",
                                          "work": openalex_id(entry.get("id")),
                                          "reported_total": reported, "locator": pointer})
        citations = next((entry.get(key) for key in ("citations", "cited_by", "citing_works")
                          if isinstance(entry.get(key), list)), [])
        if citations:
            material["directions"]["forward"] = True
            reported_citations = entry.get("cited_by_count")
            if isinstance(reported_citations, int):
                _window(material, direction="forward", requested_id=openalex_id(entry.get("id")),
                        reported_total=reported_citations, captured=len(citations), locator=pointer,
                        evidence="cited_by_count and captured citations")
            for index, citation in enumerate(citations):
                locator = _join_pointer(pointer, "citations/" + str(index))
                if isinstance(citation, dict) and (citation.get("id") or citation.get("doi")):
                    citer = _openalex_record(material, citation, locator)
                else:
                    citer = _stub_from_hint(material, {"openalex": openalex_id(citation)}, locator=locator,
                                            pointer=locator, provider=material["provider"],
                                            evidence="OpenAlex citation " + plain(citation))
                _edge(material, from_ref=citer, to_ref=owner, from_raw=openalex_id(citation),
                      to_raw=_ref_label(material, owner), direction="citation", relation_type="citing_list",
                      locator=locator, locator_kind="json_pointer", evidence="OpenAlex citation",
                      confidence=0.82, extraction="structured")
        elif isinstance(entry.get("cited_by_count"), int):
            material["directions"]["forward"] = True
            reported = entry.get("cited_by_count")
            _window(material, direction="forward", requested_id=openalex_id(entry.get("id")),
                    reported_total=reported, captured=0, locator=pointer,
                    evidence="cited_by_count without a captured citing list")
            if reported:
                material["notes"].append({"kind": "forward_citations_not_retained",
                                          "work": openalex_id(entry.get("id")),
                                          "reported_total": reported, "locator": pointer})


# ---------------------------------------------------------------------------
# Semantic Scholar


def _s2_record(material, entry, pointer):
    external = entry.get("externalIds") if isinstance(entry.get("externalIds"), dict) else {}
    doi_value = doi(external.get("DOI") or entry.get("doi"))
    pmid_value = pmid(external.get("PubMed") or "")
    pmcid_value = pmcid(external.get("PubMedCentral") or "")
    arxiv_value = arxiv_id(external.get("ArXiv") or "")
    title = entry.get("title") or ""
    authors = [plain(author.get("name")) for author in as_list(entry.get("authors"))
               if isinstance(author, dict) and plain(author.get("name"))]
    venue = entry.get("venue") or ""
    if isinstance(entry.get("publicationVenue"), dict):
        venue = entry["publicationVenue"].get("name") or venue
    year = extract_year(entry.get("year") or entry.get("publicationDate"))
    version = classify_version({"doi": doi_value, "title": title, "venue": venue,
                                "type": "journal-article", "source": {"provider": material["provider"]}})
    index = _record(
        material, title=title, authors=authors, year=year, venue=venue, doi_value=doi_value,
        pmid_value=pmid_value, pmcid_value=pmcid_value, arxiv_value=arxiv_value,
        type_value="journal-article", abstract=entry.get("abstract", ""),
        version_status=version, locator=pointer, pointer=pointer, locator_kind="json_pointer",
        evidence=plain(title) or doi_value or plain(entry.get("paperId")),
        field_pointers={"title": pointer + "/title", "authors": pointer + "/authors",
                        "year": pointer + "/year", "doi": pointer + "/externalIds/DOI"},
        extra={"s2_id": plain(entry.get("paperId"))},
    )
    return index


def parse_semantic_scholar(material):
    _label_provider(material, "Semantic Scholar")
    data = material["raw"]
    base = material["base_pointer"]
    owner = _s2_record(material, data, base or "/")
    references = data.get("references") if isinstance(data.get("references"), list) else []
    for index, entry in enumerate(references):
        location = _join_pointer(base, "references/" + str(index))
        if isinstance(entry, dict) and isinstance(entry.get("citedPaper"), dict):
            hint = entry["citedPaper"]
            target = _s2_record(material, entry["citedPaper"], location + "/citedPaper")
            raw_target = doi(entry["citedPaper"].get("externalIds", {}).get("DOI")) if isinstance(
                entry["citedPaper"].get("externalIds"), dict) else ""
        else:
            hint = entry if isinstance(entry, dict) else {"title": plain(entry)}
            target = _stub_from_hint(material, hint, locator=location, pointer=location,
                                     provider=material["provider"], evidence=plain(hint.get("title")))
            raw_target = doi(hint.get("doi") or hint.get("DOI")) if isinstance(hint, dict) else ""
        if target is not None:
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=raw_target, direction="reference", relation_type="bibliographic_reference",
                  locator=location, locator_kind="json_pointer", evidence=plain(hint.get("title") if isinstance(hint, dict) else ""),
                  confidence=0.92 if raw_target or isinstance(entry, dict) and entry.get("citedPaper") else 0.55,
                  extraction="structured", target_hint=hint if isinstance(hint, dict) else {})
    if references:
        material["directions"]["backward"] = True
    reported_refs = data.get("referenceCount")
    if isinstance(reported_refs, int):
        _window(material, direction="backward", requested_id=doi(data.get("externalIds", {}).get("DOI")) if isinstance(data.get("externalIds"), dict) else "",
                reported_total=reported_refs, captured=len(references), locator=base or "/",
                evidence="Semantic Scholar referenceCount")
        if reported_refs > len(references):
            material["notes"].append({"kind": "references_not_retained",
                                      "work": doi(data.get("externalIds", {}).get("DOI")) if isinstance(data.get("externalIds"), dict) else "",
                                      "reported_total": reported_refs, "locator": base or "/"})
    citations = data.get("citations") if isinstance(data.get("citations"), list) else []
    for index, entry in enumerate(citations):
        location = _join_pointer(base, "citations/" + str(index))
        if isinstance(entry, dict) and isinstance(entry.get("citingPaper"), dict):
            citer = _s2_record(material, entry["citingPaper"], location + "/citingPaper")
        else:
            hint = entry if isinstance(entry, dict) else {"title": plain(entry)}
            citer = _stub_from_hint(material, hint, locator=location, pointer=location,
                                    provider=material["provider"], evidence=plain(hint.get("title")))
        _edge(material, from_ref=citer, to_ref=owner, from_raw="", to_raw=_ref_label(material, owner),
              direction="citation", relation_type="citing_list", locator=location,
              locator_kind="json_pointer", evidence="Semantic Scholar citingPaper",
              confidence=0.9, extraction="structured", target_hint={})
    if citations:
        material["directions"]["forward"] = True
    reported_cites = data.get("citationCount")
    if isinstance(reported_cites, int):
        _window(material, direction="forward", requested_id=doi(data.get("externalIds", {}).get("DOI")) if isinstance(data.get("externalIds"), dict) else "",
                reported_total=reported_cites, captured=len(citations), locator=base or "/",
                evidence="Semantic Scholar citationCount")
        if reported_cites > len(citations):
            material["notes"].append({"kind": "forward_citations_not_retained",
                                      "work": doi(data.get("externalIds", {}).get("DOI")) if isinstance(data.get("externalIds"), dict) else "",
                                      "reported_total": reported_cites, "locator": base or "/"})


# ---------------------------------------------------------------------------
# Declared citation graph / generic JSON


def _normalise_direction(value, default="reference"):
    text = folded(value).replace("-", "_").replace(" ", "_")
    if text in ("reference", "references", "bibliographic_reference", "backward", "out", "outgoing"):
        return "reference"
    if text in ("citation", "citations", "citing", "forward", "in", "incoming", "cited_by"):
        return "citation"
    if text in ("related", "association", "non_citation"):
        return "related"
    return default


def _edge_endpoint(value):
    if isinstance(value, dict):
        identifier = doi(value.get("doi") or value.get("DOI")) or pmid(value.get("pmid")) or pmcid(value.get("pmcid"))
        if identifier:
            return {"kind": "id", "value": identifier}
        if plain(value.get("title")):
            return {"kind": "title", "value": plain(value.get("title")), "hint": value}
        if plain(value.get("id")):
            return {"kind": "id", "value": plain(value.get("id"))}
        return {"kind": "empty", "value": ""}
    text = plain(value)
    if not text:
        return {"kind": "empty", "value": ""}
    if doi(text) or pmid(text) or pmcid(text) or text.startswith(("doi:", "pmid:", "pmcid:", "arxiv:")) \
            or openalex_id(text) or re.fullmatch(r"W\d{6,}", text, re.I):
        return {"kind": "id", "value": text}
    return {"kind": "title", "value": text}


def _endpoint_to_ref(material, endpoint, *, locator, evidence, stub_hint=None):
    if endpoint["kind"] == "id":
        return None, endpoint["value"], stub_hint or {}
    if endpoint["kind"] == "title":
        hint = dict(stub_hint or {})
        hint.setdefault("title", endpoint["value"])
        stub = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                               provider=material["provider"], evidence=evidence)
        return stub, endpoint["value"], hint
    return None, "", stub_hint or {}


def _declared_graph(material, container, base_pointer):
    edges = container.get("edges") if isinstance(container, dict) else container
    if isinstance(container, dict) and not isinstance(edges, list):
        edges = (container.get("citation_edges") or container.get("reference_edges")
                 or container.get("links") or [])
    if not isinstance(edges, list):
        return
    for index, entry in enumerate(edges):
        resolved_direction = _normalise_direction(
            entry.get("direction") or entry.get("kind") or "reference")
        if resolved_direction == "reference":
            material["directions"]["backward"] = True
        elif resolved_direction == "citation":
            material["directions"]["forward"] = True
        if not isinstance(entry, dict):
            continue
        location = base_pointer + "/edges/" + str(index)
        start = entry.get("from") if "from" in entry else entry.get("citing") or entry.get("citing_doi") or entry.get("source_work")
        end = entry.get("to") if "to" in entry else entry.get("cited") or entry.get("cited_doi") or entry.get("target_work")
        if start is None and isinstance(entry.get("source"), (str, dict)) and "path" not in entry:
            start = entry.get("source")
        if end is None and isinstance(entry.get("target"), (str, dict)):
            end = entry.get("target")
        relation_label = folded(entry.get("direction") or entry.get("kind") or entry.get("relation") or "reference")
        relation_label = relation_label.replace("-", "_")
        if relation_label in ("is_referenced_by", "is_cited_by", "cited_by"):
            start, end = end, start
            direction = "citation"
        elif relation_label in ("references", "cites", "reference", "backward", "out"):
            direction = "reference"
        elif relation_label in ("citation", "forward", "in", "citing"):
            direction = "citation"
        elif relation_label in ("related", "association"):
            direction = "related"
        else:
            direction = _normalise_direction(relation_label)
        from_endpoint = _edge_endpoint(start)
        to_endpoint = _edge_endpoint(end)
        from_hint = entry.get("from_hint") if isinstance(entry.get("from_hint"), dict) else {}
        to_hint = entry.get("to_hint") if isinstance(entry.get("to_hint"), dict) else {}
        source_meta = entry.get("evidence_source") if isinstance(entry.get("evidence_source"), dict) else {}
        locator = plain(source_meta.get("locator") or entry.get("locator") or "") or location
        locator_kind = plain(source_meta.get("locator_kind") or "json_pointer")
        evidence = plain(entry.get("evidence") or entry.get("context") or entry.get("quote")
                         or container.get("evidence") if isinstance(container, dict) else "")
        if not evidence:
            evidence = "declared edge: " + plain(entry.get("from") or "") + " -> " + plain(entry.get("to") or "")
        if direction == "related":
            relation_type = RELATED_TYPE_ALIASES.get(
                folded(entry.get("relation_type") or entry.get("relation") or "").replace("-", "_"),
                plain(entry.get("relation_type") or entry.get("relation") or "related"),
            )
            if not relation_type or relation_type in ("related", "association"):
                _fault(material, "related_edge_without_relation_type", locator=location)
                continue
            from_ref, _, _ = _endpoint_to_ref(material, from_endpoint, locator=locator, evidence=evidence,
                                              stub_hint=from_hint)
            to_ref, _, _ = _endpoint_to_ref(material, to_endpoint, locator=locator, evidence=evidence,
                                            stub_hint=to_hint)
            _edge(material, from_ref=from_ref, to_ref=to_ref, from_raw=from_endpoint["value"],
                  to_raw=to_endpoint["value"], direction="related", relation_type=relation_type,
                  locator=locator, locator_kind=locator_kind, evidence=evidence,
                  confidence=clamp(float(entry.get("confidence", 0.6))),
                  extraction="declared", relation=relation_type,
                  target_hint=to_hint)
            continue
        from_ref, from_raw, from_hint = _endpoint_to_ref(material, from_endpoint, locator=locator,
                                                         evidence=evidence, stub_hint=from_hint)
        to_ref, to_raw, to_hint = _endpoint_to_ref(material, to_endpoint, locator=locator,
                                                   evidence=evidence, stub_hint=to_hint)
        status = "resolved" if (from_ref is not None or from_endpoint["kind"] == "id") and \
                              (to_ref is not None or to_endpoint["kind"] == "id") else "unresolved"
        _edge(material, from_ref=from_ref, to_ref=to_ref, from_raw=from_raw, to_raw=to_raw,
              direction=direction, relation_type=plain(entry.get("relation_type")) or "declared_edge",
              locator=locator, locator_kind=locator_kind, evidence=evidence, status=status,
              confidence=clamp(float(entry.get("confidence", 0.85))), extraction="declared",
              target_hint=to_hint)


def _declared_relations(material, container, base_pointer):
    entries = container.get("relations") if isinstance(container, dict) else None
    if not isinstance(entries, list):
        return
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        location = base_pointer + "/relations/" + str(index)
        kind = plain(entry.get("kind") or "relation")
        relation = plain(entry.get("relation") or entry.get("type") or kind)
        merge = entry.get("merge") is True or relation.casefold().replace("-", "_") in VERSION_RELATIONS
        _relation(material, kind=kind, relation=relation,
                  from_raw=plain(entry.get("from") or ""), to_raw=plain(entry.get("to") or ""),
                  merge=merge, locator=location, evidence=plain(entry.get("evidence") or relation),
                  confidence=clamp(float(entry.get("confidence", 0.8))),
                  flags_from=as_list(entry.get("flags_from") or entry.get("flags")),
                  flags_to=as_list(entry.get("flags_to")),
                  target_hint=entry.get("target_hint") if isinstance(entry.get("target_hint"), dict) else {})


def parse_json(material):
    data = material["raw"]
    base = material["base_pointer"]
    if isinstance(data, dict) and not material.get("_unwrapped"):
        for key in ("data", "response", "payload"):
            nested = data.get(key)
            if isinstance(nested, dict) and any(name in nested for name in (
                    "message", "referenceList", "citationList", "edges", "works", "records")):
                material["raw"] = nested
                material["base_pointer"] = base + "/" + key
                material["_unwrapped"] = True
                parse_json(material)
                return
    if isinstance(data, dict):
        if data.get("status") in ("error", "failed") or data.get("error"):
            _fault(material, "source_error", plain(data.get("message") or data.get("error")),
                   status=data.get("statusCode") or data.get("status"))
            return
        if any(key in data for key in ("referenceList", "citationList", "commentCorrectionList", "request",
                                       "resultList", "hitCount")) or (
                isinstance(data.get("message"), dict) and "referenceList" in data["message"]):
            parse_europepmc(material)
            return
        message = data.get("message")
        if isinstance(message, dict) and any(key in message for key in ("DOI", "reference", "reference-count", "title")):
            parse_crossref(material)
            return
        if isinstance(data.get("documents"), list) and any(
                isinstance(item, dict) and isinstance(item.get("passages"), list) for item in data["documents"]):
            parse_bioc_json(material)
            return
        if (("paperId" in data or "externalIds" in data)
                and ("references" in data or "citations" in data)):
            parse_semantic_scholar(material)
            return
        if (isinstance(data.get("ids"), dict) and "openalex" in data["ids"]) or \
                "referenced_works" in data or "referenced_works_count" in data or \
                str(data.get("id", "")).startswith("https://openalex.org/"):
            parse_openalex(material)
            return
        if isinstance(data.get("results"), list) and data["results"] and any(
                isinstance(item, dict) and (("ids" in item and "openalex" in (item.get("ids") or {}))
                                            or "referenced_works" in item)
                for item in data["results"][:5]):
            parse_openalex(material)
            return
        if any(key in data for key in ("reference_graph", "citation_graph", "citation_edges")):
            for key in ("reference_graph", "citation_graph", "citation_edges"):
                if key in data:
                    container = data[key]
                    _declared_graph(material, container, base + "/" + key)
                    _declared_relations(material, container, base + "/" + key)
            if any(key in data for key in ("works", "records", "items", "papers")):
                _parse_record_list(material, data, base)
            return
        if isinstance(data.get("edges"), list) or (isinstance(data.get("links"), list)
                                                   and isinstance(data.get("nodes"), list)):
            _declared_graph(material, data, base)
            _declared_relations(material, data, base)
            _parse_record_list(material, data, base)
            return
        if isinstance(data.get("seed"), dict) and (isinstance(data.get("references"), list)
                                                    or isinstance(data.get("citations"), list)):
            _parse_seed_graph(material, data, base)
            return
        if any(key in data for key in ("edges", "relations", "works", "nodes", "records", "items", "results",
                                       "papers", "data")):
            _declared_graph(material, data, base)
            _declared_relations(material, data, base)
            _parse_record_list(material, data, base)
            return
        if _looks_like_work(data):
            parse_crossref(material)
            return
        _fault(material, "json_shape_unrecognised", "No supported citation structure found")
        return
    if isinstance(data, list):
        if data and any(isinstance(item, dict) and (
                ("ids" in item and "openalex" in (item.get("ids") or {}))
                or "referenced_works" in item) for item in data[:5]):
            material["raw"] = {"results": data}
            parse_openalex(material)
            return
        if data and all(isinstance(item, dict) and ("from" in item or "citing" in item) for item in data):
            _declared_graph(material, {"edges": data}, base)
            return
        if data and any(isinstance(item, dict) and ("DOI" in item or "doi" in item or "title" in item) for item in data):
            _parse_record_list(material, {"items": data}, base)
            return
        _fault(material, "json_array_shape_unrecognised", f"Array of {len(data)} items")


def _parse_record_list(material, data, base):
    containers = []
    for key in ("works", "records", "items", "results", "papers", "data"):
        value = data.get(key)
        if isinstance(value, dict) and isinstance(value.get("items"), list):
            containers.append((value["items"], base + "/" + key + "/items"))
        elif isinstance(value, dict) and isinstance(value.get("result"), list):
            containers.append((value["result"], base + "/" + key + "/result"))
        elif isinstance(value, list):
            containers.append((value, base + "/" + key))
    if isinstance(data.get("nodes"), list):
        containers.append((data["nodes"], base + "/nodes"))
    seen = {record["source"]["locator"] for record in material["records"]}
    for rows, pointer in containers:
        for index, item in enumerate(rows):
            if not isinstance(item, dict):
                continue
            location = pointer + "/" + str(index)
            if location in seen:
                continue
            if any(key in item for key in ("DOI", "doi", "title", "pmid", "pmcid")):
                _generic_record(material, item, location)
                seen.add(location)


def _generic_record(material, item, location):
    title = item.get("title") or item.get("name") or ""
    if isinstance(title, list):
        title = title[0] if title else ""
    identifier = doi(item.get("DOI") or item.get("doi"))
    authors = item.get("authors") or item.get("author") or item.get("authorString") or ""
    year = item.get("year") or item.get("pubYear") or item.get("issued") or item.get("date")
    venue = item.get("venue") or item.get("journal") or item.get("container-title") or ""
    version = classify_version({"doi": identifier, "venue": plain(venue), "type": plain(item.get("type")),
                                "title": plain(title), "source": {"provider": material["provider"]}})
    _record(material, title=title, authors=authors, year=year, venue=venue, doi_value=identifier,
            pmid_value=item.get("pmid") or item.get("PMID") or "",
            pmcid_value=item.get("pmcid") or item.get("PMCID") or "",
            openalex_value=openalex_id(item.get("openalex") or item.get("openalex_id")
                                       or item.get("paperId") or ""),
            volume=item.get("volume", ""), issue=item.get("issue", ""), pages=item.get("pages", ""),
            type_value=item.get("type", ""), abstract=item.get("abstract", ""),
            version_status=version, locator=location, pointer=location,
            evidence=plain(title) or identifier,
            affiliations=item.get("affiliations"),
            keywords=item.get("keywords") or item.get("subjects") or item.get("subject"),
            datasets=item.get("datasets") or item.get("dataset"),
            methods=item.get("methods") or item.get("method"))


def _parse_seed_graph(material, data, base):
    seed = data.get("seed")
    seed_pointer = base + "/seed"
    if isinstance(seed, str):
        seed = {"doi": seed}
    owner = _generic_seed(material, seed, seed_pointer)
    for field, direction in (("references", "backward"), ("citations", "forward")):
        entries = data.get(field)
        if not isinstance(entries, list):
            continue
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            location = base + "/" + field + "/" + str(index)
            if direction == "backward":
                target = _generic_seed(material, entry, location)
                _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner), to_raw=doi(entry.get("doi")) or "",
                      direction="reference", relation_type="declared_reference", locator=location,
                      evidence=plain(entry.get("title") or entry.get("doi")), confidence=0.85)
            else:
                target = _generic_seed(material, entry, location)
                _edge(material, from_ref=target, to_ref=owner, from_raw=doi(entry.get("doi")) or "",
                      to_raw="", direction="citation", relation_type="declared_citation",
                      locator=location, evidence=plain(entry.get("title") or entry.get("doi")), confidence=0.85)


def _generic_seed(material, entry, location):
    if isinstance(entry, str):
        entry = {"doi": entry} if doi(entry) else {"title": entry}
    return _stub_from_hint(material, entry, locator=location, pointer=location,
                           provider=material["provider"],
                           evidence=plain(entry.get("title") or entry.get("doi") or entry.get("id")))


# ---------------------------------------------------------------------------
# JATS XML


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(element, name):
    return [child for child in list(element) if _local(child.tag) == name]


def _descendants(element, name):
    return [node for node in element.iter() if _local(node.tag) == name]


def _text(element):
    return plain("".join(element.itertext())) if element is not None else ""


def _first_text(element, *names):
    for name in names:
        for node in _descendants(element, name):
            text = _text(node)
            if text:
                return text
    return ""


def _xml_path(element, material=None):
    """A simple stable XPath-like locator (document order, 1-based)."""
    if material is not None and material.get("_xml_paths"):
        found = material["_xml_paths"].get(id(element))
        if found:
            return found
    return "/" + _local(element.tag)


def _index_xml_paths(root):
    """Build id(element)->path without modifying the parsed tree.

    ``ElementTree`` C elements reject custom attributes, so a side table is
    safer than a parent pointer and works on the oldest supported Python.
    """
    paths = {id(root): "/" + _local(root.tag)}
    stack = [(root, "/" + _local(root.tag))]
    while stack:
        node, path = stack.pop()
        counts = {}
        for child in list(node):
            name = _local(child.tag)
            counts[name] = counts.get(name, 0) + 1
            child_path = path + "/" + name + "[" + str(counts[name]) + "]"
            paths[id(child)] = child_path
            stack.append((child, child_path))
    return paths


def _jats_identifiers(element):
    values = {"doi": "", "pmid": "", "pmcid": "", "arxiv": ""}
    for node in _descendants(element, "article-id"):
        kind = folded(node.get("pub-id-type"))
        text = _text(node)
        if kind == "doi" and not values["doi"]:
            values["doi"] = doi(text)
        elif kind in ("pmid", "pmcid", "arxiv") and text:
            values[kind] = arxiv_id(text) if kind == "arxiv" else text
    for node in _descendants(element, "pub-id"):
        kind = folded(node.get("pub-id-type"))
        text = _text(node)
        if kind == "doi" and not values["doi"]:
            values["doi"] = doi(text)
        elif kind == "pmid" and not values["pmid"]:
            values["pmid"] = pmid(text)
        elif kind == "pmcid" and not values["pmcid"]:
            values["pmcid"] = pmcid(text)
        elif kind == "arxiv" and not values["arxiv"]:
            values["arxiv"] = arxiv_id(text)
    for node in _descendants(element, "ext-link"):
        href = plain(node.get("href") or node.get("{http://www.w3.org/1999/xlink}href") or _text(node))
        if not href:
            continue
        if not values["doi"]:
            values["doi"] = doi(href)
        if not values["pmid"]:
            values["pmid"] = pmid(href)
        if not values["pmcid"]:
            values["pmcid"] = pmcid(href)
        if not values["arxiv"]:
            values["arxiv"] = arxiv_id(href)
    return values


def _jats_authors(contrib_group):
    output, affiliations = [], []
    aff_map = {}
    for aff in _descendants(contrib_group, "aff"):
        aff_map[aff.get("id") or ""] = _text(aff)
    for contrib in _descendants(contrib_group, "contrib"):
        if folded(contrib.get("contrib-type")) not in ("", "author"):
            continue
        name = ""
        for node in _descendants(contrib, "name"):
            family = _first_text(node, "surname")
            given = _first_text(node, "given-names")
            name = (given + " " + family).strip() if family else _text(node)
            break
        if not name:
            name = _first_text(contrib, "string-name", "collab")
        if not name:
            continue
        output.append(name)
        for xref in _descendants(contrib, "xref"):
            if folded(xref.get("ref-type")) == "aff":
                for rid in re.split(r"\s+", plain(xref.get("rid"))):
                    if aff_map.get(rid):
                        affiliations.append(aff_map[rid])
    return unique(output), unique(affiliations)


def _jats_reference(material, ref, owner, pointer):
    citation = None
    for name in ("element-citation", "mixed-citation", "citation"):
        found = _descendants(ref, name)
        if found:
            citation = found[0]
            break
    if citation is None:
        citation = ref
    identifiers = _jats_identifiers(citation)
    title = _first_text(citation, "article-title", "chapter-title", "data-title")
    if not title:
        title = _first_text(citation, "collab")
    authors, _ = _jats_authors(citation)
    if not authors:
        for group in _descendants(citation, "person-group"):
            for node in _descendants(group, "name"):
                family = _first_text(node, "surname")
                given = _first_text(node, "given-names")
                person = (given + " " + family).strip() if family else _text(node)
                if person:
                    authors.append(person)
            for node in _descendants(group, "string-name"):
                if _text(node):
                    authors.append(_text(node))
            for node in _descendants(group, "collab"):
                if _text(node):
                    authors.append(_text(node))
        authors = unique(authors)
    year = _first_text(citation, "year")
    venue = _first_text(citation, "source", "journal-title")
    volume = _first_text(citation, "volume")
    issue = _first_text(citation, "issue")
    pages = _first_text(citation, "fpage")
    if pages:
        last = _first_text(citation, "lpage")
        pages = pages + ("-" + last if last and last != pages else "")
    mixed = _text(citation) if _local(citation.tag) == "mixed-citation" else _text(ref)
    parsed = _parse_reference_hint(mixed)
    if not identifiers["doi"] and parsed.get("doi"):
        identifiers["doi"] = parsed["doi"]
    if not title and parsed.get("title"):
        title = parsed["title"]
    if not year and parsed.get("year"):
        year = parsed["year"]
    hint = {"doi": identifiers["doi"], "pmid": identifiers["pmid"], "pmcid": identifiers["pmcid"],
            "arxiv": identifiers["arxiv"], "title": title, "authors": authors, "year": year, "venue": venue,
            "volume": volume, "issue": issue, "pages": pages, "unstructured": mixed}
    evidence = mixed or " ".join(part for part in (", ".join(authors), title, year, venue, identifiers["doi"])
                                 if part)
    target = _stub_from_hint(material, hint, locator=pointer, pointer=pointer,
                             provider=material["provider"], evidence=evidence)
    if target is None:
        _edge(material, from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner), to_raw="",
              direction="reference", relation_type="bibliographic_reference",
              locator=pointer, locator_kind="xml_path", evidence=evidence or "reference without fields",
              confidence=0.3, extraction="heuristic", status="unresolved", target_hint=hint)
        return None, hint, ref.get("id") or ""
    confidence = 0.95 if identifiers["doi"] or identifiers["pmid"] or identifiers["pmcid"] else 0.75
    _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
          to_raw=identifiers["doi"] or identifiers["pmid"] or title,
          direction="reference", relation_type="bibliographic_reference",
          locator=pointer, locator_kind="xml_path", evidence=evidence, confidence=confidence,
          extraction="structured" if confidence > 0.9 else "heuristic", target_hint=hint)
    return target, hint, ref.get("id") or ""


def _jats_contexts(article, material):
    """Return {ref_id: [(sentence, locator)]} from in-text bibr xrefs."""
    contexts = {}
    body = next((node for node in _descendants(article, "body")), None)
    if body is None:
        return contexts
    paragraph_index = 0
    for paragraph in body.iter():
        if _local(paragraph.tag) not in ("p", "title", "caption", "td", "th", "list-item"):
            continue
        paragraph_index += 1
        markers = []
        pieces = []

        def render(node):
            pieces.append(node.text or "")
            for child in list(node):
                if _local(child.tag) == "xref" and folded(child.get("ref-type")) == "bibr":
                    rid = plain(child.get("rid"))
                    marker = f" [[CITE:{rid}]] "
                    pieces.append(marker)
                    markers.append(rid)
                    pieces.append(child.tail or "")
                else:
                    render(child)
                    pieces.append(child.tail or "")

        render(paragraph)
        text = plain("".join(pieces))
        if not markers:
            continue
        sentences = re.split(r"(?<=[.!?。！？])\s+", text)
        for position, sentence in enumerate(sentences):
            for rid in re.findall(r"\[\[CITE:([^\]]+)\]\]", sentence):
                clean = re.sub(r"\s*\[\[CITE:[^\]]+\]\]\s*", " ", sentence).strip()
                locator = _xml_path(paragraph, material) + "/xref[" + str(position + 1) + "]"
                contexts.setdefault(rid, []).append((clean[:600], locator))
    return contexts


def _jats_related(material, article, owner):
    for index, node in enumerate(_descendants(article, "related-article")):
        kind = folded(node.get("related-article-type"))
        href = plain(node.get("href") or node.get("{http://www.w3.org/1999/xlink}href") or "")
        target = doi(href) or pmid(href) or pmcid(href) or href
        if not target:
            continue
        locator = _xml_path(node, material)
        if kind in ("retracted-article", "retraction-of", "retraction"):
            _relation(material, kind="editorial_relation", relation="jats_" + kind,
                      from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner), to_raw=target, merge=False,
                      locator=locator, evidence=_text(node) or kind,
                      flags_from=["retraction_notice"], flags_to=["retracted"], confidence=0.8,
                      target_hint={"doi": doi(href), "pmid": pmid(href)})
        elif kind in ("corrected-article", "correction"):
            _relation(material, kind="editorial_relation", relation="jats_" + kind,
                      from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner), to_raw=target, merge=False,
                      locator=locator, evidence=_text(node) or kind,
                      flags_from=["correction_notice"], flags_to=["corrected"], confidence=0.8,
                      target_hint={"doi": doi(href), "pmid": pmid(href)})
        elif kind in ("companion", "see-also", "related"):
            _relation(material, kind="editorial_relation", relation="jats_" + kind,
                      from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner), to_raw=target, merge=False,
                      locator=locator, evidence=_text(node) or kind, confidence=0.7,
                      target_hint={"doi": doi(href), "pmid": pmid(href)})


def _parse_xml(text):
    try:
        return ET.fromstring(text), None
    except ET.ParseError as first:
        cleaned = re.sub(r"<!DOCTYPE[^>]*>", "", text, flags=re.S)
        for entity, replacement in (("&nbsp;", " "), ("&mdash;", "—"), ("&ndash;", "–"),
                                    ("&hellip;", "…"), ("&rsquo;", "’"), ("&lsquo;", "‘"),
                                    ("&ldquo;", "“"), ("&rdquo;", "”"), ("&times;", "×")):
            cleaned = cleaned.replace(entity, replacement)
        try:
            return ET.fromstring(cleaned), None
        except ET.ParseError:
            return None, first


def parse_jats(material):
    _label_provider(material, "JATS")
    root, error = _parse_xml(material["text"])
    if root is None:
        _fault(material, "xml_parse_error", str(error))
        return
    material["_xml_paths"] = _index_xml_paths(root)
    article = next((node for node in root.iter() if _local(node.tag) == "article"), None)
    if article is None:
        _fault(material, "jats_article_missing", "No <article> root")
        return
    front = next((node for node in _descendants(article, "front")), None)
    article_meta = next((node for node in _descendants(article, "article-meta")), None)
    if article_meta is None:
        _fault(material, "jats_article_meta_missing", "No <article-meta>")
        return
    identifiers = _jats_identifiers(article_meta)
    title = _first_text(article_meta, "article-title")
    contrib_group = next((node for node in _descendants(article_meta, "contrib-group")), None)
    authors, affiliations = _jats_authors(contrib_group) if contrib_group is not None else ([], [])
    year = ""
    for pub_date in _descendants(article_meta, "pub-date"):
        candidate = _first_text(pub_date, "year")
        if candidate:
            year = candidate
            if folded(pub_date.get("pub-type")) in ("ppub", "collection", "epub"):
                break
    journal_meta = next((node for node in _descendants(article, "journal-meta")), None)
    venue = _first_text(journal_meta, "journal-title") if journal_meta is not None else ""
    volume = _first_text(article_meta, "volume")
    issue = _first_text(article_meta, "issue")
    fpage = _first_text(article_meta, "fpage")
    lpage = _first_text(article_meta, "lpage")
    pages = fpage + ("-" + lpage if lpage and lpage != fpage else "")
    article_type = plain(article.get("article-type"))
    abstract = _first_text(article_meta, "abstract")
    version = classify_version({"doi": identifiers["doi"], "venue": venue, "type": article_type,
                                "title": title, "source": {"provider": material["provider"]}})
    owner = _record(
        material, title=title, authors=authors, year=year, venue=venue, doi_value=identifiers["doi"],
        pmid_value=identifiers["pmid"], pmcid_value=identifiers["pmcid"], volume=volume, issue=issue,
        pages=pages, type_value=article_type, abstract=abstract, version_status=version,
        locator=_xml_path(article_meta, material), pointer=_xml_path(article_meta, material), locator_kind="xml_path",
        evidence=title or identifiers["doi"], field_pointers={}, affiliations=affiliations,
    )
    material["records"][owner]["source"]["field_pointers"] = {
        "title": _xml_path(article_meta, material) + "/title-group/article-title",
        "authors": _xml_path(article_meta, material) + "/contrib-group",
        "year": _xml_path(article_meta, material) + "/pub-date",
        "venue": _xml_path(journal_meta, material) if journal_meta is not None else "",
        "doi": _xml_path(article_meta, material) + "/article-id",
    }
    if _descendants(article, "ref"):
        material["directions"]["backward"] = True
    contexts = _jats_contexts(article, material)
    ref_ids = {}
    for index, ref in enumerate(_descendants(article, "ref")):
        pointer = _xml_path(ref, material)
        target, hint, ref_id = _jats_reference(material, ref, owner, pointer)
        if ref_id:
            ref_ids[ref_id] = (target, pointer)
        # Attach the in-text sentence, when available, to the edge just created.
        if ref_id and ref_id in contexts and material["edges"]:
            edge = material["edges"][-1]
            sentence, context_locator = contexts[ref_id][0]
            edge["context"] = sentence
            edge["context_locator"] = context_locator
    _jats_related(material, article, owner)
    if not _descendants(article, "ref"):
        material["notes"].append({"kind": "no_reference_list", "work": identifiers["doi"] or title,
                                  "locator": _xml_path(article, material)})


# ---------------------------------------------------------------------------
# NCBI BioC XML


def _bioc_infons(element):
    values = {}
    for infon in element.findall("infon"):
        key = plain(infon.get("key"))
        text = plain(infon.text or "")
        if key:
            values.setdefault(key, []).append(text)
    return values


def _bioc_first(values, *keys):
    for key in keys:
        for value in values.get(key, []):
            if plain(value):
                return plain(value)
    return ""


def _bioc_authors(values):
    authors = []
    for key in sorted((key for key in values if re.fullmatch(r"name_\d+", key)),
                      key=lambda item: int(item.split("_", 1)[1])):
        raw = " ".join(values[key])
        family = ""
        given = ""
        for part in re.split(r"[;]", raw):
            if ":" not in part:
                continue
            name, value = part.split(":", 1)
            if name.strip().casefold() in ("surname", "family"):
                family = plain(value)
            elif name.strip().casefold() in ("given-names", "given"):
                given = plain(value)
        if family:
            authors.append((given + " " + family).strip())
    return authors


def parse_bioc(material):
    """Parse NCBI BioC XML (collection/document/passage)."""
    _label_provider(material, "NCBI BioC")
    root, error = _parse_xml(material["text"])
    if root is None:
        _fault(material, "xml_parse_error", str(error))
        return
    material["_xml_paths"] = _index_xml_paths(root)
    documents = _descendants(root, "document") or [root]
    for document in documents:
        passages = _descendants(document, "passage")
        if not passages:
            continue
        metadata = _bioc_infons(document)
        metadata.update(_bioc_infons(passages[0]))
        title = _bioc_first(metadata, "title")
        if not title:
            title_passage = next((passage for passage in passages
                                  if _bioc_first(_bioc_infons(passage), "section_type").upper() == "TITLE"), None)
            if title_passage is not None:
                title = plain(title_passage.findtext("text") or "")
        doi_value = doi(_bioc_first(metadata, "article-id_doi"))
        pmid_value = pmid(_bioc_first(metadata, "article-id_pmid"))
        pmcid_value = pmcid(_bioc_first(metadata, "article-id_pmc"))
        authors = _bioc_authors(metadata)
        year = extract_year(_bioc_first(metadata, "year"))
        venue = _bioc_first(metadata, "journal", "source", "journal-title")
        owner = _record(
            material, title=title, authors=authors, year=year, venue=venue, doi_value=doi_value,
            pmid_value=pmid_value, pmcid_value=pmcid_value, volume=_bioc_first(metadata, "volume"),
            pages=_bioc_first(metadata, "fpage"), type_value="journal-article",
            version_status=classify_version({"doi": doi_value, "title": title, "venue": venue,
                                             "type": "journal-article", "source": {"provider": material["provider"]}}),
            locator=_xml_path(document, material), pointer=_xml_path(document, material),
            locator_kind="xml_path", evidence=title or doi_value or pmid_value,
            field_pointers={"title": _xml_path(document, material) + "/passage[1]/text",
                            "doi": _xml_path(document, material) + "/passage[1]/infon"},
            extra={"bioc_id": plain(document.findtext("id") or "")},
        )
        references = 0
        for passage in passages:
            infons = _bioc_infons(passage)
            section = _bioc_first(infons, "section_type").upper()
            kind = _bioc_first(infons, "type").casefold()
            if section != "REF" and kind not in ("ref", "reference"):
                continue
            text_value = plain(passage.findtext("text") or "")
            if not text_value:
                continue
            references += 1
            locator = _xml_path(passage, material)
            hint = {
                "doi": doi(_bioc_first(infons, "pub-id_doi", "article-id_doi")),
                "pmid": pmid(_bioc_first(infons, "pub-id_pmid", "article-id_pmid")),
                "pmcid": pmcid(_bioc_first(infons, "pub-id_pmc", "article-id_pmc")),
                "year": _bioc_first(infons, "year"),
                "venue": _bioc_first(infons, "source", "journal"),
                "volume": _bioc_first(infons, "volume"),
                "pages": _bioc_first(infons, "fpage") or _bioc_first(infons, "lpage"),
                "authors": _bioc_authors(infons),
                "unstructured": text_value,
            }
            parsed = _parse_reference_hint(text_value)
            for key in ("doi", "pmid", "pmcid", "arxiv", "title", "year", "authors"):
                if not hint.get(key) and parsed.get(key):
                    hint[key] = parsed[key]
            target = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                                     provider=material["provider"], evidence=text_value)
            if target is None:
                _edge(material, from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner),
                      to_raw="", direction="reference", relation_type="bibliographic_reference",
                      locator=locator, locator_kind="xml_path", evidence=text_value,
                      confidence=0.25, extraction="heuristic", status="unresolved")
                continue
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=hint.get("doi") or hint.get("pmid") or hint.get("title", ""),
                  direction="reference", relation_type="bibliographic_reference",
                  locator=locator, locator_kind="xml_path", evidence=text_value,
                  confidence=0.95 if hint.get("doi") else 0.65,
                  extraction="structured" if hint.get("doi") else "heuristic", target_hint=hint)
        if references:
            material["directions"]["backward"] = True
        else:
            material["notes"].append({"kind": "no_reference_list", "work": doi_value or title,
                                      "locator": _xml_path(document, material)})


def _bioc_json_value(value):
    if isinstance(value, dict):
        return plain(value.get("value") or value.get("text") or "")
    if isinstance(value, list):
        return " ".join(_bioc_json_value(item) for item in value if plain(item))
    return plain(value)


def _bioc_json_infons(entry):
    raw = entry.get("infons") if isinstance(entry, dict) else None
    return {plain(key).casefold(): _bioc_json_value(value) for key, value in (raw or {}).items()}


def _bioc_json_authors(values):
    authors = []
    for key in sorted((key for key in values if re.fullmatch(r"name_\d+", key)),
                      key=lambda item: int(item.split("_", 1)[1])):
        raw = values[key]
        family = given = ""
        for part in str(raw).split(";"):
            if ":" not in part:
                continue
            name, value = part.split(":", 1)
            if name.strip().casefold() in ("surname", "family"):
                family = plain(value)
            elif name.strip().casefold() in ("given-names", "given"):
                given = plain(value)
        if family:
            authors.append((given + " " + family).strip())
    return authors


def parse_bioc_json(material):
    """Parse the BioC JSON equivalent of collection/document/passage."""
    _label_provider(material, "NCBI BioC")
    data = material["raw"]
    documents = data.get("documents") if isinstance(data, dict) else None
    if not isinstance(documents, list):
        documents = [data]
    for position, document in enumerate(documents):
        if not isinstance(document, dict):
            continue
        passages = document.get("passages") if isinstance(document.get("passages"), list) else []
        if not passages:
            continue
        metadata = _bioc_json_infons(document)
        metadata.update(_bioc_json_infons(passages[0]))
        title = _first_value(metadata, "title")
        if not title:
            title_passage = next((passage for passage in passages
                                  if _bioc_json_infons(passage).get("section_type", "").upper() == "TITLE"), None)
            if isinstance(title_passage, dict):
                title = plain(title_passage.get("text") or "")
        doi_value = doi(_first_value(metadata, "article-id_doi"))
        pmid_value = pmid(_first_value(metadata, "article-id_pmid"))
        pmcid_value = pmcid(_first_value(metadata, "article-id_pmc"))
        year = extract_year(_first_value(metadata, "year"))
        venue = _first_value(metadata, "journal", "source", "journal-title")
        locator = f"/documents[{position}]"
        owner = _record(
            material, title=title, authors=_bioc_json_authors(metadata), year=year, venue=venue,
            doi_value=doi_value, pmid_value=pmid_value, pmcid_value=pmcid_value,
            volume=_first_value(metadata, "volume"), pages=_first_value(metadata, "fpage"),
            type_value="journal-article",
            version_status=classify_version({"doi": doi_value, "title": title, "venue": venue,
                                             "type": "journal-article", "source": {"provider": material["provider"]}}),
            locator=locator, pointer=locator, locator_kind="json_pointer",
            evidence=title or doi_value or pmid_value,
            field_pointers={"title": locator + "/passages/0/text", "doi": locator + "/infons/article-id_doi"},
        )
        refs = 0
        for index, passage in enumerate(passages):
            if not isinstance(passage, dict):
                continue
            infons = _bioc_json_infons(passage)
            section = infons.get("section_type", "").upper()
            kind = infons.get("type", "").casefold()
            if section != "REF" and kind not in ("ref", "reference"):
                continue
            text_value = plain(passage.get("text") or "")
            if not text_value:
                continue
            refs += 1
            ref_locator = f"{locator}/passages[{index}]"
            hint = {
                "doi": doi(_first_value(infons, "pub-id_doi", "article-id_doi")),
                "pmid": pmid(_first_value(infons, "pub-id_pmid", "article-id_pmid")),
                "pmcid": pmcid(_first_value(infons, "pub-id_pmc", "article-id_pmc")),
                "year": _first_value(infons, "year"),
                "venue": _first_value(infons, "source", "journal"),
                "authors": _bioc_json_authors(infons),
                "unstructured": text_value,
            }
            parsed = _parse_reference_hint(text_value)
            for key in ("doi", "pmid", "pmcid", "arxiv", "title", "year", "authors"):
                if not hint.get(key) and parsed.get(key):
                    hint[key] = parsed[key]
            target = _stub_from_hint(material, hint, locator=ref_locator, pointer=ref_locator,
                                     provider=material["provider"], evidence=text_value)
            if target is not None:
                _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                      to_raw=hint.get("doi") or hint.get("pmid") or hint.get("title", ""),
                      direction="reference", relation_type="bibliographic_reference",
                      locator=ref_locator, locator_kind="json_pointer", evidence=text_value,
                      confidence=0.95 if hint.get("doi") else 0.65,
                      extraction="structured" if hint.get("doi") else "heuristic", target_hint=hint)
        if refs:
            material["directions"]["backward"] = True
        else:
            material["notes"].append({"kind": "no_reference_list", "work": doi_value or title, "locator": locator})


# ---------------------------------------------------------------------------
# PubMed XML


PUBMED_EDITORIAL = {
    "retraction in": ("retraction_in", "retracted", "retraction_notice"),
    "retraction of": ("retraction_of", "retraction_notice", "retracted"),
    "erratum in": ("erratum_in", "corrected", "correction_notice"),
    "erratum for": ("erratum_for", "correction_notice", "corrected"),
    "expression of concern in": ("expression_of_concern_in", "expression_of_concern",
                                 "expression_of_concern_notice"),
    "expression of concern for": ("expression_of_concern_for", "expression_of_concern_notice",
                                  "expression_of_concern"),
}


def _pubmed_id_list(element):
    values = {"doi": "", "pmid": "", "pmcid": ""}
    # Only the element's own ArticleIdList belongs to this record.  Nested
    # Reference/ArticleIdList entries describe cited works, not the owner.
    for container in _children(element, "ArticleIdList"):
        for node in _children(container, "ArticleId"):
            kind = folded(node.get("IdType"))
            text = _text(node)
            if kind == "doi" and not values["doi"]:
                values["doi"] = doi(text)
            elif kind in ("pubmed", "pmid") and not values["pmid"]:
                values["pmid"] = pmid(text)
            elif kind == "pmc" and not values["pmcid"]:
                values["pmcid"] = pmcid(text)
    for node in _descendants(element, "ELocationID"):
        if folded(node.get("EIdType")) == "doi" and not values["doi"]:
            values["doi"] = doi(_text(node))
    return values


def _pubmed_record(material, article, pointer):
    citation = next(iter(_descendants(article, "MedlineCitation")), article)
    article_node = next(iter(_descendants(citation, "Article")), citation)
    pubmed_data = next((node for node in _descendants(article, "PubmedData")), None)
    identifiers = _pubmed_id_list(citation)
    if pubmed_data is not None:
        for key, value in _pubmed_id_list(pubmed_data).items():
            if value and not identifiers[key]:
                identifiers[key] = value
    title = _first_text(article_node, "ArticleTitle")
    authors = []
    for author in _descendants(article_node, "Author"):
        family = _first_text(author, "LastName")
        given = _first_text(author, "ForeName") or _first_text(author, "Initials")
        collective = _first_text(author, "CollectiveName")
        name = collective or ((given + " " + family).strip() if family else "")
        if name:
            authors.append(name)
    journal = next((node for node in _descendants(article_node, "Journal")), None)
    venue = _first_text(journal, "Title") if journal is not None else ""
    journal_or_article = journal if journal is not None else article_node
    pub_date = next(iter(_descendants(journal_or_article, "PubDate")), None)
    year = _first_text(pub_date, "Year") if pub_date is not None else ""
    if not year:
        year = _first_text(pub_date, "MedlineDate") if pub_date is not None else ""
    volume = _first_text(journal, "Volume") if journal is not None else ""
    issue = _first_text(journal, "Issue") if journal is not None else ""
    pages = _first_text(article_node, "MedlinePgn")
    type_value = _first_text(article_node, "PublicationType")
    abstract = " ".join(_text(node) for node in _descendants(article_node, "AbstractText"))
    version = classify_version({"doi": identifiers["doi"], "pmid": identifiers["pmid"],
                                "title": title, "venue": venue, "type": type_value,
                                "source": {"provider": material["provider"]}})
    index = _record(
        material, title=title, authors=authors, year=year, venue=venue,
        doi_value=identifiers["doi"], pmid_value=identifiers["pmid"], pmcid_value=identifiers["pmcid"],
        volume=volume, issue=issue, pages=pages, type_value=type_value, abstract=abstract,
        version_status=version, locator=_xml_path(citation, material),
        pointer=_xml_path(citation, material), locator_kind="xml_path",
        evidence=title or identifiers["doi"] or identifiers["pmid"],
        field_pointers={"title": _xml_path(article_node, material) + "/ArticleTitle",
                        "authors": _xml_path(article_node, material) + "/AuthorList",
                        "year": _xml_path(journal_or_article, material) + "/JournalIssue/PubDate",
                        "venue": _xml_path(journal, material) + "/Title" if journal is not None else "",
                        "doi": _xml_path(citation, material) + "/ArticleIdList"},
    )
    record = material["records"][index]
    record["provider_id"] = identifiers["pmid"]
    return index, article_node, pubmed_data


def parse_pubmed(material):
    _label_provider(material, "PubMed XML")
    root, error = _parse_xml(material["text"])
    if root is None:
        _fault(material, "xml_parse_error", str(error))
        return
    material["_xml_paths"] = _index_xml_paths(root)
    articles = _descendants(root, "PubmedArticle") or [root]
    if not articles:
        _fault(material, "pubmed_article_missing", "No PubmedArticle")
        return
    for position, article in enumerate(articles):
        owner, article_node, pubmed_data = _pubmed_record(
            material, article, _xml_path(article, material))
        references = []
        if pubmed_data is not None:
            references = _descendants(pubmed_data, "Reference")
        if references:
            material["directions"]["backward"] = True
        for index, reference in enumerate(references):
            locator = _xml_path(reference, material)
            citation_text = _first_text(reference, "Citation")
            identifiers = _pubmed_id_list(reference)
            hint = {"doi": identifiers["doi"], "pmid": identifiers["pmid"],
                    "pmcid": identifiers["pmcid"], "unstructured": citation_text}
            parsed = _parse_reference_hint(citation_text)
            for key in ("doi", "pmid", "pmcid", "title", "year", "authors"):
                if not hint.get(key) and parsed.get(key):
                    hint[key] = parsed[key]
            if not any(plain(hint.get(key)) for key in ("doi", "pmid", "pmcid", "title")):
                _edge(material, from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner),
                      to_raw="", direction="reference", relation_type="bibliographic_reference",
                      locator=locator, locator_kind="xml_path", evidence=citation_text or "reference",
                      confidence=0.25, extraction="heuristic", status="unresolved")
                continue
            target = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                                     provider=material["provider"], evidence=citation_text)
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=identifiers["doi"] or identifiers["pmid"] or hint.get("title", ""),
                  direction="reference", relation_type="bibliographic_reference",
                  locator=locator, locator_kind="xml_path", evidence=citation_text,
                  confidence=0.9 if any(identifiers.values()) else 0.62,
                  extraction="structured" if any(identifiers.values()) else "heuristic",
                  target_hint=hint)
        if pubmed_data is not None:
            for index, correction in enumerate(_descendants(pubmed_data, "CommentsCorrections")):
                relation_type = folded(correction.get("RefType"))
                mapping = PUBMED_EDITORIAL.get(relation_type)
                if not mapping:
                    continue
                relation, flag_from, flag_to = mapping
                target_raw = _first_text(correction, "PMID")
                if not target_raw:
                    continue
                _relation(material, kind="editorial_relation", relation=relation,
                          from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner),
                          to_raw=target_raw, merge=False, locator=_xml_path(correction, material),
                          evidence=_first_text(correction, "RefSource") or relation_type,
                          flags_from=[flag_from], flags_to=[flag_to], confidence=0.85,
                          target_hint={"pmid": target_raw})
        if not references:
            material["notes"].append({"kind": "no_reference_list", "work": record_id(material, owner),
                                      "locator": _xml_path(article_node, material)})


def record_id(material, index):
    record = material["records"][index]
    return record.get("doi") or record.get("pmid") or record.get("title") or ""


# ---------------------------------------------------------------------------
# Publisher HTML


class _HTMLCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = {}
        self.canonical = None
        self.ld = []
        self._ld_buffer = None
        self._ld_line = None
        self.li = []
        self._li_stack = []

    def handle_starttag(self, tag, attrs):
        attrs = {key: value for key, value in attrs if value is not None}
        line = self.getpos()[0]
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").casefold()
            content = attrs.get("content")
            if name and content:
                self.tags.setdefault(name, []).append({"content": content, "line": line})
        elif tag == "link" and (attrs.get("rel") or "").casefold() == "canonical":
            self.canonical = attrs.get("href")
        elif tag == "script" and (attrs.get("type") or "").casefold() == "application/ld+json":
            self._ld_buffer = []
            self._ld_line = line
        elif tag == "li":
            self._li_stack.append({"id": attrs.get("id") or "", "class": attrs.get("class") or "",
                                   "line": line, "text": []})
        if self._li_stack and tag not in ("li", "br"):
            pass

    def handle_data(self, data):
        if self._ld_buffer is not None:
            self._ld_buffer.append(data)
        if self._li_stack:
            self._li_stack[-1]["text"].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._ld_buffer is not None:
            raw = "".join(self._ld_buffer)
            self._ld_buffer = None
            try:
                self.ld.append({"data": json.loads(raw), "line": self._ld_line})
            except (ValueError, RecursionError):
                pass
        elif tag == "li" and self._li_stack:
            entry = self._li_stack.pop()
            entry["text"] = plain(" ".join(entry["text"]))
            if entry["text"]:
                self.li.append(entry)


def _html_meta(tags, *names):
    for name in names:
        values = tags.get(name)
        if values:
            return [item["content"] for item in values]
    return []


def _html_first(tags, *names):
    values = _html_meta(tags, *names)
    return plain(values[0]) if values else ""


def _json_ld_articles(collector):
    output = []

    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            kinds = value.get("@type", [])
            kinds = [kinds] if isinstance(kinds, str) else kinds
            if any("ScholarlyArticle" in plain(kind) for kind in kinds):
                output.append(value)
            for key in ("@graph", "mainEntity"):
                if key in value:
                    walk(value[key])

    for entry in collector.ld:
        walk(entry["data"])
    return output


def _find_doi_in(value):
    if isinstance(value, str):
        return doi(value)
    if isinstance(value, dict):
        for key in ("value", "@id", "url", "identifier"):
            if key in value:
                found = _find_doi_in(value[key])
                if found:
                    return found
    if isinstance(value, list):
        for item in value:
            found = _find_doi_in(item)
            if found:
                return found
    return ""


def parse_html(material):
    _label_provider(material, "Publisher HTML")
    collector = _HTMLCollector()
    try:
        collector.feed(material["text"])
    except Exception as exc:  # HTMLParser is forgiving; this is a defensive guard
        _fault(material, "html_parse_error", str(exc))
        return
    tags = collector.tags
    title = _html_first(tags, "citation_title", "dc.title", "dcterms.title", "bepress_citation_title")
    identifier = doi(_html_first(tags, "citation_doi", "prism.doi", "dc.identifier", "dc.identifier.doi"))
    authors = _html_meta(tags, "citation_author", "dc.creator", "dcterms.creator")
    date = _html_first(tags, "citation_publication_date", "citation_date", "dc.date", "dcterms.date")
    venue = _html_first(tags, "citation_journal_title", "prism.publicationname", "dc.source")
    volume = _html_first(tags, "citation_volume", "prism.volume")
    issue = _html_first(tags, "citation_issue", "prism.number")
    first_page = _html_first(tags, "citation_firstpage", "prism.startingpage")
    last_page = _html_first(tags, "citation_lastpage", "prism.endingpage")
    pages = first_page + ("-" + last_page if last_page and last_page != first_page else "")
    abstract = _html_first(tags, "citation_abstract", "dc.description", "description")
    pmid_value = _html_first(tags, "citation_pmid", "dc.identifier.pmid")
    pmcid_value = _html_first(tags, "citation_pmcid", "dc.identifier.pmcid")
    article = _json_ld_articles(collector)
    if not title and article:
        title = plain(article[0].get("headline") or article[0].get("name"))
    if not identifier and article:
        identifier = _find_doi_in(article[0].get("identifier")) or _find_doi_in(article[0].get("@id"))
    if not authors and article:
        authors = names(article[0].get("author"))
    if not date and article:
        date = article[0].get("datePublished")
    if not venue and article:
        container = article[0].get("isPartOf")
        if isinstance(container, dict):
            venue = plain(container.get("name"))
    if not abstract and article:
        abstract = plain(article[0].get("description"))
    if not title and not identifier:
        _fault(material, "html_metadata_missing", "No citation_title/citation_doi or JSON-LD article")
        return
    version = classify_version({"doi": identifier, "venue": venue, "type": "journal-article",
                                "title": title, "source": {"provider": material["provider"]}})
    owner = _record(
        material, title=title, authors=authors, year=date, venue=venue, doi_value=identifier,
        pmid_value=pmid_value, pmcid_value=pmcid_value, volume=volume, issue=issue, pages=pages,
        type_value="journal-article", abstract=abstract, version_status=version,
        locator="meta[title]", pointer="meta[title]", locator_kind="html_locator",
        evidence=title or identifier,
    )
    refs = _html_meta(tags, "citation_reference", "bepress_citation_reference")
    seen = set()
    if refs:
        material["directions"]["backward"] = True
        for index, reference in enumerate(refs):
            locator = f"meta[name=citation_reference][{index}]"
            hint = _citation_meta_hint(reference)
            if not hint:
                hint = _parse_reference_hint(reference)
            target = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                                     provider=material["provider"], evidence=reference)
            dedupe = (hint.get("doi") or normalized_title(hint.get("title")), hint.get("year"))
            if dedupe in seen:
                continue
            seen.add(dedupe)
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=hint.get("doi") or hint.get("title", ""), direction="reference",
                  relation_type="bibliographic_reference", locator=locator, locator_kind="html_locator",
                  evidence=reference, confidence=0.82 if hint.get("doi") else 0.55,
                  extraction="structured" if hint.get("doi") else "heuristic", target_hint=hint)
    if not refs:
        found_list = False
        for index, entry in enumerate(collector.li):
            text = entry["text"]
            marker = (entry["id"] + " " + entry["class"]).casefold()
            if not (re.search(r"\b(ref|bib|cite|reference)", marker) or "doi.org/" in text.casefold()
                    or DOI_TEXT.search(text)):
                continue
            if len(text) < 25:
                continue
            found_list = True
            hint = _parse_reference_hint(text)
            dedupe = (hint.get("doi") or normalized_title(hint.get("title")), hint.get("year"))
            if dedupe in seen:
                continue
            seen.add(dedupe)
            locator = (("#" + entry["id"]) if entry["id"] else f"reference-list/li[{index + 1}]")
            target = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                                     provider=material["provider"], evidence=text)
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=hint.get("doi") or hint.get("title", ""), direction="reference",
                  relation_type="bibliographic_reference", locator=locator, locator_kind="html_locator",
                  evidence=text, confidence=0.75 if hint.get("doi") else 0.5,
                  extraction="structured" if hint.get("doi") else "heuristic", target_hint=hint)
        material["directions"]["backward"] = found_list
    if not refs and not collector.li:
        # Some publishers use <div class="c-References__item"> instead of <li>.
        blocks = re.findall(
            r'<(?:div|section|p)[^>]*(?:class|id)="[^"]*(?:ref|reference|bibliography)[^"]*"[^>]*>'
            r'(.*?)</(?:div|section|p)>', material.get("text", ""), flags=re.S | re.I)
        for index, block in enumerate(blocks):
            block_text = strip_tags(block)
            if len(block_text) < 25 or not DOI_TEXT.search(block_text):
                continue
            hint = _parse_reference_hint(block_text)
            dedupe = (hint.get("doi") or normalized_title(hint.get("title")), hint.get("year"))
            if dedupe in seen:
                continue
            seen.add(dedupe)
            locator = f"reference-block[{index + 1}]"
            target = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                                     provider=material["provider"], evidence=block_text)
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=hint.get("doi") or hint.get("title", ""), direction="reference",
                  relation_type="bibliographic_reference", locator=locator, locator_kind="html_locator",
                  evidence=block_text, confidence=0.7 if hint.get("doi") else 0.45,
                  extraction="structured" if hint.get("doi") else "heuristic", target_hint=hint)
            material["directions"]["backward"] = True
    if not refs:
        # Last-resort publisher fallback: DOI anchors inside reference-like
        # blocks (some sites omit citation_reference and use nested markup).
        for index, match in enumerate(re.finditer(
                r'<a\b[^>]*href=["\'](https?://(?:dx\.)?doi\.org/[^"\']+)["\'][^>]*>(.*?)</a>',
                material.get("text", ""), flags=re.S | re.I)):
            target_doi = doi(match.group(1))
            if not target_doi or target_doi == doi(identifier):
                continue
            context = strip_tags(material["text"][max(0, match.start() - 260):match.end() + 260])
            if len(context) < 25:
                continue
            hint = _parse_reference_hint(context)
            hint["doi"] = target_doi
            dedupe = (target_doi, hint.get("year"))
            if dedupe in seen:
                continue
            seen.add(dedupe)
            locator = f"doi-anchor[{index + 1}]"
            target = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                                     provider=material["provider"], evidence=context)
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=target_doi, direction="reference", relation_type="bibliographic_reference",
                  locator=locator, locator_kind="html_locator", evidence=context,
                  confidence=0.55, extraction="heuristic", target_hint=hint)
            material["directions"]["backward"] = True
    if not refs and not collector.li:
        material["notes"].append({"kind": "no_reference_list", "work": identifier or title,
                                  "locator": "meta[title]"})


# ---------------------------------------------------------------------------
# PDF


def _run_pdf_tool(command, path, timeout=25):
    result = subprocess.run([*command, str(Path(path).resolve()), "-"], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode:
        raise OSError("PDF tool failed: " + plain(result.stderr)[:300])
    return result.stdout


def _pdf_pages(path):
    # Block breaks preserve bibliography paragraphs in two-column papers.
    result = _run_pdf_tool(["pdftotext", "-bbox-layout", "-enc", "UTF-8"], path)
    try:
        root = ET.fromstring(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", result))
    except ET.ParseError:
        text = _run_pdf_tool(["pdftotext", "-enc", "UTF-8"], path)
        return text.removesuffix("\f").split("\f") if text else []
    return ["\n\n".join("\n".join(" ".join(word.text or "" for word in _children(line, "word"))
                                  for line in _children(block, "line"))
                       for block in _descendants(page, "block"))
            for page in _descendants(root, "page")]


def _pdf_info(path):
    try:
        result = subprocess.run(["pdfinfo", "-enc", "UTF-8", str(Path(path).resolve())],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return {}
    if result.returncode:
        return {}
    return {plain(key).casefold(): plain(value) for key, value in
            re.findall(r"(?m)^([A-Za-z ]+):\s*(.*?)\s*$", result.stdout)}


def _pdf_doi_links(path):
    try:
        output = subprocess.run(["pdfinfo", "-url", str(path)], text=True, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return {}
    by_page = {}
    for line in output.stdout.splitlines():
        match = re.match(r"\s*(\d+)\s+Annotation\s+(https?://(?:dx\.)?doi\.org/\S+)", line, re.I)
        if match and doi(match[2]):
            by_page.setdefault(int(match[1]), {})[doi(match[2])] = match[2]
    return by_page


def _pdf_reference_doi(text, annotations):
    match = DOI_TEXT.search(text)
    if match is None:
        return "", ""
    printed = doi(match[1])
    compact = re.sub(r"[^a-z0-9]", "", text[match.start(1):].casefold())
    matches = []
    for identifier, url in annotations.items():
        spelling = re.sub(r"[^a-z0-9]", "", identifier.casefold())
        if compact.startswith(spelling) and identifier.startswith(printed):
            matches.append((identifier, url))
    if len(matches) == 1:
        return matches[0]
    continuation = re.match(r"\s+(?:[./_–-][A-Za-z0-9]+|[a-z]\s+\d{3,})", text[match.end(1):], re.I)
    if continuation or len(matches) > 1:
        return "", ""
    return printed, ""


REFERENCE_NUMBER = re.compile(r"^\s*(?:\[(\d{1,4})\]|(\d{1,4})[.)])\s+\S")
REFERENCE_DATE = re.compile(r"(?:\.\s*|\(\s*)((?:18|19|20)\d{2})[a-z]?\)?[.,]\s", re.I)


def _reference_entries(text, pdf=False):
    """Split a reference section into entries with line offsets."""
    lines = text.splitlines()
    markers = []
    for index, line in enumerate(lines):
        if match := REFERENCE_NUMBER.match(line):
            number = int(match[1] or match[2])
            if not markers and (not pdf or index < 12) and number == 1:
                markers.append((index, number))
            elif markers and number == markers[-1][1] + 1:
                markers.append((index, number))
    if markers and (not pdf or len(markers) >= 2 or sum(bool(line.strip()) for line in lines) < 12):
        entries = []
        for position, (start, _) in enumerate(markers):
            end = markers[position + 1][0] if position + 1 < len(markers) else len(lines)
            if pdf:
                # A structured block can wrap over lines but stops at the
                # first paragraph break for numbered bibliography entries.
                end = next((i for i in range(start + 1, end) if not lines[i].strip()), end)
            entries.append((start, end, "\n".join(lines[start:end]).strip()))
        return entries, "numbered"
    blocks = list(re.finditer(r"(?:^|\n[ \t]*\n)(\S[^\n]*(?:\n(?![ \t]*\n)[^\n]+)*)",
                              "\n".join(line.strip() for line in lines)))
    if len(blocks) >= 2:
        normalised = "\n".join(line.strip() for line in lines)
        entries = []
        for block in blocks:
            chunk = block[1].strip()
            flat = plain(chunk)
            if len(flat) < 20 and not DOI_TEXT.search(flat):
                continue
            if pdf:
                date = REFERENCE_DATE.search(flat[:330])
                author = flat[:date.start()] if date else ""
                if not (DOI_TEXT.search(flat) or re.search(r"\barxiv\s*:\s*\d", flat, re.I)
                        or (author and author[:1].isupper() and len(author.split()) <= 28
                            and len(author.split(". ")) <= 2)
                        or re.search(r"\b(?:19|20)\d{2}[;,) ]+\d+\s*[:(]\s*\d+", flat)):
                    continue
            offset = normalised[:block.start(1)].count("\n")
            entries.append((offset, offset + len(chunk.splitlines()), chunk))
        if entries:
            return entries, "paragraphs"
    return [(0, len(lines), text.strip())] if text.strip() else [], "whole_block"


def _ocr_engine():
    """Return (name, engine) for the first available local OCR backend."""
    try:
        from rapidocr_onnxruntime import RapidOCR
        return "rapidocr", RapidOCR()
    except (ImportError, OSError, RuntimeError):
        pass
    try:
        from rapidocr import RapidOCR
        return "rapidocr", RapidOCR()
    except (ImportError, OSError, RuntimeError):
        pass
    try:
        import pytesseract
        from PIL import Image  # noqa: F401
        return "pytesseract", pytesseract
    except (ImportError, OSError, RuntimeError):
        pass
    if shutil.which("tesseract"):
        return "tesseract", None
    return "", None


def _ocr_pages(path, page_numbers, max_pages=20):
    """Render pages and OCR them with whatever local backend is available.

    Returns (pages, metadata).  The caller is responsible for deciding whether
    OCR output is trustworthy enough to parse as a scientific document.
    """
    name, engine = _ocr_engine()
    if not name:
        return {}, {"engine": "unavailable", "pages": 0,
                    "detail": "No rapidocr_onnxruntime, pytesseract or tesseract found."}
    if not shutil.which("pdftoppm"):
        return {}, {"engine": name, "pages": 0, "detail": "pdftoppm is unavailable."}
    selected = page_numbers[:max_pages]
    pages = {}
    scores = []
    errors = []
    with tempfile.TemporaryDirectory(prefix="citation-ocr-") as temp:
        prefix = str(Path(temp) / "page")
        image = Path(prefix + ".png")
        for index in selected:
            page = str(index + 1)
            command = ["pdftoppm", "-png", "-singlefile", "-r", "180", "-f", page, "-l", page, str(path), prefix]
            try:
                render = subprocess.run(command, capture_output=True, text=True, timeout=15)
                if render.returncode or not image.is_file():
                    errors.append(f"p.{page}: {plain(render.stderr)[:160]}")
                    continue
                if name == "rapidocr":
                    result, _ = engine(str(image))
                    lines = []
                    for entry in result or []:
                        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                            lines.append(plain(entry[1]))
                            try:
                                scores.append(float(entry[2]))
                            except (TypeError, ValueError, IndexError):
                                pass
                    text = "\n".join(lines)
                elif name == "pytesseract":
                    from PIL import Image
                    with Image.open(image) as bitmap:
                        text = engine.image_to_string(bitmap, timeout=20)
                else:
                    result = subprocess.run(["tesseract", str(image), "stdout", "--psm", "3"],
                                            capture_output=True, text=True, timeout=20)
                    text = result.stdout if not result.returncode else ""
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                errors.append(f"p.{page}: {exc}")
                continue
            cleaned = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
            if cleaned:
                pages[index] = cleaned
    confidence = round(sum(scores) / len(scores), 4) if scores else None
    return pages, {"engine": name, "pages": len(pages), "confidence": confidence,
                   "limited_to": len(selected), "errors": errors[:5]}


def _apply_ocr(material, pages):
    missing = [index for index, page in enumerate(pages) if len(plain(page)) < 20]
    if not missing:
        return pages, set()
    ocr_pages, metadata = _ocr_pages(material["path"], missing)
    if not ocr_pages:
        material["ocr"] = metadata
        if len(missing) == len(pages):
            _fault(material, "ocr_unavailable" if metadata.get("engine") == "unavailable"
                   else "ocr_failed", metadata.get("detail", "OCR produced no text"))
        return pages, set()
    merged = list(pages)
    for index, text in ocr_pages.items():
        merged[index] = text
    material["ocr"] = metadata
    material["notes"].append({"kind": "ocr_applied", "engine": metadata.get("engine"),
                              "pages": metadata.get("pages"),
                              "confidence": metadata.get("confidence"),
                              "limited_to": metadata.get("limited_to")})
    return merged, set(ocr_pages)


def parse_pdf(material):
    _label_provider(material, "Publisher PDF")
    try:
        pages = _pdf_pages(material["path"])
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        _fault(material, "pdf_unreadable", str(exc))
        return
    pages, ocr_pages = _apply_ocr(material, pages)
    material["pages"] = pages
    material["page_count"] = len(pages)
    material["text"] = "\f".join(pages)
    if not any(plain(page) for page in pages):
        _fault(material, "pdf_no_text_layer", "No text layer and OCR produced no usable text")
        return
    info = _pdf_info(material["path"])
    first_page = pages[0] if pages else ""
    first_page_flat = plain(first_page)
    header = re.split(r"(?im)^\s*(?:abstract|introduction|summary|keywords)\b", first_page, maxsplit=1)[0]
    header = header if header != first_page else "\n".join(first_page.splitlines()[:12])
    title = info.get("title", "")
    if (not title or len(normalized_title(title)) < 8
            or normalized_title(title) not in normalized_title(first_page_flat)):
        blocks = [plain(block) for block in header.split("\n\n")[:8]
                  if len(plain(block)) > 12
                  and not re.match(r"(?i)^(?:arxiv:|https?://|doi:|issn|open access)", plain(block))]
        title = re.split(r"\s+(?:Warning|Content warning|Disclaimer):\s+", blocks[0],
                         maxsplit=1, flags=re.I)[0][:350] if blocks else ""
    identifier = doi(header)
    arxiv_value = next((arxiv_id(match[1]) for match in re.finditer(
        r"(?im)^\s*(arxiv:\s*\d{4}\.\d{4,5}(?:v\d+)?)\b", first_page)), "")
    if not identifier:
        identifier = doi(info.get("subject", ""))
    authors = names(info.get("author", ""))
    year = extract_year(header)
    version = classify_version({"doi": identifier, "venue": "", "type": "", "title": title,
                                "source": {"provider": material["provider"]}})
    owner = _record(
        material, title=title, authors=authors, year=year, venue="", doi_value=identifier, arxiv_value=arxiv_value,
        volume="", issue="", pages="", type_value="", abstract="", version_status=version,
        locator="p.1.lines.1-18", pointer="p.1.lines.1-18", locator_kind="pdf_location",
        evidence=first_page_flat[:500], extra={"pdf_header": plain(header)[:1500]},
    )
    heading = re.compile(r"(?i)^\s*(?:\d+\.?\s+)?(?:references|bibliography|works cited|literature cited|参考文献)\s*$")
    heading_page, heading_line = None, None
    for page_index in range(len(pages) - 1, -1, -1):
        for line_index, line in enumerate(pages[page_index].splitlines()):
            if heading.fullmatch(line):
                heading_page, heading_line = page_index, line_index
                break
        if heading_page is not None:
            break
    if heading_page is None:
        material["notes"].append({"kind": "no_reference_section", "work": identifier or title,
                                  "locator": "p.1"})
        _fault(material, "no_reference_section", "No References/Bibliography heading found")
        return
    lines = []
    coordinates = []
    after_bibliography = re.compile(r"(?i)^\s*(?:(?:appendix|appendices|supplementary (?:material|information))(?:\s+[A-Z])?"
                                    r"(?:[.:]\s*.*)?|supporting information)\s*$")
    done = False
    for page_index in range(heading_page, len(pages)):
        raw_lines = pages[page_index].splitlines()
        for line_index, line in enumerate(raw_lines):
            if page_index == heading_page and line_index <= heading_line:
                continue
            if after_bibliography.fullmatch(line) and any(item.strip() for item in lines):
                done = True
                break
            if line_index >= len(raw_lines) - 3 and re.fullmatch(r"\s*\d{1,4}\s*", line):
                continue
            lines.append(line)
            coordinates.append((page_index + 1, line_index + 1))
        if done:
            break
    section_text = "\n".join(lines)
    entries, method = _reference_entries(section_text, pdf=True)
    if method == "whole_block":
        doi_lines = [index for index, line in enumerate(lines) if DOI_TEXT.search(line)]
        if len(doi_lines) > 1:
            entries = [(start, start + 1, lines[start]) for start in doi_lines]
            method = "doi_lines"
            material["notes"].append({"kind": "reference_section_partially_segmented",
                                      "locator": f"p.{heading_page + 1}.lines.{heading_line + 1}"})
    if entries:
        material["directions"]["backward"] = True
    material["notes"].append({"kind": "pdf_reference_extraction", "method": method,
                              "entries": len(entries), "heading_page": heading_page + 1})
    if not entries:
        material["notes"].append({"kind": "no_reference_entries", "work": identifier or title})
        return
    doi_links = _pdf_doi_links(material["path"]) if DOI_TEXT.search(section_text) else {}
    for start, end, entry_text in entries:
        while start + 1 < end and not lines[start].strip():
            start += 1
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        first_page_no, first_line = coordinates[start]
        last_page_no, last_line = coordinates[end - 1]
        locator = (f"p.{first_page_no}.lines.{first_line}-{last_line}" if first_page_no == last_page_no
                   else f"p.{first_page_no}.lines.{first_line}-p.{last_page_no}.lines.{last_line}")
        entry_text = re.sub(r"^\s*(?:\[\d{1,4}\]|\d{1,4}[.)])\s+", "", entry_text)
        normalised_entry = re.sub(r"(?<=\w)[-\u00ad]\s*\n\s*(?=[a-z])", "", entry_text)
        hint = _parse_reference_hint(normalised_entry)
        annotations = {key: url for page in range(first_page_no, last_page_no + 1)
                       for key, url in doi_links.get(page, {}).items()}
        repaired, annotation = _pdf_reference_doi(normalised_entry, annotations)
        if hint.get("doi") and hint["doi"] != repaired:
            hint.pop("doi")
        if repaired:
            hint["doi"] = repaired
        if method in ("whole_block", "doi_lines") and len({doi(item) for item in DOI_TEXT.findall(entry_text)}) > 1:
            hint = {}
        target = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                                 provider=material["provider"], evidence=plain(entry_text)[:500])
        if target is None:
            _edge(material, from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner), to_raw="",
                  direction="reference", relation_type="bibliographic_reference", locator=locator,
                  locator_kind="pdf_location", evidence=plain(entry_text)[:500], confidence=0.25,
                  extraction="heuristic", status="unresolved", target_hint=hint)
        else:
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=hint.get("doi") or hint.get("title", ""), direction="reference",
                  relation_type="bibliographic_reference", locator=locator, locator_kind="pdf_location",
                  evidence=plain(entry_text)[:500], confidence=0.68 if hint.get("doi") else 0.42,
                  extraction="ocr_heuristic" if any(first_page_no <= index + 1 <= last_page_no for index in ocr_pages)
                  else "heuristic", target_hint=hint)
            if material["edges"][-1]["extraction"] == "ocr_heuristic":
                material["edges"][-1]["confidence"] *= 0.85
            if annotation:
                material["edges"][-1]["identifier_annotation"] = annotation


# ---------------------------------------------------------------------------
# CSV / TSV / plain text / JSONL


def _table_rows(material):
    text = material["text"]
    dialect = "excel-tab" if material["path"].casefold().endswith(".tsv") else "excel"
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    rows = list(reader)
    fieldnames = [plain(name).casefold() for name in (reader.fieldnames or [])]
    material["table"] = {"fieldnames": fieldnames, "rows": rows}
    return rows, fieldnames


def parse_table(material):
    rows, fieldnames = _table_rows(material)
    if not rows:
        _fault(material, "empty_table", "No data rows")
        return
    from_key = next((name for name in ("from", "citing", "citing_doi", "source", "source_work") if name in fieldnames), "")
    to_key = next((name for name in ("to", "cited", "cited_doi", "target", "target_work") if name in fieldnames), "")
    doi_key = next((name for name in ("doi", "DOI", "identifier") if name.casefold() in fieldnames), "")
    title_key = next((name for name in ("title", "name") if name in fieldnames), "")
    if from_key and to_key:
        for index, row in enumerate(rows):
            normalized = {plain(key).casefold(): value for key, value in row.items() if key}
            start = plain(normalized.get(from_key))
            end = plain(normalized.get(to_key))
            if not start or not end:
                continue
            locator = f"row:{index + 1}"
            evidence = " | ".join(plain(value) for value in row.values() if plain(value))[:500]
            source_endpoint = _edge_endpoint(start)
            target_endpoint = _edge_endpoint(end)
            from_ref, from_raw, _ = _endpoint_to_ref(material, source_endpoint, locator=locator,
                                                     evidence=evidence)
            to_ref, to_raw, to_hint = _endpoint_to_ref(material, target_endpoint, locator=locator,
                                                       evidence=evidence)
            direction = _normalise_direction(normalized.get("direction") or "reference")
            if direction == "related":
                relation_type = RELATED_TYPE_ALIASES.get(
                    plain(normalized.get("relation_type") or normalized.get("relation")).casefold(), "")
                if not relation_type:
                    _fault(material, "related_edge_without_relation_type", locator=locator)
                    continue
            else:
                relation_type = "bibliographic_reference" if direction == "reference" else "citing_list"
            _edge(material, from_ref=from_ref, to_ref=to_ref, from_raw=from_raw, to_raw=to_raw,
                  direction=direction, relation_type=relation_type, locator=locator,
                  locator_kind="table_row", evidence=evidence, confidence=0.85, extraction="declared",
                  target_hint=to_hint)
        return
    if doi_key or title_key:
        for index, row in enumerate(rows):
            normalized = {plain(key).casefold(): value for key, value in row.items() if key}
            locator = f"row:{index + 1}"
            _generic_record(material, {**normalized,
                                       "authors": normalized.get("authors") or normalized.get("author")},
                            locator)
        return
    _fault(material, "table_columns_unrecognised", ", ".join(fieldnames))


def parse_text(material):
    text = material["text"]
    lines = text.splitlines()
    heading = re.compile(r"(?im)^\s*(?:references|bibliography|works cited|literature cited|参考文献)\s*$")
    match = heading.search(text)
    if not match:
        material["notes"].append({"kind": "text_without_reference_section"})
        return
    start_line = text[:match.start()].count("\n") + 1
    section = "\n".join(lines[start_line:])
    entries, method = _reference_entries(section)
    if entries:
        material["directions"]["backward"] = True
    material["notes"].append({"kind": "text_reference_extraction", "method": method,
                              "entries": len(entries)})
    if not entries:
        return
    owner = _record(material, title="", authors=[], year="", venue="", doi_value="", volume="",
                    issue="", pages="", type_value="", abstract="", version_status="unknown",
                    locator="text.lines.1", pointer="text.lines.1", locator_kind="text_lines",
                    evidence="document without bibliographic header")
    for index, (start, end, entry_text) in enumerate(entries):
        locator = f"text.lines.{start_line + start + 1}-{start_line + end}"
        hint = _parse_reference_hint(entry_text)
        target = _stub_from_hint(material, hint, locator=locator, pointer=locator,
                                 provider=material["provider"], evidence=plain(entry_text)[:500])
        if target is None:
            _edge(material, from_ref=owner, to_ref=None, from_raw=_ref_label(material, owner), to_raw="",
                  direction="reference", relation_type="bibliographic_reference", locator=locator,
                  locator_kind="text_lines", evidence=plain(entry_text)[:500], confidence=0.2,
                  extraction="heuristic", status="unresolved", target_hint=hint)
        else:
            _edge(material, from_ref=owner, to_ref=target, from_raw=_ref_label(material, owner),
                  to_raw=hint.get("doi") or hint.get("title", ""), direction="reference",
                  relation_type="bibliographic_reference", locator=locator, locator_kind="text_lines",
                  evidence=plain(entry_text)[:500], confidence=0.55 if hint.get("doi") else 0.35,
                  extraction="heuristic", target_hint=hint)


def _merge_material(target, sub):
    """Append a parsed sub-material, rebasing its parser-local record indices."""
    offset = len(target["records"])
    for record in sub["records"]:
        record["local_index"] = len(target["records"])
        target["records"].append(record)
    for edge in sub["edges"]:
        if edge.get("from_ref") is not None:
            edge["from_ref"] += offset
        if edge.get("to_ref") is not None:
            edge["to_ref"] += offset
        target["edges"].append(edge)
    for relation in sub["relations"]:
        for key in ("from_ref", "to_ref"):
            if relation.get(key) is not None:
                relation[key] += offset
        target["relations"].append(relation)
    target["windows"].extend(sub["windows"])
    target["faults"].extend(sub["faults"])
    target["notes"].extend(sub["notes"])
    target["index"].update(sub["index"])
    target["observed"].extend(sub["observed"])
    for key, value in (sub.get("directions") or {}).items():
        target["directions"][key] = target["directions"].get(key, False) or bool(value)


def parse_jsonl(material):
    rows = []
    for index, line in enumerate(material["text"].splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError as exc:
            _fault(material, "jsonl_line_error", str(exc), locator=f"line:{index}")
            continue
        rows.append(obj)
        sub = new_material(material["path"], provider=material["provider"],
                           base_pointer=f"{material['base_pointer']}/line[{index}]")
        sub["kind"] = "inline"
        sub["raw"] = obj
        if plain(sub["provider"]) in ("", "Local material"):
            sub["provider"] = infer_provider(material["path"], obj)
        parse_json(sub)
        _merge_material(material, sub)
    material["raw"] = rows


# ---------------------------------------------------------------------------
# Entry point


def _read_text(path):
    data = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def read_source(path, provider="", base_pointer=""):
    path = Path(path)
    material = new_material(path, provider=provider or infer_provider(path), base_pointer=base_pointer)
    material["fingerprint"] = _fingerprint(path)
    suffix = path.suffix.casefold()
    if not path.exists():
        _fault(material, "missing_source", str(path))
        return material
    if suffix not in SUPPORTED_SUFFIXES:
        _fault(material, "unsupported_format", suffix)
        return material
    try:
        if suffix == ".pdf":
            parse_pdf(material)
        elif suffix in (".html", ".htm"):
            material["text"] = _read_text(path)
            parse_html(material)
        elif suffix in (".xml", ".jats", ".nxml"):
            material["text"] = _read_text(path)
            if "<PubmedArticle" in material["text"] or "<PubmedArticleSet" in material["text"]:
                parse_pubmed(material)
            elif "<collection" in material["text"] and "<passage" in material["text"]:
                parse_bioc(material)
            else:
                parse_jats(material)
        elif suffix == ".jsonl":
            material["text"] = _read_text(path)
            parse_jsonl(material)
        elif suffix in (".csv", ".tsv"):
            material["text"] = _read_text(path)
            parse_table(material)
        elif suffix in (".txt", ".md"):
            material["text"] = _read_text(path)
            parse_text(material)
        else:
            material["text"] = _read_text(path)
            material["raw"] = json.loads(material["text"])
            if plain(material["provider"]) in ("", "Local material"):
                material["provider"] = infer_provider(path, material["raw"])
            parse_json(material)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
        _fault(material, "unreadable_source", f"{type(exc).__name__}: {exc}")
    return material


def _fingerprint(path):
    import hashlib
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        return {"path": str(path), "error": str(exc)}
    return {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def material_summary(material):
    return {
        "path": material["path"],
        "provider": material["provider"],
        "kind": material["kind"] or Path(material["path"]).suffix.lstrip("."),
        "records": len(material["records"]),
        "edges": len(material["edges"]),
        "relations": len(material["relations"]),
        "windows": material["windows"],
        "faults": material["faults"],
        "notes": material["notes"],
        "page_count": material["page_count"],
        "fingerprint": material["fingerprint"],
    }
