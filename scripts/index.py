"""Deterministic lexical index and sentence ranking.

No model and no network are used.  The index keeps every passage tied to a
block and every sentence tied to an exact character span, so an answer can be
validated character by character against the source file.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Any

from common import (
    STOP_WORDS,
    clamp,
    collapse_ws,
    content_terms,
    normalize_for_hash,
    split_paragraphs,
    split_sentences,
    term_coverage,
    tokenize,
    truncate,
)

SYNONYMS = {
    "sample": ("participant", "participants", "subject", "subjects", "n", "样本", "受试者", "例数"),
    "size": ("number", "count", "数量", "例数"),
    "method": ("methods", "procedure", "protocol", "approach", "design", "方法", "流程", "设计"),
    "result": ("results", "finding", "findings", "outcome", "outcomes", "observed", "结果", "发现"),
    "conclusion": ("conclusions", "summary", "implication", "结论", "总结"),
    "author": ("authors", "creator", "written", "prepared", "作者", "撰写"),
    "year": ("date", "published", "publication", "年份", "发表"),
    "version": ("versions", "revision", "revisions", "draft", "final", "supersede",
                "supersedes", "版本", "修订", "终稿", "取代"),
    "current": ("latest", "active", "newest", "最新", "当前", "现行"),
    "permission": ("access", "restricted", "embargo", "confidential", "private",
                   "权限", "受限", "保密", "访问"),
    "duplicate": ("duplicates", "copy", "copies", "identical", "sha256", "重复", "副本"),
    "difference": ("differences", "change", "changes", "changed", "diff", "compare",
                   "差异", "变化", "区别"),
    "missing": ("absent", "not found", "gap", "gaps", "缺少", "缺失", "没有"),
    "data": ("dataset", "datasets", "measurement", "measurements", "数据", "数据集"),
    "instrument": ("device", "equipment", "model", "仪器", "设备", "型号"),
    "project": ("study", "grant", "funding", "项目", "课题", "基金"),
    "limitation": ("limitations", "caveat", "weakness", "局限", "不足"),
    "doi": ("identifier", "数字对象标识",),
    "file": ("files", "document", "documents", "文件", "文档"),
    "directory": ("folder", "folders", "path", "目录", "文件夹", "路径"),
}

ZH_EN = {
    "样本": "sample", "样本量": "sample size", "方法": "method", "结果": "result",
    "结论": "conclusion", "作者": "author", "年份": "year", "版本": "version",
    "最新": "current", "权限": "permission", "重复": "duplicate", "差异": "difference",
    "缺失": "missing", "数据": "data", "仪器": "instrument", "项目": "project",
    "局限": "limitation", "文件": "file", "目录": "directory", "摘要": "abstract",
    "引言": "introduction", "讨论": "discussion", "参考文献": "references",
}


def expand_terms(question: str) -> tuple[list[str], list[str]]:
    base = content_terms(question)
    expanded = list(base)
    for term in base:
        for key, values in SYNONYMS.items():
            if term == key or term in values:
                expanded.extend([key, *values])
        for zh, en in ZH_EN.items():
            if zh in question and en not in expanded:
                expanded.append(en)
            if en == term and zh not in expanded:
                expanded.append(zh)
    # Stable, bounded expansion.
    output = []
    for term in expanded:
        if term and term not in output and len(output) < 24:
            output.append(term)
    return base, output


def subqueries(question: str) -> list[dict]:
    base, expanded = expand_terms(question)
    queries = [{"kind": "original", "query": question, "terms": base}]
    if expanded != base:
        queries.append({"kind": "expanded", "query": " ".join(expanded), "terms": expanded})
    # A compact keyword query avoids function-word noise in long questions.
    if base:
        queries.append({"kind": "keywords", "query": " ".join(base[:12]), "terms": base[:12]})
    # Quoted phrases are strong signals when present.
    quoted = re.findall(r"[\"“”'‘’]([^\"“”'‘’]{2,80})[\"“”'‘’]", question)
    for phrase in quoted[:3]:
        queries.append({"kind": "quoted", "query": phrase, "terms": content_terms(phrase)})
    return queries


class SearchIndex:
    def __init__(self, documents: list[dict]):
        self.documents = documents
        self.docs = {doc["doc_id"]: doc for doc in documents}
        self.passages: list[dict] = []
        self.sentences: list[dict] = []
        self.df: Counter = Counter()
        self.avgdl = 1.0
        self._build()

    # ------------------------------------------------------------------

    def _build(self) -> None:
        for doc in self.documents:
            blocks = doc.get("blocks") or []
            if not blocks and doc.get("text"):
                blocks = [
                    {"block_id": f"{doc['doc_id']}-B{index:04d}", "text": paragraph["text"],
                     "locator": {"line_start": paragraph.get("line_start"),
                                 "line_end": paragraph.get("line_end")},
                     "section": "", "kind": "paragraph"}
                    for index, paragraph in enumerate(split_paragraphs(doc["text"]), start=1)
                ]
            for block in blocks:
                text = block.get("text", "")
                if not text:
                    continue
                chunks = self._chunk(text)
                for chunk_text, offset in chunks:
                    passage_id = f"P{len(self.passages) + 1:05d}"
                    metadata_text = " ".join([
                        doc.get("title", ""),
                        (doc.get("metadata_flat") or {}).get("title", "") if isinstance(
                            (doc.get("metadata_flat") or {}).get("title", ""), str) else "",
                        block.get("section", ""),
                        doc.get("name", ""),
                        doc.get("path", ""),
                        " ".join(str(value) for key, value in (doc.get("metadata_flat") or {}).items()
                                 if key in ("tags", "keywords", "project", "method", "data_type")),
                    ])
                    search_text = f"{metadata_text} {chunk_text}"
                    tokens = tokenize(search_text)
                    tf = Counter(tokens)
                    passage = {
                        "passage_id": passage_id,
                        "doc_id": doc["doc_id"],
                        "path": doc["path"],
                        "block_id": block.get("block_id"),
                        "text": chunk_text,
                        "search_text": search_text,
                        "tokens": tokens,
                        "tf": tf,
                        "length": max(1, len(tokens)),
                        "section": block.get("section", ""),
                        "kind": block.get("kind", "paragraph"),
                        "locator": dict(block.get("locator") or {}),
                        "char_offset_in_block": offset,
                        "role": doc.get("role", "document"),
                        "version": doc.get("version"),
                        "is_current": doc.get("is_current"),
                        "duplicate_of": doc.get("duplicate_of"),
                        "chain_id": doc.get("chain_id"),
                        "ocr": bool(block.get("ocr")),
                        "doc_title": doc.get("title", ""),
                    }
                    self.passages.append(passage)
                    for term in set(tokens):
                        self.df[term] += 1
                    for sentence_index, sentence in enumerate(split_sentences(chunk_text), start=1):
                        self.sentences.append({
                            "sentence_id": f"S{len(self.sentences) + 1:05d}",
                            "passage_id": passage_id,
                            "doc_id": doc["doc_id"],
                            "text": sentence["text"],
                            "start": sentence["start"] + offset,
                            "end": sentence["end"] + offset,
                            "sentence_index": sentence_index,
                        })
        self.avgdl = (sum(passage["length"] for passage in self.passages) /
                      max(1, len(self.passages)))
        self.idf = {
            term: math.log(1 + (len(self.passages) - count + 0.5) / (count + 0.5))
            for term, count in self.df.items()
        }
        self.passage_by_id = {passage["passage_id"]: passage for passage in self.passages}
        self.sentences_by_passage: dict[str, list[dict]] = defaultdict(list)
        for sentence in self.sentences:
            self.sentences_by_passage[sentence["passage_id"]].append(sentence)

    @staticmethod
    def _chunk(text: str, size: int = 900, overlap: int = 120) -> list[tuple[str, int]]:
        if len(text) <= size:
            return [(text, 0)]
        output = []
        start = 0
        while start < len(text):
            end = min(len(text), start + size)
            if end < len(text):
                # Prefer a sentence/paragraph boundary near the end.
                window = text[start:end]
                cut = max(window.rfind("。"), window.rfind("."), window.rfind("\n"))
                if cut > size // 2:
                    end = start + cut + 1
            output.append((text[start:end], start))
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
        return output

    # ------------------------------------------------------------------

    def search(self, query: str, top_k: int = 12, *, doc_ids: set[str] | None = None,
               current_only: bool = False, include_duplicates: bool = False,
               role: str | None = None, sheet_names: set[str] | None = None) -> list[dict]:
        terms = [term for term in tokenize(query) if term not in STOP_WORDS]
        if not terms:
            return []
        query_tf = Counter(terms)
        scored = []
        for passage in self.passages:
            if sheet_names and str((passage.get("locator") or {}).get("sheet","")).casefold() not in sheet_names:
                continue
            if doc_ids and passage["doc_id"] not in doc_ids:
                continue
            if current_only and passage.get("is_current") is False:
                continue
            if not include_duplicates and passage.get("duplicate_of"):
                continue
            if role and passage.get("role") != role:
                continue
            score = 0.0
            for term, qtf in query_tf.items():
                tf = passage["tf"].get(term, 0)
                if not tf:
                    continue
                idf = self.idf.get(term, 0.0)
                denom = tf + 1.5 * (1 - 0.75 + 0.75 * passage["length"] / max(1e-9, self.avgdl))
                score += idf * (tf * 2.5) / denom * min(2.0, qtf)
            if not score:
                continue
            normalized_query = collapse_ws(query).casefold()
            normalized_text = passage["text"].casefold()
            if len(normalized_query) >= 3 and normalized_query in normalized_text:
                score += 4.0
            title = str(passage.get("doc_title") or "").casefold()
            if any(term in title for term in query_tf):
                score += 1.2
            if passage.get("role") == "admin":
                score *= 0.85
            if passage.get("ocr"):
                score *= 0.92
            scored.append((score, passage))
        scored.sort(key=lambda item: (-item[0], item[1]["doc_id"], item[1]["passage_id"]))
        output = []
        for score, passage in scored[:top_k]:
            item = dict(passage)
            item["score"] = round(score, 4)
            output.append(item)
        return output

    def rank_sentences(self, query: str, passages: list[dict], top_k: int = 8) -> list[dict]:
        base, expanded = expand_terms(query)
        terms = set(expanded) | set(base)
        wants_number = bool(re.search(r"(?i)\b(how many|number|count|sample size|n\s*=|"
                                      r"percent|percentage|rate|多少|数量|样本量|比例)\b", query))
        wants_version = bool(re.search(r"(?i)version|revision|draft|final|current|latest|"
                                       r"版本|修订|终稿|最新|现行", query))
        candidates = []
        for passage in passages:
            for sentence in self.sentences_by_passage.get(passage["passage_id"], []):
                text = sentence["text"]
                # A sentence inherits the section heading's terms: a method
                # sentence under "Methods" is relevant to a question that says
                # "method" even when the sentence itself does not repeat it.
                context_terms = set(tokenize(passage.get("section", "")))
                sentence_terms = set(tokenize(text)) | context_terms
                # Base question terms carry most of the weight; synonym
                # expansion helps recall but must not drown the key terms.
                coverage = (0.75 * term_coverage(base, sentence_terms)
                            + 0.25 * term_coverage(terms, sentence_terms))
                phrase = 1.0 if collapse_ws(query).casefold() in text.casefold() else 0.0
                number_bonus = 0.0
                if wants_number and re.search(r"\d", text):
                    number_bonus = 0.6
                version_bonus = 0.0
                if wants_version and re.search(r"(?i)v\d|version|revision|final|current|latest|"
                                               r"版本|修订|终稿|最新", text):
                    version_bonus = 0.5
                length_penalty = 0.15 if len(text) > 600 else 0.0
                score = (3.2 * coverage + 1.8 * phrase + number_bonus + version_bonus
                         - length_penalty + 0.12 * min(2.0, passage.get("score", 0) / 8.0))
                if score <= 0.05:
                    continue
                candidates.append({
                    "sentence_id": sentence["sentence_id"],
                    "passage_id": passage["passage_id"],
                    "doc_id": passage["doc_id"],
                    "path": passage["path"],
                    "text": text,
                    "start": sentence["start"],
                    "end": sentence["end"],
                    "score": round(score, 4),
                    "coverage": round(coverage, 4),
                    "passage_score": passage.get("score", 0),
                    "passage": passage,
                })
        candidates.sort(key=lambda item: (-item["score"], item["doc_id"], item["start"]))
        # De-duplicate near-identical sentences while keeping the best.
        output = []
        seen = set()
        for candidate in candidates:
            key = normalize_for_hash(candidate["text"])[:180]
            if key in seen:
                continue
            seen.add(key)
            output.append(candidate)
            if len(output) >= top_k:
                break
        return output

    def sentence_to_quote(self, sentence: dict, limit: int = 180) -> dict:
        """Return the exact source span and a short quote within it."""
        text = sentence["text"]
        quote = text
        if len(quote) > limit:
            # Prefer a clause around the first query-like content, else the head.
            cut = quote[:limit]
            for separator in ("。", "；", "，", ".", ";", ","):
                index = cut.rfind(separator)
                if index > limit // 3:
                    cut = cut[:index + 1]
                    break
            quote = cut.strip()
        return {
            "quote": quote,
            "quote_full": text,
            "char_start": sentence["start"] + max(0, text.find(quote)),
            "char_end": sentence["start"] + max(0, text.find(quote)) + len(quote),
        }

    # ------------------------------------------------------------------

    def metadata(self) -> dict:
        return {
            "documents": len(self.documents),
            "passages": len(self.passages),
            "sentences": len(self.sentences),
            "terms": len(self.df),
            "avg_passage_length": round(self.avgdl, 2),
        }

    def search_log_entry(self, query: dict, hits: list[dict], miss_reason: str | None = None) -> dict:
        return {
            "kind": query.get("kind"),
            "query": query.get("query"),
            "terms": query.get("terms", [])[:20],
            "hits": [
                {"path": hit.get("path"), "doc_id": hit.get("doc_id"),
                 "passage_id": hit.get("passage_id"), "score": hit.get("score"),
                 "section": hit.get("section"), "version": hit.get("version")}
                for hit in hits[:10]
            ],
            "hit_count": len(hits),
            "miss_reason": miss_reason,
        }


def build_index(documents: list[dict]) -> SearchIndex:
    return SearchIndex(documents)
