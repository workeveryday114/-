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
    split_sentences,
    tokenize,
    truncate,
)
from science import sheet_labels, measurements_disagree, without_project_names, method_facet, direct_method_lookup, archive_detail, project_scope, named_source, paths_in, metric, measurements, changed_blocks, family_match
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
                  "sha256", "hash", "重复文件", "副本", "相同文件", "哈希"),
    "count": ("how many", "number of", "count", "total", "多少个", "数量", "总数", "几个"),
    "boolean": ("is there", "are there", "does", "do ", "did", "whether", "is it", "are they",
                "是否", "有没有", "是否存在", "能否"),
    "comparison": ("compare", "comparison", "difference", "versus", "vs", "better", "worse",
                   "比较", "对比", "区别", "差异"),
    "summary": ("summarize", "summary", "overview", "main findings", "概括", "总结", "综述", "主要发现"),
}

FIELD_PATTERNS = {
    "authors": re.compile(r"(?i)\b(author|authors|authored|who wrote|creator|written by|prepared by|作者|撰写)\b"),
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
    file_context=bool(re.search(r"(?i)\b(?:files?|documents?|library|folders?|director(?:y|ies)|repository)\b|文件|文档|资料库|知识库|目录",question))
    if (re.search(r"(?i)\bfile (?:types?|extensions?|formats?)\b|文件类型|文件格式|扩展名|后缀名",question)
            or file_context and re.search(r"(?i)\b(?:extensions?|formats?)\b|格式",question)):
        return "file_types"
    if (re.search(r"(?i)\b(?:director(?:y|ies)|folders?)\b|目录|文件夹",question)
            or file_context and re.search(r"(?i)\b(?:depth|hierarchy)\b|层级|深度",question)):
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
        scores[intent] = sum(1 for word in words if word in text
                             and (word != "access" or re.search(r"\baccess\b", text)))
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
        locator["block_id"] = passage.get("block_id")
        locator["coordinate_space"] = "extracted_block" if "char_start" not in block_locator else "extracted_text"
        if passage.get("kind") == "table_row":
            locator["representation"] = "parsed_table_row"
        base_char = int(block_locator.get("char_start") or 0)  # Sentence offsets already include chunk start.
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
                  claim_id: str | None = None, source_block: dict | None = None) -> dict | None:
        """Add an exact document span found by string search.

        Used for version-difference snippets, which are computed by diffing two
        documents rather than by the retrieval index.
        """
        target = (text or "").rstrip("…").strip()
        if not target:
            return None
        candidates = [target]
        # Never resolve a different finding on an identical sentence prefix.
        for block in ([source_block] if source_block is not None else doc.get("blocks", [])):
            block_text = block.get("text", "")
            for candidate in candidates:
                if candidate and candidate in block_text:
                    start = block_text.find(candidate)
                    sentence = {"text": candidate, "start": start,
                                "end": start + len(candidate), "coverage": 1.0}
                    passage = {
                        "locator": dict(block.get("locator") or {}),
                        "block_id": block.get("block_id"),
                        "kind": block.get("kind"),
                        "char_offset_in_block": 0,
                        "section": block.get("section", ""),
                        "ocr": bool(block.get("ocr")),
                        "score": 0,
                    }
                    return self.add_text(doc, sentence, passage, claim_id=claim_id,
                                         question_id=question_id, confidence=0.85)
        if source_block is not None:
            return None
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
    "authors": ("作者", "撰写人", "谁撰写", "谁编写", "谁执笔"),
    "year": ("年份", "发表年", "哪一年", "哪年"),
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
    values = []
    for m in re.finditer(r"(?i)(?<![a-z0-9])v(?:er(?:sion)?)?\s*(\d{1,3}(?:\.\d{1,3})*)(?![a-z0-9]|\.\d)", question):
        # A model parameter or software release is not a document selector.
        if "." in m[1] and re.search(r"(?i)模型参数|软件|工具版本|software|model parameters?", question) and not re.search(
                r"(?i)报告|文件|文档|手稿|论文|report|manuscript|document|protocol|paper", question):
            if not re.search(r"(?i)\b(?:used|employed|reported|specified)\s+in\s*$|(?:在|根据|见)\s*$", question[:m.start()]):
                continue
        values.append(m[1])
    ordinals = re.findall(r"第([一二三四五六七八九十百零〇\d]{1,3})版", question)
    digits = dict(zip("一二三四五六七八九十",map(str,range(1,11))))
    for item in ordinals:
        if re.fullmatch(r"[一二三四五六七八九]?十[一二三四五六七八九]?",item):
            tens,units=item.split("十")
            values.append(digits.get(tens,"1")+digits.get(units,"0"))
        else:
            values.append(digits.get(item,item))
    if re.search(r"(?i)\b(final|latest|current|最新|现行|终稿|定稿)\b", question):
        values.append("final")
    if "final" not in values and re.search(r"最新(?:一)?版|当前版|现行版|终稿|定稿|most recent (?:version|revision)", question,re.I):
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
    facet=method_facet(question)
    if facet:
        wants_versions=False
    documents=project_scope(question,documents)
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
            numeric=[v for v in versions if v!="final"]
            if numeric and not any(re.fullmatch(r"(?:v(?:ersion)?\s*)?"+re.escape(v),label) for v in numeric):
                continue
            if not numeric and doc.get("is_current") is False:
                continue
        if passage.get("duplicate_of") and intent != "duplicate":
            continue
        if doc.get("role") == "admin" and intent not in ("version", "permission",
                                                         "duplicate", "metadata", "count"):
            # Administrative notes are evidence for version/permission
            # questions, not for substantive scientific answers.
            continue
        if not wants_versions and doc.get("is_current") is False and not any(v!="final" for v in versions):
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
        r"数据|表格|数值|第[零一二三四五六七八九十百0-9几]+[行列]|[行列](?:号|名|数)|哪[行列]|各[行列]", question))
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


def _condition_scope(question, ranked):
    """Narrow only where the question names one of several parallel contexts."""
    if not re.search(r"[一-鿿]", question) or re.search(r"比较|对比|分别|差异|哪些|两种|以及|各自", question):
        return ranked
    # Match complete condition labels, not a suffix such as 正式 inside 非正式.
    labels = re.compile(r"([一-鿿]{2,10}?(?:任务|场合|测验|测试|阶段|组别|组|条件|场景|情境|模式|课程|作业|互动(?!度|率|量|频次|频率)|环境|时期|情形|语境|语体|学习者))")
    def contexts(text):
        # Limitations often put the variable immediately after a reporting
        # verb. Keep the same context boundary as a comma in the result.
        text=re.sub(r"(?:无法|不能|尚未|未能)(?:确定|确认|判断|证实|推断|确立|证明)","，",text)
        return {x.removeprefix("在").removeprefix("对于") for x in labels.findall(text)}
    asked = contexts(question)
    if len(asked) != 1:
        return ranked
    target = next(iter(asked))
    scope = [(item,contexts(item["text"])) for item in ranked]
    if not any(target in keys for _,keys in scope):
        return ranked
    return [item for item,keys in scope if target in keys or not keys]


_METHOD_PLAN = re.compile(
    r"(?i)\b(?:next (?:year|season|semester|term|month|round|phase)|future (?:study|studies|round|work|experiment|research|project|investigation|survey)|"
    r"(?:plan(?:s|ned|ning)?|intend(?:s|ed)?|propos(?:e|es|ed)|aims?) to|"
    r"planned (?:for|in|use|method|study)|will (?:be |use|employ|adopt|switch|record|collect|conduct|archive))\b|"
    r"明年|下个(?:月|季度|学期)|来年|(?:后续|未来|下一轮|下一阶段|将来)(?:的)?(?:研究|调查|实验|项目|工作|观测)|"
    r"计划(?:将|在|于|使用|采用|开展|选用|改用|以|用)|拟(?:将|用|于|在|采用|使用|选用)|将(?:会)?(?:使用|采用|改用|选用)")
_METHOD_REJECTED = re.compile(
    r"(?i)\b(?:did not|was not|were not|never)\s+(?:actually )?(?:use[ds]?|adopt(?:ed)?|select(?:ed)?|employ(?:ed)?)\b|"
    r"\b(?:ruled out|set aside|played no (?:part|role)|(?:was|were|but|later|then|ultimately) rejected|not (?:actually )?(?:used|adopted|chosen|employed)|not selected|"
    r"excluded from consideration|never (?:served|entered|implemented|applied|deployed)|not part of|did not (?:figure|feature))\b|"
    r"(?:未|没有)(?:曾|予|实际|投入|被|正式|最终){0,3}(?:采用|使用|选用|启用|应用|投入|纳入)|"
    r"(?:被|予以|决定|明确)排除(?:在本研究之外)?|未入选|不予采用|放弃使用")


_METHOD_GAP = re.compile(
    r"(?i)\b(?:not|never|no)\b.{0,55}\b(?:report(?:ed)?|specify|specified|list(?:ed)?|provide[ds]?|give|given|record(?:ed)?|"
    r"document(?:ed)?|name[ds]?|state[ds]?|identify|identified|mention(?:ed)?|disclose[ds]?|include[ds]?|describe[ds]?|note[ds]?|indicate[ds]?)\b|"
    r"\b(?:unknown|unspecified|undocumented|unreported|omitted|unavailable|missing)\b|"
    r"(?:未|没有|并无|无从|无法)[^。！？；，,]{0,24}(?:填写|列明|展示|披露|定义|给定|登记|载明|记载|记录|说明|注明|提及|交代|给出|提供|列出|标注|标明|写明|指明|披露|确定|明确|详述)|缺失|不详")
_OTHER_DETAIL = re.compile(
    r"(?i)\b(?:operator|observer|researcher|author|technician|assistant|interviewer|staff|annotator|collector|"
    r"personnel|participant|date|timestamp|serial number|funding|cost|price)\b|"
    r"操作[员者]|操作人员|观察员|研究人员|技术员|录入员|记录员|调查员|编码员|姓名|日期|经费|资助|资金|基金|价格|序列号")


def _method_missing(facet, text):
    """Keep full quotes but scope explicit omissions to the field they qualify."""
    if not _METHOD_GAP.search(text):
        return False
    parts = re.split(r"[,，;；]|\b(?:but|whereas|while)\b|但是|然而|但", text, flags=re.I)
    positive = False
    for part in parts:
        relevant = re.search(facet, part, re.I)
        if _METHOD_GAP.search(part):
            if relevant or not _OTHER_DETAIL.search(part):
                return True
        elif relevant:
            positive = True
    return not positive


def _select_sentences(question: str, index: SearchIndex, passages: list[dict],
                      documents: list[dict], max_evidence: int = 5) -> tuple[list[dict], list[dict]]:
    # File selectors and project names already narrowed the search. They are
    # not evidence for the requested fact within a project.
    focus=without_project_names(question,documents)
    scoped=(focus!=question and bool(focus.strip()))
    ranked = _condition_scope(question, index.rank_sentences(focus if scoped else question, passages, top_k=16))
    compound=bool(re.search(r"(?i)compar|differ|contrast|versus|\bvs\b|both|between|changed?|两者|改变|对比|与.+(?:区别|差异)|比较|分别|哪些",focus))
    selected = []
    per_doc: dict[str, int] = defaultdict(int)
    seen = set()
    facet=method_facet(question)
    schema=archive_detail(question)
    data_question = bool(re.search(
        r"(?i)data|dataset|table|spreadsheet|csv|xlsx|value|row|column|"
        r"数据|表格|数值|第[零一二三四五六七八九十百0-9几]+[行列]|[行列](?:号|名|数)|哪[行列]|各[行列]", question))
    min_coverage = 0.40 if data_question else 0.15
    entity_tokens = set(re.findall(r"\b[A-Za-z]{1,4}\d{2,}\b|\b\d{4,}\b", question))
    for candidate in ranked:
        if facet and not re.search(facet,candidate["text"],re.I):
            continue
        if schema and _method_missing(schema, candidate["text"]):
            continue
        if facet and direct_method_lookup(facet):
            sentence = candidate["text"]
            if bool(_METHOD_PLAN.search(question)) != bool(_METHOD_PLAN.search(sentence)):
                continue
            if _METHOD_REJECTED.search(sentence) or _method_missing(facet, sentence):
                continue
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
        if not facet and data_question and candidate.get("coverage", 0) < min_coverage:
            continue
        if not facet and candidate.get("coverage", 0) < min_coverage and candidate.get("score", 0) < 0.45:
            continue
        han = len(re.findall(r"[一-鿿]", candidate["text"]))
        if han >= 4 and selected and candidate["coverage"] < 0.45 * selected[0]["coverage"]:
            continue
        if not facet and len(candidate["text"]) < 40 and han < 4 and not re.search(r"\d", candidate["text"]) and not re.search(
                r"(?i)title|name|who|what is|作者|标题|名称", question):
            continue
        if candidate.get("passage", {}).get("kind") == "heading" and not re.search(
                r"(?i)section|heading|chapter|章节|标题", question):
            # A heading is a locator, not a factual sentence.
            continue
        if not relation_question(question) and re.search(r"(?i)(p[\s-]*value|p\s*[=<>]|percent|percentage|\brate\b|sample size|"
                     r"n\s*=|how many|number of|数量|比例|样本量|多少)", question):
            if not (facet and re.search(r"每(?:秒|分钟|小时|天|周|月|年)",candidate["text"])) and not re.search(r"\d|百分之[零一二三四五六七八九十百]+|[一二三四五六七八九十百]+(?:分之|秒钟?|分钟|小时|天|周|个月|年)", candidate["text"]):
                continue
        if scoped and not facet and selected and not compound:
            # Avoid attaching a marginally related paragraph to a simple lookup.
            if candidate["coverage"]<0.80*selected[0]["coverage"]:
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


def _named_stem(text, path):
    if named_source(text, path):
        return True
    stem = Path(path).stem.casefold()
    if paths_in(text) or not stem or stem in {"report","results","study","paper","data","报告","结果","数据"}:
        return False
    return bool(re.search(r"(?<![a-z0-9_-])"+re.escape(stem)+r"(?![a-z0-9_-])",text))


def _restricted_revision(case, question, library, documents):
    """Use only metadata and filenames, never open restricted records."""
    requested = mentioned_versions(question)
    # A method lookup without a version uses the current revision only.
    facet=method_facet(question)
    if facet and not requested:
        requested=["final"]
    if not requested or paths_in(question) or re.search(r"(?i)\.(md|docx|pdf|xlsx|txt|csv|html|json)\b",question):
        return []
    restricted = {e["path"]:e for e in library.get("permissions",[]) if e.get("restricted")}
    if not restricted:
        return []
    declarations = {d["pointer"]:d for d in case.declared_paths}
    families = set()
    for file in library.get("files",[]):
        if file.get("role")!="document":
            continue
        meta=declarations.get(file.get("declared_pointer"),{})
        families.add((str(meta.get("project") or "").strip(),str(meta.get("title") or "")))
    def number(label):
        m = re.fullmatch(r"(?i)(?:v(?:ersion)?\s*)?(\d+(?:\.\d+)*)",str(label or ""))
        return tuple(int(n) for n in m[1].split(".")) if m else ()
    exact = {number(x) for x in requested if x!="final" and number(x)}
    # Without a manifest, infer only a single unambiguous series. Keep
    # directories distinct and require a terminal, explicitly marked version.
    if facet and not declarations:
        series = {}
        for item in library.get("files", []):
            if item.get("role") != "document":
                continue
            path = Path(item["path"])
            m = re.fullmatch(r"(?i)(.+?)[ ._-]+(?:version|v|rev)[ ._-]*(\d{1,6}(?:\.\d{1,6})*)", path.stem)
            if not m:
                return []
            series.setdefault((path.parent, m[1], path.suffix), {})[item["path"]] = number(m[2])
        if len(series) == 1:
            versions = next(iter(series.values()))
            if len(set(versions.values())) > 1:
                targets = exact or {max(versions.values())}
                return [restricted[path] for path, v in versions.items()
                        if path in restricted and v in targets]
    matches = []
    for item in library.get("files",[]):
        if item["path"] not in restricted:
            continue
        decl = declarations.get(item.get("declared_pointer"),{})
        name = str(decl.get("project") or "").strip()
        v = number(decl.get("version"))
        if not v or (not name and not facet):
            continue
        marker = {"metadata_flat":{"project":name}}
        candidates = project_scope(question, documents+[marker])
        if name and not any(d is marker for d in candidates):
            continue
        sole_family=facet and decl.get("title") and families=={(name,str(decl["title"]))}
        if not sole_family and not name:
            continue
        if not sole_family and not re.search(r"(?<![a-z0-9_-])"+re.escape(name)+r"(?![a-z0-9_-])",question,re.I):
            continue
        if exact and v not in exact:
            continue
        if not exact and "final" in requested:
            newer = [d for d in documents if ((d.get("metadata_flat") or {}).get("project") or "")==name
                     and decl.get("title") and d.get("title")==decl["title"]
                     and number(d.get("version"))>v and d.get("is_current") is not False]
            if newer:
                continue
        matches.append(restricted[item["path"]])
    return matches


def _relevant_unreadable(question: str, library: dict, documents: list[dict]) -> list[dict]:
    text = question.casefold()
    output = []
    for record in library.get("files", []):
        if record.get("readable") is not False and record.get("text_status") not in (
                "no_text_layer", "denied"):
            continue
        path = record.get("path", "")
        if _named_stem(text, path):
            output.append(record)
    return output


def _relevant_restricted(question: str, library: dict) -> list[dict]:
    text = question.casefold()
    output = []
    for entry in library.get("permissions", []):
        if not entry.get("restricted"):
            continue
        path = entry.get("path", "")
        if _named_stem(text, path):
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
    missing = [] if reason == "no_direct_measurement" else _missing_terms(question["question"], index)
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
    if reason == "no_direct_measurement":
        detail = "未找到同时满足问题所列条件的直接测量结果，请核对研究范围、测量指标和原始记录。"
        answer += detail
        missing_evidence.append(dict(kind="requested_measurement", detail=detail))
    if reason == "causal_evidence_missing":
        detail = "仅有相关性、反向关系或待验证的假设都不足以确认所问因果关系。需要核对变量、作用方向和研究范围。"
        answer += detail
        missing_evidence.append(dict(kind="causal_evidence",detail=detail))
    if reason == "unmatched_project":
        detail = "现有项目标签未能匹配问题中的项目，请核对项目全名或补充该项目的记录。"
        answer += detail
        missing_evidence.append(dict(kind="project",detail=detail))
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
    q=question["question"]
    scoped=project_scope(q,documents)
    if fields==["project"] and len(scoped)<len(documents) and not re.search(
            r"(?i)project (?:id|name|code)|which project|what project|项目(?:名|编号|代码)|哪个项目",q):
        return None
    if "project" in fields and len(fields)>1 and not re.search(
            r"(?i)project (?:id|name|code)|which project|what project|项目(?:名|编号|代码)|哪个项目",q):
        fields.remove("project")
    literal=[d for d in documents if named_source(q,d["path"])]
    if literal:
        scoped=literal
    elif paths_in(q) or re.search(r"(?i)\.(?:md|txt|pdf|docx|xlsx|csv|pptx)\b",q):
        return None
    doc_ids = mentioned_doc_ids(q,scoped)
    docs = [doc for doc in scoped if not doc.get("permission",{}).get("restricted") and
            (not doc_ids or doc["doc_id"] in doc_ids)]
    requested_versions=[v for v in mentioned_versions(q) if v!="final"]
    if requested_versions:
        docs=[d for d in docs if any(re.fullmatch(r"(?:v(?:ersion)?\s*)?"+re.escape(v),
              str(d.get("version_label") or d.get("version") or ""),re.I) for v in requested_versions)]
    if not docs:
        return None
    # Duplicate copies are one logical document; do not list them as separate
    # metadata facts unless the question is specifically about duplicates.
    docs = [doc for doc in docs if not doc.get("duplicate_of")]
    if not requested_versions and re.search(r"(?i)final|current|latest|最新|当前|现行|终稿|定稿", question["question"]):
        current = [doc for doc in docs if doc.get("is_current") is not False]
        if current:
            docs = current
    if not doc_ids:
        # Prefer current versions and cap the catalog listing so one question
        # cannot dump every row in a large library.
        docs = sorted(docs, key=lambda item: (0 if item.get("is_current") else 1,
                                              item.get("path", "")))[:6]
    claims,lines,conflicts,missing=[],[],[],[]
    for doc in docs:
        for field in fields:
            primary = (doc.get("metadata") or {}).get(field)
            if not primary or primary.get("value") in (None, "", []):
                if len(docs)==1:
                    missing.append(dict(kind="metadata_field",field=field,detail=doc["path"]))
                continue
            alternatives=[]
            if field in {"authors","year","doi","venue"}:
                for issue in doc.get("metadata_conflicts",[]):
                    if issue["field"]==field:
                        alternatives.extend(x for x in issue.get("alternatives",[])
                                            if x.get("method") in {"sidecar","case_manifest","file_metadata"})
            positions=[]
            for entry in [primary]+alternatives:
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
                        locator={"field": field, "method": method, **{k:entry[k] for k in ("row","column") if entry.get(k) is not None}}, quote=f"{field}: {display}",
                        doc_id=None, question_id=qid, confidence=entry.get("confidence", 0.8),
                        extra={"target_doc_id": doc["doc_id"]},
                    )
                claim_id = pool.new_claim_id()
                evidence["claim_ids"].append(claim_id)
                origin = "case.json#"+str(source) if str(source).startswith("/") else Path(str(source)).name
                if entry.get("row") is not None:
                    origin+=f" 第{entry['row']}行 {entry.get('column',field)}列"
                claim = {
                    "claim_id": claim_id,
                    "question_id": qid,
                    "text": f"《{doc['title']}》的 {field} 为 {display}（来源：{origin}）",
                    "evidence_ids": [evidence["evidence_id"]],
                    "support": "direct" if method != "filename_hint" else "indirect",
                    "confidence": evidence["confidence"],
                }
                claims.append(claim)
                lines.append(f"{field}={display}")
                positions.append(dict(value=value,path=evidence["path"],evidence_id=evidence["evidence_id"]))
            if alternatives:
                conflicts.append(dict(kind="metadata_disagreement",field=field,positions=positions,
                                      note="同一文件的元数据来源不一致，需核对原始署名和出版记录"))
    if not claims:
        return None
    answer = "；\n".join(f"{claim['text']}[{claim['evidence_ids'][0]}]" for claim in claims)
    indirect=any(c["support"]!="direct" for c in claims)
    level="conflicting" if conflicts else "insufficient" if missing or indirect else "sufficient"
    reasons=[]
    if conflicts:
        reasons.append("元数据来源不一致，未裁决")
        answer="来源存在冲突。"+answer
    if missing:
        reasons.append("所问字段未完整提供")
        answer+="。缺少字段 "+"、".join(x["field"] for x in missing)
    if indirect:
        reasons.append("部分字段只有文件名线索，未找到独立来源")
    return {
        "question_id": qid,"question": question["question"],"intent": "metadata",
        "answer":answer,"answer_short":"；".join(lines),"claims":claims,
        "citations":[claim["evidence_ids"][0] for claim in claims],
        "evidence":[pool.by_id[eid] for claim in claims for eid in claim["evidence_ids"]],
        "uncertainty":dict(level=level,score=0.9 if not reasons else 0.5,reasons=reasons,
                           missing=missing,next_steps=["核对原件或补充书目记录"] if reasons else []),
        "conflicts": conflicts,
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
    scoped = project_scope(question["question"],documents)
    docs = {doc["doc_id"]: doc for doc in scoped}
    claims = []
    lines = []
    conflicts = []
    for chain in chains:
        members = [docs[doc_id] for doc_id in chain["members"] if doc_id in docs]
        if not members or not family_match(question["question"], members):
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
                if re.search(r"(?i)change|changed|difference|compare|differ|revised|版本差异|修订|变化|差异|区别|变更|改变|改动|不同",
                             question["question"]):
                    summary = difference.get("summary")
                    if summary:
                        quote_evidence = []
                        for text_value in _method_diff_blocks(newer, older, question["question"]):
                            evidence = pool.add_quote(newer, text_value, question_id=qid)
                            if evidence:
                                quote_evidence.append(evidence)
                        for text_value in _method_diff_blocks(older, newer, question["question"]):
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
                            if evidence.get("doc_id") == newer["doc_id"] and added_claims < 10:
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
                            elif evidence.get("doc_id") == older["doc_id"] and removed_claims < 10:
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
            "text": f"{entry['path']} 的管理状态：{status}（文件系统权限：{entry.get('scope')}）",
            "evidence_ids": [evidence["evidence_id"]],
            "support": "direct" if doc else "indirect",
            "confidence": evidence["confidence"],
        })
        lines.append(f"{entry['path']}: {status}")
    # If the question asks what the version/administrative note says, quote the
    # relevant line from the note rather than paraphrasing it.
    if re.search(r"(?i)version note|note|说明|备注|记录", text):
        needles = [Path(entry["path"]).name for entry in relevant if entry.get("path")]
        seen_notes = set()
        for note in library.get("version_notes", []):
            for line in re.split(r"\n(?![ \t])", str(note.get("text", ""))):
                line = line.strip(" -\t")
                key = collapse_ws(line).casefold()
                if key in seen_notes:
                    continue
                seen_notes.add(key)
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
        kind = group["kind"]
        if kind == "exact_sha256":
            basis = "文件 SHA-256 相同"
        elif kind == "identical_text":
            basis = "提取文本规范化空白后相同，文件哈希不完全相同"
        else:
            basis = f"词片段 Jaccard 相似度 {group['similarity']:.4f}，仅提示人工复核"
        action = ("保留各自的项目或版本记录" if group.get("retained_for_provenance") else
                  "未合并" if kind == "near_duplicate_unmerged" else f"主副本为 {group['canonical_path']}")
        # Keep hash evidence for distinct versions in separate claims.
        for doc in members:
            claim_id = pool.new_claim_id()
            evidence = pool.add_hash(doc, question_id=qid, claim_id=claim_id)
            version = f"（{doc['version']}）" if doc.get("version") else ""
            claims.append({
                "claim_id": claim_id,
                "question_id": qid,
                "text": (f"{group['group_id']}：{doc['path']}{version}，SHA-256 前缀 "
                         f"{doc['sha256'][:12]}，{basis}，{action}"),
                "evidence_ids": [evidence["evidence_id"]],
                "support": "direct",
                "confidence": 0.99 if kind == "exact_sha256" else 0.85,
            })
        lines.append(f"{group['group_id']}：{len(members)} 个文件，{basis}")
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
    scoped=project_scope(question["question"],documents)
    if len(scoped)<len(documents):
        named={d["doc_id"] for d in scoped}
        search_doc_ids=named if not search_doc_ids else search_doc_ids.intersection(named)
        if not search_doc_ids:
            return [],[],[]
    sheets = sheet_labels(question["question"]) if exclusion_id(question["question"]) or decision_id(question["question"]) else set()
    fused: dict[str, dict] = {}
    logs = []
    queries = subqueries(question["question"])
    for query_index, query in enumerate(queries):
        hits = index.search(query["query"], top_k=16, doc_ids=search_doc_ids, sheet_names=sheets)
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
        hits = index.search(question["question"], top_k=16, include_duplicates=True, doc_ids=search_doc_ids, sheet_names=sheets)
        logs.append(index.search_log_entry(
            {"kind": "fallback_all_versions", "query": question["question"], "terms": []}, hits))
        passages = hits
    facet=method_facet(question["question"])
    if facet:
        candidates=[dict(p,score=6.0) for p in index.passages
                    if p.get("role")=="document" and not p.get("duplicate_of")
                    and (not sheets or str((p.get("locator") or {}).get("sheet","")).casefold() in sheets)
                    and re.search(facet,p["text"],re.I)]
        candidates,_ = _filter_passages(candidates,question["question"],documents,"method")
        logs.append(index.search_log_entry(dict(kind="method_terms",query=question["question"]),candidates))
        return candidates[:32],[],logs
    filtered, historical = _filter_passages(passages, question["question"], documents, intent)
    if not filtered and historical and not method_facet(question["question"]):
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


_COLLECTION_TOPIC = re.compile(
    r"(?i)measurement (?:source|approach|method|device)|recording (?:setup|equipment)|observation(?:al)? methods?|field methods?|sampling (?:schedule|method)|data sources?|"
    r"data (?:acquisition|gathering)|observations? were collected|(?:instrument|platform) (?:or |shift)|"
    r"观测的规定方式|采集(?:地点|设备|仪器|手段)|录音设备|采样方式|数据来源|观测方法|采集工具|资料来源|样本来源|取样方式|(?:recording|collection) (?:method|approach|procedure)|collection of [a-z -]{0,48}(?:records|data)|"
    r"(?:collecting|gathering) [a-z -]{0,44}data|(?:data|observations?) (?:was|were) obtained|获取语料|观测方式|获取方式|采集手段|数据的获取|gathered data|feedback was collected|(?:collection of|gathering) (?:written )?feedback|数据是怎么收集|data[- ](?:gathering|collection|acquisition)|collect(?:ing|ed)? (?:data|observations)|"
    r"data (?:was|were|is|are) (?:collected|gathered)|collection (?:method|procedure|technique)|数据(?:收集|采集|获取)|收集方式|采集方式|收集数据|采集数据|(?:收集|采集)(?:流程|手段|方法|途径|过程|[一-鿿]{1,10}数据)")
_ADMIN_CHANGE = re.compile(
    r"(?i)\b(?:funding|budget|author(?:ship)? (?:list|order)|meeting|planning meetings|venue|file format|storage|"
    r"servers?|shared drive|filenames?|reimbursement|grant|document format|file naming|unchanged|"
    r"archive room|stored|data retention|retention period|database migration|seminar|report format|report template|reformatted|purchased|quarterly report|"
    r"poster (?:presentation|session)|purchase order|double.booked|supplier discount|report (?:was )?(?:later )?translated|"
    r"files? .{0,58}(?:renamed|deleted|kept for)|per diem|meal expenses|(?:were|are|was) archived|migrating .{0,30}database|(?:first|second|lead) author|author order|deleting raw|billing|expense claim)\b"
    r"|存放|存储|资料室|会议|经费|预算|署名|作者名单|(?:文件|文档|报告)格式|文件名|服务器|报销|"
    r"保留策略|保存期限|保留期限|数据库迁移|研讨会|采购|课题组例会|海报展示|第一作者|第二作者|作者顺序|场地预订|报告翻译|翻译(?:研究)?报告|报告模板|更换.{0,15}供应商|迁移.{0,16}数据库")


def _method_diff_blocks(doc, previous, question):
    for span in changed_blocks(doc, previous):
        if _COLLECTION_TOPIC.search(question) and _ADMIN_CHANGE.search(span):
            if re.search(r"(?i)视频会议.{0,45}(?:采集|收集|录制|访谈)|(?:recorded|collected|captured) .{0,55} (?:via|on|using) .{0,30}(?:meeting|server)|recorded observations .{0,100}server",span):
                yield span
            continue
        yield span


_ANALYSIS_Q = re.compile(r"(?i)statistical (?:treatment|technique|procedure|analysis|analyses|methods?|approach|model)|分析方法|统计分析|统计方法|统计模型|分析策略")
_FINDING_Q = re.compile(r"(?i)\b(?:reported |study |main |research )?findings?\b|(?:reported|main|study) results?\b|实证发现|实证结果|实证结论|报告的(?:结论|结果)|研究结论|报告发现|研究发现|研究结果|主要发现|报告的结果")

def _comparison_topic(text):
    selected = [name for name, pattern in (("collection", _COLLECTION_TOPIC),
                ("analysis", _ANALYSIS_Q), ("finding", _FINDING_Q)) if pattern.search(text)]
    return selected[0] if len(selected) == 1 else None


_ANALYTIC_SPAN = re.compile(
    r"(?i)\b(?:analysts?|statistic(?:al|ally|s)|analy[sz](?:ed|is)|model(?:s|led|ed|ling|ing)?|"
    r"t.tests?|paired tests?|statistical tests?|fitted(?! with)|regressed|bootstrapped|intervals were estimated|"
    r"examined|assessed|evaluated|type.token|curve.fitting|mixed.effects?|regression|inferential|descriptive|anova|chi.square|t.test|tallied|"
    r"counted|frequency counts?|computed|estimated|clustered|correlation|calculated|"
    r"compared .{0,40}(?:frequency|averages?|means?|scores?))\b|"
    r"统计|拟合|建模|模型|回归|检验|方差分析|对.{0,24}进行分析|收集的数据|机器学习分类器|模式识别|变化点分析|收集到的.{0,18}(?:转化|分析|编码)|计算.{0,16}(?:均值|频率|比例)")
_COLLECTION_SPAN = re.compile(
    r"(?i)\b(?:observers?|participants? (?:described|named|typed|submitted|completed|read|heard|filled|wrote)|"
    r"deploying|distribute|mount|collect|log|extract|capture|uploaded|recruiting|recorders?|rated|crowdsourced|uploaded|tracked|photographed|answered|coded from|streamed|deployed|"
    r"installed|fitted with|placed|mounted|digitized|intercepted|visited|surveyed|monitored|"
    r"timestamps?|photographs? were taken|record(?:ed|ings?)?|transcrib(?:e|ed)|captured|gathered|sampled|observed|observations?|"
    r"interviewed|fieldworkers?|administered|obtained|compiled|recruited|logged|extracted|collected|"
    r"elicited|conducted|asked|wore|submit(?:ted)?|prompted|logging|typed|completed a .{0,24}test)\b|"
    r"采集|收集|日记|录音|目测|时间戳|日志|遥感|传感器|探测|布设|部署|采样|抽取|实地|安装|逐段标注|观察(?:来自|数据|通过|改为)|"
    r"记录|受试者|被试|参与者|访谈|问卷|录制|扫描|提取|测点|观测站|监测|定点|传感|视频抽帧|手工读取|自动获取|现场测量")
_FINDING_SPAN = re.compile(
    r"(?i)\b(?:findings?|results?|reported|found|concluded|communities described|revealed|showed|indicated|suggested|"
    r"averaged|reached|accounted for|was associated|were associated|declined|improved|rose|fell|dropped|grew|remained|exceeded|narrowed|widened|persisted|peaked|"
    r"became|shifted|emerged|explained|preserved|reflected|more|significantly|varied (?!settings)|differed|depended|appeared|tended|outperformed|higher|lower|was (?:absent|present)|effect was observed|observed as|"
    r"more often|less often|most(?:ly)?|often|more likely|increased|decreased|favored)\b|"
    r"发现|结果(?!报告)|显示|表明|倾向于|更倾向|更容易|更频繁|高于|低于|显著增加|显著减少|上升|下降|增加了|减少了|高出|低出|结果表明|差异达到|差异显著|高了|低了")


def _facet_spans(doc, other, topic):
    """Keep original sentences, excluding unchanged text and other aspects."""
    def sentences(d):
        for block in d.get("blocks", []):
            if block.get("section") == block["text"].strip():
                continue
            for sentence in split_sentences(block["text"]):
                yield sentence["text"]
    prior = {" ".join(s.split()) for s in sentences(other)}
    choices = []
    for line in sentences(doc):
        if " ".join(line.split()) in prior:
            continue
        if _ADMIN_CHANGE.search(line) and not re.search(
                r"(?i)定性发现|(?:视频|线上)会议.{0,55}(?:采集|收集|录制|访谈|记录)|recorded observations .{0,100}server",line):
            continue
        if re.search(
                r"(?i)\b(?:will (?:extract|conduct|collect|record)|conducted .{0,45}interviews?|"
                r"(?:retrieve[ds]?|imported|downloaded|sampled|photographed|digitized) (?:from|archived|raw)|"
                r"(?:propose|proposed) (?:counting|tallying|tracking|gathering|photographing|surveying)|"
                r"logs were (?:exported|extracted)|collect performances|video frame counts|placed .{0,28}cameras|"
                r"propose (?:to )?(?:using|measur|record|deploy|assess|collect|extract|analy[sz]|install|monitor|conduct|survey|recruit)\w*|"
                r"(?:must|shall) (?:deploy|use|record|collect|monitor|obtain|place|measure)|"
                r"(?:pulled|reviewed) .{0,48}(?:records|footage|logs)|field staff (?:used|gathered))\b|"
                r"(?:拟|规定|实际)(?:改为|改)?(?:用|采用|使用|通过|搭载|发放).{0,36}(?:仪|观测|卫星|航拍|相机|记录|采集|提取|计时|录制|拍摄|问卷|反演|传感|探空)|调取|发放.{0,6}问卷|刷卡时间戳|抓取|规定.{0,36}(?:仪器|观[测察]员|记录表|测量|测定|设备|采样)|结果报告.{0,42}(?:录音|记录|采集|监测站|调取|采样|问卷|提取|观测|访谈)",line):
            kind = "collection"
        elif re.search(r"(?i)^(?:the )?(?:findings?|results?) (?:show|indicate)|发现|结果显示|结果表明|显著上升|显著下降",line):
            kind = "finding"
        elif re.search(r"(?i)^(?:.{0,32}分析(?:采用|使用|运用|通过)|采用.{0,18}(?:模型|检验))|\b(?:fitted(?! with)|regressed|t-tests?|analysis of variance)\b",line):
            kind = "analysis"
        elif re.search(
                r"(?i)\b(?:gathered|captured|scraped|distributed .{0,25}questionnaires?|conducted .{0,40}interviews?|"
                r"recorded (?!as\b)|analysts? (?:transcribed|coded .{0,35}from video))\b|"
                r"系统记录|受试者.{0,18}口头复述",line) and not re.search(
                r"(?i)\b(?:reported|found|showed|observed as|revealed)\b|发现|显示",line):
            kind = "collection"
        elif re.search(r"(?i)\b(?:counted|computed|statistical models?|statistically analy[sz]ed)\b|^(?:the )?(?:collected data|data (?:were|was) analy[sz]ed)|^.{0,38}收集(?:到)?的.{0,30}(?:分析|统计|模型|编码)",line):
            kind = "analysis"
        elif re.search(r"(?i)\b(?:participants? reported (?:their|daily)|fixation (?:times?|duration)|participants? (?:completed|submitted|named|read)|analysts? (?:compiled|extracted)|field recordings|fieldworkers?|observers?)\b|观察通过",line):
            kind = "collection"
        elif _FINDING_SPAN.search(line) and not re.search(r"(?i)\b(?:analysts?|observers?)\b|收集的数据",line):
            kind = "finding"
        elif _ANALYTIC_SPAN.search(line):
            kind = "analysis"
        elif _COLLECTION_SPAN.search(line):
            kind = "collection"
        else:
            kind = None
        choices.append((line,kind))
    # A standalone method statement may name only a domain-specific instrument.
    if topic == "collection":
        core = [(line,kind) for line,kind in choices if not re.search(
            r"(?i)because|due to|in order to|to reduce|, so (?:the|v[0-9])|由于|为了|因为",line)]
        if len(core) == 1 and core[0][1] is None and re.search(
                r"(?i)diar(?:y|ies)|survey|questionnaire|interview|camera|recording|instrument|form|"
                r"satellite|observatory|radar|imagery|video|footage|archival|photographs?|interviews?|loggers?|recorders?|sensor|handwritten|logbook|device|corpus|tracking|microphone|annotat|"
                r"采样|填写|测量|朗读|实验任务|标注|转写|眼动|录音|设备|仪器|样本|招募|阅读|对话|取样|平台",
                core[0][0]):
            return [core[0][0]]
    return [line for line, kind in choices if kind == topic][:10]


def _comparison_pair(question, library, documents, pool, index, versions, topic):
    """Compare only the requested endpoints, without inferring intermediate history."""
    text, qid = question["question"], question["question_id"]
    restricted = _relevant_restricted(text, library)
    unreadable = _relevant_unreadable(text, library, documents)
    def missing(reason):
        return _abstain(question, library, documents, index, reason,
                        restricted=restricted, unreadable=unreadable)
    if restricted or unreadable:
        return missing("permission_limited" if restricted else "unreadable_source")
    scoped = project_scope(text, documents)
    by_id = {d["doc_id"]: d for d in scoped if d.get("role") == "document"
             and not d.get("duplicate_of") and not d.get("permission", {}).get("restricted")}
    candidates = []
    for chain in library.get("version_chains", []):
        members = [by_id[k] for k in chain["members"] if k in by_id]
        if not family_match(_FINDING_Q.sub("", text) if topic == "finding" else text, members):
            continue
        labels = {d["doc_id"]: re.sub(r"(?i)^v(?:ersion)?\s*", "", str(d.get("version"))) for d in members}
        pair = [[d for d in members if labels[d["doc_id"]] == v] for v in versions]
        if all(pair):
            if any(len(group) != 1 for group in pair):
                return missing("ambiguous_version")
            candidates.append([group[0] for group in pair])
    if len(candidates) != 1:
        return missing("missing_or_ambiguous_version_pair")
    pair = candidates[0]
    groups = [_facet_spans(doc, pair[1-i], topic) for i, doc in enumerate(pair)]
    if not all(groups):
        return missing("no_two_sided_topic_evidence")
    claims, evidence = [], []
    for doc, spans in zip(pair, groups):
        for span in spans:
            cid = pool.new_claim_id()
            ev = pool.add_quote(doc, span, question_id=qid, claim_id=cid)
            if not ev:
                return missing("unverified_version_span")
            evidence.append(ev)
            claims.append(dict(claim_id=cid, question_id=qid, text=f"{doc['name']}（{doc['version']}）：{span}",
                               evidence_ids=[ev["evidence_id"]], support="direct", confidence=0.78))
    answer = _compose_answer(claims, pool)
    return dict(question_id=qid, question=text, intent="version", answer=answer,
                answer_short=truncate(answer, 260), claims=claims,
                citations=[e["evidence_id"] for e in evidence], evidence=evidence,
                abstained=False, conflicts=[], coverage=_coverage(library, documents, text),
                historical_evidence=[], uncertainty=dict(level="sufficient", score=0.78,
                reasons=["explicit_version_pair"], missing=[], next_steps=[]),
                search_log=[dict(kind="version_pair", query=text, hit_count=len(evidence), miss_reason=None)])


def _revision_reason(question, library, documents, pool):
    """Extract a stated method-change rationale from the newer of two adjacent versions."""
    text, qid = question["question"], question["question_id"]
    versions = {v for v in mentioned_versions(text) if v != "final"}
    if (len(versions)!=2 or question.get("scope") or paths_in(text)
            or _relevant_restricted(text,library) or _relevant_unreadable(text,library,documents)):
        return None
    method = r"data[- ]collection|collect(?:ing|ed)? data|method|survey|interview|questionnaire|observation|recording|sampling|annotation|diar(?:y|ies)|数据收集|收集方式|自动解析器|标注方式|评分|抽样|眼动|数据采集|采样|方法|采集|问卷|访谈|录音|测量|观察"
    if not re.search(method+r"|that change|this change|这一变|此变|这种变",text,re.I):
        return None
    scoped = project_scope(text,documents)
    if any(named_source(text,d["path"]) for d in documents):
        return None
    by_id = {d["doc_id"]:d for d in scoped if d.get("role")=="document" and
             not d.get("duplicate_of") and not d.get("permission",{}).get("restricted")}
    pairs = []
    for chain in library.get("version_chains",[]):
        for rel in chain.get("relations",[]):
            new,old = by_id.get(rel["from"]),by_id.get(rel["to"])
            if new and old and {re.sub(r"(?i)^v(?:ersion)?\s*","",str(d.get("version"))) for d in [new,old]}==versions:
                pairs.append((new,old))
    if len(pairs)!=1:
        return None
    doc,prior = pairs[0]
    # A change to storage, attribution or meeting logistics is not a
    # method change just because its sentence mentions an interview.
    source = " ".join(block["text"] for block in doc.get("blocks",[]))
    hits=[]
    for block in doc.get("blocks",[]):
        for s in split_sentences(block.get("text","")):
            line=s["text"]
            if len(line)>360 or line in prior.get("text","") or _ADMIN_CHANGE.search(line):
                continue
            if line.rstrip().endswith(("?", "？")):
                continue
            if not re.search(r"(?i)because|due to|owing to|to avoid|in order to|to reduce|so that|, so (?:the |we |v[0-9]+ )|因为|由于|为了|缘于|原因是",line):
                continue
            if not re.search(r"(?i)switch|replac|chang|shift|mov(?:ed|ing) from|adopt|introduced|决定.{0,22}(?:采用|引入)|转为|改为|改用|转向|改成|变更|替代|取代|调整为",line):
                continue
            if re.search(r"(?i)hypothetical|might have|possibly|speculat|may have|not because|not (?:adopted|selected|chosen|changed)|did not (?:adopt|switch|choose|change|replace)|would have|could have|perhaps|post hoc|retrospect|future (?:study|project)|if (?:we|the team)|提出疑问|猜测|如果|将来|并非|并不|事后|或许|假如|可能(?:是|因为|由于|采用|改|将)|推测|未说明|尚未|未改变",line):
                continue
            # The new procedure may have a domain-specific name. Require
            # an independent mention outside the rationale in the new report.
            other = source.replace(line,"")
            terms = re.findall(r"(?=([一-鿿]{4}))",line.casefold())
            repeated = any(m[0] in other.casefold() for m in re.finditer(
                r"[a-z]{5,}",line.casefold()) if m[0] not in {"study","research","because","changed","participants","collection"})
            explicit_target = re.search(r"(?i)\b(?:adopted|switched to|introduced|chose) (?:the )?v" +
                                        re.escape(re.sub(r"(?i)^v", "", str(doc.get("version")))) + r"\b", line)
            if not explicit_target and not re.search(method,line,re.I) and not repeated and not any(term and term in other for term in terms):
                continue
            hits.append((line,block))
    if len(hits)!=1:
        return None
    line,block=hits[0]
    cid=pool.new_claim_id()
    ev=pool.add_quote(doc,line,question_id=qid,claim_id=cid,source_block=block)
    if not ev:
        return None
    ids=[ev["evidence_id"]]
    claim=dict(claim_id=cid,question_id=qid,text=line,evidence_ids=ids,support="direct",confidence=0.82)
    return dict(question_id=qid,question=text,intent="version",answer=_compose_answer([claim],pool),
                answer_short=line,claims=[claim],citations=ids,evidence=[ev],abstained=False,conflicts=[],
                coverage=_coverage(library,documents,text),historical_evidence=[],
                uncertainty=dict(level="sufficient",score=0.82,reasons=["explicit_method_change_reason"],missing=[],next_steps=[]),
                search_log=[dict(kind="revision_reason",query=text,hit_count=1,miss_reason=None)])


def asks_for_reason(text):
    return bool(re.search(r"(?i)\bwhy\b|\breasons?\b|\brationale\b|what (?:(?:specific |documented )?(?:condition|factor|issue|event|problem) )?(?:prompted|motivated|led to|caused)|为什么|原因|为何|缘由|出于何种|理由|动机",text))


_PREFIX_SITE = re.compile(r"^(?:在([^，,。？]{2,30})|(?:[Ii]n )?([A-Z][\w-]*(?: [A-Z][\w-]*){0,5})(?=,\s*(?i:did|does|can|was|were)\b))[，,]\s*")


_NESTED_VENUE = re.compile(
    r"\s+(?i:at|in) (?:the )?([A-Z][\w-]*(?: (?:of |and |of the )?[A-Z][\w-]*){0,5}) in "
    r"([A-Z][\w-]*(?: [A-Z][\w-]*){0,4})(?![\w-])")


def mentions_site(name,text):
    # Retain the venue as well as its town. A town-wide result is insufficient.
    nested=re.fullmatch(r"([一-鿿]{2,8})的([一-鿿]{2,16}?)(?:里|中|内)?",name)
    if nested:
        pattern=(r"(?:^|在|于|来自|仅凭|根据|针对|[，,。:：、\s])"+re.escape(nested[1])+
                 "的?"+re.escape(nested[2])+r"(?=的|开展|进行|实施|内|里|中|所|仅|观|采集|收集|提供|发现|[，,。:：、\s]|$)")
        return bool(re.search(pattern,text))
    if re.search("[一-鿿]",name):
        return bool(re.search(r"(?:^|在|于|来自|据|仅凭|根据|通过|[，,。:：、\s])"+re.escape(name)+
                              r"(?=的|开展|进行|实施|接受|发现|完成|仅凭|一份|一项|当地|仅有|研究|观测|观察|随机|试验|实验|[，,。:：、\s]|$)",text))
    # A whole place name is needed. East Milton and Milton Park are distinct.
    return bool(re.search(r"(?i:(?:^|在|于|\b(?:in|at|over|from|across|within|of|among) (?:the )?)"+re.escape(name)+
                          r")(?![A-Za-z0-9_-]| [A-Z][a-z]+(?![A-Za-z]))",text))


def _population_order(question):
    """Put an explicit population and town after the outcome for pair matching."""
    if re.match(r"(?i)^(?:did|does) .+? cause ",question):
        question=re.sub(r" (?:specifically )?for ([a-z -]+?) in ([A-Z][\w-]*(?: [A-Z][\w-]*){0,3})[?.]?$",r" among \1 in \2?",question)
    lead=re.fullmatch(r"Among ([a-z -]+) in ([A-Za-z][\w-]*(?: [A-Za-z][\w-]*){0,3}), (did|does) (.+?)[?.]?",question)
    if lead:
        return lead[3].capitalize()+" "+lead[4]+" among "+lead[1]+" in "+lead[2]+"?"
    prefix=re.fullmatch(r"In ([A-Z][\w-]*(?: [A-Z][\w-]*){0,3}), (did|does) (.+?) among ([a-z -]+)[?.]?",question)
    if prefix:
        return prefix[2].capitalize()+" "+prefix[3]+" among "+prefix[4]+" in "+prefix[1]+"?"
    return question


def _place_first(question):
    """Separate a trailing location before looking for causal markers."""
    question=_population_order(question)
    question=re.sub(r"^在([一-鿿]{2,10})[，,]([一-鿿]{2,16})中[，,]",r"在\1的\2中，",question)
    question=re.sub(r"^(?!在)([一-鿿]{1,7}[镇村市县])的([一-鿿]{2,16})中[，,]",r"在\1的\2中，",question)
    if re.match(r"在[^，,]{2,28}的[^，,]+[中里][，,]",question):
        question=re.sub(r"(?:是否会|会不会)(?:让|使)(.+?)发生变化",r"是否导致\1的变化",question)
        question=re.sub(r"是否会(导致|引起|造成)",r"是否\1",question)
        question=question.replace("的提升是否","的提高是否")
    end = re.fullmatch(r"(.+?)[，,]\s*在([一-鿿]{2,15})[?？]?",question)
    if end:
        return "在"+end[2]+"，"+end[1]+"？"
    cause_last = re.fullmatch(r"([一-鿿]{1,7}?(?:镇|城|县|市|村|川|乡))的(.+?)的?(变化|上升|增加|下降|减少)"
                              r"是(?:因为(.+?)|(?:由)?(.+?)(?:造成|引起|导致)的)吗[？?]?",question)
    if cause_last:
        return "在"+cause_last[1]+"，"+(cause_last[4] or cause_last[5])+"是否导致"+cause_last[2]+"的变化？"
    return question


def _active_relation(question):
    """Turn a passive causal question into cause-first order, keeping qualifiers."""
    if " among " in question:
        question=re.sub(r"^(Did|Does) changes in ",r"\1 ",question)
        question=re.sub(r" (?:lead to|affect) ", " cause ",question,count=1)
    question=re.sub(r"是否使(.+?)发生了?变化",r"是否导致\1的变化",question)
    question = _NESTED_VENUE.sub("",question,count=1)
    question = re.sub(r"(是否因.+?)在[一-鿿]{1,6}?(?:镇|县|村|市|乡)发生了?变化",r"\1而变化",question) if "而" not in question else question
    result = re.fullmatch(r"(?i)did (.+?) (?:result from|follow from|come from|because(?: of)?) (.+?)[?.]?",question)
    if result:
        cause = re.sub(r"(?i)^changes? in ","",result[2])
        cause = re.sub(r"(?i) (?:was |were )?(?:enlarged|increased|decreased|changed|rose|caused it|caused them)(?= (?:in|at) |$)","",cause)
        effect = re.sub(r"(?i)^changes? in ","",result[1])
        effect = re.sub(r"(?i) (?:increase|decrease|change|rise|fall|improve)(?= (?:in|at) |$)","",effect)
        cause = re.sub(r"(?i), or did (?:something else|another factor) (?:move|affect|change) both$", "", cause)
        return "Did "+cause+" cause "+effect+"?"
    direct = re.fullmatch(r"(?i:(did|does) (.+?) (?:increase|decrease|reduce|raise|lower) (.+?))"
                          r" ((?:in|at) [A-Z][\w-]*(?: [A-Z][\w-]*){0,3})[?.]?",question)
    if direct and not re.search(r"(?i)\b(?:cause|drive|alter)\b",question):
        return f"Did {direct[2]} cause {direct[3]} {direct[4]}?"
    question = re.sub(r"的增大会导致(.+?)吗[?？]?$",r"的增加是否导致\1？",question)
    question = re.sub(r"(?<=.{3})(?:增加|增大)是否导致(.{2,}?)(减少|增加|下降|上升)[？?]?$",
                      r"是否导致\1的\2？",question) if "的增加是否" not in question else question
    question = re.sub(r"是否让(.+?)发生了?变化",r"是否导致\1的变化",question)
    if re.match(r"^[一-鿿]{1,6}(?:镇|村|市|县)的",question):
        question = re.sub(r"是否(?:提高|降低)了", "是否导致", question)
    m = re.fullmatch(r"(.+?)[，,]?(?:是否(?:是)?|是)(?:由|被)(.+?)(?:所)?(?:导致|引起|造成|引发|致使|改变|影响)(?:的?变化|的|了)?吗?[？?。]?",question)
    if m:
        effect = re.sub(r"(?:发生变化|的变化|的改变|的升高|的增加|的提高|的下降|的提升|的?上升)$","",m[1])
        cause = re.sub(r"的(?:改变|变化|提高|升高|增加|调整|降低|减少|下降|延长|缩短)$","",m[2])
        cause = re.sub(r"(?<=.{3})(?:增大|延长|增加)$","",cause)
        return cause+"是否导致"+effect+"？"
    m = re.fullmatch(r"(?i)(?:was|were|is|are|has|have) (.+?) (?:been )?"
                     r"(?:caused(?: to change)?|changed|altered|affected|driven|influenced|increased|reduced|shifted(?: upward| downward)?) by (.+?)[?.]?",question)
    if not m:
        return question
    effect = re.sub(r"(?i)^(?:the )?(?:changes?|shifts?|increase|decrease) in ","",m[1])
    cause = re.sub(r"(?i)^(?:changes?|shifts?) in ","",m[2])
    site = re.search(r" (?:in|at) [A-Z][\w-]*(?: [A-Z][\w-]*){0,4}$",cause)
    if site:
        effect += site[0]
        cause = cause[:site.start()]
    return "Did "+cause+" cause "+effect+"?"


_CALENDAR_YEAR = r"(?<!\d)(?:1[5-9]|20)\d{2}(?!\d)"


def _study_time(question):
    """Isolate a single calendar-year adjunct without losing other qualifiers."""
    years=re.findall(_CALENDAR_YEAR,question)
    if len(years)!=1:
        return question,None
    year=years[0]
    for pattern in (rf"^(?:[Ii]n|[Dd]uring) (?:the year )?{year},\s*",
                    rf" (?:in|during) (?:the year )?{year}(?:, the (?:study year|year of the study))?(?=[?.]?$)",
                    rf"^(?:在|于)?{year}年(?:期间|的?(?:研究|实验|试验)中)?[，,]?\s*",rf"(?:在|于){year}年"):
        cleaned,n=re.subn(pattern,"",question,count=1)
        if n:
            return cleaned,year
    return question,None


def _conducted_in(text,year):
    """Publication years cannot by themselves establish the experimental year."""
    single=len(set(re.findall(_CALENDAR_YEAR,text)))==1
    month=r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    for hit in re.finditer(r"(?<!\d)"+year+r"(?!\d)",text):
        before=text[:hit.start()]
        after=text[hit.end():]
        # Prefer the event most directly associated with the year. In a
        # multi-year sentence only an explicit study event is sufficient.
        if re.search(r"(?i)\b(?:conducted|run|performed|carried out|undertaken|held|took place) (?:in|during) (?:the year |"+month+r" )?$",before):
            return True
        if re.match(r"年(?:[一二三四五六七八九十\d]{1,2}月)?(?:开展|实施|进行|完成|启动)",after):
            return True
        if not single:
            continue
        if re.search(r"(?i)\b(?:published|released|reported|printed|appeared|publication|accepted|registered|submitted|posted|preprint|archived|reprinted)\b[^,;.!?]{0,48}$|(?:发表|出版|刊登|公布|投稿|注册|报道|接收)(?:于|在)?$",before):
            continue
        # A fronted date often modifies a later metadata verb rather than
        # the trial itself ("In 2012 the protocol ... was registered").
        clause=re.split(r"[.;!?。；！？]|, (?:and|but) ",after,maxsplit=1)[0]
        if re.search(r"(?i)\b(?:registered|published|accepted|submitted|released|reprinted|archived)\b",clause):
            continue
        if re.match(r"年[^，,。；;]{0,14}?(?:发表|出版|刊登|发布|公布|接收|报道|注册|投稿|上线|印发)",after):
            continue
        if re.search(r"(?i)\b(?:in|during) $",before) or re.match(r"年",after) or re.match(r" (?i:randomized|randomised|experiment|trial)\b",after):
            return True
    return False


def relation_question(question):
    question,_=_study_time(question)
    question=_active_relation(_PREFIX_SITE.sub("",_place_first(question),count=1))
    if re.search(r"是否因(?:为)?[^，。？?]{1,50}而",question):
        return "causal"
    if re.search(r"(?i)^(?:did|does|do|can|could|has|is|was)\b.+?\b(?:cause[ds]?|alter|drive|push|causal(?:ly|ity)?)\b|"
                 r"(?:是否|能否|有无).{0,20}(?:导致|引起|引发|造成|因果|提升了|减少了|带来|改变了)",question):
        return "causal"
    if re.search(r"(?i)\b(?:association|correlation)\b|关联|相关性|相关关系",question) and re.search(
            r"(?i)\b(?:observed|between|association with|correlation with)\b|观察|之间|与.+(?:关联|相关)",question):
        return "association"
    return None


_PASSIVE_EFFECT = re.compile(
    r"(?i)\b(?:due to\b|(?:was|were|is|are|been)\s+(?:(?:significantly|directly|substantially)\s+)?"
    r"(?:raised|increased|changed|altered|reduced|decreased|affected|driven|influenced) by\b)")


def relation_evidence(text,question=""):
    # 计划 can be part of a metric (scheduled vs. actual time). Mask
    # only that shared label for classification, preserving source offsets.
    if "计划" in text and "计划" in question:
        for label in re.findall(r"计划(?!在|将|于|开展|通过|对|研究|检验|分析|比较|评估|测试|进行|验证)"
                                r"[一-鿿]{0,8}?(?:时间|时长|间隔|时刻|偏差|差值|差距|误差|值|延迟|周期|进度|数量)",question):
            text=text.replace(label,"指标")
    if re.search(r"(?i)propos(?:e|ed|al)|future (?:trial|study|test|randomized)|plan(?:s|ned)? to (?:test|investigate)|hypothesi[sz]|no data|data (?:are |is )?unavailable|"
                 r"not (?:yet )?(?:tested|examined)|did not (?:test|examine)|预注册|拟开展|未检验|未报告结果|"
                 r"拟在|将开展|未来将|拟进行|计划|假说|假设|没有数据|暂无数据|尚无数据|缺乏数据",text):
        return None
    if _PASSIVE_EFFECT.search(text) and re.search(r"(?i)\brandomi[sz]ed\b", text):
        if not re.search(r"(?i)\b(?:whether|cannot|could not|future|plan|proposed|might|may|if)\b",text):
            return "causal"
    if re.search(r"(?i)\b(?:caus\w*|led to|resulted in|drove)\b|导致|因果|引起|引发|造成|随机.{0,15}(?:试验|实验|干预|对照结果)",text):
        if re.search(r"(?i)cannot|can['’]t|could not|unable to|not (?:be )?(?:establish|infer|prove|demonstrate)|"
                     r"无法|不能|不足以|未能|尚不|不代表|并不意味|并不确立|不构成因果",text):
            return "limitation"
        if re.search(r"(?i)\b(?:may|might|could|possibly|hypothesized|whether)\b|可能|假设|是否|[?？]",text):
            return None
        if re.search(r"(?i)\b(?:caused|causes|did not cause|does not cause|drove|led to|resulted in|causal effect)\b|导致|引起|引发|造成|随机.{0,15}(?:试验|实验|干预|对照结果).{0,100}(?:变化|改变|减少|提升|影响|下降|降低|增加|提高|升高|上升|提前|延后|延长|缩短|增大|变长)",text):
            return "causal"
    if re.search(r"(?i)\b(?:associat\w*|correlat\w*|observational|linked to|tended to|(?:higher|lower)\b.{1,45}\bshowed (?:greater|lower|higher|less))\b|相关|关联|观测|观察|呈正比|呈反比",text):
        return "association"
    return None


def _outcome_direction(question, sentence):
    """Compare only explicit signs for the same exposure increase and outcome."""
    if relation_evidence(sentence,question)!="causal":
        return None
    question,_=_study_time(question)
    q=_NESTED_VENUE.sub("",_PREFIX_SITE.sub("",question,count=1))
    q=re.sub(r"(?i) among [a-z -]+ in [a-z -]+[?.]?$","",q)
    en=re.fullmatch(r"(?i)(?:did|does) (?:an? |the )?(?:rise|increase) in (.+?) cause (?:an? |the )?"
                    r"(increase|rise|drop|decrease|decline) in (.+?)(?: recorded)?(?: in [A-Z][\w -]*)?[?]?",q)
    if en:
        exposure,expected,outcome=en.groups()
        found=re.search(r"(?i)\b(?:raising|increasing|increased|higher) (?:the )?"+re.escape(exposure)+
                        r" caused "+re.escape(outcome)+r" to (increase|rise|fall|drop|decrease|decline)\b",sentence)
    else:
        q=re.sub(r"^(?:提高|增加|延长)(.+?)是否",r"\1的增加是否",q)
        zh=re.fullmatch(r"(.+?)的?(?:增加|提高|上升|增大)(?:是否|会)(?:导致|引起|造成)了?(.+?)的?(上升|增加|提高|增大|下降|降低|减少|减小)吗?[？?]?",q)
        if not zh:
            return None
        exposure,outcome,expected=zh.groups()
        found=re.search(r"(?:提高|增加|提升|增大|延长)"+re.escape(exposure)+r"(?:反而|会)?(?:使得?|引起|导致)了?"+
                        re.escape(outcome)+r"的?(?:明显|显著)?(上升|增加|提高|增大|下降|降低|减少|减小)",sentence)
    if not found:
        return None
    up={"increase","rise","上升","增加","提高","增大"}
    return (expected.casefold() in up,found[1].casefold() in up)


def supports_relation(question,text):
    """For directed questions, check both variables and the stated direction."""
    kind=relation_question(question)
    evidence=relation_evidence(text,question)
    if kind!="causal":
        return evidence=="association"
    if evidence not in ("causal","limitation"):
        return False
    # Never use an undated causal statement to answer a dated question.
    dates=re.findall(r"(?<!\d)(?:1[5-9]|20)\d{2}(?!\d)",question)
    if any(not re.search(r"(?<!\d)"+year+r"(?!\d)",text) for year in dates):
        return False
    question,study_year=_study_time(question)
    if study_year and not _conducted_in(text,study_year):
        return False
    # An explicitly named population cannot be supplied by a town-wide report.
    question=_population_order(question)
    pop = re.search(r"\bamong (?:the )?([a-z][a-z -]{2,55}?) in ([A-Za-z][\w-]*(?: [A-Za-z][\w-]*){0,4})[?.]?$",question)
    if pop and (not mentions_site(pop[2],text) or not re.search(
            r"(?:^|\b(?:for|among|in|on|of|with|from|enrolled|recruited|included|involving) (?:the )?)"+
            re.escape(pop[1])+r"\b",text,re.I)):
        return False
    subset=re.search(r"(?:among [A-Z][\w-]*['’]s |along the [A-Z][\w-]* )([a-z][a-z -]+)[?.]?$",question)
    if subset and not re.search(r"\b"+re.escape(subset[1])+r"\b",text,re.I):
        return False
    # Location qualifiers may occur before the subject or after the outcome.
    # Match them separately from the directed variable pair.
    question=_place_first(question)
    compound=re.match(r"在([一-鿿]{2,10}?)的([一-鿿]{2,18})[中里][，,]",question)
    if compound:
        location,group=compound.groups()
        separated=mentions_site(location,text) and re.search(
            r"(?:^|在|对|使|导致|引起|[，,。])"+re.escape(group)+r"(?=的|中|[，,。])",text)
        if not separated and not mentions_site(location+"的"+group,text) and not re.search(r"(?:^|[，,。]|在|发现|表明|显示|针对|对|来自)"+re.escape(location)+"的"+re.escape(group),text):
            return False
        question=question[compound.end():]
    # An occupational modifier can attach to either variable in Chinese.
    # Verify it in the source before removing it from the variable pair.
    role=re.match(r"在([一-鿿]{2,10})[，,]",question) or re.search(r"(?:^在|^|(?:导致|使|引起)了?)([一-鿿]{1,6}?[镇县市村])(?:[，,]|的)?",question)
    if role:
        name=role[1]
        rest=question[role.end():]
        # A shared possessive separator can reveal a role not in the lexicon.
        # Require its complete phrase on both sides, including any qualifier.
        linked=re.match(r"([一-鿿]{2,12})的",rest)
        if linked and any(m[1].endswith(linked[1]) and m[1] not in (linked[1],name+linked[1]) for m in
                          re.finditer(r"(?:使|导致|引起|造成)了?([一-鿿]{2,12}?)的",text)):
            return False
        for marker in re.finditer(r"(?:使|导致|引起|造成)了?([一-鿿]{2,10}?)的([一-鿿]{2,})",text):
            if rest.find(marker[1]+marker[2][:2])>=0:
                rest=rest.replace(marker[1]+marker[2][:2],marker[1]+"的"+marker[2][:2],1)
                question=question[:role.end()]+rest
                break
        job=re.search(r"(?:^|(?:导致|使|引起|改变)了?)([一-鿿]{0,5}?(?:教师|司机|设计师|管理员|快递员|护士|摄影师|会计师|渔民|茶农|消防员|工程师|馆员|医生|农民|画家|导航员|导游)们?)的?",rest)
        if job and not re.match(r"(?:人数|数量|比例|占比|密度|总数)",rest[job.end():]):
            occupation=job[1]
            attached=rest[job.end():job.end()+3]
            boundary=r"的|中|因|[，,。]"
            if len(attached)==3 and "是否" not in attached:
                boundary+="|"+re.escape(attached)
            if not re.search(r"(?:^|[，,。]|在|对|使|中|导致了?|引起了?|"+re.escape(name)+"的?)"+re.escape(occupation)+r"(?="+boundary+r")",text):
                return False
            if not (mentions_site(name,text) or re.search(r"(?:^|[，,。]|在|使|导致|发现)"+re.escape(name)+"的?"+re.escape(occupation),text)):
                return False
            question=question[:role.start(1)]+rest[:job.start(1)]+rest[job.end():]
            if question.startswith("在") and role.start()==0:
                question=question[1:]
            question=question.replace("的提升是否导致","的增加是否导致").replace("是否改变了","是否导致").replace("是否导致他们的","是否导致")
    local=_PREFIX_SITE.match(question)
    if local:
        if not mentions_site(local[1] or local[2],text):
            return False
        question=question[local.end():]
    nested=_NESTED_VENUE.search(question)
    if nested:
        venue,town_name=nested.groups()
        linked=re.escape(venue)+r"\s+(?:in|of|at)\s+"+re.escape(town_name)
        if not re.search(r"(?<![\w-])"+linked+r"(?![\w-])",text,re.I):
            return False
        question=question[:nested.start()]+question[nested.end():]
    # Move an internal location out of either variable before parsing the
    # direction. Inverted questions can put the town after the word 因.
    adjunct = re.search(r"在([一-鿿]{1,6}?(?:镇|县|村|市|乡))(?=是否|发生了?变化|[？?。]?$)",question)
    if adjunct and not local:
        if not mentions_site(adjunct[1], text):
            return False
        if "是否因" in question and "而" not in question and "发生" in question[adjunct.end():]:
            question=question[:adjunct.start()]+"而"+question[adjunct.end():]
        else:
            question=question[:adjunct.start()]+question[adjunct.end():]
    question=_active_relation(question)
    # Geographic adjuncts can describe an outcome rather than form part of its name.
    region=re.search(r"\s+(?:across|throughout|among|within|along) (?:the (?:[a-z -]+ of )?)?([A-Z][\w-]*(?: [A-Z][\w-]*){0,4})(?:['’]s)?(?: [a-z -]+)?[?.]?$",question)
    if region:
        if not mentions_site(region[1],text):
            return False
        question=question[:region.start()]
    embedded=re.search(r"\s+in ([A-Z][\w-]*(?: [A-Z][\w-]*){0,3})(?= (?:cause|drive|alter) )",question)
    if embedded:
        if not mentions_site(embedded[1],text):
            return False
        question=question[:embedded.start()]+question[embedded.end():]
    town=None if local else re.match(r"^([一-鿿]{1,6}?(?:镇|村|县|市|城))的?",question)
    # In an effect-first question, a population may separate the site
    # from the outcome. Require that entire population, not a loose suffix.
    population=None
    if town and "是否" in question:
        question=question[town.end():]
        if "是否因" in question:
            subject=question.split("是否因",1)[0]
            parts=re.split(r"[，,]\s*其",subject,maxsplit=1)
            # 的 can occur inside both the population and outcome. Preserve
            # complete phrases and require the two matching source spans.
            splits=[parts] if len(parts)==2 else [
                (subject[:i],subject[i+1:]) for i,c in enumerate(subject)
                if c=="的" and i>=2 and len(subject)-i>2]
            for group,outcome in splits:
                group=re.sub(r"所(?:感知|观察|记录|报告|测得)$","",group)
                if len(group)<2 or len(outcome)<2 or outcome not in text:
                    continue
                combined=re.search(r"(?:^|在|对|于|关于|针对|[，,。])"+re.escape(town[1]+group),text)
                separated=mentions_site(town[1],text) and re.search(
                    r"(?:^|在|对|于|关于|针对|的|[，,。])"+re.escape(group),text)
                if combined or separated:
                    population=(group,outcome)
                    break
            if splits and not population and subject not in text:
                return False
        if not population and not mentions_site(town[1],text):
            return False
    site=re.search(r"\s+(?:in|at|over) (?:the )?([A-Z][\w-]*(?: [A-Z][\w-]*){0,5})[?.]?$",question)
    if site and re.search(r"(?i)\b(?:cause|alter|drive|push)\b",question[:site.start()]) and not re.search(
            r"(?i)(?<!to )\b(?:changes?|shifts?|increases?|decreases?)$",question[:site.start()]):
        if not mentions_site(site[1],text):
            return False
        question=re.sub(r" (?:along|across) the [a-z -]+$","",question[:site.start()])
    pair=re.fullmatch(r"(?i)\s*(?:did|does|can)\s+(.+?)\s+(?:cause|alter|drive|push)\s+(?:(?:(?:an?|the|any) )?(?:sudden |measurable |significant )?(?:changes?|shifts?|increase|decrease|rise|drop|decline) in )?(.+?)(?: among | during | in the study|[?？.]?$).*",question)
    if not pair:
        pair=re.fullmatch(r"([^，。？]+?)(?:的变化|的改变|的调整|的升高|的增加|的降低|的延长|的提高|的缩短|的减少|的变化幅度)?是否(?:真正|真的|直接)?(?:导致|引起|引发|造成|提升|减少)了?(.+?)(?:发生变化|的变化|的改变|的增加|的减少|的提高|的降低|的上升|的下降|的?增大|的?扩大|的?缩小|变化)?[?？。]?",question)
    inverted=re.fullmatch(r"(.+?)是否因(?:为)?(.+?)而.+",question)
    if inverted:
        effect,cause=inverted.groups()
        if population:
            effect=population[1]
        cause=re.sub(r"的(?:持续)?(?:增强|上升|变化|提高|增加|下降|改变|减少)$","",cause)
        # Require both names as written, including any qualified population.
        pair=inverted
    if not pair:
        # Do not lose the named locality when the question contains background
        # and a second clause referring back to a change.
        return not (town and re.search(r"这一|这种|该调整",question))
    names=(cause,effect) if inverted else pair.groups()
    left,right=[v.strip().casefold().replace("（","(").replace("）",")") for v in names]
    body=re.split(r"(?i)without (?:any )?mention(?:ing| of)|未提及|没有提到",text,maxsplit=1)[0].casefold()
    body=body.replace("（","(").replace("）",")")
    left,right=(re.sub(r"^(?:the|an?) ","",v) for v in (left,right))
    if re.match(r"^(?:提高|增加|延长).+?是否导致",question):
        left=re.sub(r"^(?:提高|增加|延长)","",left)
        right=re.sub(r"(?:上升|下降|增加|减少)$","",right)
    left=re.sub(r"^(?:rise|increase) in ","",left)
    right=re.sub(r" recorded$","",right)
    if nested:
        left=re.sub(r"^(?:longer|shorter|increased|decreased) ","",left)
        right=re.sub(r"^(?:higher|lower|greater|fewer) ","",right)
    left=re.sub(r"^(?:raising|increasing|lowering|reducing|tightening|rising|boosting|installation of|wider|higher|lower) ","",left)
    right=re.sub(r" (?:to (?:change|shift|rise|fall|increase|decrease)|upward|downward)$","",right)
    # A shorter role can be a literal suffix of a different population.
    # Compare the phrase immediately after the causal verb before using
    # substring matches. A named town may precede that phrase.
    if "的" in right:
        subject,metric=right.split("的",1)
        if len(subject)>=2 and len(metric)>=2:
            marker=re.search(r"(?:使得?|引起|导致|造成)了?([一-鿿]{2,18}?)的"+re.escape(metric),body)
            place_name=local[1] if local and local[1] else ""
            if marker and marker[1].endswith(subject) and marker[1] not in (subject,place_name+subject):
                return False
            if right not in body and re.search(r"(?:^|[，,。]|发现|表明)"+re.escape(subject)+r"在"+re.escape(place_name)+r"接受",body):
                right=metric
    if "的" in left and left not in body:
        subject,metric=left.split("的",1)
        if len(subject)>=2 and len(metric)>=2 and re.search(r"(?:使得?|导致|引起)了?"+re.escape(subject+"的"+right),body):
            left=metric
    if right not in body and (compound_site:=re.fullmatch(
            r"([一-鿿]{1,6}?(?:镇|市|县|村))([一-鿿]{2,12}(?:公园|大厅|书房|剧场|馆|广场|中心))的(.{2,})",right)):
        if not mentions_site(compound_site[1]+"的"+compound_site[2],text):
            return False
        right=compound_site[3]
    if right not in body and (place:=re.fullmatch(r"([一-鿿]{1,6}?(?:镇|村|市|县|岭|湾|乡))的?(.{2,})",right)):
        if mentions_site(place[1],text):
            right=place[2]
    if not left or not right or left not in body or right not in body:
        return False
    if evidence=="limitation":
        return True
    first,last=sorted((body.find(left),body.find(right)))
    if re.search(r"被颠倒|被推翻|并非事实|错误归因|was reversed|incorrectly attributed",body):
        return False
    between=body[first+(len(left) if body.startswith(left,first) else len(right)):last]
    if re.search(r"(?i)\bcaused by\b|由|被(?!发现|观察到|证实|证明|认为|报告)|因(?:为)?$",between) or _PASSIVE_EFFECT.search(between):
        return body.find(right)<body.find(left)
    return body.find(left)<body.find(right)


def decision_id(question):
    """Recognize a direct question about one record's disposition."""
    if asks_for_reason(question) or not re.search(r"(?i)\b(?:was|is|has|did)\b|是否|有无|了吗",question):
        return None
    if not re.search(r"(?i)\b(?:excluded|retained|included|removed|discarded|kept|dropped)\b|剔除|保留|排除|纳入|包含在",question):
        return None
    if not any(scope.search(question) for scope in _DECISION_SCOPES) and not re.search(r"(?i)\brecord\b|final analysis|记录|最终分析",question):
        return None
    codes=record_codes(question)
    return codes[0] if len(codes)==1 else None


_FINAL_ANALYSIS = re.compile(r"(?i)\bfinal(?:\s+[\w-]+){0,4}\s+analys(?:is|es)\b|最终[^，。；！？]{0,10}分析")

_DECISION_SCOPES = (_FINAL_ANALYSIS,) + tuple(re.compile(pattern,re.I) for pattern in (
    r"\bpilot (?:analysis|study|phase)\b|(?:试点|预试|先导|试验性)(?:分析|研究|阶段)",
    r"\btrain(?:ing)? (?:set|data(?:set)?|cohort)\b|训练(?:数据)?集|训练队列",
    r"\bsensitivity analys(?:is|es)\b|敏感(?:性|度)分析",
    r"\binterim analysis\b|(?:中期|期中|中间)分析",
    r"\b(?:initial|preliminary) screening\b|初筛|初步筛查|初步筛选",
    r"\bvalidation (?:set|cohort|dataset)\b|验证(?:队列|组|集|数据集)",
    r"\btest (?:set|cohort|dataset)\b|测试(?:队列|组|集|数据集)",
))

def disposition(code,text,question):
    """Require explicit evidence for the requested stage or cohort."""
    requested=[scope for scope in _DECISION_SCOPES if scope.search(question)]
    # A clause about missing coverage does not bind a decision to that scope.
    asserted=re.split(r"(?i)[,，] *(?:但|且|并|而|but |with )?(?:未(?:曾)?提(?:及|到)|没有提(?:到|及)|"
                      r"不涉及|no mention of|without mentioning|nothing (?:stated|said) about)",text,maxsplit=1)[0]
    scopes=[scope for scope in _DECISION_SCOPES if scope.search(asserted)]
    if len(scopes)>1 or (requested and requested!=scopes):
        return None
    if {x.casefold() for x in record_codes(text)}!={code.casefold()}:
        return None
    if re.search(r"(?i)propos|speculat|hypothetical|might|pending|recommend|should|\bif\b|draft|rumou?r|discuss|unconfirmed|"
                 r"unclear|undecided|retracted|unknown|rejected|uncertain|would|could|[?？]|"
                 r"草案|未定|传言|讨论|提议|提案|否决|未知|不明|拟|可能|建议|尚未|撤回|假设|是否|待审",text):
        return None
    if re.search(r"(?i)\b(?:field|column|variable|attribute)\b.{0,48}(?:excluded|removed|dropped)|"
                 r"(?:excluded|removed|dropped).{0,28}\b(?:field|column|variable|attribute)\b|"
                 r"字段.{0,14}(?:排除|剔除)|(?:排除|剔除).{0,20}字段",text):
        return None
    # Bind negation to the disposition verb. Both polarities in one
    # sentence without a clear resolution are insufficient evidence.
    values=set()
    for match in re.finditer(r"(?i)\b(excluded|removed|discarded|dropped|retained|kept|included)\b|排除|剔除|保留|纳入",text):
        prefix=text[:match.start()]
        if re.search(r"(?i)\b(?:not|never)\s+(?:only|just)\s*$|不仅(?:被)?$",prefix):
            return None
        negative=bool(re.search(r"(?i)(?:\bnot|\bnever|n['’]t)(?:\s+(?:been|actually|ultimately|explicitly|formally))*\s+$|"
                                r"(?:未|没有|不曾|并非|不)(?:被|实际|明确|最终|予以|遭到)*$",prefix))
        if not negative:
            negative=bool(re.search(r"(?:未|没有|不曾)(?:从(?:本次)?最终分析中|(?:将|把)(?:该|此)?(?:记录|样本)?\s*"
                                    +re.escape(code)+r"\s*)$",prefix,re.I))
        excluded=match.group().casefold() in {"excluded","removed","discarded","dropped","排除","剔除"}
        values.add("excluded" if excluded != negative else "retained")
    return next(iter(values)) if len(values)==1 else None


def exclusion_id(question):
    if not asks_for_reason(question) or not re.search(r"(?i)exclu|discard|remov|排除|剔除|移除",question):
        return None
    ids = record_codes(question)
    if len(ids)!=1:
        return None
    return ids[0]


_RECORD_CODE = re.compile(r"(?i)(?<![a-z0-9_-])[a-z]{1,6}[-_]?\d+[a-z]?(?![a-z0-9_-])")


def record_codes(text):
    # A release label may accompany a record identifier in the same question.
    return [code for code in _RECORD_CODE.findall(text)
            if not re.fullmatch(r"(?i)v\d+",code)]


def exclusion_clauses(item):
    """Preserve source offsets when coordinated records have separate causes."""
    text = item["text"]
    if len(set(record_codes(text))) < 2:
        yield item
        return
    start = 0
    boundary = r"(?i)[,，]?\s*(?:\bwhereas\b|\bwhile\b|\band\b|\bbut\b|而|但是|但)\s*(?=(?:record\s+|记录\s*)?[a-z]{1,6}[-_]?\d+[a-z]?)"
    for m in re.finditer(boundary,text):
        if start < m.start():
            yield dict(item,text=text[start:m.start()],start=item["start"]+start,end=item["start"]+m.start())
        start=m.end()
    if start<len(text):
        yield dict(item,text=text[start:],start=item["start"]+start,end=item["start"]+len(text))


_AUDIT_COLUMNS = {
    "id": re.compile(r"(?:(?:record|case|entry|survey|item|sample|participant|audit|observation|source|annotation|data|corpus|archive|study|subject)*"
                     r"(?:id|identifier|number|reference|code)|record|(?:记录|条目|样本|数据|个案|受试者|参与者|档案|标注)*(?:编号|号|标识符?|编码|id))"),
    "status": re.compile(r"(?:final|review|selection|screening|audit|inclusion|exclusion)?(?:decision|disposition|outcome|status)(?:status)?|"
                         r"(?:最终|处置|审核|审查|处理|筛选|甄选|判定|审定|纳入|排除|复核)*(?:决定|决策|判定|状态|结果|结论)"),
    "reason": re.compile(r"(?:assigned|documented|final)?(?:exclusion|decision)?(?:reason|rationale|basis|grounds|justification)|reasonforexclusion|"
                         r"(?:排除|剔除|处置|判定|审核|处理)*(?:原因|理由|事由|依据)"),
}


def table_exclusion(record,text):
    """Bind decision and documented reason to the ID in one source row."""
    fields = {}
    for cell in text.split("|"):
        header,sep,value = cell.partition(":")
        if not sep:
            return False
        header = re.sub(r"[\s_-]+","",header.casefold())
        for key,pattern in _AUDIT_COLUMNS.items():
            if pattern.fullmatch(header):
                if key in fields:
                    return False
                fields[key] = value.strip().casefold()
    if fields.get("id")!=record.casefold() or not re.fullmatch(
            r"(?:finally )?(?:excluded|removed|discarded|rejected)|(?:已|最终|终予|予以)?(?:排除|剔除)",fields.get("status","")):
        return False
    reason = fields.get("reason","")
    # Uncertainty about a data field can itself be the documented ground.
    if re.search(r"(?i)(?:reason|rationale|cause|grounds?)(?: for exclusion)?\s*(?:is|was|:)?\s*"
                 r"(?:unknown|unverified|unconfirmed|suspected|not established|not known|not confirmed|missing|undetermined)(?=[.,;:!? ]*$|[,;]| (?:or|and|but|as yet)\b)|"
                 r"no established cause|only (?:a )?(?:guess|suspected)|"
                 r"(?:原因|事由|理由)(?:是|为|:)?(?:不明|未知|未核实|不详|尚未|缺失|无法确认|未确定)|仅怀疑|尚无",reason):
        return False
    # In "collection year unknown", the uncertainty modifies an attribute.
    # Apply this only after ruling out an explicit lack of decision grounds.
    reason = re.sub(r"\b(?:identity|model|origin|timestamp|date|year|location|coordinates?|"
                    r"method|history|ownership|format|provenance|site|source|author|device|"
                    r"attribution|metadata|location data) (?:is |was )?(?:unknown|unverified)"
                    r"(?: or (?:unknown|unverified))?\b", "attribute unavailable", reason)
    reason = re.sub(r"\b(?:unknown|unverified) (?=(?!(?:actual |specific |exclusion )?(?:reason|rationale|cause|grounds?|basis|claim|explanation|hypothesis|guess|possibility|assumption|report|why|whether|or|and|but)\b)[a-z]{2,})"
                    r"|(?<=timestamp )unknown\b|(?<=due to )suspected (?=metadata|duplicate|equipment|data)", "",reason)
    reason = re.sub(r"(?:档案馆|来源|出处|地点|坐标|方法|身份|型号|年份|格式|归属|所有权|"
                    r"权属|时间|日期|文件类型|设备|位置|授权情况)(?:历史|信息|记录)?(?:未知|不明|未核实|未经核实)"
                    r"(?:且未经核实)?", "资料属性未确认", reason)
    reason = re.sub(r"(?<=excluded: )suspected (?=metadata|duplicate|equipment|data)|"
                    r"(?<=地点)未经核实|(?<=坐标)未经核实|(?<=来源)未经核实|(?<=身份)未经核实", "", reason)
    return bool(reason and not re.fullmatch(r"[-—./?\s]+|n/?a|none|null|tbd|无|不详|未知|待定|缺失",reason)
                and not re.search(r"unknown|unrecorded|unspecified|undocumented|not (?:recorded|provided|documented|supplied|stated|specified|given)|"
                                  r"no (?:specific |actual |documented )?(?:exclusion )?(?:reason|rationale|cause|grounds|justification|basis)|speculat|possible|unverified|unconfirmed|unsubstantiated|guess|suspected|hypothe|"
                                  r"未(?:予|能)?(?:记录|说明|提供|填写|注明|给出|披露)|不明|猜测|可能|尚未核实|未经证实|未经核实|推测|待核实",reason))


def audit_path(path):
    """Only a designated audit subobject can share its parent's identifier."""
    parent,_,key=path.rpartition("/")
    if key.casefold() in {"audit","adjudication","review","screening","审核","筛选"}:
        return parent
    return path


def json_exclusion(record,text):
    parents=set()
    cells=[]
    for line in text.splitlines():
        path,sep,value=line.partition(": ")
        parent,slash,key=path.rpartition("/")
        if not sep or not slash or not key or "|" in value or "|" in key:
            return False
        parents.add(audit_path(parent))
        cells.append(key+": "+value)
    return len(parents)==1 and table_exclusion(record," | ".join(cells))


_STAGE_HEADER=re.compile(r"(?:analysis|study|review)?(?:stage|phase)|cohort|(?:研究|分析)?阶段|队列")

def record_spans(record,item,question=None):
    """Keep identifiers, decisions and reasons together in one row or object."""
    passage = item["passage"]
    text = item["text"]
    table = passage.get("kind")=="table_row"
    structured = passage.get("kind")=="record" and text.startswith("/")
    if not table and not structured:
        if question:
            return [dict(piece,decision_value=value) for piece in exclusion_clauses(item)
                    if passage.get("kind")!="heading" and (value:=disposition(record,piece["text"],question))]
        return [piece for piece in exclusion_clauses(item)
                if passage.get("kind")!="heading" and
                supports_exclusion(record,piece["text"],passage.get("section"),passage.get("kind"))]
    root=passage.get("locator",{}).get("json_pointer")
    if not table and not root:
        return []
    fields=[]
    for line in re.finditer(r"[^|\s](?:[^|]*?[^|\s])?(?=\s*\||\s*$)" if table else r"[^\n]+",text):
        path,sep,value=line[0].partition(":")
        parent,_,key=path.rpartition("/")
        if not sep or (not table and audit_path(parent)!=root):
            continue
        key=re.sub(r"[\s_-]+","",key.casefold())
        if question and _STAGE_HEADER.fullmatch(key):
            fields.append(("stage",line))
        for label,pattern in _AUDIT_COLUMNS.items():
            if question and label=="reason":
                continue
            if pattern.fullmatch(key):
                fields.append((label,line))
    joiner = " | " if table else "\n"
    check = table_exclusion if table else json_exclusion
    relevant = joiner.join(line[0] for _,line in fields)
    if question:
        values={label:line[0].partition(":")[2].strip().casefold() for label,line in fields}
        if len(values)!=len(fields) or values.get("id")!=record.casefold():
            return []
        requested=[scope for scope in _DECISION_SCOPES if scope.search(question)]
        stage=values.get("stage","")
        stage={"training":"training set","test":"test set","validation":"validation cohort",
               "sensitivity":"sensitivity analysis","final":"final analysis"}.get(stage,stage)
        found=[scope for scope in _DECISION_SCOPES if scope.search(stage)]
        if len(requested)>1 or requested!=found or (not requested and "stage" in values):
            return []
        status=values.get("status","")
        if re.fullmatch(r"excluded|exclude|discarded|removed|dropped|drop|(?:已)?(?:剔除|排除)",status):
            value="excluded"
        elif re.fullmatch(r"retained|retain|included|kept|keep|(?:已)?(?:保留|纳入|留存)",status):
            value="retained"
        else:
            return []
        item=dict(item,decision_value=value)
    elif not check(record,relevant):
        return []
    start,end=fields[0][1].start(),fields[-1][1].end()
    if end-start<=180 and text[start:end]==relevant:
        return [dict(item,text=relevant,start=item["start"]+start,end=item["start"]+end)]
    # A proposal or note may separate the supporting lines. Never splice
    # source text into an invented contiguous quotation.
    fields.sort(key=lambda pair:pair[0]!=("status" if question else "reason"))
    return [dict(item,text=line[0],start=item["start"]+line.start(),end=item["start"]+line.end())
            for _,line in fields]


def supports_exclusion(record,text,section=None,kind=None):
    if kind == "record" and text.startswith("/"):
        return json_exclusion(record,text)
    if kind == "table_row":
        return table_exclusion(record,text)
    codes = record_codes(text)
    if not codes and section:
        # Inherit identity only for a record-specific heading and an explicit
        # reference to that record. A new identifier always overrides it.
        if not re.fullmatch(r"(?i)\s*(?:record|entry|case|记录|条目|个案)?\s*[:：#]?\s*"+
                            re.escape(record)+r"\s*",str(section)):
            return False
        if not re.match(r"(?i)^\s*(?:(?:the|this) (?:record|entry|case)\b|该记录|本记录|此记录)",text):
            return False
        codes = [record]
    if {v.casefold() for v in codes} != {record.casefold()}:
        return False
    if not re.search(r"(?i)exclu|discard|remov|排除|剔除|移除",text):
        return False
    if re.search(r"(?i)\b(?:retain(?:ed|ing)?|kept|not removed|proposal|proposed|"
                 r"no final decision|no decision|pending|never excluded)\b|"
                 r"only [^.;]{0,65}\b(?:field|column|attribute|variable)\b|"
                 r"保留|未排除|未被排除|否决|未采纳|提议|拟排除|未决定|仅.{0,16}(?:字段|列|属性)|而非整",text):
        return False
    if re.search(r"(?i)unconfirmed|speculat|possibly|might|may (?:have|be)|hypothetical|"
                 r"example|training manual|retract|withdrawn|incorrect|wrongly|false claim|"
                 r"ruled out|rejected|denied|not (?:excluded|because|due|recorded|documented)|"
                 r"no evidence|no reason|unclear|unknown|not established|培训手册|举例|不适用|猜测|推测|可能|未经证实|尚未|"
                 r"原因(?:是未知|未.{0,12}(?:记录|注明|记载|说明))|未(?:被)?记录|原因不明|否认|并非|排除了.*原因|不是|无证据|撤回|示例|假设|误称",text):
        return False
    return bool(re.search(r"(?i)because|due to|owing to|as a result of|led to|"
                          r"reason (?:was|is)|excluded since (?:its|it|the|there)|reason for (?:this|the) exclusion was|excluded for|(?<!原)因(?!素)|原因是|原因为|由于|导致|故被|缘于",text))


def adjacent_exclusion(record, item, index):
    """Quote only a direct continuation in the same extracted passage."""
    if not re.search(r"(?i)was excluded|was removed|被排除|被剔除", item["text"]):
        return None
    if record.casefold() not in {v.casefold() for v in record_codes(item["text"])}:
        return None
    sentences = index.sentences_by_passage.get(item["passage_id"],[])
    for previous, following in zip(sentences,sentences[1:]):
        if previous["sentence_id"]!=item["sentence_id"]:
            continue
        if not re.match(r"(?i)^(?:the reason for (?:this|the) exclusion was |this was because |"
                        r"该记录被排除的原因是|其排除原因是|排除原因为)",following["text"]):
            return None
        if record_codes(following["text"]):
            return None
        passage = item["passage"]
        offset = passage.get("char_offset_in_block",0)
        text = passage["text"][previous["start"]-offset:following["end"]-offset]
        if len(text)>180 or not text.startswith(previous["text"]) or not text.endswith(following["text"]):
            return None
        if supports_exclusion(record,text):
            return dict(item,text=text,end=following["end"])
    return None


def _answer_general(question: dict, library: dict, documents: list[dict],
                    index: SearchIndex, pool: EvidencePool) -> dict:
    qid = question["question_id"]
    intent = "method" if method_facet(question["question"]) else detect_intent(without_project_names(question["question"],documents))
    unreadable = _relevant_unreadable(question["question"], library, documents)
    restricted = _relevant_restricted(question["question"], library)
    if restricted:
        return _abstain(question, library, documents, index, "permission_limited",
                        restricted=restricted)
    relation=relation_question(question["question"])
    if relation and intent=="version" and not mentioned_versions(question["question"]):
        intent="general"
    decision = decision_id(question["question"])
    record = exclusion_id(question["question"])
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
    if not (record or decision) and key_terms and len(missing_key) >= len(key_terms) and not method_facet(question["question"]):
        return _abstain(question, library, documents, index, "terms_not_in_library",
                        unreadable=unreadable, restricted=restricted)
    passages, historical, logs = _merge_search(pool, question, index, documents, intent)
    sheets = sheet_labels(question["question"]) if record or decision else set()
    if sheets:
        # Scope before sentence de-duplication: two tabs may contain identical rows.
        def on_sheet(p):
            return str((p.get("locator") or {}).get("sheet","")).casefold() in sheets
        passages = [p for p in passages if on_sheet(p)]
        historical = [p for p in historical if on_sheet(p)]
    if not passages:
        return _abstain(question, library, documents, index, "no_retrieval_hits",
                        unreadable=unreadable, restricted=restricted)
    selected, ranked = _select_sentences(question["question"], index, passages, documents)
    if relation and not (decision or record):
        selected=[item for item in selected if supports_relation(question["question"],item["text"])]
        if relation=="causal" and selected and not any(relation_evidence(s["text"],question["question"])=="limitation" for s in selected):
            # A concise qualification may rank below the selected observations.
            for item in ranked:
                if (item.get("coverage",0)>=0.15 and item["passage"].get("kind")!="heading"
                        and relation_evidence(item["text"],question["question"])=="limitation"
                        and supports_relation(question["question"],item["text"])):
                    selected.append(item)
                    break
        if relation=="causal" and not selected:
            return _abstain(question,library,documents,index,"causal_evidence_missing",
                            unreadable=unreadable,restricted=restricted)
        if relation=="causal":
            selected.sort(key=lambda item:relation_evidence(item["text"],question["question"])!="causal")
    if record or decision:
        groups = []
        seen_records = set()
        for full in ranked:
            passage = full["passage"]
            if passage.get("kind")=="table_row" or (
                    passage.get("kind")=="record" and passage.get("locator",{}).get("json_pointer")):
                if full["passage_id"] in seen_records:
                    continue
                seen_records.add(full["passage_id"])
                offset=passage.get("char_offset_in_block",0)
                full=dict(full,text=passage["text"],start=offset,end=offset+len(passage["text"]))
            if pieces := record_spans(record or decision,full,question["question"] if decision else None):
                groups.append(pieces)
        if decision:
            # Keep at least one full evidence group per position before truncation.
            first={}
            for group in groups:
                first.setdefault(group[0]["decision_value"],group)
            groups=list(first.values())+[g for g in groups if g is not first[g[0]["decision_value"]]]
        selected = [item for group in groups[:5] for item in group]
        if record and not selected:
            selected = [pair for full in ranked if (pair := adjacent_exclusion(record,full,index))][:5]
    if not selected:
        return _abstain(question, library, documents, index, "no_supporting_sentence",
                        unreadable=unreadable, restricted=restricted)
    focus=without_project_names(question["question"],documents)
    if not record and (focus!=question["question"] or asks_for_reason(focus)):
        # A reason needs causal evidence, not just an account of the event.
        if asks_for_reason(focus):
            selected = [item for item in selected if re.search(
                r"(?i)\bbecause\b|due to|\breasons?\s+(?:for|was|is)|owing to|in order to|so that|to avoid|caused|led to|原因为|原因是|为了|因为|由于|导致|缘于",item["text"])]
            if not selected:
                return _abstain(question,library,documents,index,"cause_not_established",unreadable=unreadable,restricted=restricted)
    if not (record or decision) and not method_facet(question["question"]) and (
            selected[0].get("score", 0) < 0.15 or selected[0].get("coverage", 0) < 0.12):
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
    superseded = {r["to"] for c in library.get("version_chains", [])
                  for r in c.get("relations", []) if "version note:" in r.get("evidence", "")}
    unresolved = [h for h in historical if h["doc_id"] not in superseded]
    conflicts = _detect_conflicts(selected + unresolved, question["question"], documents, intent)
    directions = []
    if relation=="causal" and not (record or decision):
        directions=[(item,sign) for item in selected if (sign:=_outcome_direction(question["question"],item["text"]))]
        if not conflicts and len({sign[1] for _,sign in directions})>1:
            positions=[dict(doc_id=item["doc_id"],path=item["path"],quote=item["text"],
                            value="increase" if sign[1] else "decrease") for item,sign in directions]
            conflicts.append(dict(kind="direction_disagreement",field="outcome_direction",positions=positions,
                                  note="对同一因素增加后的结果变化，资料分别报告上升和下降。"))
    if decision:
        positions = [dict(doc_id=item["doc_id"],path=item["path"],quote=item["text"],
                          value=item["decision_value"]) for item in selected]
        if len({p["value"] for p in positions})>1:
            conflicts.append(dict(kind="record_disposition",field=decision,positions=positions,
                                  note="资料对同一记录的排除决定不一致，请核对记录与裁决依据。"))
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
    if directions and len(directions)==sum(relation_evidence(i["text"],question["question"])=="causal" for i in selected):
        expected,actual=directions[0][1]
        if expected!=actual:
            prefix = "原文报告的变化方向与提问相反。结果"+("上升" if actual else "下降")+"。"
        else:
            prefix = "原文报告的变化方向与提问一致。"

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
        "answer_short": ("记录处理结论存在冲突，无法确定" if decision and conflicts else truncate(claims[0]["text"], 220)),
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
    request_text=without_project_names(text,documents)
    intent = detect_intent(request_text)
    fields = requested_fields(request_text)
    # A study can treat access as an exposure rather than a file permission.
    if (intent in ("permission", "permissions") and relation_question(text) == "causal"
            and not re.search(r"(?i)\b(?:files?|folders?|permissions?|documents?|restricted)\b|文件|权限|受限",text)):
        return _answer_general(question,library,documents,index,pool)
    if asks_for_reason(request_text) and (mentioned_versions(request_text) or re.search(
            r"(?i)change|revis|replac|switch|变更|变动|变化|改动|调整|改变",request_text)):
        reason = _revision_reason(question,library,documents,pool)
        if reason:
            return reason
        if len(set(mentioned_versions(request_text))) == 2 and _COLLECTION_TOPIC.search(request_text):
            return _abstain(question, library, documents, index, "cause_not_established",
                            restricted=_relevant_restricted(text,library),
                            unreadable=_relevant_unreadable(text,library,documents))
        return _answer_general(question, library, documents, index, pool)
    spec = metric(request_text)
    versions = list(dict.fromkeys(mentioned_versions(request_text)))
    if (len(versions) == 2 and "final" not in versions and not spec and not question.get("scope")
            and not paths_in(text) and (topic := _comparison_topic(request_text))
            and re.search(r"(?i)chang|differ|compar|shift|alter|evol|modif|versus|contrast|from .+ to |转变|变化|差异|变动|不同|改变|改动|调整|变更|区别|对比|比较", request_text)):
        return _comparison_pair(question, library, documents, pool, index, versions, topic)
    if spec and _relevant_restricted(text, library):
        return _abstain(question, library, documents, index, "permission_limited",
                        restricted=_relevant_restricted(text, library))
    if spec and intent not in ("permissions", "permission"):
        versions = [v for v in mentioned_versions(text) if v != "final"]
        superseded = {r["to"] for c in library.get("version_chains", [])
                      for r in c.get("relations", []) if "version note:" in r.get("evidence", "")}
        if documents and not project_scope(text, documents):
            return _abstain(question, library, documents, index, "unmatched_project",
                            unreadable=_relevant_unreadable(text, library, documents), restricted=[])
        hits = measurements(text, documents, spec, versions, superseded, include_context=True)
        if not hits:
            return _abstain(question, library, documents, index, "no_direct_measurement",
                            unreadable=_relevant_unreadable(text, library, documents), restricted=[])
        claims, positions = [], []
        for value, doc, quote, source_block, anchor in hits:
            claim_id = pool.new_claim_id()
            ev = pool.add_quote(doc, quote, question_id=qid, claim_id=claim_id, source_block=source_block)
            if not ev:
                continue
            references = [ev["evidence_id"]]
            if anchor:
                extra = pool.add_quote(doc, anchor, question_id=qid, claim_id=claim_id, source_block=source_block)
                if not extra:
                    continue
                if extra["evidence_id"] not in references:
                    references.append(extra["evidence_id"])
            statement = f"{spec[0]} {value}（{doc['name']}）"
            claims.append(dict(claim_id=claim_id, question_id=qid, text=statement,
                               evidence_ids=references, support="direct", confidence=0.85))
            positions.append(dict(doc_id=doc["doc_id"], path=doc["path"], version=doc.get("version"),
                                  quote=quote, values=[value]))
        if claims:
            conflicts = [] if not measurements_disagree(spec[0], [p["values"][0] for p in positions]) else [dict(kind="numeric_disagreement", field=spec[0],
                         positions=positions, note="存在多个取值，请核对组别、时间点及分析口径")]
            ids = list(dict.fromkeys(e for c in claims for e in c["evidence_ids"]))
            return dict(question_id=qid, question=text, intent="measurement",
                        answer=_compose_answer(claims, pool, prefix="存在多个取值，需核对口径：" if conflicts else ""),
                        answer_short=claims[0]["text"] if not conflicts else "存在多个取值",
                        claims=claims, citations=ids, evidence=[pool.by_id[e] for e in ids],
                        uncertainty=dict(level="conflicting" if conflicts else "sufficient",
                                         score=0.5 if conflicts else 0.85,
                                         reasons=[c["note"] for c in conflicts], missing=[],
                                         next_steps=["核对分析口径"] if conflicts else []),
                        conflicts=conflicts, coverage=_coverage(library, documents, text), abstained=False,
                        historical_evidence=[], search_log=[dict(kind="measurement", query=text,
                        hit_count=len(claims), miss_reason=None)])
    if intent in ("file_types", "directory", "inventory", "metadata_fields"):
        answer = _answer_library(question, library, documents, pool)
        if answer:
            return answer
        return _answer_general(question, library, documents, index, pool)
    if intent == "count" and not (method_facet(text) and re.search(r"(?i)\bto count\b",text)):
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
    if method_facet(text):
        return _answer_general(question, library, documents, index, pool)
    if set(fields).intersection({"authors","year","doi","venue","title"}) and not re.search(
            r"(?i)supersed|replac|compare|change|difference|变化|差异|取代|比较|替代",text):
        restricted=_relevant_restricted(text,library)
        if restricted:
            return _abstain(question,library,documents,index,"permission_limited",restricted=restricted)
        answer=_answer_metadata(question,library,documents,pool)
        if answer:
            return answer
        if mentioned_versions(text) or re.search(r"(?i)\.(?:md|txt|pdf|docx|xlsx|csv|pptx)\b",text):
            return _abstain(question,library,documents,index,"no_metadata_for_requested_version")
    handlers = []
    if fields and any(field not in ("permissions", "duplicates", "files", "version")
                      for field in fields):
        handlers.append(_answer_metadata)
    if (intent in ("version", "comparison") or re.search(
            r"(?i)which version|current version|当前版本|哪个版本|哪一版|哪版|最新版本|变更|改变|改动|有何不同|相比|相较",request_text)) and not re.search(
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
        text = question["question"]
        limited = _restricted_revision(case, text, library, documents) if metric(text) or method_facet(text) else []
        if limited:
            answers.append(_abstain(question, library, documents, index, "permission_limited", restricted=limited))
        else:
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
