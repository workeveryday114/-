"""Rank evidence-linked works by words observed in retained material."""

import math
import re
import unicodedata
from collections import Counter

from core import plain


TOKEN = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")
STOP_WORDS = frozenset("""
about after along also among analyze and any are based before best both can case
cite cited cites citing compare connected did direct does during evidence explain
find first focus for from groups have how identify include into key list main
most only other papers paper please publication related reference references
report research result results retain retained search seed similar source sources
study studies support that the their them these this those three through track
trace tracing two use used useful using what when where which who why will with work works
""".split())
CHINESE_STOP = re.compile(r"请(?:帮我)?|查找|找出|围绕|哪些|什么|如何|是否|关于|相关|研究|论文|文献|引文|引用|种子|比较|解释|主要|使用|用于|能够|证明|给出")
CHINESE_FILLER = frozenset("的了和与及或对在为由将以从中是与其这该")


def _terms(text):
    text = unicodedata.normalize("NFKC", plain(text)).casefold()
    output = set()
    for token in TOKEN.findall(CHINESE_STOP.sub(" ", text)):
        if "\u3400" <= token[0] <= "\u9fff":
            output.update(token[i:i + 2] for i in range(len(token) - 1)
                          if not set(token[i:i + 2]) & CHINESE_FILLER)
        elif len(token) >= 3 and token not in STOP_WORDS and not token.isdecimal():
            if len(token) > 5 and token.endswith("ies"):
                token = token[:-3] + "y"
            elif len(token) > 4 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
                token = token[:-1]
            output.add(token)
    return output


def _fields(work, paths):
    for field, strength in (("title", 1.0), ("abstract", 0.65)):
        source = (work.get("field_evidence") or {}).get(field) or {}
        if source.get("path") and source.get("locator") and work.get(field):
            yield field, strength, work[field], source
    for path in paths:
        hop = path["hops"][-1]
        if hop.get("context") and hop.get("context_source_path") and hop.get("context_locator"):
            yield "citation_context", 0.8, hop["context"], {
                "path": hop["context_source_path"], "locator": hop["context_locator"],
            }


def _excerpt(text, matched):
    text = plain(text)
    positions = [text.casefold().find(term) for term in matched]
    first = min((position for position in positions if position >= 0), default=0)
    start = max(0, first - 45)
    return text[start:start + 190]


def relevance(question, candidate_ids, work_index, paths_by_target):
    """Return source-linked matches. Distinct query terms only count once per work."""
    query = _terms(question)
    if not query:
        return {}
    documents = {}
    frequencies = Counter()
    for work_id in candidate_ids:
        work = work_index.get(work_id)
        if not work:
            continue
        matches = []
        strengths = {}
        for field, strength, text, source in _fields(work, paths_by_target.get(work_id, ())):
            terms = sorted(query & _terms(text))
            if not terms:
                continue
            matches.append({"field": field, "terms": terms, "path": source["path"],
                            "locator": source["locator"], "excerpt": _excerpt(text, terms)})
            for term in terms:
                strengths[term] = max(strength, strengths.get(term, 0))
        documents[work_id] = (strengths, matches)
        frequencies.update(strengths.keys())
    if not frequencies:
        return {}
    # Terms absent from the whole retained graph are shown as unmatched rather
    # than depressing all scores unpredictably.
    weights = {term: 1.0 + math.log((len(documents) + 1) / (count + 1))
               for term, count in frequencies.items()}
    total = sum(weights.values())
    return {work_id: {"score": round(sum(weights[term] * strength for term, strength in sorted(strengths.items()))
                                     / total, 4),
                      "matched_terms": sorted(strengths), "missing_terms": sorted(query - strengths.keys()),
                      "evidence": matches[:4]}
            for work_id, (strengths, matches) in documents.items()}
