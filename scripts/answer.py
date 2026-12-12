"""Evidence-bound question answering.

The baseline answer is extractive on purpose: every sentence in the answer is a
real sentence from a real block, and every citation carries the exact file,
version, page/paragraph and character span.  The optional LLM pass in
``kbqa.py prepare/finalize`` can improve the prose, but it must cite the same
evidence pool and pass the same validator.

Five uncertainty levels are used exactly as required by the task:

* ``sufficient``       direct evidence, no unresolved conflict
* ``insufficient``     the library does not contain enough evidence
* ``conflicting``      two or more sources disagree; both are shown
* ``unreadable``       a relevant file has no readable text layer
* ``permission_limited`` a relevant file is access-restricted
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from common import (
    clamp,
    collapse_ws,
    confidence_from_score,
    content_terms,
    extract_numbers,
    first_nonempty,
    json_dumps,
    normalize_for_hash,
    normalize_text,
    sha256_text,
    term_coverage,
    tokenize,
    truncate,
)
from index import SearchIndex, expand_terms, subqueries

UNCERTAINTY_LEVELS = ("sufficient", "insufficient", "conflicting",
                      "unreadable", "permission_limited")

INTENT_WORDS = {
    "metadata": ("author", "authors", "year", "title", "doi", "venue", "journal", "project",
                 "instrument", "metadata", "creator", "published", "作者", "年份", "标题",
                 "元数据", "项目", "仪器", "期刊", "发表"),
    "version": ("version", "versions", "revision", "draft", "final", "current", "latest",
                "supersede", "supersedes", "updated", "change", "changed", "difference",
                "版本", "修订", "终稿", "最新", "现行", "取代", "替代", "变化", "差异"),
    "permission": ("permission", "permissions", "access", "restricted", "embargo",
                   "confidential", "private", "readable", "unreadable", "权限", "受限",
                   "保密", "访问", "可读"),
    "duplicate": ("duplicate", "duplicates", "copy", "copies", "identical", "same file",
                  "sha256", "hash", "重复", "副本", "相同", "哈希"),
    "count": ("how many", "number of", "count", "total", "多少个", "数量", "总数", "几个"),
    "boolean": ("is there", "are there", "does", "do ", "did", "whether", "is it", "are they",
                "是否", "有没有", "是否存在", "能否"),
    "comparison": ("compare", "comparison", "difference", "versus", "vs", "better", "worse",
                   "比较", "对比", "区别", "差异"),
    "summary": ("summarize", "summary", "overview", "main findings", "概括", "总结", "综述", "主要发现"),
}

FIELD_PATTERNS = {
    "authors": re.compile(r"(?i)\b(author|authors|creator|written by|prepared by|作者|撰写)\b"),
    "year": re.compile(r"(?i)\b(year|published|publication year|发表年份|年份)\b"),
    "title": re.compile(r"(?i)\b(title|document title|标题|题目)\b"),
    "doi": re.compile(r"(?i)\b(doi|digital object identifier|数字对象标识)\b"),
    "venue": re.compile(r"(?i)\b(venue|journal|conference|publisher|期刊|会议|出版社)\b"),
    "project": re.compile(r"(?i)\b(project|grant|funding|study id|项目|课题|基金)\b"),
    "instrument": re.compile(r"(?i)\b(instrument|device|equipment|model|仪器|设备|型号)\b"),
    "sample_size": re.compile(r"(?i)\b(sample size|sample_size|participants|subjects|n\s*=|"
                              r"样本量|样本数|受试者|例数)\b"),
    "method": re.compile(r"(?i)\b(method|methods|procedure|approach|design|方法|流程|设计)\b"),
    "version": re.compile(r"(?i)\b(version|revision|draft|supersede|supersedes|版本|修订|终稿|取代|替代)\b"),
    "permissions": re.compile(r"(?i)\b(permission|access|restricted|embargo|confidential|"
                              r"权限|受限|保密|访问)\b"),
    "duplicates": re.compile(r"(?i)\b(duplicate|duplicates|copy|identical|sha256|重复|副本|哈希)\b"),
    "files": re.compile(r"(?i)\b(file|files|document|documents|目录|文件|文档)\b"),
}


def detect_intent(question: str) -> str:
    text = question.casefold()
    # Explicit task families outrank incidental words such as "current" or
    # "version note" inside a permission question.
    if FIELD_PATTERNS["permissions"].search(question):
        return "permission"
    if FIELD_PATTERNS["duplicates"].search(question):
        return "duplicate"
    if re.search(r"(?i)\b(file type|file types|extension|extensions|format|formats)\b|"
                 r"文件类型|扩展名|格式", question):
        return "file_types"
    if re.search(r"(?i)\b(directory|directories|folder|folders|depth|hierarchy)\b|"
                 r"目录|文件夹|层级|深度", question):
        return "directory"
    if re.search(r"(?i)\b(which files|what files|file list|list files|inventory)\b|"
                 r"哪些文件|有哪些文件|文件清单|文件列表", question):
        return "inventory"
    if re.search(r"(?i)\b(metadata field|metadata fields|field dictionary)\b|"
                 r"元数据字段|字段字典", question):
        return "metadata_fields"
    if re.search(r"(?i)\b(how many|number of|count|total)\b|多少个|多少份|多少条|"
                 r"数量|总数|几个|几份", question):
        return "count"
    scores = {}
    for field, words in CN_FIELD_WORDS.items():
        if any(word in question for word in words):
            scores[field] = scores.get(field, 0) + 2
    for intent, words in INTENT_WORDS.items():
        scores[intent] = sum(1 for word in words if word in text)
    # A direct question about a metadata field outranks generic words.
    for field in ("permissions", "duplicates", "version", "sample_size", "method",
                  "authors", "year", "doi", "venue", "project", "instrument"):
        if FIELD_PATTERNS.get(field) and FIELD_PATTERNS[field].search(question):
            scores[field if field not in ("permissions", "duplicates") else field] = \
                scores.get(field, 0) + 2
    scores["metadata"] = scores.get("metadata", 0) + sum(
        1 for field in ("authors", "year", "title", "doi", "venue", "project", "instrument")
        if FIELD_PATTERNS[field].search(question)
    )
    best = max(scores, key=lambda key: (scores[key], key))
    if scores[best] <= 0:
        return "general"
    return best


def requested_fields(question: str) -> list[str]:
    fields = [field for field, pattern in FIELD_PATTERNS.items() if pattern.search(question)]
    for field, words in CN_FIELD_WORDS.items():
        if field not in fields and any(word in question for word in words):
            fields.append(field)
    return fields


def _is_abstention(text: str) -> bool:
    return bool(re.search(r"(?i)没有找到|未找到|没有依据|证据不足|无法回答|not found|"
                          r"insufficient|no evidence|cannot answer|无法确定", text))


class EvidencePool:
    def __init__(self, documents: list[dict], library: dict):
        self.documents = {doc["doc_id"]: doc for doc in documents}
        self.library = library
        self.records: list[dict] = []
        self.by_id: dict[str, dict] = {}
        self.claim_counter = 0

    def new_claim_id(self) -> str:
        self.claim_counter += 1
        return f"C{self.claim_counter:04d}"

    def add_text(self, doc: dict, sentence: dict, passage: dict, claim_id: str | None = None,
                 support: str = "direct", confidence: float | None = None,
                 question_id: str = "") -> dict:
        quote_info = _quote_info(sentence, passage)
        evidence_id = f"E{len(self.records) + 1:04d}"
        block_locator = dict(passage.get("locator") or {})
        locator = dict(block_locator)
        base_char = int(block_locator.get("char_start") or 0) + int(passage.get("char_offset_in_block") or 0)
        locator["char_start"] = base_char + int(quote_info.get("char_start", sentence.get("start", 0)))
        locator["char_end"] = base_char + int(quote_info.get("char_end", sentence.get("end", 0)))
        locator["sentence_start_in_block"] = int(sentence.get("start", 0))
        locator["sentence_end_in_block"] = int(sentence.get("end", 0))
        locator["section"] = passage.get("section") or locator.get("section") or ""
        if "page" not in locator and doc.get("pages") == 1:
            locator["page"] = 1
        record = {
            "evidence_id": evidence_id,
            "claim_ids": [claim_id] if claim_id else [],
            "question_id": question_id,
            "doc_id": doc["doc_id"],
            "path": doc["path"],
            "version": doc.get("version"),
            "chain_id": doc.get("chain_id"),
            "is_current": doc.get("is_current"),
            "source_type": "document_text" if doc.get("role") != "admin" else "admin_note",
            "source": doc.get("source", "filesystem_scan"),
            "locator": locator,
            "quote": quote_info["quote"],
            "quote_full": quote_info["quote_full"],
            "text_sha256": sha256_text(quote_info["quote_full"]),
            "doc_sha256": doc.get("sha256"),
            "support": support,
            "confidence": round(clamp(confidence if confidence is not None
                                      else 0.55 + 0.4 * min(1.0, sentence.get("coverage", 0))), 3),
            "ocr": bool(passage.get("ocr")),
        }
        self.records.append(record)
        self.by_id[evidence_id] = record
        return record

    def add_quote(self, doc: dict, text: str, *, question_id: str = "",
                  claim_id: str | None = None) -> dict | None:
        """Add an exact document span found by string search.

        Used for version-difference snippets, which are computed by diffing two
        documents rather than by the retrieval index.
        """
        target = (text or "").rstrip("…").strip()
        if not target:
            return None
        candidates = [target]
        if len(target) > 80:
            candidates.append(target[:80].strip())
        for block in doc.get("blocks", []):
            block_text = block.get("text", "")
            for candidate in candidates:
                if candidate and candidate in block_text:
                    start = block_text.find(candidate)
                    sentence = {"text": candidate, "start": start,
                                "end": start + len(candidate), "coverage": 1.0}
                    passage = {
                        "locator": dict(block.get("locator") or {}),
                        "char_offset_in_block": 0,
                        "section": block.get("section", ""),
                        "ocr": bool(block.get("ocr")),
                        "score": 0,
                    }
                    return self.add_text(doc, sentence, passage, claim_id=claim_id,
                                         question_id=question_id, confidence=0.85)
        full = doc.get("text", "")
        if target in full:
            start = full.find(target)
            return self.add_structured(
                path=doc["path"], source_type="document_text", value=target,
                locator={"char_start": start, "char_end": start + len(target)},
                quote=target, doc_id=doc["doc_id"], question_id=question_id,
                claim_id=claim_id, confidence=0.8,
            )
        return None

    def add_structured(self, *, path: str, source_type: str, value: Any, locator: dict | None = None,
                       quote: str | None = None, doc_id: str | None = None,
                       version: str | None = None, support: str = "direct",
                       confidence: float = 0.9, question_id: str = "",
                       claim_id: str | None = None, extra: dict | None = None) -> dict:
        evidence_id = f"E{len(self.records) + 1:04d}"
        doc = self.documents.get(doc_id or "")
        record = {
            "evidence_id": evidence_id,
            "claim_ids": [claim_id] if claim_id else [],
            "question_id": question_id,
            "doc_id": doc_id,
            "path": path,
            "version": version or (doc.get("version") if doc else None),
            "chain_id": doc.get("chain_id") if doc else None,
            "is_current": doc.get("is_current") if doc else None,
            "source_type": source_type,
            "source": (doc.get("source") if doc else "case_manifest"),
            "locator": locator or {},
            "quote": quote if quote is not None else str(value),
            "quote_full": quote if quote is not None else str(value),
            "value": value,
            "text_sha256": sha256_text(str(value)),
            "doc_sha256": doc.get("sha256") if doc else None,
            "support": support,
            "confidence": round(clamp(confidence), 3),
            "ocr": False,
        }
        if extra:
            record.update(extra)
        self.records.append(record)
        self.by_id[evidence_id] = record
        return record

    def add_hash(self, doc: dict, *, question_id: str = "", claim_id: str | None = None) -> dict:
        return self.add_structured(
            path=doc["path"], source_type="computed_hash", value=doc.get("sha256"),
            locator={"sha256": doc.get("sha256"), "size": doc.get("size")},
            quote=doc.get("sha256") or "", doc_id=doc["doc_id"],
            confidence=0.99, question_id=question_id, claim_id=claim_id,
            extra={"hash_algorithm": "sha256"},
        )

    def add_filename(self, doc: dict, *, question_id: str = "", claim_id: str | None = None) -> dict:
        return self.add_structured(
            path=doc["path"], source_type="filename", value=doc["name"],
            locator={"filename": doc["name"]}, quote=doc["name"],
            doc_id=doc["doc_id"], confidence=0.55, question_id=question_id, claim_id=claim_id,
        )

    def add_manifest(self, path: str = "case.json", pointer: str = "", value: Any = None,
                     *, question_id: str = "", claim_id: str | None = None,
                     confidence: float = 0.95) -> dict:
        return self.add_structured(
            path=path, source_type="case_manifest", value=value,
            locator={"json_pointer": pointer}, quote=f"{pointer}: {value}",
            question_id=question_id, claim_id=claim_id, confidence=confidence,
        )


def _quote_info(sentence: dict, passage: dict) -> dict:
    text = sentence.get("text", "")
    quote = text
    if len(quote) > 180:
        cut = quote[:180]
        for separator in ("。", "；", "，", ".", ";", ","):
            index = cut.rfind(separator)
            if index > 60:
                cut = cut[:index + 1]
                break
        quote = cut.strip()
    start = int(sentence.get("start", 0))
    offset = max(0, text.find(quote))
    return {
        "quote": quote,
        "quote_full": text,
        "char_start": start + offset,
        "char_end": start + offset + len(quote),
    }


# Generic title words do not identify a particular document.
_GENERIC_DOC_WORDS = frozenset(
    "project study report data current final version draft paper document research "
    "method methods library file files result results sample samples size note notes "
    "deep hidden".split()
)

CN_FIELD_WORDS = {
    "authors": ("作者", "撰写人"),
    "year": ("年份", "发表年", "哪一年"),
    "title": ("标题", "题目"),
    "doi": ("数字对象标识",),
    "venue": ("期刊", "会议", "出版社"),
    "project": ("项目", "课题", "基金"),
    "instrument": ("仪器", "设备", "型号"),
    "sample_size": ("样本量", "样本数", "受试者", "例数"),
    "method": ("方法", "流程", "设计"),
    "version": ("版本", "修订", "终稿"),
    "permissions": ("权限", "受限", "保密", "访问"),
    "duplicates": ("重复", "副本", "哈希"),
}


def _identifier_tokens(text: str) -> set[str]:
    return {token for token in tokenize(text)
            if ((len(token) >= 4) if not re.search(r"[\u3400-\u9fff]", token)
                else (len(token) >= 2)) and token not in _GENERIC_DOC_WORDS}


def _doc_matches_question(doc: dict, question: str) -> bool:
    text = question.casefold()
    name = doc.get("name", "").casefold()
    stem = Path(name).stem.casefold()
    title = str(doc.get("title") or "").casefold()
    if name and name in text and "/" not in text:
        return True
    if stem and len(stem) >= 4 and stem in text and "/" not in text:
        return True
    if title and len(title) >= 6 and title in text:
        return True
    normalized_path = str(doc.get("path") or "").replace("\\", "/").casefold()
    if normalized_path:
        if normalized_path in text:
            return True
        if "/" in text:
            # Match a path suffix, not every file with the same basename.
            path_token = re.search(r"[\w.-]+(?:/[\w.-]+)+", text)
            if path_token and normalized_path.endswith("/" + path_token.group(0)):
                return True
        elif normalized_path.rsplit("/", 1)[-1] in text:
            return True
    question_tokens = _identifier_tokens(question)
    # A CSV header is not a title; do not let columns such as "authors" or
    # "method" make a table look like the document a question is about.
    if "|" not in title and len(title) <= 90:
        title_tokens = _identifier_tokens(title)
        if question_tokens & title_tokens:
            return True
    stem_tokens = _identifier_tokens(stem)
    if question_tokens & stem_tokens:
        return True
    for alias in doc.get("aliases") or []:
        if len(alias) >= 3 and alias.casefold() in text:
            return True
    return False


def mentioned_doc_ids(question: str, documents: list[dict]) -> set[str]:
    return {doc["doc_id"] for doc in documents if _doc_matches_question(doc, question)}


def mentioned_versions(question: str) -> list[str]:
    values = re.findall(r"(?i)\bv(?:er(?:sion)?)?\s*(\d{1,3})\b", question)
    values += re.findall(r"第([一二三四五六七八九十百零〇\d]{1,3})版", question)
    if re.search(r"(?i)\b(final|latest|current|最新|现行|终稿|定稿)\b", question):
        values.append("final")
    return values


def _filter_passages(passages: list[dict], question: str, documents: list[dict],
                     intent: str) -> tuple[list[dict], list[dict]]:
    doc_ids = mentioned_doc_ids(question, documents)
    explicit_doc = bool(re.search(
        r"(?i)\bin (this|the|that) (file|document|protocol|paper|report)\b|"
        r"根据(这份|该|本)(文件|资料|文档|方案|报告)|该文件|本文件|"
        r"[\w.-]+/[\w.-]+|\.(?:md|txt|pdf|csv|tsv|docx|xlsx|pptx)\b", question))
    versions = mentioned_versions(question)
    requested_years = re.findall(r"\b(19\d{2}|20\d{2})\b", question)
    wants_versions = intent in ("version", "comparison") or bool(
        re.search(r"(?i)change|difference|compare|版本|修订|差异|变化", question))
    selected = []
    historical = []
    for passage in passages:
        doc = next((item for item in documents if item["doc_id"] == passage["doc_id"]), None)
        if not doc:
            continue
        if explicit_doc and doc_ids and doc["doc_id"] not in doc_ids:
            # Keep a different version of an explicitly mentioned document if
            # it is part of the version question; otherwise filter it out.
            if not (wants_versions and doc.get("chain_id") and any(
                    other.get("chain_id") == doc.get("chain_id") and other["doc_id"] in doc_ids
                    for other in documents)):
                continue
        if versions:
            label = str(doc.get("version_label") or doc.get("version") or "").casefold()
            if not any(value.casefold() in label or label in value.casefold() for value in versions):
                if not (("final" in [item.casefold() for item in versions])
                        and doc.get("is_current")):
                    continue
        if passage.get("duplicate_of") and intent != "duplicate":
            continue
        if doc.get("role") == "admin" and intent not in ("version", "permission",
                                                         "duplicate", "metadata", "count"):
            # Administrative notes are evidence for version/permission
            # questions, not for substantive scientific answers.
            continue
        if not wants_versions and doc.get("is_current") is False:
            # A question that names a year/version explicitly must keep that
            # version as evidence; otherwise the old version is still retained
            # for conflict detection, but not used as the current answer.
            labels = " ".join(str(value) for value in (
                doc.get("version_label"), doc.get("version"), doc.get("name"),
                (doc.get("metadata_flat") or {}).get("year"),
            ) if value)
            if requested_years and any(year in labels for year in requested_years):
                selected.append(passage)
            else:
                historical.append(passage)
            continue
        selected.append(passage)
    # Tables are useful for explicit data questions, but a stray CSV row should
    # not outrank prose evidence for a general question.
    data_question = bool(re.search(
        r"(?i)data|dataset|table|spreadsheet|csv|xlsx|value|row|column|"
        r"数据|表格|数值|行|列", question))
    if intent not in ("count", "metadata", "version", "permission", "duplicate") and not data_question:
        non_tabular = []
        for passage in selected:
            doc = next((item for item in documents if item["doc_id"] == passage["doc_id"]), None)
            if doc and doc.get("ext") not in (".csv", ".tsv", ".xlsx", ".xls"):
                non_tabular.append(passage)
        if non_tabular:
            selected = non_tabular
            historical = [item for item in historical
                          if item.get("doc_id") not in {p["doc_id"] for p in non_tabular}]
    return selected, historical


def _select_sentences(question: str, index: SearchIndex, passages: list[dict],
                      documents: list[dict], max_evidence: int = 5) -> tuple[list[dict], list[dict]]:
    ranked = index.rank_sentences(question, passages, top_k=16)
    selected = []
    per_doc: dict[str, int] = defaultdict(int)
    seen = set()
    data_question = bool(re.search(
        r"(?i)data|dataset|table|spreadsheet|csv|xlsx|value|row|column|"
        r"数据|表格|数值|行|列", question))
    min_coverage = 0.40 if data_question else 0.15
    entity_tokens = set(re.findall(r"\b[A-Za-z]{1,4}\d{2,}\b|\b\d{4,}\b", question))
    for candidate in ranked:
        key = normalize_for_hash(candidate["text"])[:160]
        if key in seen:
            continue
        if per_doc[candidate["doc_id"]] >= 2:
            continue
        # Require a minimal query-term overlap; a single incidental word is not
        # enough to support a claim.
        table_like = (str(candidate["passage"].get("kind") or "").startswith("table")
                      or Path(candidate["path"]).suffix.lower() in (".csv", ".tsv", ".xlsx", ".xls"))
        if not data_question and table_like:
            continue
        if data_question and entity_tokens and not any(
                token.casefold() in candidate["text"].casefold() for token in entity_tokens):
            continue
        if data_question and candidate.get("coverage", 0) < min_coverage:
            continue
        if candidate.get("coverage", 0) < min_coverage and candidate.get("score", 0) < 0.45:
            continue
        if len(candidate["text"]) < 40 and not re.search(r"\d", candidate["text"]) and not re.search(
                r"(?i)title|name|who|what is|作者|标题|名称", question):
            continue
        if candidate.get("passage", {}).get("kind") == "heading" and not re.search(
                r"(?i)section|heading|chapter|章节|标题", question):
            # A heading is a locator, not a factual sentence.
            continue
        if re.search(r"(?i)(p[\s-]*value|p\s*[=<>]|percent|percentage|rate|sample size|"
                     r"n\s*=|how many|number of|数量|比例|样本量|多少)", question):
            if not re.search(r"\d", candidate["text"]):
                continue
        seen.add(key)
        selected.append(candidate)
        per_doc[candidate["doc_id"]] += 1
        if len(selected) >= max_evidence:
            break
    return selected, ranked


def _coverage(library: dict, documents: list[dict], question: str) -> dict:
    files = library.get("files", [])
    paths = [doc["path"] for doc in documents]
    return {
        "files_searched": len(documents),
        "file_paths": paths,
        "files_in_scope": len([record for record in files
                               if record.get("role") in ("document", "admin")]),
        "excluded_duplicates": [record["path"] for record in files
                                if record.get("duplicate_of")],
        "unreadable": [record["path"] for record in files
                       if (not record.get("readable")
                           or record.get("text_status") in ("no_text_layer", "denied"))],
        "restricted": [entry["path"] for entry in library.get("permissions", [])
                       if entry.get("restricted")],
        "version_chains": [chain["chain_id"] for chain in library.get("version_chains", [])],
        "question_terms": content_terms(question)[:12],
    }


def _missing_terms(question: str, index: SearchIndex) -> list[str]:
    terms = content_terms(question)
    missing = []
    for term in terms:
        if term in index.df:
            continue
        # A path/filename term matches a longer indexed path token.
        if "/" in term and any(key.endswith("/" + term) or key == term for key in index.df):
            continue
        # A Chinese character may be indexed through a bigram.
        if any(term in key for key in index.df if len(term) == 1):
            continue
        missing.append(term)
    return missing[:12]


def _relevant_unreadable(question: str, library: dict, documents: list[dict]) -> list[dict]:
    text = question.casefold()
    output = []
    for record in library.get("files", []):
        if record.get("readable") is not False and record.get("text_status") not in (
                "no_text_layer", "denied"):
            continue
        name = Path(record.get("path", "")).name.casefold()
        if name and (name in text or Path(name).stem.casefold() in text):
            output.append(record)
    return output


def _relevant_restricted(question: str, library: dict) -> list[dict]:
    text = question.casefold()
    output = []
    for entry in library.get("permissions", []):
        if not entry.get("restricted"):
            continue
        name = Path(entry.get("path", "")).name.casefold()
        if name and (name in text or Path(name).stem.casefold() in text):
            output.append(entry)
    return output


def _claim_from_sentence(pool: EvidencePool, doc: dict, sentence: dict, passage: dict,
                         question_id: str, confidence: float | None = None) -> dict:
    claim_id = pool.new_claim_id()
    evidence = pool.add_text(doc, sentence, passage, claim_id=claim_id,
                             confidence=confidence, question_id=question_id)
    return {
        "claim_id": claim_id,
        "question_id": question_id,
        "text": sentence["text"],
        "evidence_ids": [evidence["evidence_id"]],
        "support": "direct",
        "confidence": evidence["confidence"],
    }


def _claim_markers(claim: dict, pool: EvidencePool) -> str:
    markers = "".join(f"[{evidence_id}]" for evidence_id in claim["evidence_ids"])
    versions = []
    for evidence_id in claim["evidence_ids"]:
        record = pool.by_id.get(evidence_id) or {}
        version = record.get("version")
        if version and str(version) not in claim.get("text", ""):
            versions.append(str(version))
    suffix = f"（版本：{' / '.join(dict.fromkeys(versions))}）" if versions else ""
    return markers + suffix


def _compose_answer(claims: list[dict], pool: EvidencePool, *, prefix: str = "") -> str:
    parts = [f"{claim['text']}{_claim_markers(claim, pool)}" for claim in claims]
    body = "；\n".join(parts)
    return (prefix + body) if prefix else body


def _abstain(question: dict, library: dict, documents: list[dict], index: SearchIndex,
             reason: str, *, unreadable: list[dict] | None = None,
             restricted: list[dict] | None = None) -> dict:
    qid = question["question_id"]
    coverage = _coverage(library, documents, question["question"])
    missing = _missing_terms(question["question"], index)
    level = "insufficient"
    details = []
    if restricted:
        level = "permission_limited"
        details = [entry["path"] for entry in restricted]
    elif unreadable:
        level = "unreadable"
        details = [entry["path"] for entry in unreadable]
    missing_evidence = []
    if missing:
        missing_evidence.append({
            "kind": "terms_not_found",
            "terms": missing,
            "detail": "这些词在已索引文本中没有出现；可能是资料未覆盖，也可能是术语不同",
        })
    if unreadable:
        missing_evidence.append({
            "kind": "unreadable_files",
            "paths": [record["path"] for record in unreadable],
            "detail": "相关文件无可读文本层或读取失败",
        })
    if restricted:
        missing_evidence.append({
            "kind": "permission_limited",
            "paths": [entry["path"] for entry in restricted],
            "detail": "相关文件被权限策略限制",
        })
    missing_evidence.append({
        "kind": "scope",
        "detail": f"本次只检索了 {coverage['files_searched']} 个可读文件；"
                  f"{len(coverage['unreadable'])} 个文件不可读",
    })
    answer = (f"在本次检索范围内没有找到能支持该问题的依据。已检索 "
              f"{coverage['files_searched']} 个可读文件。")
    if missing:
        answer += f"未命中的关键词：{', '.join(missing)}。"
    if unreadable:
        answer += f"相关文件不可读：{', '.join(record['path'] for record in unreadable)}。"
    if restricted:
        answer += f"相关文件权限受限：{', '.join(entry['path'] for entry in restricted)}。"
    answer += "这不等于该说法不成立；需要补充相应文件、可读文本或访问权限后才能判断。"
    return {
        "question_id": qid,
        "question": question["question"],
        "intent": reason,
        "answer": answer,
        "answer_short": "本次知识库中没有找到足够依据。",
        "claims": [],
        "citations": [],
        "evidence": [],
        "uncertainty": {
            "level": level,
            "score": 0.0,
            "reasons": [reason] + ([f"unreadable:{len(unreadable)}"] if unreadable else [])
            + ([f"restricted:{len(restricted)}"] if restricted else []),
            "missing": missing_evidence,
            "next_steps": [
                "补充与问题直接相关的文件或章节",
                "若相关文件无文本层，提供 OCR 文本或可读版本",
                "若权限受限，请资料所有者授权后再检索",
            ],
        },
        "conflicts": [],
        "coverage": coverage,
        "abstained": True,
        "historical_evidence": [],
    }


def _answer_library(question: dict, library: dict, documents: list[dict],
                    pool: EvidencePool) -> dict | None:
    qid = question["question_id"]
    text = question["question"]
    intent = detect_intent(text)
    six = library.get("six_dimensions") or {}
    claim_text = ""
    value = None
    section = intent
    if intent == "file_types":
        counts = (six.get("file_types") or {}).get("counts") or {}
        value = counts
        claim_text = "库内文件类型：" + "；".join(f"{key}={count}"
                                                    for key, count in sorted(counts.items()))
    elif intent == "directory":
        hierarchy = six.get("directory_hierarchy") or {}
        value = hierarchy
        claim_text = (f"目录数={hierarchy.get('directories')}；"
                      f"最大深度={hierarchy.get('max_depth')}；"
                      f"空目录={len(hierarchy.get('empty_dirs') or [])}")
    elif intent == "metadata_fields":
        fields = six.get("metadata_fields") or {}
        value = fields
        filled = {key: item for key, item in (fields.get("fields") or {}).items()
                  if item.get("filled")}
        claim_text = "已填充元数据字段：" + "；".join(
            f"{key}={item.get('filled')}/{item.get('total')}"
            for key, item in sorted(filled.items())) or "没有已填充字段"
    elif intent == "inventory":
        files = [record for record in library.get("files", [])
                 if record.get("role") in ("document", "admin")]
        value = [{"file": record.get("path"), "role": record.get("role"),
                  "readable": record.get("readable"),
                  "text_status": record.get("text_status")}
                 for record in files]
        claim_text = f"库内共 {len(files)} 个文件：" + "；".join(
            record.get("path") or "" for record in files[:20])
    else:
        return None
    evidence = pool.add_structured(
        path="manifest.json", source_type="generated_manifest", value=value,
        locator={"section": section}, quote=claim_text,
        question_id=qid, confidence=0.95,
    )
    claim_id = pool.new_claim_id()
    evidence["claim_ids"].append(claim_id)
    claim = {
        "claim_id": claim_id,
        "question_id": qid,
        "text": claim_text,
        "evidence_ids": [evidence["evidence_id"]],
        "support": "direct",
        "confidence": 0.95,
    }
    return {
        "question_id": qid,
        "question": text,
        "intent": intent,
        "answer": f"{claim_text}[{evidence['evidence_id']}]",
        "answer_short": claim_text,
        "claims": [claim],
        "citations": [evidence["evidence_id"]],
        "evidence": [evidence],
        "uncertainty": {"level": "sufficient", "score": 0.95, "reasons": [],
                        "missing": [], "next_steps": []},
        "conflicts": [],
        "coverage": _coverage(library, documents, text),
        "abstained": False,
        "historical_evidence": [],
        "search_log": [{"kind": "inventory_lookup", "query": text,
                        "hit_count": 1, "miss_reason": None}],
    }


def _answer_metadata(question: dict, library: dict, documents: list[dict],
                     pool: EvidencePool) -> dict | None:
    qid = question["question_id"]
    fields = [field for field in requested_fields(question["question"])
              if field not in ("permissions", "duplicates", "files", "version")]
    if not fields:
        return None
    doc_ids = mentioned_doc_ids(question["question"], documents)
    docs = [doc for doc in documents if not doc_ids or doc["doc_id"] in doc_ids]
    if not docs:
        return None
    # A question that names v2/version 2 must not pull v1 or an unversioned
    # lookalike into the metadata answer.
    requested_versions = mentioned_versions(question["question"])
    if requested_versions:
        filtered = []
        for doc in docs:
            labels = " ".join(str(value) for value in (
                doc.get("version_label"), doc.get("version"), doc.get("name"),
                (doc.get("metadata_flat") or {}).get("version")) if value)
            if any(str(version).casefold() in labels.casefold()
                   or f"v{version}".casefold() in labels.casefold()
                   for version in requested_versions):
                filtered.append(doc)
        if filtered:
            docs = filtered
    # Duplicate copies are one logical document; do not list them as separate
    # metadata facts unless the question is specifically about duplicates.
    docs = [doc for doc in docs if not doc.get("duplicate_of")]
    if re.search(r"(?i)final|current|latest|最新|现行|终稿|定稿", question["question"]):
        current = [doc for doc in docs if doc.get("is_current") is not False]
        if current:
            docs = current
    if not doc_ids:
        # Prefer current versions and cap the catalog listing so one question
        # cannot dump every row in a large library.
        docs = sorted(docs, key=lambda item: (0 if item.get("is_current") else 1,
                                              item.get("path", "")))[:6]
    claims = []
    lines = []
    for doc in docs:
        for field in fields:
            entry = (doc.get("metadata") or {}).get(field)
            if not entry or entry.get("value") in (None, "", []):
                continue
            value = entry["value"]
            display = ", ".join(str(item) for item in value) if isinstance(value, list) else str(value)
            source = entry.get("source") or "case.json"
            method = entry.get("method") or "metadata"
            if source == "case.json" or str(source).startswith("/"):
                evidence = pool.add_manifest(path="case.json", pointer=str(source),
                                             value=value, question_id=qid)
            elif method == "filename_hint":
                evidence = pool.add_filename(doc, question_id=qid)
            else:
                evidence = pool.add_structured(
                    path=str(source), source_type="metadata_sidecar", value=value,
                    locator={"field": field, "method": method}, quote=f"{field}: {display}",
                    doc_id=None, question_id=qid, confidence=entry.get("confidence", 0.8),
                    extra={"target_doc_id": doc["doc_id"]},
                )
            claim_id = pool.new_claim_id()
            evidence["claim_ids"].append(claim_id)
            claim = {
                "claim_id": claim_id,
                "question_id": qid,
                "text": f"《{doc['title']}》的 {field} 为 {display}（来源：{Path(str(source)).name}）",
                "evidence_ids": [evidence["evidence_id"]],
                "support": "direct" if method != "filename_hint" else "indirect",
                "confidence": evidence["confidence"],
            }
            claims.append(claim)
            lines.append(f"{field}={display}")
    if not claims:
        return None
    answer = "；\n".join(f"{claim['text']}[{claim['evidence_ids'][0]}]" for claim in claims)
    return {
        "question_id": qid,
        "question": question["question"],
        "intent": "metadata",
        "answer": answer,
        "answer_short": "；".join(lines),
        "claims": claims,
        "citations": [claim["evidence_ids"][0] for claim in claims],
        "evidence": [pool.by_id[eid] for claim in claims for eid in claim["evidence_ids"]],
        "uncertainty": {
            "level": "sufficient" if all(claim["support"] == "direct" for claim in claims)
            else "insufficient",
            "score": 0.9 if all(claim["support"] == "direct" for claim in claims) else 0.5,
            "reasons": [] if all(claim["support"] == "direct" for claim in claims)
            else ["部分字段只有文件名线索，未找到独立来源"],
            "missing": [],
            "next_steps": [],
        },
        "conflicts": [],
        "coverage": _coverage(library, documents, question["question"]),
        "abstained": False,
        "historical_evidence": [],
    }


def _answer_versions(question: dict, library: dict, documents: list[dict],
                     pool: EvidencePool) -> dict | None:
    qid = question["question_id"]
    chains = library.get("version_chains", [])
    if not chains:
        return None
    intent = detect_intent(question["question"])
    docs = {doc["doc_id"]: doc for doc in documents}
    claims = []
    lines = []
    conflicts = []
    for chain in chains:
        members = [docs[doc_id] for doc_id in chain["members"] if doc_id in docs]
        if not members:
            continue
        if mentioned_doc_ids(question["question"], documents):
            mentioned = mentioned_doc_ids(question["question"], documents)
            if not any(doc["doc_id"] in mentioned for doc in members):
                continue
        current = docs.get(chain["current"])
        if not current:
            continue
        # Evidence for the current version: exact filename plus the version note
        # line when present.
        filename_ev = pool.add_filename(current, question_id=qid)
        claim_id = pool.new_claim_id()
        filename_ev["claim_ids"].append(claim_id)
        claims.append({
            "claim_id": claim_id,
            "question_id": qid,
            "text": f"版本链 {chain['chain_id']} 的当前版本是 {current['name']} "
                    f"（{current.get('version_label') or current.get('version') or '未标注版本'}）",
            "evidence_ids": [filename_ev["evidence_id"]],
            "support": "indirect",
            "confidence": 0.65,
        })
        lines.append(f"{chain['chain_id']}: current={current['name']}")
        for relation in chain.get("relations", []):
            newer = docs.get(relation["from"])
            older = docs.get(relation["to"])
            if not newer or not older:
                continue
            note_ev = None
            if "version note:" in relation.get("evidence", ""):
                quoted = relation["evidence"].split("version note:", 1)[1].strip()
                note = next((note for note in library.get("version_notes", [])
                             if quoted and quoted in note.get("text", "")), None)
                if note and note.get("path"):
                    note_ev = pool.add_structured(
                        path=note["path"], source_type="version_note", value=quoted,
                        locator={"match": quoted}, quote=quoted,
                        doc_id=None, question_id=qid, confidence=0.9,
                        extra={"target_doc_id": newer["doc_id"]},
                    )
            if not note_ev:
                note_ev = pool.add_filename(older, question_id=qid)
            claim_id = pool.new_claim_id()
            note_ev["claim_ids"].append(claim_id)
            claims.append({
                "claim_id": claim_id,
                "question_id": qid,
                "text": f"{newer['name']} 取代 {older['name']}（{relation.get('evidence', '')}）",
                "evidence_ids": [note_ev["evidence_id"]],
                "support": "direct" if note_ev["source_type"] == "version_note" else "indirect",
                "confidence": note_ev["confidence"],
            })
            lines.append(f"{newer['name']} > {older['name']}")
            for difference in chain.get("differences", []):
                if {difference.get("from"), difference.get("to")} != {newer["doc_id"], older["doc_id"]}:
                    continue
                if re.search(r"(?i)change|changed|difference|compare|版本差异|修订|变化|差异|区别",
                             question["question"]):
                    summary = difference.get("summary")
                    if summary:
                        quote_evidence = []
                        for text_value in (difference.get("added_sentences") or [])[:2]:
                            evidence = pool.add_quote(newer, text_value, question_id=qid)
                            if evidence:
                                quote_evidence.append(evidence)
                        for text_value in (difference.get("removed_sentences") or [])[:2]:
                            evidence = pool.add_quote(older, text_value, question_id=qid)
                            if evidence:
                                quote_evidence.append(evidence)
                        if not quote_evidence:
                            quote_evidence = [note_ev]
                        # Split added and removed material into separate claims:
                        # one claim never cites two versions of the same chain.
                        added_claims = 0
                        removed_claims = 0
                        for evidence in quote_evidence:
                            if evidence.get("source_type") == "version_note":
                                continue
                            if evidence.get("doc_id") == newer["doc_id"] and added_claims < 2:
                                added_claims += 1
                                claim_id = pool.new_claim_id()
                                evidence["claim_ids"].append(claim_id)
                                claims.append({
                                    "claim_id": claim_id,
                                    "question_id": qid,
                                    "text": f"{newer['name']} 新增/改写：{truncate(evidence.get('quote_full') or evidence.get('quote') or '', 180)}",
                                    "evidence_ids": [evidence["evidence_id"]],
                                    "support": "direct",
                                    "confidence": 0.75,
                                })
                            elif evidence.get("doc_id") == older["doc_id"] and removed_claims < 2:
                                removed_claims += 1
                                claim_id = pool.new_claim_id()
                                evidence["claim_ids"].append(claim_id)
                                claims.append({
                                    "claim_id": claim_id,
                                    "question_id": qid,
                                    "text": f"{older['name']} 中被替换/删除：{truncate(evidence.get('quote_full') or evidence.get('quote') or '', 180)}",
                                    "evidence_ids": [evidence["evidence_id"]],
                                    "support": "direct",
                                    "confidence": 0.75,
                                })
                        if not added_claims and not removed_claims:
                            claim_id = pool.new_claim_id()
                            note_ev["claim_ids"].append(claim_id)
                            claims.append({
                                "claim_id": claim_id,
                                "question_id": qid,
                                "text": f"{newer['name']} 相对 {older['name']} 的变化：{summary}",
                                "evidence_ids": [note_ev["evidence_id"]],
                                "support": "indirect",
                                "confidence": 0.6,
                            })
                        lines.append(summary)
    if not claims:
        return None
    answer = "；\n".join(
        f"{claim['text']}{''.join(f'[{eid}]' for eid in claim['evidence_ids'])}"
        for claim in claims
    )
    return {
        "question_id": qid,
        "question": question["question"],
        "intent": "version",
        "answer": answer,
        "answer_short": "；".join(lines),
        "claims": claims,
        "citations": [eid for claim in claims for eid in claim["evidence_ids"]],
        "evidence": [pool.by_id[eid] for claim in claims for eid in claim["evidence_ids"]],
        "uncertainty": {
            "level": "sufficient",
            "score": 0.8,
            "reasons": [],
            "missing": [],
            "next_steps": [],
        },
        "conflicts": conflicts,
        "coverage": _coverage(library, documents, question["question"]),
        "abstained": False,
        "historical_evidence": [],
    }


def _answer_permissions(question: dict, library: dict, documents: list[dict],
                        pool: EvidencePool) -> dict | None:
    qid = question["question_id"]
    entries = library.get("permissions", [])
    if not entries:
        return None
    text = question["question"]
    relevant = entries
    doc_ids = mentioned_doc_ids(text, documents)
    if doc_ids:
        relevant = [entry for entry in entries if entry.get("doc_id") in doc_ids]
    if re.search(r"(?i)restricted|access|permission|受限|权限|不可读|unreadable", text):
        filtered = [entry for entry in relevant
                    if entry.get("restricted") or not entry.get("readable")]
        if filtered:
            relevant = filtered
    if not relevant:
        return None
    claims = []
    lines = []
    for entry in relevant:
        doc = next((doc for doc in documents if doc["doc_id"] == entry.get("doc_id")), None)
        if doc:
            evidence = pool.add_filename(doc, question_id=qid)
        else:
            evidence = pool.add_manifest(path="case.json", pointer="/permissions",
                                         value=entry, question_id=qid)
        claim_id = pool.new_claim_id()
        evidence["claim_ids"].append(claim_id)
        status = ("受限" if entry.get("restricted") else
                  "可读" if entry.get("readable") else "不可读")
        claims.append({
            "claim_id": claim_id,
            "question_id": qid,
            "text": f"{entry['path']} 的访问状态：{status}（{entry.get('scope')}）",
            "evidence_ids": [evidence["evidence_id"]],
            "support": "direct" if doc else "indirect",
            "confidence": evidence["confidence"],
        })
        lines.append(f"{entry['path']}: {status}")
    # If the question asks what the version/administrative note says, quote the
    # relevant line from the note rather than paraphrasing it.
    if re.search(r"(?i)version note|note|说明|备注|记录", text):
        needles = [Path(entry["path"]).name for entry in relevant if entry.get("path")]
        needles += ["embargo"]
        for note in library.get("version_notes", []):
            for line in str(note.get("text", "")).splitlines():
                line = line.strip(" -\t")
                if not line or line.startswith("#"):
                    continue
                lowered_line = line.casefold()
                if not re.search(r"(?i)restrict|embargo|confidential|受限|保密|机密|until|202\d", line):
                    continue
                self_match = bool(note.get("path")) and Path(note["path"]).name.casefold() in {
                    needle.casefold() for needle in needles
                }
                if any(needle.casefold() in lowered_line for needle in needles) or \
                        (self_match and re.search(r"(?i)restrict|embargo|受限|保密", line)):
                    note_path = note.get("path")
                    if not note_path:
                        continue
                    evidence = pool.add_structured(
                        path=note_path, source_type="version_note", value=line,
                        locator={"match": line}, quote=line,
                        question_id=qid, confidence=0.9,
                    )
                    claim_id = pool.new_claim_id()
                    evidence["claim_ids"].append(claim_id)
                    claims.append({
                        "claim_id": claim_id,
                        "question_id": qid,
                        "text": f"版本/管理说明：{line}",
                        "evidence_ids": [evidence["evidence_id"]],
                        "support": "direct",
                        "confidence": 0.9,
                    })
                    lines.append(f"note: {line}")
                    break
    if not claims:
        return None
    answer = "；\n".join(f"{claim['text']}{''.join(f'[{eid}]' for eid in claim['evidence_ids'])}"
                         for claim in claims)
    restricted = [entry for entry in relevant if entry.get("restricted")]
    unreadable = [entry for entry in relevant if not entry.get("readable")]
    level = "sufficient"
    missing = []
    if restricted:
        level = "permission_limited"
        missing.append({"kind": "permission_limited",
                        "paths": [entry["path"] for entry in restricted],
                        "detail": "相关文件被权限策略限制，需所有者授权"})
    elif unreadable:
        level = "unreadable"
        missing.append({"kind": "unreadable_files",
                        "paths": [entry["path"] for entry in unreadable],
                        "detail": "相关文件不可读，需可读副本或 OCR"})
    return {
        "question_id": qid,
        "question": text,
        "intent": "permission",
        "answer": answer,
        "answer_short": "；".join(lines),
        "claims": claims,
        "citations": list(dict.fromkeys(eid for claim in claims for eid in claim["evidence_ids"])),
        "evidence": [pool.by_id[eid] for claim in claims for eid in claim["evidence_ids"]],
        "uncertainty": {
            "level": level,
            "score": 0.8,
            "reasons": (["存在权限受限文件"] if restricted else
                        ["存在不可读文件"] if unreadable else []),
            "missing": missing,
            "next_steps": ["向资料所有者申请权限"] if restricted else [],
        },
        "conflicts": [],
        "coverage": _coverage(library, documents, text),
        "abstained": False,
        "historical_evidence": [],
    }


def _answer_duplicates(question: dict, library: dict, documents: list[dict],
                       pool: EvidencePool) -> dict | None:
    qid = question["question_id"]
    groups = (library.get("duplicates") or {}).get("groups", [])
    if not groups:
        return None
    docs = {doc["path"]: doc for doc in documents}
    claims = []
    lines = []
    for group in groups:
        members = [docs[path] for path in group["members"] if path in docs]
        if len(members) < 2:
            continue
        hashes = []
        for doc in members:
            evidence = pool.add_hash(doc, question_id=qid)
            hashes.append((doc, evidence))
        claim_id = pool.new_claim_id()
        evidence_ids = []
        for doc, evidence in hashes:
            evidence["claim_ids"].append(claim_id)
            evidence_ids.append(evidence["evidence_id"])
        claims.append({
            "claim_id": claim_id,
            "question_id": qid,
            "text": f"{group['group_id']}：{', '.join(doc['name'] for doc in members)} "
                    f"的 SHA-256 相同（{group['kind']}），保留 {group['canonical_path']} 为主副本",
            "evidence_ids": evidence_ids,
            "support": "direct",
            "confidence": 0.99,
        })
        lines.append(f"{group['group_id']}: {len(members)} copies")
    if not claims:
        return None
    answer = "；\n".join(f"{claim['text']}{''.join(f'[{eid}]' for eid in claim['evidence_ids'])}"
                         for claim in claims)
    return {
        "question_id": qid,
        "question": question["question"],
        "intent": "duplicate",
        "answer": answer,
        "answer_short": "；".join(lines),
        "claims": claims,
        "citations": [eid for claim in claims for eid in claim["evidence_ids"]],
        "evidence": [pool.by_id[eid] for claim in claims for eid in claim["evidence_ids"]],
        "uncertainty": {"level": "sufficient", "score": 0.95, "reasons": [],
                        "missing": [], "next_steps": []},
        "conflicts": [],
        "coverage": _coverage(library, documents, question["question"]),
        "abstained": False,
        "historical_evidence": [],
    }


def _answer_count(question: dict, library: dict, documents: list[dict],
                  pool: EvidencePool) -> dict | None:
    qid = question["question_id"]
    text = question["question"]
    counts = {}
    if re.search(r"(?i)file|文件|文档", text):
        counts["files"] = len(library.get("files", []))
    if re.search(r"(?i)document|paper|论文|文献|资料", text):
        counts["documents"] = len(documents)
    if re.search(r"(?i)version|版本", text):
        counts["version_chains"] = len(library.get("version_chains", []))
    if re.search(r"(?i)duplicate|重复|副本", text):
        counts["duplicate_groups"] = len((library.get("duplicates") or {}).get("groups", []))
    if not counts:
        return None
    claim_id = pool.new_claim_id()
    evidence = pool.add_manifest(
        path="manifest.json", pointer="/stats", value=counts, question_id=qid,
        claim_id=claim_id, confidence=0.95,
    )
    claim = {
        "claim_id": claim_id,
        "question_id": qid,
        "text": "计数结果：" + "；".join(f"{key}={value}" for key, value in counts.items()),
        "evidence_ids": [evidence["evidence_id"]],
        "support": "direct",
        "confidence": 0.95,
    }
    return {
        "question_id": qid,
        "question": text,
        "intent": "count",
        "answer": f"{claim['text']}[{evidence['evidence_id']}]",
        "answer_short": claim["text"],
        "claims": [claim],
        "citations": [evidence["evidence_id"]],
        "evidence": [evidence],
        "uncertainty": {"level": "sufficient", "score": 0.95, "reasons": [],
                        "missing": [], "next_steps": []},
        "conflicts": [],
        "coverage": _coverage(library, documents, text),
        "abstained": False,
        "historical_evidence": [],
    }


def _merge_search(pool: EvidencePool, question: dict, index: SearchIndex,
                  documents: list[dict], intent: str) -> tuple[list[dict], list[dict], list[dict]]:
    qid = question["question_id"]
    doc_ids = mentioned_doc_ids(question["question"], documents)
    explicit_doc = bool(re.search(
        r"(?i)\bin (this|the|that) (file|document|protocol|paper|report)\b|"
        r"根据(这份|该|本)(文件|资料|文档|方案|报告)|该文件|本文件|"
        r"[\w.-]+/[\w.-]+|\.(?:md|txt|pdf|csv|tsv|docx|xlsx|pptx)\b",
        question["question"]))
    search_doc_ids = doc_ids if explicit_doc else None
    fused: dict[str, dict] = {}
    logs = []
    queries = subqueries(question["question"])
    for query_index, query in enumerate(queries):
        hits = index.search(query["query"], top_k=16, doc_ids=search_doc_ids)
        logs.append(index.search_log_entry(query, hits))
        for rank, hit in enumerate(hits):
            key = hit["passage_id"]
            if key not in fused:
                fused[key] = dict(hit)
                fused[key]["_fused"] = 0.0
                fused[key]["_best_rank"] = rank
            fused[key]["_fused"] += 1.0 / (60 + rank + 1)
            fused[key]["score"] = max(fused[key].get("score", 0), hit.get("score", 0))
    passages = sorted(fused.values(), key=lambda item: (-item["_fused"], -item.get("score", 0)))
    if not passages:
        # Honest second pass: duplicates and historical versions are still
        # searchable when the first pass returns nothing.
        hits = index.search(question["question"], top_k=16, include_duplicates=True)
        logs.append(index.search_log_entry(
            {"kind": "fallback_all_versions", "query": question["question"], "terms": []}, hits))
        passages = hits
    filtered, historical = _filter_passages(passages, question["question"], documents, intent)
    if not filtered and historical:
        # If the only evidence is an old version, keep it but mark it historical.
        filtered = historical
        historical = []
    return filtered, historical, logs


def _target_numbers(question: str, text: str) -> list[float]:
    """Numbers that plausibly answer the question, not every number nearby."""
    if re.search(r"(?i)p[\s-]*value|p\s*[=<>]", question):
        values = re.findall(r"(?i)\bp\s*[=<>]\s*([0-9]*\.?[0-9]+)", text)
        if not values:
            values = re.findall(r"(?i)p[\s-]*value\D{0,12}([0-9]*\.?[0-9]+)", text)
        return [float(value) for value in values]
    if re.search(r"(?i)sample size|sample_size|participants|subjects|n\s*=", question):
        values = re.findall(r"(?i)(?:sample size|sample_size|n\s*=|participants?|subjects?|"
                            r"样本量|样本数|受试者)\D{0,24}([0-9]+)", text)
        return [float(value) for value in values]
    if re.search(r"(?i)percent|percentage|rate|比例|百分比|率", question):
        values = re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*%", text)
        return [float(value) for value in values]
    return []


_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?)\s*"
    r"(mM|µM|μM|nM|mg|kg|g|mL|ml|L|min|minutes?|h|hours?|days?|%|°C|C)\b"
)


def _condition_conflict(selected: list[dict], documents: list[dict]) -> list[dict]:
    docs = {doc["doc_id"]: doc for doc in documents}
    room = []
    explicit = []
    for sentence in selected:
        doc = docs.get(sentence["doc_id"])
        if not doc:
            continue
        if re.search(r"(?i)room temperature|ambient temperature|室温", sentence["text"]):
            room.append((doc, sentence))
        elif re.search(r"(?<![A-Za-z0-9])\d+\s*°?\s*C\b", sentence["text"]):
            explicit.append((doc, sentence))
    if room and explicit:
        left_doc, left_sentence = room[0]
        right_doc, right_sentence = explicit[0]
        if left_doc["doc_id"] != right_doc["doc_id"]:
            return [{
                "kind": "condition_conflict",
                "field": "temperature",
                "unit": "°C",
                "positions": [
                    {"doc_id": left_doc["doc_id"], "path": left_doc["path"],
                     "version": left_doc.get("version"),
                     "quote": truncate(left_sentence["text"], 180),
                     "value": "room temperature"},
                    {"doc_id": right_doc["doc_id"], "path": right_doc["path"],
                     "version": right_doc.get("version"),
                     "quote": truncate(right_sentence["text"], 180),
                     "value": "explicit temperature"},
                ],
                "note": "室温与显式温度条件并置；并列呈现，不擅自裁决",
            }]
    return []


def _detect_conflicts(selected: list[dict], question: str, documents: list[dict],
                      intent: str) -> list[dict]:
    if len(selected) < 2:
        return []
    docs = {doc["doc_id"]: doc for doc in documents}
    conflicts = []
    # A true conflict: two independent documents report different values for
    # the same requested field.  Version differences are handled by the version
    # model and deliberately not called a conflict here.
    if intent not in ("version", "comparison"):
        targets = []
        for sentence in selected:
            values = _target_numbers(question, sentence["text"])
            if not values:
                continue
            doc = docs.get(sentence["doc_id"])
            if not doc:
                continue
            targets.append({
                "doc_id": doc["doc_id"],
                "path": doc["path"],
                "version": doc.get("version"),
                "values": values,
                "quote": truncate(sentence["text"], 180),
            })
        distinct_docs = {item["doc_id"] for item in targets}
        distinct_values = {tuple(sorted(item["values"])) for item in targets}
        if len(distinct_docs) >= 2 and len(distinct_values) > 1:
            conflicts.append({
                "kind": "numeric_disagreement",
                "field": "requested_numeric_field",
                "positions": targets[:5],
                "note": "不同文件给出不同数值；并列呈现，不擅自选边",
            })
    # Unit-aware numeric conflicts: compare the same unit across different
    # documents.  A sentence that merely has more numbers is not a conflict.
    def canonical_unit(unit: str) -> str:
        unit = unit.casefold().replace("μ", "µ")
        return {
            "minutes": "min", "minute": "min", "hours": "h", "hour": "h",
            "days": "day", "°c": "c", "c": "c", "ml": "ml", "l": "l",
        }.get(unit, unit)

    unit_groups: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for sentence in selected:
        doc = docs.get(sentence["doc_id"])
        if not doc:
            continue
        for value, unit in _UNIT_RE.findall(sentence["text"]):
            unit_groups[canonical_unit(unit)][doc["doc_id"]].append({
                "doc_id": doc["doc_id"],
                "path": doc["path"],
                "version": doc.get("version"),
                "value": value,
                "quote": truncate(sentence["text"], 180),
            })
    for unit, by_doc in unit_groups.items():
        value_sets = {frozenset(entry["value"] for entry in entries)
                      for entries in by_doc.values()}
        if len(by_doc) >= 2 and len(value_sets) > 1:
            entries = [entries[0] for entries in by_doc.values()]
            conflicts.append({
                "kind": "numeric_value_conflict",
                "field": unit,
                "unit": unit,
                "positions": entries[:4],
                "note": f"同一单位 {unit} 下不同文件给出不同数值；并列呈现，不擅自选边",
            })
    for conflict in _condition_conflict(selected, documents):
        if not any(item.get("kind") == conflict.get("kind") for item in conflicts):
            conflicts.append(conflict)
    return conflicts


def _add_conflict_claims(claims: list[dict], conflicts: list[dict], documents: list[dict],
                        pool: EvidencePool, question_id: str) -> None:
    docs = {doc["doc_id"]: doc for doc in documents}
    existing = {(record.get("doc_id"), record.get("quote_full"))
                for record in pool.records}
    for conflict in conflicts:
        for position in conflict.get("positions", [])[:4]:
            doc = docs.get(position.get("doc_id") or "")
            quote = position.get("quote") or ""
            if not doc or not quote:
                continue
            if any(evidence.get("doc_id") == doc["doc_id"]
                   and evidence.get("quote_full") == quote for evidence in pool.records):
                continue
            evidence = pool.add_quote(doc, quote, question_id=question_id)
            if not evidence:
                continue
            claim_id = pool.new_claim_id()
            evidence["claim_ids"].append(claim_id)
            claims.append({
                "claim_id": claim_id,
                "question_id": question_id,
                "text": f"（冲突来源：{doc.get('name')} / {doc.get('version') or '未标注版本'}）{quote}",
                "evidence_ids": [evidence["evidence_id"]],
                "support": "direct",
                "confidence": 0.7,
            })


def _answer_general(question: dict, library: dict, documents: list[dict],
                    index: SearchIndex, pool: EvidencePool) -> dict:
    qid = question["question_id"]
    intent = detect_intent(question["question"])
    unreadable = _relevant_unreadable(question["question"], library, documents)
    restricted = _relevant_restricted(question["question"], library)
    if restricted:
        return _abstain(question, library, documents, index, "permission_limited",
                        restricted=restricted)
    missing_query_terms = _missing_terms(question["question"], index)
    generic_terms = {"result", "results", "sample", "samples", "study", "data",
                     "value", "values", "file", "files", "document", "documents",
                     "report", "information", "evidence"}
    key_terms = [term for term in content_terms(question["question"])
                 if term not in generic_terms]
    missing_key = [term for term in missing_query_terms if term in key_terms]
    # Only abstain before retrieval when every *specific* query term is absent.
    # A question can still be answerable when some words (e.g. "centrifuge",
    # "speed") are paraphrased by the source text.
    if key_terms and len(missing_key) >= len(key_terms):
        return _abstain(question, library, documents, index, "terms_not_in_library",
                        unreadable=unreadable, restricted=restricted)
    passages, historical, logs = _merge_search(pool, question, index, documents, intent)
    if not passages:
        return _abstain(question, library, documents, index, "no_retrieval_hits",
                        unreadable=unreadable, restricted=restricted)
    selected, ranked = _select_sentences(question["question"], index, passages, documents)
    if not selected:
        return _abstain(question, library, documents, index, "no_supporting_sentence",
                        unreadable=unreadable, restricted=restricted)
    if selected[0].get("score", 0) < 0.15 or selected[0].get("coverage", 0) < 0.12:
        return _abstain(question, library, documents, index, "weak_evidence",
                        unreadable=unreadable, restricted=restricted)
    docs = {doc["doc_id"]: doc for doc in documents}
    claims = []
    for sentence in selected:
        doc = docs.get(sentence["doc_id"])
        if not doc:
            continue
        claims.append(_claim_from_sentence(pool, doc, sentence, sentence["passage"], qid))
    if not claims:
        return _abstain(question, library, documents, index, "no_claims",
                        unreadable=unreadable, restricted=restricted)
    conflicts = _detect_conflicts(selected + historical, question["question"], documents, intent)
    if conflicts:
        _add_conflict_claims(claims, conflicts, documents, pool, qid)
    version_mixing = []
    chains = defaultdict(set)
    for sentence in selected:
        doc = docs.get(sentence["doc_id"])
        if doc and doc.get("chain_id"):
            chains[doc["chain_id"]].add(doc.get("version_label") or doc.get("version") or "?")
    for chain_id, versions in chains.items():
        if len(versions) > 1:
            version_mixing.append({"chain_id": chain_id, "versions": sorted(versions)})
    prefix = "根据知识库中的直接证据："
    if conflicts:
        prefix = "知识库中存在冲突，以下并列呈现，不擅自选边："
        answer = prefix + "\n" + "；\n".join(
            f"{claim['text']}{_claim_markers(claim, pool)}" for claim in claims
        )
        level = "conflicting"
        score = 0.55
        reasons = [conflict["kind"] for conflict in conflicts]
    elif unreadable:
        answer = _compose_answer(claims, pool, prefix="已找到部分可读证据，但仍有文件不可读：")
        level = "unreadable"
        score = 0.6
        reasons = ["相关文件无可读文本层"]
    elif version_mixing and intent not in ("version", "comparison"):
        answer = _compose_answer(claims, pool, prefix="以下证据来自不同版本，已标注版本，未混为同一句引用：")
        level = "sufficient"
        score = 0.62
        reasons = ["证据跨版本，已逐条标注"]
    else:
        answer = _compose_answer(claims, pool, prefix=prefix)
        level = "sufficient"
        score = confidence_from_score(selected[0].get("score", 0),
                                      selected[0].get("coverage", 0), len(claims))
        reasons = []
    missing = _missing_terms(question["question"], index)
    missing_evidence = []
    if missing:
        missing_evidence.append({"kind": "terms_not_found", "terms": missing})
    if unreadable:
        missing_evidence.append({
            "kind": "unreadable_files",
            "paths": [record["path"] for record in unreadable],
        })
    if version_mixing and level == "sufficient":
        missing_evidence.append({
            "kind": "version_mixing_prevented",
            "chains": version_mixing,
        })
    return {
        "question_id": qid,
        "question": question["question"],
        "intent": intent,
        "answer": answer,
        "answer_short": truncate(claims[0]["text"], 220) if claims else "",
        "claims": claims,
        "citations": [eid for claim in claims for eid in claim["evidence_ids"]],
        "evidence": [pool.by_id[eid] for claim in claims for eid in claim["evidence_ids"]],
        "uncertainty": {
            "level": level,
            "score": round(clamp(score), 3),
            "reasons": reasons,
            "missing": missing_evidence,
            "next_steps": (["核对冲突版本或补充裁决材料"] if level == "conflicting" else
                           ["补充不可读文件的 OCR 文本"] if level == "unreadable" else []),
        },
        "conflicts": conflicts,
        "coverage": _coverage(library, documents, question["question"]),
        "abstained": False,
        "historical_evidence": [
            {"path": item["path"], "doc_id": item["doc_id"],
             "version": item.get("version"), "reason": "older version not used as current"}
            for item in historical[:8]
        ],
        "search_log": logs,
    }


def answer_question(question: dict, library: dict, documents: list[dict],
                    index: SearchIndex, pool: EvidencePool) -> dict:
    qid = question["question_id"]
    text = question["question"]
    intent = detect_intent(text)
    fields = requested_fields(text)
    if intent in ("file_types", "directory", "inventory", "metadata_fields"):
        answer = _answer_library(question, library, documents, pool)
        if answer:
            return answer
        return _answer_general(question, library, documents, index, pool)
    if intent == "count":
        answer = _answer_count(question, library, documents, pool)
        if answer:
            answer.setdefault("search_log", [{
                "kind": "catalog_or_version_lookup",
                "query": text,
                "hit_count": len(answer.get("claims", [])),
                "miss_reason": None,
            }])
            return answer
        return _answer_general(question, library, documents, index, pool)
    if intent in ("permission", "permissions"):
        answer = _answer_permissions(question, library, documents, pool)
        if answer:
            answer.setdefault("search_log", [])
            return answer
        return _answer_general(question, library, documents, index, pool)
    if intent in ("duplicate", "duplicates"):
        answer = _answer_duplicates(question, library, documents, pool)
        if answer:
            answer.setdefault("search_log", [])
            return answer
        return _answer_general(question, library, documents, index, pool)
    handlers = []
    if fields and any(field not in ("permissions", "duplicates", "files", "version")
                      for field in fields):
        handlers.append(_answer_metadata)
    if intent in ("version", "comparison") and not re.search(
            r"(?i)permission|access|restricted|权限|受限", text):
        handlers.append(_answer_versions)
    elif re.search(r"(?i)supersed|取代|现行|最新|终稿|change|changed|difference|差异|变化", text) and \
            not re.search(r"(?i)permission|access|restricted|权限|受限", text):
        handlers.append(_answer_versions)
    direct_answers = []
    for handler in handlers:
        try:
            answer = handler(question, library, documents, pool)
        except Exception:
            answer = None
        if answer:
            answer.setdefault("search_log", [])
            direct_answers.append(answer)
    if len(direct_answers) == 1:
        return direct_answers[0]
    if len(direct_answers) > 1:
        return _merge_answers(question, direct_answers, library, documents)
    return _answer_general(question, library, documents, index, pool)


def _merge_answers(question: dict, answers: list[dict], library: dict,
                   documents: list[dict]) -> dict:
    """Combine catalog/version/permission answers for one multi-part question."""
    qid = question["question_id"]
    claims = []
    seen = set()
    evidence = []
    conflicts = []
    missing = []
    levels = []
    for answer in answers:
        levels.append((answer.get("uncertainty") or {}).get("level", "sufficient"))
        for claim in answer.get("claims", []):
            key = normalize_for_hash(claim.get("text", ""))[:160]
            if key in seen:
                continue
            seen.add(key)
            claims.append(claim)
        for record in answer.get("evidence", []):
            if record["evidence_id"] not in {item["evidence_id"] for item in evidence}:
                evidence.append(record)
        conflicts.extend(answer.get("conflicts", []))
        missing.extend((answer.get("uncertainty") or {}).get("missing", []))
    severity = {"sufficient": 0, "insufficient": 1, "unreadable": 2,
                "permission_limited": 3, "conflicting": 4}
    level = max(levels, key=lambda value: severity.get(value, 0)) if levels else "sufficient"
    if conflicts:
        level = "conflicting"
    answer_text = "；\n".join(
        f"{claim['text']}{''.join(f'[{eid}]' for eid in claim['evidence_ids'])}"
        for claim in claims
    )
    return {
        "question_id": qid,
        "question": question["question"],
        "intent": "combined",
        "answer": answer_text,
        "answer_short": claims[0]["text"] if claims else "",
        "claims": claims,
        "citations": list(dict.fromkeys(eid for claim in claims for eid in claim["evidence_ids"])),
        "evidence": evidence,
        "uncertainty": {
            "level": level,
            "score": max((answer.get("uncertainty") or {}).get("score", 0) for answer in answers),
            "reasons": list(dict.fromkeys(
                reason for answer in answers
                for reason in (answer.get("uncertainty") or {}).get("reasons", [])
            )),
            "missing": missing,
            "next_steps": list(dict.fromkeys(
                step for answer in answers
                for step in (answer.get("uncertainty") or {}).get("next_steps", [])
            )),
        },
        "conflicts": conflicts,
        "coverage": _coverage(library, documents, question["question"]),
        "abstained": not claims,
        "historical_evidence": [],
        "search_log": [],
    }


def answer_all(case, library: dict, documents: list[dict], index: SearchIndex) -> dict:
    pool = EvidencePool(documents, library)
    answers = []
    for question in case.questions:
        answers.append(answer_question(question, library, documents, index, pool))
    # Keep only evidence actually referenced; unreferenced leads stay in the
    # work directory but not in the delivered evidence table.
    referenced = {eid for answer in answers for eid in answer.get("citations", [])}
    evidence = [record for record in pool.records if record["evidence_id"] in referenced]
    # Attach claim ids to evidence for the audit.
    for record in evidence:
        record["claim_ids"] = sorted(set(record.get("claim_ids", [])))
    for answer in answers:
        answer["evidence"] = [record for record in evidence
                              if record["evidence_id"] in answer.get("citations", [])]
    return {"answers": answers, "evidence": evidence, "pool": pool}
