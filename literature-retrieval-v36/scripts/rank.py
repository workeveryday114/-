"""Merge source observations, apply constraints and rank with explicit evidence."""

from bisect import bisect_right
from collections import defaultdict
import re
from math import log
import unicodedata
from functools import lru_cache

from abbreviations import contains_phrase, definitions, phrase_location, phrase_terms
from lexical_rank import LexicalIndex, TOKEN, lexical_terms
from question import EQUIVALENTS, FOCUS, NEGATIVE_COGNATES, OWN_METHOD
from study_role import sentence_signals, title_signals
from records import citation_id, doi_url, folded, plain, query_signature


def as_list(value):
    return value if isinstance(value, list) else ([value] if value else [])


def by_title(row):
    title = folded(row["title"])
    return title if len(title) >= 12 else ""


def author_family(row):
    authors = row.get("authors", [])
    return folded(authors[0]).split()[-1:] if authors else []


def same_work(left, right):
    # Absent metadata may not establish equivalence.
    return (left.get("year") and left.get("year") == right.get("year")
            and author_family(left) and author_family(left) == author_family(right))


def venue_equivalences(rows):
    reported = defaultdict(set)
    for row in rows:
        abbreviation = folded(row.get("venue_abbreviation", ""))
        title = folded(row.get("venue", ""))
        if abbreviation and title and title != abbreviation:
            reported[abbreviation].add(title)
    return {abbreviation: next(iter(titles)) for abbreviation, titles in reported.items() if len(titles) == 1}


def metadata_value_key(field, value, venue_names):
    if field == "venue":
        key = folded(value)
        return venue_names.get(key, key)
    if field == "publication_types":
        return tuple(sorted({folded(label) for label in value}))
    return folded(" ".join(value) if isinstance(value, list) else value)


def merge(rows):
    buckets = defaultdict(list)
    titles = defaultdict(set)
    accession_dois = defaultdict(set)
    bridges = defaultdict(list)
    unresolved_identity = defaultdict(list)
    for row in rows:
        if row.get("doi"):
            buckets[row["doi"]].append(row)
            for accession in row["accessions"]:
                accession_dois[accession].add(row["doi"])
            if by_title(row):
                titles[by_title(row)].add(row["doi"])
    for accession, candidate_dois in accession_dois.items():
        if len(candidate_dois) > 1:
            for key in candidate_dois:
                unresolved_identity[key].append({"candidate_dois": sorted(candidate_dois), "accessions": [accession]})
    for index, row in enumerate(rows):
        if row.get("doi"):
            continue
        title = by_title(row)
        matches = [key for key in sorted(titles[title]) if any(same_work(row, old) for old in buckets[key])]
        supported = set().union(*(accession_dois[identifier] for identifier in row["accessions"]))
        if len(supported) == 1:
            key = next(iter(supported))
            for identifier, location in row["accessions"].items():
                if key not in accession_dois[identifier]:
                    continue
                anchors = [{"path": row["source"]["path"], **location}]
                anchors.extend({"path": record["source"]["path"], **record["accessions"][identifier],
                                "doi_field_pointer": record["source"]["field_pointers"]["doi"]}
                               for record in buckets[key] if record.get("doi") and identifier in record["accessions"])
                bridge = {"identifier": identifier, "doi": key, "anchors": anchors}
                if bridge not in bridges[key]:
                    bridges[key].append(bridge)
        elif len(supported) > 1:
            key = f"record:{index + 1}"
            unresolved_identity[key].append({"candidate_dois": sorted(supported), "accessions": sorted(row["accessions"])})
        elif len(matches) == 1:
            key = matches[0]
        elif title and row.get("year") and author_family(row):
            key = f"title:{title}|{row['year']}|{author_family(row)[0]}"
        else:
            key = f"record:{index + 1}"
        buckets[key].append(row)

    result = []
    support = defaultdict(set)
    for key, group in buckets.items():
        record = {"record_id": key, "identity_links": bridges[key], "identity_conflicts": unresolved_identity[key]}
        source_fields = defaultdict(list)
        sources = []
        supported_ids = set()
        texts = {}
        for row in group:
            for identifier in row["ids"]:
                support[identifier].add(key)
                supported_ids.add(identifier)
            for accession in row["accessions"]:
                support[accession].add(key)
                supported_ids.add(accession)
            support[key].add(key)
            source = row["source"]
            if source not in sources:
                sources.append(source)
            for fragment in row["search_texts"]:
                text_key = (fragment["field"], fragment["value"])
                if text_key not in texts:
                    texts[text_key] = {**fragment, "source": source}
            for field, value in row.items():
                if field in ("source", "ids", "search_texts", "accessions"):
                    continue
                source_fields[field].append((value, source))
        venue_names = venue_equivalences(group)
        conflicts = {}
        chosen_evidence = {}
        for field, observations in source_fields.items():
            if field == "abstract":
                preferred = max(observations, key=lambda pair: len(pair[0]))
            else:
                preferred = min(observations, key=lambda pair: (
                    provider_priority(field, pair[1]["provider"]),
                    field == "venue" and folded(pair[0]) in venue_names,
                    field == "authors" and pair[1]["field_pointers"]["authors"].endswith("/authorString"),
                ))
            record[field] = preferred[0]
            chosen_evidence[field] = {**preferred[1], "field_pointer": preferred[1]["field_pointers"].get(field)}
            if field == "abstract":
                pointer = chosen_evidence[field]["field_pointer"]
                record["abstract_kind"] = "source_summary" if pointer.endswith("/summary") else "source_abstract"
            if field not in ("abstract", "url"):
                variants = {}
                for value, source in observations:
                    normalized = metadata_value_key(field, value, venue_names)
                    variants.setdefault(normalized, value)
                if len(variants) > 1:
                    conflicts[field] = [
                        {"value": value, "path": source["path"],
                         "pointer": source["field_pointers"].get(field), "record_pointer": source["pointer"],
                         "provider": source["provider"]} for value, source in observations
                    ]
        record["_search_texts"] = sorted(texts.values(), key=lambda entry: (
            entry["field"] != "title", provider_priority(entry["field"], entry["source"]["provider"]),
            entry["pointer"] != chosen_evidence.get(entry["field"], {}).get("field_pointer"),
        ))
        record["sources"] = sources
        record["identifiers"] = sorted(supported_ids)
        record["metadata_evidence"] = chosen_evidence
        record["metadata_conflicts"] = conflicts
        record["missing_metadata"] = [key for key in ("title", "authors", "year", "venue", "doi")
                                      if not record.get(key)]
        if "doi" in record:
            record["doi_url"] = doi_url(record["doi"])
        result.append(record)
    return result, {identifier: next(iter(keys)) for identifier, keys in support.items() if len(keys) == 1}


def provider_priority(field, provider):
    provider = provider.casefold()
    if "publisher" in provider:
        return 0
    if "crossref" in provider and field in ("doi", "venue", "year", "title", "year_print", "year_online"):
        return 1
    if "datacite" in provider and field in ("doi", "title", "year"):
        return 1
    if any(name in provider for name in ("europepmc", "europe pmc", "crossref", "pubmed", "datacite")):
        return 2
    return 3


def variants(value):
    return [plain(term) for term in as_list(value) if plain(term)]


@lru_cache(maxsize=2048)
def indexed_text(value):
    parts, positions = [], []
    for token in re.finditer(r"[^\W_]+", value):
        text = unicodedata.normalize("NFKC", token[0]).casefold()
        if parts:
            parts.append(" ")
            positions.append((token.start(), token.start()))
        parts.append(text)
        if len(text) == len(token[0]):
            positions.extend((token.start() + i, token.start() + i + 1) for i in range(len(text)))
        else:
            positions.extend((token.start(), token.end()) for _ in text)
    return "".join(parts), positions


def locator(fragment, start, end, term):
    text = fragment["value"]
    left, right = max(start - 60, 0), min(len(text), end + 65)
    return {
        "term": term, "field": fragment["field"],
        "source": {**fragment["source"], "field_pointer": fragment["pointer"]},
        "match": text[start:end], "span": [start, end],
        "excerpt": text[left:right], "excerpt_span": [left, right],
    }


def term_spans(fragment, term):
    needle = folded(term)
    if not needle:
        return
    is_cjk = bool(re.search(r"[\u3400-\u9fff]", needle))
    text, positions = indexed_text(fragment["value"])
    for match in re.finditer(re.escape(needle), text):
        start, end = match.span()
        if not is_cjk and (start and text[start - 1] != " " or end < len(text) and text[end] != " "):
            continue
        original_start, original_end = positions[start][0], positions[end - 1][1]
        if not re.search(r"\bnon[-‐‑–]$", fragment["value"][:original_start], re.I):
            yield original_start, original_end


def hit(term, row, fields=None):
    for fragment in (row["_search_texts"] if fields is None else fields):
        if fields is None and fragment["field"] == "method_evidence":
            continue
        first = next(term_spans(fragment, term), None)
        if first is not None:
            yield_start, yield_end = first
            return locator(fragment, yield_start, yield_end, term)
    return None


def evidence_requirements(constraints):
    specs = constraints.get("evidence_requirements", [])
    if not isinstance(specs, list):
        raise ValueError("evidence_requirements must be a list")
    rules = {}
    for spec in specs:
        if not isinstance(spec, dict) or not plain(spec.get("name")) or not isinstance(spec.get("groups"), list):
            raise ValueError("each evidence requirement needs a name and term groups")
        groups = [variants(group) for group in spec["groups"]]
        width = int(spec.get("max_chars", 180))
        fields = set(variants(spec.get("fields", ["abstract"])))
        if not 1 <= len(groups) <= 8 or not all(groups) or not 20 <= width <= 600 or not fields <= {"abstract", "title", "method_evidence"}:
            raise ValueError("invalid evidence groups, max_chars or fields")
        unit = spec.get("unit", "window")
        if unit not in ("window", "sentence"):
            raise ValueError("evidence requirement unit must be window or sentence")
        name = plain(spec["name"])
        if name in rules:
            raise ValueError("duplicate evidence requirement name")
        rules[name] = (groups, width, fields, spec.get("allow_summary") is True, unit)
    return rules


SENTENCE_END = re.compile(r'[。！？]+[）”’」』]*|[.!?]+[)"’”\]]*(?=\s|$)')
ABBREVIATION = re.compile(r"\b(?i:e\.g|i\.e|et al|fig|dr|mr|mrs|vs|no)\.$|\b(?:[A-Z]\.)+$")


def sentence_ends(text):
    for match in SENTENCE_END.finditer(text):
        if match[0].startswith(".") and ABBREVIATION.search(text[max(0, match.start() - 18):match.start() + 1]):
            continue
        yield match.end()
    yield len(text)


def best_window(fragment, hits, group_count, width, boundaries=(), acceptable=None):
    best = None
    for start in sorted({hit[0] for hit in hits}):
        end = min(start + width, boundaries[bisect_right(boundaries, start)]) if boundaries else start + width
        found = {}
        for left, right, group, term in hits:
            if left < start:
                continue
            if left >= end:
                break
            if right <= end and (group not in found or right < found[group][1]):
                found[group] = (left, right, term)
        if len(found) != group_count:
            continue
        stop = max(value[1] for value in found.values())
        if acceptable and not acceptable(start, stop):
            continue
        if best is None or stop - start < best["chars"]:
            best = {"chars": stop - start, "passage": locator(fragment, start, stop, "required evidence passage"),
                    "matches": [locator(fragment, *found[group]) for group in range(group_count)]}
    return best


def passage_evidence(row, rule):
    groups, width, fields, allow_summary, unit = rule
    best = cross_sentence = None
    has_text = False
    for fragment in row["_search_texts"]:
        if fragment["field"] not in fields or not allow_summary and fragment["pointer"].endswith("/summary"):
            continue
        has_text = True
        hits = sorted((left, right, index, term) for index, group in enumerate(groups) for term in group
                      for left, right in term_spans(fragment, term))
        window = best_window(fragment, hits, len(groups), width)
        if not window:
            continue
        if unit == "window":
            confirmed = window
        else:
            boundaries = tuple(sentence_ends(fragment["value"]))
            confirmed = best_window(fragment, hits, len(groups), width, boundaries)
            if not confirmed and (cross_sentence is None or window["chars"] < cross_sentence["chars"]):
                cross_sentence = window
        if confirmed and (best is None or confirmed["chars"] < best["chars"]):
            best = {**confirmed, "unit": unit}
            if unit == "sentence":
                best["passage"]["sentence_bound"] = True
    if best:
        return best, None
    if cross_sentence:
        return None, {"reason": "cross_sentence_only", "cross_sentence_window": cross_sentence}
    return None, {"reason": "required_terms_not_co_located" if has_text else "missing_eligible_text"}


def group_hit(terms, row, fields=None):
    found = [evidence for term in terms if (evidence := hit(term, row, fields))]
    return min(found, key=lambda match: (match["field"] != "title", -len(match["term"]))) if found else None


def review_evidence(row, entry):
    exact = plain(entry.get("quote"))
    field = entry.get("field")
    if len(exact) < 12 or field not in ("title", "abstract", "method_evidence"):
        return None
    for fragment in row["_search_texts"]:
        source = fragment["source"]
        if field != fragment["field"]:
            continue
        reference = entry.get("source_path")
        if reference and not (source["path"] == reference or source["path"].endswith("/" + reference)):
            continue
        if entry.get("source_pointer") and entry["source_pointer"] != fragment["pointer"]:
            continue
        start = fragment["value"].find(exact)
        if start >= 0:
            return locator(fragment, start, start + len(exact), exact)
    return None


def review_records(records, reviews, concepts, identifiers):
    by_id = {row["record_id"]: row for row in records}
    accepted, errors, conflicted = {}, [], set()
    for entry in as_list(reviews):
        if not isinstance(entry, dict):
            errors.append({"kind": "invalid_screening_review"})
            continue
        record_id = citation_id(entry.get("record_id") or entry.get("doi"))
        key = record_id if record_id in by_id else identifiers.get(record_id)
        decision = entry.get("decision")
        reason = plain(entry.get("reason"))
        role = entry.get("role", "primary") if decision == "include" else "background"
        anchors = as_list(entry.get("evidence"))
        validated = [review_evidence(by_id[key], anchor) if key in by_id and isinstance(anchor, dict)
                     else None for anchor in anchors]
        confirmations = {}
        for anchor, evidence in zip(anchors, validated):
            name = anchor.get("confirms") if evidence else None
            if isinstance(name, str) and name in concepts:
                confirmations[name] = {**evidence, "match_kind": "reviewed_interpretation"}
        if key and (key in accepted or key in conflicted):
            accepted.pop(key, None)
            conflicted.add(key)
            errors.append({"kind": "duplicate_screening_review", "record_id": key})
        elif (key and decision in ("include", "context", "exclude") and role in ("primary", "supporting", "background") and reason and
              validated and len(validated) == len(anchors) and all(validated)):
            accepted[key] = {"decision": decision, "role": role, "reason": reason, "evidence": validated,
                             "confirmed_concepts": confirmations}
        else:
            errors.append({"kind": "unverifiable_screening_review", "record_id": record_id})
    return accepted, errors


TYPE_ALIASES = {"research article": "journal article", "original research": "journal article",
                "posted content": "preprint", "review article": "review",
                "systematic reviews": "systematic review"}
LANGUAGE_ALIASES = {"en": "english", "eng": "english", "zh": "chinese", "chi": "chinese",
                    "zho": "chinese", "fr": "french", "fre": "french", "fra": "french"}


def filter_record(row, constraints):
    reasons, unknown = [], []
    basis = {"online": "year_online", "print": "year_print", "bibliographic": "year"}.get(
        constraints.get("year_basis", "bibliographic")
    )
    if basis is None:
        raise ValueError("year_basis must be bibliographic, online or print")
    for key, test in (("year_from", lambda y, x: y < x), ("year_to", lambda y, x: y > x)):
        if (wanted := constraints.get(key)) is None:
            continue
        if not row.get(basis):
            unknown.append(basis)
            continue
        date_values = {row[basis]} | {entry["value"] for entry in row["metadata_conflicts"].get(basis, [])}
        outcomes = {test(year, int(wanted)) for year in date_values}
        if outcomes == {True, False}:
            unknown.append(basis)
        elif outcomes == {True}:
            reasons.append(key)
    for key, field, aliases in (("languages", "language", LANGUAGE_ALIASES), ("types", "type", TYPE_ALIASES)):
        allowed = {aliases.get(value, value) for term in variants(constraints.get(key)) if (value := folded(term))}
        if not allowed:
            continue
        value = folded(row.get(field, ""))
        positives = {aliases.get(value, value)} if value else set()
        if field == "type":
            positives.update(aliases.get(value, value) for item in row.get("publication_types", [])
                             if (value := folded(item)))
        if not positives:
            unknown.append(field)
            continue
        conflicting = {aliases.get(value, value) for entry in row["metadata_conflicts"].get(field, [])
                       if (value := folded(entry["value"]))}
        decisions = {bool(positives & allowed)} | {item in allowed for item in conflicting - positives}
        if decisions == {True, False}:
            unknown.append(field)
        elif decisions == {False}:
            reasons.append(field)
    for term in variants(constraints.get("exclude_terms")):
        if hit(term, row):
            reasons.append("exclude_term:" + term)
    return reasons, sorted(set(unknown))


def boolean_match(expression, row):
    operator = expression["op"]
    if operator == "term":
        scope = set(expression["fields"])
        fragments = [fragment for fragment in row["_search_texts"]
                     if fragment["field"] in scope and not fragment["pointer"].endswith("/summary")]
        evidence = hit(expression["term"], row, fragments)
        if evidence:
            return True, [evidence]
        known = {fragment["field"] for fragment in fragments}
        return (False if scope <= known else None), []
    if operator == "NOT":
        outcome, _ = boolean_match(expression["clause"], row)
        return (None if outcome is None else not outcome), []
    clauses = [boolean_match(item, row) for item in expression["clauses"]]
    outcomes = {outcome for outcome, _ in clauses}
    decisive = operator == "OR"
    if decisive in outcomes:
        matched = decisive
    else:
        matched = None if None in outcomes else not decisive
    return matched, [anchor for outcome, evidence in clauses if outcome is True for anchor in evidence]


def distinct_query_evidence(matches):
    """Count separate supporting passages without rewarding repeated queries."""
    locations = defaultdict(set)
    for match in matches:
        if not match["local_match"]:
            continue
        for evidence in match["match_evidence"]:
            source = evidence["source"]
            key = (source["path"], source["field_pointer"])
            locations[key].add(tuple(evidence["span"]))

    count = 0
    for spans in locations.values():
        rightmost = -1
        for start, stop in sorted(spans):
            if start >= rightmost:
                count += 1
            rightmost = max(rightmost, stop)
    return count



def clustered_alternative(row, terms):
    """Find several distinct replacement terms in one title or abstract sentence."""
    for fragment in row["_search_texts"]:
        if fragment["field"] not in {"title", "abstract"} or fragment["pointer"].endswith("/summary"):
            continue
        boundaries = tuple(sentence_ends(fragment["value"]))
        by_sentence = defaultdict(dict)
        for term in terms:
            normalized = next(lexical_terms(term), "")
            for start, end in term_spans(fragment, term):
                index = bisect_right(boundaries, start)
                if end <= boundaries[index]:
                    by_sentence[index].setdefault(normalized, (start, end))
        for locations in by_sentence.values():
            if len(locations) < 3:
                continue
            start = min(span[0] for span in locations.values())
            end = max(span[1] for span in locations.values())
            if end - start <= 140:
                anchor = locator(fragment, start, end, "cluster of alternative search terms")
                return {**anchor, "sentence_bound": True, "match_kind": "alternative_query_passage"}
    return None


def explicit_abbreviation_plans(records, question):
    """Select only corpus-defined forms with a single observed expansion."""
    query_words = phrase_terms(question)
    proposed_shorts = set(TOKEN.findall(question))
    catalog = defaultdict(lambda: defaultdict(dict))
    for row in records:
        for fragment in row["_search_texts"]:
            if fragment["field"] not in {"title", "abstract"} or fragment["pointer"].endswith("/summary"):
                continue
            for short, long_form, start, end in definitions(fragment["value"]):
                normalized = phrase_terms(long_form)
                if normalized:
                    observations = catalog[short][normalized]
                    observations.setdefault(row["record_id"], (long_form, fragment, start, end))
    plans = []
    for short, expansions in sorted(catalog.items()):
        if len(expansions) != 1:
            continue
        normalized, observations = next(iter(expansions.items()))
        use_short = short in proposed_shorts
        use_long = contains_phrase(query_words, normalized)
        if use_short == use_long:
            continue
        # An isolated two-letter abbreviation is easy to confuse with units
        # or symbols. Require a second observed definition for that direction.
        if (not use_short or len(short) == 2) and len(observations) < 2:
            continue
        key, (long_form, fragment, start, end) = next(iter(observations.items()))
        plans.append({"short_form": short, "long_form": long_form,
                      "query_form": "abbreviation" if use_short else "long_form",
                      "defining_record_id": key, "definition_count": len(observations),
                      "definition": locator(fragment, start, end, "explicit abbreviation definition")})
    plans.sort(key=lambda item: (-item["definition_count"], -len(item["long_form"]), item["short_form"]))
    return plans[:3]


def abbreviation_support(row, plan):
    short_query = plan["query_form"] == "abbreviation"
    if group_hit([plan["short_form"] if short_query else plan["long_form"]], row):
        return None
    for fragment in row["_search_texts"]:
        if fragment["field"] not in {"title", "abstract"} or fragment["pointer"].endswith("/summary"):
            continue
        if short_query:
            if match := phrase_location(fragment["value"], plan["long_form"]):
                return locator(fragment, *match, plan["long_form"])
        else:
            for start, end in term_spans(fragment, plan["short_form"]):
                if fragment["value"][start:end] == plan["short_form"]:
                    return locator(fragment, start, end, plan["short_form"])
    return None


def question_matches(query, records):
    labels = query["question_labels"]
    match_by_id = {}
    by_id = {row["record_id"]: row for row in records}
    counts = dict.fromkeys(labels, 0)
    for row in records:
        matches = {}
        seen_spans = set()
        for label, terms in zip(labels, query["groups"], strict=True):
            evidence = group_hit(terms, row)
            if not evidence:
                continue
            span = (evidence["source"]["path"], evidence["source"]["field_pointer"], *evidence["span"])
            if span in seen_spans:
                continue
            seen_spans.add(span)
            matches[label] = evidence
            counts[label] += 1
        match_by_id[row["record_id"]] = matches
    weights = {label: 1 + log((1 + len(records)) / (1 + count))
               for label, count in counts.items() if count}
    possible = sum(weights.values())
    open_question = query.get("allow_discovery") and not (
        query.get("scope_clauses") or query.get("focus_requirements")
    )
    adjusted, recovery, recovery_terms, abbreviation_plans = {}, {}, [], []
    if open_question:
        index = LexicalIndex((row["record_id"], row["title"], row.get("abstract", "")) for row in records)
        adjusted = index.score(query["text"])
        abbreviation_plans = explicit_abbreviation_plans(records, query["text"])
        if rewrite := query.get("recovery_query"):
            original_terms = set(lexical_terms(query["text"]))
            recovery_terms = list(dict.fromkeys(term for term in TOKEN.findall(rewrite)
                                                if set(lexical_terms(term)) - original_terms))
            recovery = index.score(" ".join(recovery_terms)) if recovery_terms else {}
    alias_words = set(lexical_terms(query["text"])) if abbreviation_plans else set()
    scores = {}
    for key, matches in match_by_id.items():
        support = sum(weights[label] for label in matches)
        minimum_overlap = 0.22 if open_question else 0.34
        enough = len(matches) >= min(2, len(labels)) and support >= minimum_overlap * possible
        score = sum(weights[label] * (1.45 if hit["field"] == "title" else 1)
                    for label, hit in matches.items())
        if open_question:
            score = adjusted[key] + 0.2 * score
        evidence = sorted(matches.values(), key=lambda hit: (hit["field"] != "title", -len(hit["match"])))
        if matches and (additional := recovery.get(key)):
            if alternative := group_hit(recovery_terms, by_id[key]):
                # Keep an independently located link to the original question.
                enough = enough or support >= 0.15 * possible
                cluster = None if enough else clustered_alternative(by_id[key], recovery_terms)
                enough = enough or bool(cluster)
                score += 0.65 * additional
                evidence.append(cluster or {**alternative, "match_kind": "alternative_query_term"})
        for plan in (() if enough else abbreviation_plans):
            short_query = plan["query_form"] == "abbreviation"
            incoming = set(lexical_terms(plan["short_form"] if short_query else plan["long_form"]))
            distinct_anchor = any(set(lexical_terms(label)) - incoming for label in matches)
            if not incoming or not (distinct_anchor or alias_words <= incoming):
                continue
            if anchor := abbreviation_support(by_id[key], plan):
                matched_weight = 1 + log((1 + len(records)) / (1 + plan["definition_count"]))
                score += 1.15 * matched_weight
                enough = True
                evidence.append({**anchor, "match_kind": "corpus_defined_abbreviation",
                                 "short_form": plan["short_form"], "long_form": plan["long_form"]})
        scores[key] = (bool(evidence and enough), score, evidence)
    return scores, [label for label in labels if counts[label]], abbreviation_plans


def local_sentence(fragment, start, end):
    bounds = [0, *sentence_ends(fragment["value"])]
    index = bisect_right(bounds, start)
    return locator(fragment, bounds[index - 1], max(end, bounds[index]), "reported method")


def reported_method(terms, row):
    for fragment in row["_search_texts"]:
        if fragment["field"] != "abstract" or fragment["pointer"].endswith("/summary"):
            continue
        for term in terms:
            for start, end in term_spans(fragment, term):
                sentence = local_sentence(fragment, start, end)
                offset = sentence["span"][0]
                if OWN_METHOD.search(sentence["match"]) and not method_is_denied(sentence["match"], start - offset, end - offset):
                    return sentence
    return None


BACKGROUND_METHOD = re.compile(
    r"\b(?:prior (?:work|research)|previous (?:work|studies)|existing methods|other studies|"
    r"future (?:work|research|studies)|possibility of|could (?:use|combine)|"
    r"did not use|without (?:using|applying|access to)|instead of(?: using)?|rather than)\b"
    r"|既往研究|以往研究|其他研究|未来(?:研究|工作)|本研究未使用", re.I
)
OWN_RESEARCH = re.compile(
    r"\b(?:we|this (?:paper|study|work))\s+(?:use[ds]?|apply|applied|train(?:ed)?|propose[ds]?|"
    r"present(?:s|ed)?|conduct(?:ed)?|evaluat\w+|implement\w+|employ\w+|develop\w+)\b"
    r"|本研究(?:采用|使用|开展)|我们(?:采用|使用|评估)", re.I
)



DENIAL_BEFORE_METHOD = re.compile(
    r"\b(?:we did not (?:use|apply|employ)|without(?: (?:using|applying))?)\s*$"
    r"|(?:本研究未使用|未采用|没有使用)\s*$", re.I
)
DENIAL_AFTER_METHOD = re.compile(
    r"^\s+(?:was|were|is|are|has been|had been)\s+(?:not|never)\s+"
    r"(?:used|employed|applied|collected|recorded|measured)\b", re.I
)


def method_is_denied(passage, start, end):
    return bool(DENIAL_BEFORE_METHOD.search(passage[:start]) or DENIAL_AFTER_METHOD.match(passage[end:]))


def affirmed_method(terms, row):
    confirmed, explicit_denial = [], None
    for fragment in row["_search_texts"]:
        if fragment["field"] == "method_evidence" or fragment["pointer"].endswith("/summary"):
            continue
        for term in terms:
            for start, end in term_spans(fragment, term):
                sentence = local_sentence(fragment, start, end)
                offset = sentence["span"][0]
                if method_is_denied(sentence["match"], start - offset, end - offset):
                    if explicit_denial is None:
                        explicit_denial = {**sentence, "sentence_bound": True}
                else:
                    confirmed.append(locator(fragment, start, end, term))
    best = min(confirmed, key=lambda match: (match["field"] != "title", -len(match["term"])), default=None)
    return best, explicit_denial


AUTHOR_METHOD_REPORT = re.compile(
    r"\b(?:we|this (?:study|paper|work))\s+(?:here\s+)?"
    r"(?:report(?:s|ed)?|demonstrat\w+|show\w*|develop\w*|appl\w+|use[sd]?|perform\w*|"
    r"[a-z]{5,}(?:ates?|ated|izes?|ized|ises?|ised))\b", re.I
)
METHOD_CONTRAST = re.compile(r"\b(?:not|never|without|rather than|instead of|prior|previous|other authors)\b", re.I)


def method_action_passage(row, groups):
    """Recover a supported verbal form of a named method from one author-reported sentence."""
    if len(groups) != 1:
        return None
    for phrase in groups[0]:
        words = phrase.casefold().split()
        if len(words) != 2 or not words[1].endswith("ation") or len(words[1]) < 9:
            continue
        target, name = words
        stem = name[:-5]
        forms = [name, stem + "ate", stem + "ated", stem + "ating", stem + "e", stem + "ed", stem + "ing"]
        objects = {target, target + "s"}
        for fragment in row["_search_texts"]:
            if fragment["field"] != "abstract" or fragment["pointer"].endswith("/summary"):
                continue
            text = fragment["value"]
            for form in forms:
                for start, end in term_spans(fragment, form):
                    sentence = local_sentence(fragment, start, end)
                    offset = sentence["span"][0]
                    lead = text[offset:start]
                    report = AUTHOR_METHOD_REPORT.search(text[offset:end])
                    if report is None or METHOD_CONTRAST.search(lead[report.start():]):
                        continue
                    candidates = [(left, right) for obj in sorted(objects) for left, right in term_spans(fragment, obj)
                                  if (end <= left <= end + 90 or offset <= left <= start and start - right <= 28)
                                  and right <= sentence["span"][1]]
                    for left, right in sorted(candidates, key=lambda pair: (abs(pair[0] - start), pair)):
                        first, last = min(left, start), max(right, end)
                        if not METHOD_CONTRAST.search(text[first:last]) and not method_is_denied(sentence["match"], start - offset, end - offset):
                            hit = locator(fragment, first, last, phrase)
                            return {**hit, "sentence_bound": True, "match_kind": "method_action_and_object"}
    return None

def clause_passage(row, clause):
    groups = clause["groups"]
    best, background = None, None
    for fragment in row["_search_texts"]:
        if fragment["field"] == "method_evidence" or fragment["pointer"].endswith("/summary"):
            continue
        text = fragment["value"]
        bounds = tuple(sentence_ends(text))
        hits = sorted((start, stop, index, term) for index, group in enumerate(groups)
                      for term in group for start, stop in term_spans(fragment, term))

        def accepted(start, stop):
            if clause["kind"] == "topic":
                return True
            passage = local_sentence(fragment, start, stop)
            left = passage["span"][0]
            if clause["kind"] == "method" and method_is_denied(passage["match"], start - left, stop - left):
                return False
            lead = text[left:start]
            if re.search(r"\b(?:rather than|instead of|did not use)\b", text[start:stop], re.I):
                return False
            warnings = list(BACKGROUND_METHOD.finditer(lead))
            if not warnings:
                return True
            # A later first-person methods statement can supersede a related-work clause
            # earlier in the sentence. A claim under "without" stays unconfirmed.
            return bool(OWN_RESEARCH.search(lead, warnings[-1].end()))

        candidate = best_window(fragment, hits, len(groups), 245, bounds, accepted)
        if candidate:
            passage = candidate["passage"]
            passage["sentence_bound"] = True
            priority = (fragment["field"] != "title", candidate["chars"])
            if best is None or priority < best[0]:
                best = (priority, passage)
        elif background is None and (near := best_window(fragment, hits, len(groups), 245, bounds)):
            background = local_sentence(fragment, *near["passage"]["span"])
    if best:
        return best[1], None
    if clause["kind"] == "method" and (verb_form := method_action_passage(row, groups)):
        return verb_form, None
    if background:
        return None, {"reason": "background_mention_only", "evidence": background}
    return None, {"reason": "clause_unconfirmed_in_title_or_sentence"}


def check_clauses(row, clauses):
    evidence, gaps = {}, {}
    for clause in clauses:
        match, gap = clause_passage(row, clause)
        if match:
            evidence[clause["label"]] = match
        else:
            gaps[clause["label"]] = gap
    return {"evidence": evidence, "gaps": gaps}


def check_focus(row, requirements):
    evidence, gaps = {}, {}
    method_names = {item["concept"] for item in requirements if item["kind"] == "method"}
    title = [fragment for fragment in row["_search_texts"] if fragment["field"] == "title"]
    conflicts = [names for names in EQUIVALENTS if FOCUS.get(names[0]) == "method" and names[0] not in method_names]
    competing_method = next((found for names in conflicts if (found := group_hit(names, row, title))), None)
    for item in requirements:
        concept, terms, label = item["concept"], item["terms"], item["label"]
        anchor = group_hit(terms, row)
        conflict = None
        denial = None
        if item["kind"] == "method":
            anchor, denial = affirmed_method(terms, row)
            if competing_method and (not anchor or anchor["field"] != "title"):
                anchor = reported_method(terms, row) if anchor else None
                conflict = competing_method if not anchor else None
            if not anchor and concept == "眼动" and "视觉情境范式" in method_names:
                # Some abstracts name the experiment and report the measurement
                # without spelling out the eye-tracker a second time.
                anchor = reported_method(("visual world", "视觉情境范式", "视觉世界范式"), row)
        if concept == "同源词":
            for fragment in title:
                if match := NEGATIVE_COGNATES.search(fragment["value"]):
                    anchor = None
                    conflict = locator(fragment, *match.span(), match[0])
                    break
        if anchor:
            evidence[label] = anchor
        elif denial:
            gaps[label] = {"reason": "method_explicitly_denied", "evidence": denial}
        elif conflict:
            gaps[label] = {"reason": "conflicting_scope_evidence", "evidence": conflict}
        else:
            gaps[label] = {"reason": "required_focus_unconfirmed"}
    return {"evidence": evidence, "gaps": gaps}


def study_role(row, focus=None, *, require_new_data=False):
    """Use source sentences to attribute the study's role to the current authors."""
    signals = {}
    has_abstract = False
    for fragment in row["_search_texts"]:
        if fragment["field"] == "method_evidence" or fragment["pointer"].endswith("/summary"):
            continue
        text = fragment["value"]
        if fragment["field"] == "title":
            for label in title_signals(text):
                signals.setdefault(label, locator(fragment, 0, len(text), "article type in title"))
            continue
        has_abstract = True
        start = 0
        for end in sentence_ends(text):
            sentence = text[start:end]
            left = start + len(sentence) - len(sentence.lstrip())
            for label in sentence_signals(sentence):
                hit = locator(fragment, left, end, label.replace("_", " "))
                signals.setdefault(label, {**hit, "sentence_bound": True})
            start = end
    if focus and not require_new_data and not ({"original_measurement", "planned_collection", "data_reuse"} & signals.keys()):
        for method in (item for item in focus if item["kind"] == "method"):
            if evidence := reported_method(method["terms"], row):
                signals["original_measurement"] = evidence
                break
    if "protocol_or_review" in signals or ("planned_collection" in signals and "original_measurement" not in signals):
        role = "protocol_or_review"
    elif "data_reuse" in signals and "original_measurement" not in signals:
        role = "secondary_or_modeling"
    elif "original_measurement" in signals and "data_reuse" not in signals:
        role = "primary_evidence"
    else:
        role = "undetermined"
    return {"role": role, "evidence": signals, "abstract_available": has_abstract}


def retrieve(records, queries, concepts, constraints, edges, k, reviews=None, reference_search=None,
             work_relations=(), editorial_statuses=(), *, empirical=False, seeks_method_documents=False,
             require_new_data=False):
    reviews = reviews or {}
    query_plan = []
    by_id = {row["record_id"]: row for row in records}
    observations = defaultdict(list)
    strict_hits = defaultdict(dict)
    question_scores, clause_checks = {}, {}
    abbreviation_only = set()
    hard_scope = any(query.get("scope_origin") == "declared" for query in queries)
    for query in queries:
        from_question = query.get("origin") == "current_question"
        if from_question:
            question_scores, matched_labels, abbreviation_plans = question_matches(query, records)
            abbreviation_only = {key for key, (_, _, evidence) in question_scores.items()
                                 if any(hit.get("match_kind") == "corpus_defined_abbreviation" for hit in evidence)}
            if clauses := query.get("scope_clauses"):
                clause_checks = {row["record_id"]: check_clauses(row, clauses) for row in records}
        matches, lexical_ids, captured_ids, blocked_matches, unconfirmed = [], [], [], [], []
        for row in records:
            if from_question:
                matched_positive, _, evidence = question_scores[row["record_id"]]
                clause_check = clause_checks.get(row["record_id"])
                if clause_check and not clause_check["gaps"]:
                    matched_positive = True
                    evidence = [*evidence, *clause_check["evidence"].values()]
            elif "boolean_expression" in query:
                matched_positive, evidence = boolean_match(query["boolean_expression"], row)
                if matched_positive is None:
                    unconfirmed.append(row["record_id"])
            else:
                evidence = [group_hit(group, row) for group in query["groups"]]
                matched_positive = bool(evidence and all(evidence))
            captures = [] if from_question else [source for source in row["sources"]
                        if source.get("recorded_query") and query_signature(source["recorded_query"]) == query_signature(query["text"])]
            exclusion = group_hit(query.get("exclude_terms", []), row) if matched_positive else None
            if exclusion:
                blocked_matches.append({"record_id": row["record_id"], "evidence": exclusion})
            local_match = matched_positive is True and not exclusion
            if not (local_match or captures):
                continue
            key = row["record_id"]
            matches.append(key)
            if local_match:
                lexical_ids.append(key)
            if captures:
                captured_ids.append(key)
            observations[row["record_id"]].append({
                "query_id": query["query_id"],
                "origin": query.get("origin", "explicit_plan"),
                "local_match": local_match,
                "match_evidence": [item for item in evidence if item],
                "recorded_response": captures,
            })
        query_plan.append({**query, "matched_ids": matches, "matched_count": len(matches),
                           "local_match_ids": lexical_ids, "recorded_response_ids": captured_ids,
                           "excluded_local_matches": blocked_matches,
                           "scope": "retained input corpus", "status": "complete" if matches else "empty"})
        if from_question:
            if clause_checks:
                query_plan[-1]["scope_verified_ids"] = [key for key, check in clause_checks.items() if not check["gaps"]]
            if abbreviation_plans:
                query_plan[-1]["corpus_abbreviations"] = abbreviation_plans
            if query.get("recovery_query"):
                query_plan[-1]["recovery_policy"] = "alternative terms add weight only; original question evidence remains required"
            query_plan[-1].update(matched_labels=matched_labels,
                                  unmatched_labels=[label for label in query["question_labels"] if label not in matched_labels])
        if "boolean_expression" in query or "local_parse_error" in query:
            local_status = "unsupported" if "local_parse_error" in query else "partial" if unconfirmed else "checked"
            query_plan[-1].update(local_status=local_status, local_unconfirmed_ids=unconfirmed)
            if not matches and local_status != "checked":
                query_plan[-1]["status"] = "partial"

    explicit_paths = reference_search["reachable_works"] if reference_search else {}
    require_connection = reference_search and reference_search["require_connection"]
    exclusions = []
    editorial = defaultdict(list)
    for relation in work_relations:
        if relation["kind"].startswith("editorial_"):
            editorial[relation["to"]].append(relation)
    statuses = defaultdict(list)
    for observation in editorial_statuses:
        statuses[observation["record_id"]].append(observation)
    required = as_list(constraints.get("required_concepts"))
    passages = evidence_requirements(constraints)
    for row in records:
        key = row["record_id"]
        reasons, unknown = filter_record(row, constraints)
        row["editorial_updates"] = editorial[key]
        if statuses[key]:
            row["editorial_statuses"] = statuses[key]
        kinds = {item["kind"] for item in (*editorial[key], *statuses[key])}
        if constraints.get("exclude_retracted") is True and kinds.intersection(
                {"editorial_retraction", "editorial_withdrawal", "retracted_publication"}):
            reasons.append("retained_retraction_or_withdrawal")
        hits = {name: found for name, terms in concepts.items() if (found := group_hit(terms, row))}
        screening_review = reviews.get(key, {})
        for name, evidence in screening_review.get("confirmed_concepts", {}).items():
            hits.setdefault(name, evidence)
        if screening_review.get("decision") in ("exclude", "context"):
            reasons.append("reviewed_" + screening_review["decision"])
        row["screening_review"] = screening_review or None
        strict_hits[key] = hits
        row.update(concept_matches=hits, relevance={}, unresolved_constraints=unknown)
        checked_passages = {name: passage_evidence(row, rule) for name, rule in passages.items()}
        anchored = {name: evidence for name, (evidence, _) in checked_passages.items() if evidence}
        passage_gaps = {name: gap for name, (_, gap) in checked_passages.items() if gap}
        missing_passages = sorted(passage_gaps)
        if missing_passages:
            reasons.append("required_passage_unconfirmed")
        row["required_evidence_passages"] = anchored
        missing = [name for name in required if name not in hits]
        if missing:
            reasons.append("required_concepts_unconfirmed")
        if require_connection and key not in explicit_paths:
            reasons.append("outside_reference_scope")
        if reasons:
            exclusions.append({"record_id": key, "title": row["title"], "reason_codes": reasons,
                               "unconfirmed_concepts": missing, "sources": row["sources"],
                               "concept_matches": hits, "screening_review": screening_review or None,
                               "editorial_updates": editorial[key], "editorial_statuses": statuses[key],
                               "unconfirmed_passages": missing_passages, "confirmed_passages": anchored,
                               "passage_gaps": passage_gaps,
                               "query_ids": [item["query_id"] for item in observations.get(key, [])]})

    # Scope gaps stay visible even when a query found a thematically adjacent work.
    excluded = {item["record_id"] for item in exclusions}
    reviewed_inclusions = {key for key, review in reviews.items() if review["decision"] == "include"}
    if constraints.get("prefer_published") is True:
        for relation in work_relations:
            if relation["kind"] == "has-preprint":
                published, preprint = relation["from"], relation["to"]
            elif relation["kind"] == "is-preprint-of":
                preprint, published = relation["from"], relation["to"]
            else:
                continue
            if (preprint in excluded or published in excluded or preprint not in by_id or published not in by_id
                    or published not in (set(observations) | set(explicit_paths) | reviewed_inclusions)
                    or by_id[published].get("type") != "journal-article"
                    or (concepts and not strict_hits[published])
                    or by_id[published]["unresolved_constraints"]):
                continue
            row = by_id[preprint]
            exclusions.append({"record_id": preprint, "title": row["title"], "reason_codes": ["prefer_published"],
                               "alternative_id": published, "relation": relation,
                               "unconfirmed_concepts": [], "sources": row["sources"],
                               "concept_matches": strict_hits[preprint], "screening_review": row["screening_review"],
                               "query_ids": [item["query_id"] for item in observations.get(preprint, [])]})
            excluded.add(preprint)
    discovery = next((item for item in queries if item.get("allow_discovery")), {})
    allow_discovery = bool(discovery)
    requirements = discovery.get("focus_requirements", [])
    method_scoped = any(item["kind"] == "method" for item in requirements) and not seeks_method_documents
    seeds = {key for key, matches in observations.items()
             if strict_hits[key] and any(item["local_match"] and (item["origin"] != "current_question" or allow_discovery) for item in matches)}
    if not concepts:
        seeds = {key for key, matches in observations.items() if any(item["local_match"] and (item["origin"] != "current_question" or allow_discovery) for item in matches)}
    seeds = ((seeds - abbreviation_only) | reviewed_inclusions).difference(excluded)
    graph_hits = defaultdict(list)
    for edge in (() if reference_search else edges):
        if edge["from"] in seeds and edge["to"] in by_id:
            graph_hits[edge["to"]].append({**edge, "direction": "backward"})
        if edge["to"] in seeds and edge["from"] in by_id:
            graph_hits[edge["from"]].append({**edge, "direction": "forward"})

    candidates = []
    observed = {key for key, matches in observations.items()
                if allow_discovery or any(item["origin"] != "current_question" for item in matches)}
    available = observed | set(graph_hits) | set(explicit_paths) | reviewed_inclusions
    for key in sorted(available.difference(excluded)):
        row = by_id[key]
        hits = strict_hits[key]
        reasons = observations[key]
        question_fit = question_scores.get(key, (False, 0, []))
        planned_reasons = [item for item in reasons if item["origin"] != "current_question"]
        strict_query_count = sum(item["local_match"] for item in planned_reasons)
        clause_check = clause_checks.get(key)
        discovered = allow_discovery and (question_fit[0] or (clause_check is not None and not clause_check["gaps"]))
        if clause_check:
            row["question_focus"] = clause_check
        elif requirements:
            row["question_focus"] = check_focus(row, requirements)
        if empirical or method_scoped or require_new_data:
            row["screening_assessment"] = study_role(row, requirements, require_new_data=require_new_data)
            if require_new_data and row["screening_assessment"]["role"] == "undetermined":
                row["screening_assessment"]["unconfirmed_condition"] = "original_data_collection"
        if concepts:
            grade = 3 if len(hits) == len(concepts) else (2 if hits else 0)
        else:
            grade = 2 if strict_query_count or explicit_paths.get(key) or discovered or key in reviewed_inclusions else 1
        canonical = [fragment for fragment in row["_search_texts"]
                     if fragment["value"] == row.get(fragment["field"])]
        # Use a consistent set of bibliographic fields for ranking, while the
        # screening step can recover candidates via all retained observations.
        canonical_hits = [match for terms in concepts.values() if (match := group_hit(terms, row, canonical))]
        outcome_evidence = {label: match for label, terms in zip(discovery.get("question_labels", []),
                                                                discovery.get("groups", []), strict=True)
                            if terms[0] == "词汇访问" and (match := group_hit(terms, row))}
        if outcome_evidence and "question_focus" in row:
            row["question_focus"]["requested_outcomes"] = outcome_evidence
        row.update(
            queries=reasons,
            citation_evidence=graph_hits[key],
            citation_paths=explicit_paths.get(key, []),
            relevance={
                "grade": grade, "basis": "retained citation path" if not concepts and key in explicit_paths
                else "topic and query evidence",
                "scale": "0–3 based on lexical or reference scope evidence. Human relevance review is pending.",
                "concepts_matched": list(hits),
                "concepts_unconfirmed": sorted(set(concepts).difference(hits)),
                "required_concepts": required,
                "title_concept_count": sum(item["field"] == "title" for item in hits.values()),
                "query_match_count": strict_query_count,
                "distinct_query_evidence_count": distinct_query_evidence(reasons),
                "current_question_score": round(question_fit[1], 6),
                "canonical_concept_count": len(canonical_hits),
                "canonical_title_concept_count": sum(item["field"] == "title" for item in canonical_hits),
            },
        )
        if key in abbreviation_only and not (strict_query_count or explicit_paths.get(key) or key in reviewed_inclusions):
            row["relevance"]["retrieved_through_corpus_abbreviation"] = True
        candidates.append(row)

    def ranking(row):
        quality = row["relevance"]
        review_role = (row["screening_review"] or {}).get("role")
        review_tier = {"primary": 0, "supporting": 1}.get(review_role, 2)
        min_depth = min((path["depth"] for path in row["citation_paths"]), default=3) if reference_search else 0
        assessment = row.get("screening_assessment", {})
        role_tier = {"protocol_or_review": 2, "secondary_or_modeling": 2,
                     "undetermined": 1}.get(assessment.get("role"), 0)
        # In a citation lookup the question can describe the seed, not its neighbors.
        question_score = quality["current_question_score"] if not reference_search else 0
        planned_queries = [item for item in row["queries"] if item["origin"] != "current_question"]
        automatic = not concepts and not reference_search and allow_discovery
        focus = row.get("question_focus", {})
        scope_gaps = len(focus.get("gaps", {}))
        outcomes = len(focus.get("requested_outcomes", {}))
        return (bool(quality.get("retrieved_through_corpus_abbreviation")),
                bool(row["unresolved_constraints"]), review_tier, min_depth, scope_gaps, role_tier, -outcomes,
                -question_score if automatic else 0, -quality["canonical_concept_count"],
                -quality["canonical_title_concept_count"], -quality["grade"], -len(quality["concepts_matched"]),
                -quality["title_concept_count"],
                -distinct_query_evidence(planned_queries),
                -question_score, not bool(planned_queries), len(row["missing_metadata"]), folded(row["title"]),
                row["record_id"])

    candidates.sort(key=ranking)
    for row in candidates:
        row.pop("_search_texts", None)
    def eligible(row):
        if row["relevance"]["grade"] < 2:
            return False
        has_scope_gaps = bool(row.get("question_focus", {}).get("gaps"))
        if hard_scope and has_scope_gaps:
            return False
        if row["screening_review"] and row["screening_review"]["decision"] == "include":
            return True
        if has_scope_gaps:
            return False
        role = row.get("screening_assessment", {}).get("role")
        if require_new_data and role != "primary_evidence":
            return False
        return role not in {"protocol_or_review", "secondary_or_modeling"}

    counted = [row for row in candidates if eligible(row)]
    selected = counted[:k]
    for rank, row in enumerate(selected, 1):
        row["rank"] = rank
    if abbreviation_only:
        followup = []
        for row in counted[k:]:
            if not row["relevance"].get("retrieved_through_corpus_abbreviation"):
                continue
            anchors = [hit for query in row["queries"] for hit in query["match_evidence"]
                       if hit.get("match_kind") == "corpus_defined_abbreviation"]
            followup.append({"record_id": row["record_id"], "title": row["title"], "match_evidence": anchors})
            if len(followup) == 3:
                break
        if followup:
            next(query for query in query_plan if query.get("corpus_abbreviations"))["abbreviation_followup"] = followup
    return query_plan, selected, exclusions, [row for row in candidates if not eligible(row)], len(counted)
