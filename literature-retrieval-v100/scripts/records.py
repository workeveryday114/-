"""Read documented local snapshots and retain evidence pointers to raw fields."""

import csv
import hashlib
import html
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from pdf_source import read_pdf_metadata
from publisher import from_html


RECORDS = ("records", "items", "results", "works", "papers", "documents", "articles",
           "candidates", "reference", "references", "responses", "materials", "entries",
           "bibliography", "data", "message", "resultList", "result", "sources", "seed", "citations",
           "referenceList", "citationList", "citation")
METADATA = {
    "title": ("title", "article_title", "article-title", "display_name", "enName", "zhName", "titles"),
    "authors": ("authors", "author", "article_authors", "authorList", "authorString", "creators"),
    "year": ("year", "publication_year", "pubYear", "publicationYear", "published_year",
             "published-print", "issued", "published", "published-online", "coverDateStart",
             ("journalInfo", "yearOfPublication")),
    "year_print": ("published-print", "year_print", ("journalInfo", "printPublicationDate")),
    "year_online": ("published-online", "year_online", "electronicPublicationDate"),
    "venue": ("venue", ("journalInfo", "journal", "title"), "journalTitle", "journal", "journalAbbreviation",
              "container-title", "publicationEnName", "source_title"),
    "venue_abbreviation": ("journalAbbreviation", ("journalInfo", "journal", "medlineAbbreviation")),
    "doi": ("doi", "DOI"),
    "url": ("url", "URL", "landing_page_url", "publisher_url", "paperUrl"),
    "language": ("language", "lang"),
    "type": ("type", "publicationType", "pubTypeList", "pubType"),
    "publication_types": ("pubTypeList", "publication_types", "pubType"),
    "abstract": ("abstract", "abstractText", "enAbstract", "zhAbstract", "summary"),
}


def plain(value):
    if isinstance(value, (list, tuple)):
        return plain(value[0]) if value else ""
    if isinstance(value, dict):
        return plain(value.get("title") or value.get("name"))
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"</?[A-Za-z][^>]*>", " ", str(value)))).strip()
    return ""


def doi(value):
    observed = plain(value)
    if observed.lower().startswith(("https://", "http://")):
        try:
            url = urlsplit(observed)
        except ValueError:
            return ""
        if url.hostname not in ("doi.org", "dx.doi.org"):
            return ""
        observed = url.path.lstrip("/")
    else:
        observed = re.sub(r"(?i)^doi:\s*", "", observed)
    normalized = unquote(observed).strip().lower()
    return normalized if re.fullmatch(r"10\.\d{4,9}/[^\s\x00-\x1f\x7f]+", normalized) else ""


def doi_url(value):
    return "https://doi.org/" + quote(value, safe="/:;().+-_") if value else ""


def folded(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", plain(text)).casefold()))


def names(value):
    if isinstance(value, dict):
        value = value.get("author") or [value]
    if isinstance(value, str):
        return [name.strip() for name in re.split(r"[;,]", value) if name.strip()]
    if isinstance(value, list):
        output = []
        for author in value:
            if isinstance(author, dict):
                given = plain(author.get("given") or author.get("firstName") or author.get("givenName"))
                family = plain(author.get("family") or author.get("lastName") or author.get("familyName"))
                name = " ".join(filter(None, (given, family)))
                name = name or plain(author.get("fullName") or author.get("name") or author.get("collectiveName"))
            else:
                name = plain(author)
            if name:
                output.append(name)
        return output
    return []


def escape(key):
    return str(key).replace("~", "~0").replace("/", "~1")


def citation_id(value):
    identifier = doi(value) or plain(value)
    match = re.fullmatch(r"(?i)(MED|PMID|PMC|AGR|CBA|PPR|PAT)\s*:\s*(\S+)", identifier)
    if match:
        source, local_id = match.groups()
        return ("MED" if source.upper() == "PMID" else source.upper()) + ":" + local_id
    return identifier


def biomedical_accession(value):
    identifier = citation_id(value)
    if re.fullmatch(r"MED:[1-9]\d*|PMC:(?:PMC)?[1-9]\d*", identifier, re.IGNORECASE):
        if identifier.startswith("PMC:"):
            accession = identifier[4:].upper().removeprefix("PMC")
            return "PMC:PMC" + accession
        return identifier
    return ""


def response_failure(value):
    for key in ("http_status", "status_code", "httpStatus", "status"):
        code = value.get(key)
        if (type(code) is int or isinstance(code, str) and code.isdigit()) and 400 <= int(code) <= 599:
            return key, {"http_status": int(code)}
    for key in ("status", "ok", "success"):
        marker = value.get(key)
        if marker is False or isinstance(marker, str) and marker.casefold() in (
            "failed", "error", "timeout", "rate_limited", "unavailable", "unauthorized"
        ):
            return key, {"reported_state": marker}
    return None


def query_signature(value):
    return unicodedata.normalize("NFC", value.strip()) if isinstance(value, str) else ""


def query_binding(value, pointer=""):
    locations = ("query", "query_text", "q", "request.queryString", "request.query", "request",
                 "message.query.search-terms", "query.search-terms", "query.queryString", "query.text")
    for location in locations:
        keys = location.split(".")
        found = value
        for key in keys:
            found = found.get(key) if isinstance(found, dict) else None
        if query_signature(found):
            return {"query": found.strip(), "query_pointer": pointer + "/" + "/".join(map(escape, keys))}
    return {}


def walk_records(value, pointer="", context=None):
    context = context or {}
    if isinstance(value, list):
        for index, raw in enumerate(value):
            yield from walk_records(raw, f"{pointer}/{index}", context)
        return
    if not isinstance(value, dict):
        return
    if value.get("source_catalog") is False or response_failure(value):
        return
    is_case = any(key in value for key in ("case_id", "caseId", "output_contract"))
    binding = {} if is_case else query_binding(value, pointer)
    source = plain(value.get("database") or value.get("provider") or value.get("backend"))
    namespace_or_provider = plain(value.get("source")) if isinstance(value.get("source"), str) else ""
    if namespace_or_provider.upper() not in {"MED", "PMID", "PMC", "AGR", "CBA", "PPR", "PAT"}:
        source = source or namespace_or_provider
    if not source:
        if value.get("message-type") or ("DOI" in value and "container-title" in value):
            source = "Crossref"
        elif "resultList" in value or ("pubYear" in value and "journalTitle" in value):
            source = "Europe PMC"
    context = {**context, **binding, **({"provider": source} if source else {})}
    if any(plain(value.get(name)) for name in METADATA["title"] + METADATA["doi"]) and not any(
        isinstance(value.get(name), (dict, list)) for name in ("message", "resultList", "records", "items")
    ):
        yield value, pointer, context
        return
    for key in (*RECORDS, "response", "payload", "body", "raw", "record", "metadata", "attributes"):
        if key in value:
            yield from walk_records(value[key], f"{pointer}/{escape(key)}", context)
    for key in ("input", "inputs", "searches", "snapshots", "database_responses", "retained_sources"):
        if key in value:
            yield from walk_records(value[key], f"{pointer}/{escape(key)}", context)


def source_fingerprint(path):
    digest = hashlib.sha256()
    length = 0
    with Path(path).open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(data)
            length += len(data)
    return {"path": str(path), "sha256": digest.hexdigest(), "bytes": length}


def read(path):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return read_pdf_metadata(path)
    with path.open(encoding="utf-8-sig") as stream:
        if suffix in (".html", ".htm"):
            return from_html(stream.read())
        if suffix == ".json":
            return json.load(stream)
        if suffix == ".jsonl":
            return [json.loads(line) for line in stream if line.strip()]
        if suffix in (".csv", ".tsv"):
            return list(csv.DictReader(stream, delimiter="\t" if suffix == ".tsv" else ","))
        if suffix == ".xml":
            root = ET.parse(stream).getroot()
            for element in root.iter():
                element.tag = element.tag.split("}")[-1]
            articles = root.findall(".//article") if root.tag != "article" else [root]
            output = []
            for article in articles:
                meta = article.find(".//article-meta")
                info = article.find(".//journal-title")
                if meta is None:
                    continue
                item = {key: " ".join(meta.findtext(expr, default="").split()) for key, expr in {
                    "year": ".//pub-date/year"}.items()}
                for key, expr in (("title", ".//article-title"), ("abstract", ".//abstract")):
                    node = meta.find(expr)
                    if node is not None:
                        item[key] = " ".join("".join(node.itertext()).split())
                item["venue"] = "".join(info.itertext()) if info is not None else ""
                item["doi"] = meta.findtext(".//article-id[@pub-id-type='doi']", default="")
                item["authors"] = [{"given": node.findtext("given-names", default=""),
                                    "family": node.findtext("surname", default="")}
                                   for node in meta.findall(".//contrib[@contrib-type='author']/name")]
                item["language"] = article.get("{http://www.w3.org/XML/1998/namespace}lang", "")
                item["type"] = article.get("article-type", "")
                item["reference"] = []
                for ordinal, ref in enumerate(article.findall("./back/ref-list/ref"), 1):
                    reference_doi = ref.findtext(".//pub-id[@pub-id-type='doi']", default="")
                    if doi(reference_doi):
                        item["reference"].append({"DOI": reference_doi, "xml_ref_id": ref.get("id"),
                                                  "xml_ref_ordinal": ordinal})
                output.append(item)
            return output
    raise ValueError(f"unsupported input type {suffix}")


def metadata_value(raw, key):
    if isinstance(key, str):
        return raw.get(key)
    value = raw
    for part in key:
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def metadata_pointer(record_pointer, key):
    parts = (key,) if isinstance(key, str) else key
    return record_pointer + "/" + "/".join(map(escape, parts))


def publication_labels(value):
    if isinstance(value, dict):
        value = value.get("pubType")
    if isinstance(value, str):
        value = value.split(";")
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(label for entry in value if (label := plain(entry))))


def metadata_fields(raw):
    fields = {}
    for field, keys in METADATA.items():
        if field == "title" and raw.get("enName"):
            observed = plain(raw.get("title"))
            if not observed or (" " not in observed and observed.count("-") >= 3):
                keys = ("enName", *keys)
        for key in keys:
            value = metadata_value(raw, key)
            if field in ("year", "year_print", "year_online"):
                if isinstance(value, dict):
                    parts = value.get("date-parts") or [[]]
                    value = plain(parts[0])
                match = re.match(r"\d{4}", plain(value))
                value = int(match[0]) if match else None
            elif field == "doi":
                value = doi(value)
            elif field == "authors":
                value = names(value)
            elif field == "publication_types" or field == "type" and key in {"pubTypeList", "pubType"}:
                labels = publication_labels(value)
                value = labels if field == "publication_types" else next(
                    (label for label in labels if folded(label) == "journal article"), next(iter(labels), ""))
            elif field == "type" and isinstance(value, (dict, list)):
                value = next(iter(publication_labels(value)), "")
            else:
                if isinstance(value, dict):
                    value = value.get("title") or value.get("name") or value.get("pubType")
                value = plain(value)
            if value:
                fields[field] = value, key
                break
    return fields


def normalize(raw, path, pointer, context):
    fields = metadata_fields(raw)
    if "title" not in fields:
        return None
    source = {
        "path": path, "pointer": pointer or "/", "provider": context.get("provider", "local source"),
        "field_pointers": {field: metadata_pointer(pointer, raw_key) for field, (_, raw_key) in fields.items()},
    }
    search_texts = [{"field": field, "value": value, "pointer": f"{pointer}/{escape(key)}"}
                    for field in ("title", "abstract") for key in METADATA[field]
                    if (value := plain(raw.get(key)))]
    if "title" in fields and raw.get("enName") and fields["title"][1] == "enName":
        search_texts = [entry for entry in search_texts if entry["pointer"] != f"{pointer}/title"]
    passage = raw.get("method_evidence")
    if isinstance(passage, dict) and all(isinstance(passage.get(key), str) for key in ("text", "url", "section")):
        url = passage["url"].strip()
        if re.fullmatch(r"https?://[^/\s]+(?:/[^\s]*)?", url) and (section := plain(passage["section"])):
            if text := plain(passage["text"]):
                field_pointer = f"{pointer}/method_evidence/text"
                source["field_pointers"]["method_evidence"] = field_pointer
                source["method_locator"] = {"url": url, "section": section}
                search_texts.append({"field": "method_evidence", "value": text, "pointer": field_pointer})
    if isinstance(raw.get("publisher_fields"), dict):
        source["publisher_locators"] = raw["publisher_fields"]
    if isinstance(raw.get("pdf_fields"), dict):
        source["pdf_locators"] = raw["pdf_fields"]
    if context.get("query"):
        source["recorded_query"] = context["query"]
        if context.get("query_pointer"):
            source["recorded_query_pointer"] = context["query_pointer"]
    if raw.get("evidence_locator"):
        source["original_locator"] = raw["evidence_locator"]
    ids = [citation_id(raw[key]) for key in ("id", "record_id", "source_id", "pmid", "pmcid", "paperId", "paper_id")
           if plain(raw.get(key))]
    namespace = plain(raw.get("source")).upper()
    if namespace in ("MED", "PMC", "AGR", "CBA", "PPR", "PAT") and plain(raw.get("id")):
        ids.append(citation_id(namespace + ":" + plain(raw["id"])))
    accessions = {}
    if namespace in ("MED", "PMC") and plain(raw.get("id")):
        key = biomedical_accession(namespace + ":" + plain(raw["id"]))
        if key:
            accessions[key] = {"id_field_pointer": f"{pointer}/id",
                               "namespace_field_pointer": f"{pointer}/source", "namespace": namespace}
    for field, namespace in (("pmid", "MED"), ("pmcid", "PMC")):
        if plain(raw.get(field)):
            ids.append(citation_id(namespace + ":" + plain(raw[field])))
            key = biomedical_accession(namespace + ":" + plain(raw[field]))
            if key:
                accessions[key] = {"id_field_pointer": f"{pointer}/{field}", "namespace": namespace}
    for field in ("id", "record_id", "source_id"):
        if key := biomedical_accession(raw.get(field)):
            accessions[key] = {"id_field_pointer": f"{pointer}/{field}"}
    return {
        **{key: value for key, (value, _) in fields.items()},
        "source": source,
        "accessions": accessions,
        "search_texts": search_texts,
        "ids": list(dict.fromkeys(ids)),
    }
