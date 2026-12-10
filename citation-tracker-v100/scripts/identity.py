"""Identity resolution and version clustering.

The rules are intentionally conservative:

1. A shared DOI is the strongest evidence.  A shared PMID/PMCID/arXiv id is
   accepted only when it does not create a DOI conflict.
2. A shared title is *not* sufficient.  Title-based merging additionally needs
   the same first author, a year within one, and compatible author lists.
3. A different title is never merged on similarity alone.  It needs a DOI match
   or an explicit version relation from the retained material.
4. Everything that looks like a possible duplicate but was not merged is listed
   as an uncertainty instead of being silently merged.

Every merge carries a source pointer and a short evidence string.
"""

from __future__ import annotations

import re
from collections import defaultdict

from core import (
    author_family,
    author_given_initial,
    authors_key,
    clamp,
    folded,
    json_dumps,
    normalized_author,
    normalized_title,
    plain,
    sha1_short,
    stable_key,
    unique,
)

VERSION_PRIORITY = {"published": 4, "conference": 3, "preprint": 2, "supplement": 1, "unknown": 0}
REQUIRED_FIELDS = ("title", "authors", "year", "venue")
IDENTIFIER_FIELDS = ("doi", "pmid", "pmcid", "arxiv", "openalex")


class _UnionFind:
    def __init__(self, size):
        self.parent = list(range(size))
        self.rank = [0] * size

    def find(self, item):
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left, right):
        left_root, right_root = self.find(left), self.find(right)
        if left_root == right_root:
            return False
        if self.rank[left_root] < self.rank[right_root]:
            left_root, right_root = right_root, left_root
        self.parent[right_root] = left_root
        if self.rank[left_root] == self.rank[right_root]:
            self.rank[left_root] += 1
        return True


def _source(record):
    source = record.get("source") or {}
    return {
        "path": source.get("path", ""),
        "locator": source.get("locator", ""),
        "provider": source.get("provider", ""),
        "pointer": source.get("pointer", ""),
    }


def _record_label(record):
    return (record.get("doi") or record.get("pmid") or record.get("pmcid")
            or record.get("arxiv") or record.get("title") or "record")


def _match_author_key(name):
    family = author_family(name)
    initial = author_given_initial(name)
    return family + ("|" + initial if initial else "") if family else normalized_author(name)


def _first_author_key(record):
    authors = record.get("authors") or []
    return _match_author_key(authors[0]) if authors else ""


def _author_overlap(left, right):
    left_keys = {_match_author_key(name) for name in (left.get("authors") or [])}
    right_keys = {_match_author_key(name) for name in (right.get("authors") or [])}
    if not left_keys or not right_keys:
        return False
    if _first_author_key(left) and _first_author_key(right) and _first_author_key(left) != _first_author_key(right):
        return False
    shared = left_keys & right_keys
    if not shared:
        return False
    if len(left_keys) >= 2 and len(right_keys) >= 2:
        return len(shared) / len(left_keys | right_keys) >= 0.5
    return True


def same_work_pair(left, right):
    """Conservative pairwise check used only for exact-title records."""
    left_doi, right_doi = left.get("doi", ""), right.get("doi", "")
    if left_doi and right_doi and left_doi != right_doi:
        return False, "different DOI"
    left_title, right_title = normalized_title(left.get("title")), normalized_title(right.get("title"))
    if not left_title or left_title != right_title:
        return False, "title differs"
    left_year, right_year = left.get("year"), right.get("year")
    if not left_year or not right_year:
        return False, "year missing"
    if abs(int(left_year) - int(right_year)) > 1:
        return False, "year gap"
    if not _author_overlap(left, right):
        return False, "author list incompatible"
    left_full = left.get("metadata_completeness") != "reference_only"
    right_full = right.get("metadata_completeness") != "reference_only"
    if left_full and right_full:
        left_keys = {_match_author_key(name) for name in (left.get("authors") or [])}
        right_keys = {_match_author_key(name) for name in (right.get("authors") or [])}
        if len(left_keys) >= 2 and len(right_keys) >= 2 and len(left_keys & right_keys) / len(left_keys | right_keys) < 0.5:
            return False, "author list incompatible"
    return True, "same exact title, first author and year within one"


def _identifier_indexes(records):
    indexes = {field: defaultdict(list) for field in IDENTIFIER_FIELDS}
    for index, record in enumerate(records):
        for field in IDENTIFIER_FIELDS:
            value = plain(record.get(field))
            if value:
                indexes[field][value.casefold()].append(index)
    return indexes


def _merge_evidence(kind, left, right, detail, source=None, locator=None, relation=None):
    left_source = _source(left)
    return {
        "kind": kind,
        "records": [left.get("global_index"), right.get("global_index")],
        "record_labels": [_record_label(left), _record_label(right)],
        "detail": detail,
        "relation": relation or "",
        "source": source or left_source.get("path", ""),
        "provider": left_source.get("provider", ""),
        "locator": locator or left_source.get("locator", ""),
    }


def _reference_matches(records, uf):
    """Link raw bibliography mentions to an unambiguous retained work."""
    titles = defaultdict(list)
    for index, record in enumerate(records):
        if record.get("metadata_completeness") not in ("full", "partial"):
            continue
        title = normalized_title(record.get("title"))
        family = author_family((record.get("authors") or [""])[0])
        if len(title) >= 18 and record.get("year") and family:
            titles[title.split()[0]].append((index, title, family, record["year"]))

    for index, record in enumerate(records):
        raw = (record.get("extra") or {}).get("unstructured")
        if (not raw or record.get("metadata_completeness") != "reference_only"
                or any(record.get(field) for field in IDENTIFIER_FIELDS)):
            continue
        excerpt = normalized_title(raw)
        tokens = excerpt.split()
        if len(tokens) < 4:
            continue
        matches = {}
        for token in dict.fromkeys(tokens):
            for target, title, family, year in titles.get(token, ()):
                for match in re.finditer(r"(?<!\w)" + re.escape(title) + r"(?!\w)", excerpt):
                    prefix = excerpt[:match.start()]
                    surrounding = excerpt[:match.start()] + " " + excerpt[match.end():]
                    if (re.search(r"(?<!\w)" + re.escape(family) + r"(?!\w)", prefix)
                            and re.search(rf"\b(?:{year - 1}|{year}|{year + 1})[a-z]?\b", surrounding)):
                        matches[uf.find(target)] = (target, title)
                        break
        if len(matches) == 1:
            target, title = next(iter(matches.values()))
            if uf.find(index) != uf.find(target):
                yield index, target, title


def _pdf_header_matches(records, uf):
    metadata = [(index, normalized_title(record.get("title")), record)
                for index, record in enumerate(records)
        if (record.get("role") == "seed" or any(record.get(field) for field in IDENTIFIER_FIELDS))
        and record.get("authors")]
    for index, record in enumerate(records):
        raw = (record.get("extra") or {}).get("pdf_header")
        if not raw or any(record.get(field) for field in IDENTIFIER_FIELDS):
            continue
        header = normalized_title(raw)
        matches = {}
        for target, title, retained in metadata:
            if len(title) < 18:
                continue
            match = re.search(r"(?<!\w)" + re.escape(title) + r"(?!\w)", header)
            if not match:
                continue
            family = author_family(retained["authors"][0])
            if family and re.search(r"(?<!\w)" + re.escape(family) + r"(?!\w)", header[match.end():]):
                matches[uf.find(target)] = (target, title)
        if len(matches) == 1:
            target, title = next(iter(matches.values()))
            if uf.find(index) != uf.find(target):
                yield index, target, title


def build_works(records, relations):
    """Cluster records into works and describe every merge decision."""
    records = list(records)
    size = len(records)
    uf = _UnionFind(size)
    evidence = []
    indexes = _identifier_indexes(records)
    conflicts = defaultdict(list)
    pair_evidence = {}
    group_dois = {index: {record["doi"]} if record.get("doi") else set()
                  for index, record in enumerate(records)}

    def merge(left, right, *, explicit=False):
        left_root, right_root = uf.find(left), uf.find(right)
        combined = group_dois[left_root] | group_dois[right_root]
        if len(combined) > 1 and not explicit:
            return False
        if not uf.union(left, right):
            return False
        group_dois[uf.find(left)] = combined
        return True

    # Same DOI is decisive.
    for identifier, members in indexes["doi"].items():
        for other in members[1:]:
            if merge(members[0], other):
                pair = (min(members[0], other), max(members[0], other))
                if pair not in pair_evidence:
                    pair_evidence[pair] = _merge_evidence(
                        "same_doi", records[members[0]], records[other], "identical DOI " + identifier)

    # Accessions bridge records only when they do not create a DOI conflict.
    for field in ("pmid", "pmcid", "arxiv", "openalex"):
        for identifier, members in indexes[field].items():
            dois = {plain(records[item].get("doi")).casefold() for item in members if plain(records[item].get("doi"))}
            if len(dois) > 1:
                for item in members:
                    conflicts[item].append({
                        "kind": "identifier_conflict",
                        "identifier": f"{field}:{identifier}",
                        "candidate_dois": sorted(dois),
                        "source": _source(records[item]),
                    })
                continue
            for other in members[1:]:
                if merge(members[0], other):
                    pair = (min(members[0], other), max(members[0], other))
                    if pair not in pair_evidence:
                        pair_evidence[pair] = _merge_evidence(
                            "shared_accession", records[members[0]], records[other],
                            f"shared {field} {identifier}")

    # Exact title + compatible author/year.  Never merge on title alone.
    title_index = defaultdict(list)
    for index, record in enumerate(records):
        title = normalized_title(record.get("title"))
        first = _first_author_key(record)
        if title and first:
            title_index[(title, first)].append(index)
    for (title, first), members in title_index.items():
        for position, left in enumerate(members):
            for right in members[position + 1:]:
                if uf.find(left) == uf.find(right):
                    continue
                eligible, reason = same_work_pair(records[left], records[right])
                if not eligible:
                    continue
                if merge(left, right):
                    pair = (min(left, right), max(left, right))
                    if pair not in pair_evidence:
                        pair_evidence[pair] = _merge_evidence(
                            "title_author_year", records[left], records[right], reason)

    # Explicit version relations are evidence even when titles differ.
    unresolved_relations = []
    for relation in relations:
        if relation.get("kind") != "version_relation" or not relation.get("merge"):
            continue
        left_record = relation.get("from_record")
        right_record = relation.get("to_record")
        if left_record is None or right_record is None:
            unresolved_relations.append(relation)
            continue
        if merge(int(left_record), int(right_record), explicit=True):
            pair = (min(int(left_record), int(right_record)), max(int(left_record), int(right_record)))
            pair_evidence.setdefault(pair, _merge_evidence(
                "version_relation", records[int(left_record)], records[int(right_record)],
                relation.get("relation") or "version relation",
                source=(relation.get("source") or {}).get("path"),
                locator=(relation.get("source") or {}).get("locator"),
                relation=relation.get("relation")))

    for method, matches, detail in (
        ("pdf_header_match", _pdf_header_matches(records, uf), "PDF header contains title and first-author family"),
        ("bibliography_match", _reference_matches(records, uf), "Reference contains title, first-author family and year"),
    ):
        for left, right, title in matches:
            if merge(left, right):
                pair = (min(left, right), max(left, right))
                pair_evidence[pair] = {
                    **_merge_evidence(method, records[left], records[right], f"{detail}: {title}"),
                    "evidence": records[left].get("evidence", ""),
                    "matched_metadata_source": _source(records[right]),
                }

    groups = defaultdict(list)
    for index in range(size):
        groups[uf.find(index)].append(index)

    pair_by_root = defaultdict(list)
    for pair, entry in pair_evidence.items():
        pair_by_root[uf.find(pair[0])].append(entry)

    works = []
    record_to_work = {}
    allocated_ids = set()
    for root, members in groups.items():
        member_records = [records[index] for index in members]
        work = _compose_work(member_records, pair_by_root.get(root, []), conflicts)
        if work["work_id"] in allocated_ids:
            work["work_id"] += ":" + str(members[0])
            work["identity_cluster"] = work["work_id"]
        allocated_ids.add(work["work_id"])
        works.append(work)
        for index in members:
            record_to_work[index] = work["work_id"]

    # Deterministic order and IDs.
    works.sort(key=lambda item: (item.get("year") or 9999, item["work_id"]))
    work_index = {work["work_id"]: work for work in works}
    for record_index, work_id in record_to_work.items():
        records[record_index]["work_id"] = work_id
    return {
        "works": works,
        "work_index": work_index,
        "record_to_work": record_to_work,
        "merge_evidence": [entry for entries in pair_by_root.values() for entry in entries],
        "unresolved_version_relations": unresolved_relations,
        "identity_conflicts": [
            {"record_index": index, "record": _record_label(records[index]), **conflict}
            for index, items in conflicts.items() for conflict in items
        ],
    }


def _field_priority(record):
    status = VERSION_PRIORITY.get(record.get("version_status"), 0)
    completeness = {"full": 3, "partial": 2, "reference_only": 1, "minimal": 0}.get(
        record.get("metadata_completeness"), 2)
    provider = folded((record.get("source") or {}).get("provider"))
    provider_score = 3 if "publisher" in provider else 2 if "crossref" in provider or "europe" in provider else 1
    return (-status, -completeness, -provider_score, str(record.get("source", {}).get("locator", "")))


def _compose_work(members, merge_evidence, conflicts_by_record):
    ordered = sorted(members, key=_field_priority)
    canonical_doi = next((member["doi"] for member in ordered if member.get("doi")), "")
    # If the best member has no DOI, still prefer a published DOI from the cluster.
    if not canonical_doi:
        canonical_doi = next((member["doi"] for member in members if member.get("doi")), "")
    identifiers = {}
    for field in IDENTIFIER_FIELDS:
        values = unique(plain(member.get(field)) for member in members if plain(member.get(field)))
        identifiers[field] = values
    if canonical_doi:
        work_id = "doi:" + canonical_doi
    elif identifiers["pmid"]:
        work_id = "pmid:" + identifiers["pmid"][0]
    elif identifiers["pmcid"]:
        work_id = "pmcid:" + identifiers["pmcid"][0]
    elif identifiers["arxiv"]:
        work_id = "arxiv:" + identifiers["arxiv"][0]
    elif identifiers["openalex"]:
        work_id = "openalex:" + identifiers["openalex"][0]
    else:
        representative = next((member.get("title") for member in ordered if member.get("title")),
                              "record-" + str(ordered[0].get("global_index", 0)))
        work_id = "work:" + stable_key(representative, ordered[0].get("year"),
                                       _first_author_key(ordered[0]))[:12]

    def best(field):
        for member in ordered:
            value = member.get(field)
            if value not in (None, "", [], ()):
                return value, member
        return "", ordered[0]

    title, title_member = best("title")
    authors, authors_member = best("authors")
    year, year_member = best("year")
    venue, venue_member = best("venue")
    volume, volume_member = best("volume")
    issue, issue_member = best("issue")
    pages, pages_member = best("pages")
    type_value, type_member = best("type")
    abstract, abstract_member = best("abstract")
    version_status = max((member.get("version_status", "unknown") for member in members),
                         key=lambda item: VERSION_PRIORITY.get(item, 0))
    affiliations = unique(item for member in members for item in member.get("affiliations", []))
    keywords = unique(item for member in members for item in member.get("keywords", []))
    datasets = unique(item for member in members for item in member.get("datasets", []))
    methods = unique(item for member in members if isinstance(member, dict)
                     for item in member.get("methods", []))
    completeness_rank = {"full": 3, "partial": 2, "reference_only": 1, "minimal": 0}
    completeness = max((member.get("metadata_completeness", "partial") for member in members),
                       key=lambda item: completeness_rank.get(item, 0))
    if not title:
        completeness = "reference_only" if canonical_doi else "minimal"
    elif not authors or not year:
        completeness = "partial"
    else:
        completeness = "full" if (venue and (canonical_doi or identifiers["pmid"] or identifiers["pmcid"])) else "partial"

    actual_versions = [member for member in members
                       if member.get("metadata_completeness") != "reference_only" and member.get("role") != "seed"]
    if not actual_versions:
        actual_versions = members
    known_versions = [member for member in actual_versions
                      if member.get("version_status") in ("preprint", "conference", "published", "supplement")]
    version_members = known_versions or actual_versions
    versions = []
    version_keys = set()
    for member in sorted(version_members, key=_field_priority):
        key = next(((field, member[field]) for field in IDENTIFIER_FIELDS if member.get(field)), None)
        key = key or ("bibliography", member.get("version_status"), normalized_title(member.get("title")))
        if key in version_keys:
            continue
        version_keys.add(key)
        versions.append({
            "record_index": member.get("global_index"),
            "doi": member.get("doi", ""),
            "pmid": member.get("pmid", ""),
            "pmcid": member.get("pmcid", ""),
            "title": member.get("title", ""),
            "year": member.get("year"),
            "venue": member.get("venue", ""),
            "version_status": member.get("version_status", "unknown"),
            "source": _source(member),
            "metadata_completeness": member.get("metadata_completeness", ""),
        })

    work = {
        "work_id": work_id,
        "identity_cluster": "vc:" + sha1_short(work_id, 12),
        "title": plain(title),
        "authors": list(authors or []),
        "year": year,
        "venue": plain(venue),
        "volume": plain(volume),
        "issue": plain(issue),
        "pages": plain(pages),
        "type": plain(type_value),
        "abstract": plain(abstract),
        "doi": canonical_doi,
        "pmid": identifiers["pmid"][0] if identifiers["pmid"] else "",
        "pmcid": identifiers["pmcid"][0] if identifiers["pmcid"] else "",
        "arxiv": identifiers["arxiv"][0] if identifiers["arxiv"] else "",
        "openalex": identifiers["openalex"][0] if identifiers["openalex"] else "",
        "dois": identifiers["doi"],
        "pmids": identifiers["pmid"],
        "pmcids": identifiers["pmcid"],
        "arxiv_ids": identifiers["arxiv"],
        "openalex_ids": identifiers["openalex"],
        "version_status": version_status,
        "versions": versions,
        "affiliations": affiliations,
        "keywords": keywords,
        "datasets": datasets,
        "methods": methods,
        "metadata_completeness": completeness,
        "identity_unresolved": not any(identifiers[field] for field in IDENTIFIER_FIELDS),
        "sources": [_source(member) for member in members],
        "merge_evidence": merge_evidence,
        "member_records": [member.get("global_index") for member in members],
        "conflicts": [],
        "missing_metadata": [],
        "field_evidence": {
            "title": _source(title_member),
            "authors": _source(authors_member),
            "year": _source(year_member),
            "venue": _source(venue_member),
            "volume": _source(volume_member),
            "issue": _source(issue_member),
            "pages": _source(pages_member),
            "doi": _source(next((member for member in members if member.get("doi") == canonical_doi), ordered[0])),
        },
        "cited_by_count": max((member.get("extra", {}).get("cited_by_count") or 0 for member in members), default=0),
    }
    work["missing_metadata"] = [field for field in REQUIRED_FIELDS if not work_value(work, field)]
    work["schema_identity"] = identity_keys(work)
    work["conflicts"] = _field_conflicts(members, work, merge_evidence, conflicts_by_record)
    return work


def work_value(work, field):
    if field == "authors":
        return work.get("authors") or []
    return work.get(field) or ""


def identity_keys(work):
    keys = []
    for field, plural in (("doi", "dois"), ("pmid", "pmids"), ("pmcid", "pmcids"),
                          ("arxiv", "arxiv_ids"), ("openalex", "openalex_ids")):
        for value in work.get(plural, []):
            keys.append(f"{field}:{value}")
    if work.get("title") and work.get("authors") and work.get("year"):
        keys.append("tay:" + sha1_short(normalized_title(work["title"]), 16)
                    + ":" + str(work["year"]) + ":" + _first_author_key(work))
    return keys


def _field_conflicts(members, work, merge_evidence, conflicts_by_record):
    output = []
    substantive = [member for member in members if member.get("metadata_completeness") != "reference_only"]
    if not substantive:
        substantive = members
    known_substantive = [member for member in substantive
                         if member.get("version_status") in ("preprint", "conference", "published", "supplement")]
    version_variant = len({member.get("version_status") for member in known_substantive}) > 1 or any(
        entry.get("kind") == "version_relation" for entry in merge_evidence)
    for field, normalizer in (
        ("title", lambda value: normalized_title(value)),
        ("year", lambda value: str(value)),
        ("venue", lambda value: folded(value)),
        ("volume", lambda value: folded(value)),
        ("issue", lambda value: folded(value)),
        ("pages", lambda value: folded(value)),
    ):
        observations = []
        for member in substantive:
            value = member.get(field)
            if value in (None, "", [], ()):
                continue
            observations.append({"value": value, "record_index": member.get("global_index"),
                                 "version_status": member.get("version_status"), "source": _source(member)})
        normalized = {normalizer(item["value"]) for item in observations}
        if len(normalized) <= 1:
            continue
        output.append({
            "field": field,
            "kind": "version_variant" if version_variant else "metadata_conflict",
            "severity": "info" if version_variant else "warning",
            "values": observations,
        })
    # Author order / membership differences.
    author_observations = []
    for member in substantive:
        if member.get("authors"):
            author_observations.append({"value": member["authors"],
                                        "record_index": member.get("global_index"),
                                        "version_status": member.get("version_status"),
                                        "source": _source(member)})
    author_keys = {tuple(_match_author_key(name) for name in item["value"])
                   for item in author_observations}
    if len(author_keys) > 1:
        output.append({"field": "authors", "kind": "author_list_variant",
                       "severity": "info" if version_variant else "warning",
                       "values": author_observations})
    for conflict in conflicts_by_record.get(work.get("work_id"), []):
        output.append(conflict)
    # Include identifier conflicts that belong to member records.
    for member in members:
        for conflict in conflicts_by_record.get(member.get("global_index"), []):
            output.append(conflict)
    return output


def possible_duplicates(works):
    """Pairs that may be the same work but were not merged with evidence."""
    output = []
    for left_index, left in enumerate(works):
        for right in works[left_index + 1:]:
            left_title, right_title = normalized_title(left.get("title")), normalized_title(right.get("title"))
            left_first, right_first = _first_author_key(left), _first_author_key(right)
            if not left_title or not right_title:
                continue
            same_title = left_title == right_title
            one_contains = (len(left_title) > 20 and left_title in right_title) or (
                len(right_title) > 20 and right_title in left_title)
            if same_title and left_first and right_first and left_first != right_first:
                output.append({
                    "left": left["work_id"], "right": right["work_id"],
                    "reason": "same_title_different_first_author",
                    "detail": "Exact title match but first authors differ; kept as separate works.",
                    "titles": [left.get("title"), right.get("title")],
                    "evidence": [left.get("field_evidence", {}).get("title"),
                                 right.get("field_evidence", {}).get("title")],
                })
                continue
            if not same_title and not one_contains:
                continue
            if not left_first or left_first != right_first:
                continue
            years = [left.get("year"), right.get("year")]
            year_gap = abs(int(years[0]) - int(years[1])) if all(isinstance(year, int) for year in years) else None
            same_doi = bool(left.get("doi")) and left.get("doi") == right.get("doi")
            if same_doi:
                continue
            output.append({
                "left": left["work_id"], "right": right["work_id"],
                "reason": "similar_title_same_first_author",
                "detail": "Similar/exact title and same first author but no DOI or version relation; "
                          "not merged automatically.",
                "titles": [left.get("title"), right.get("title")],
                "year_gap": year_gap,
                "evidence": [left.get("field_evidence", {}).get("title"),
                             right.get("field_evidence", {}).get("title")],
            })
    return output


def apply_editorial_relations(works, record_to_work, relations):
    """Attach retraction/correction flags without merging the notice and the work."""
    work_index = {work["work_id"]: work for work in works}
    links = []
    unresolved = []
    for relation in relations:
        kind = relation.get("kind")
        if kind not in ("editorial_relation", "supplement_relation"):
            continue
        from_record = relation.get("from_record")
        to_record = relation.get("to_record")
        from_work = record_to_work.get(from_record) if from_record is not None else None
        to_work = record_to_work.get(to_record) if to_record is not None else None
        if not from_work or not to_work:
            unresolved.append({
                "relation": relation.get("relation"),
                "from_record": from_record,
                "to_record": to_record,
                "source": relation.get("source"),
                "evidence": relation.get("evidence", ""),
            })
            continue
        link = {
            "from": from_work,
            "to": to_work,
            "relation": relation.get("relation", ""),
            "source": (relation.get("source") or {}).get("path", ""),
            "locator": (relation.get("source") or {}).get("locator", ""),
            "provider": (relation.get("source") or {}).get("provider", ""),
            "evidence": relation.get("evidence", ""),
            "confidence": relation.get("confidence", 0.8),
        }
        links.append(link)
        for work_id, flags in ((from_work, relation.get("flags_from", [])),
                               (to_work, relation.get("flags_to", []))):
            work = work_index.get(work_id)
            if work is None:
                continue
            for flag in flags:
                if flag and flag not in work.setdefault("flags", []):
                    work["flags"].append(flag)
    for work in works:
        work.setdefault("flags", [])
        if "retracted" in work["flags"] or "partially_retracted" in work["flags"]:
            work["validity"] = "retracted"
        elif "corrected" in work["flags"]:
            work["validity"] = "corrected"
        elif "expression_of_concern" in work["flags"]:
            work["validity"] = "expression_of_concern"
        elif "withdrawn" in work["flags"]:
            work["validity"] = "withdrawn"
        else:
            work["validity"] = "valid"
    return {"links": links, "unresolved": unresolved}
