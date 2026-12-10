"""Extract explicitly marked bibliographic metadata from a retained HTML page."""

from collections import defaultdict
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit


class ArticleMetadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = defaultdict(list)
        self.canonical = None
        self.scripts = []
        self.ld_buffer = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            name = attrs.get("name") or attrs.get("property")
            content = attrs.get("content")
            if name and content and content.strip():
                self.tags[name.casefold()].append((content, self.getpos()[0]))
        elif tag == "link" and (attrs.get("rel") or "").lower() == "canonical":
            href = attrs.get("href")
            if href and urlsplit(href).scheme in ("http", "https"):
                self.canonical = href, self.getpos()[0]
        elif tag == "script" and (attrs.get("type") or "").lower() == "application/ld+json":
            self.ld_buffer = [], self.getpos()[0]

    def handle_data(self, data):
        if self.ld_buffer is not None:
            self.ld_buffer[0].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.ld_buffer is not None:
            parts, line = self.ld_buffer
            self.ld_buffer = None
            try:
                self.scripts.append((json.loads("".join(parts)), line))
            except (ValueError, RecursionError):
                pass


def scholarly_documents(value):
    if isinstance(value, list):
        for entry in value:
            yield from scholarly_documents(entry)
    elif isinstance(value, dict):
        kinds = value.get("@type", [])
        if isinstance(kinds, str):
            kinds = [kinds]
        if isinstance(kinds, list) and {"ScholarlyArticle", "MedicalScholarlyArticle", "https://schema.org/ScholarlyArticle"}.intersection(
            item for item in kinds if isinstance(item, str)
        ):
            yield value
        if "@graph" in value:
            yield from scholarly_documents(value["@graph"])
        if "mainEntity" in value:
            yield from scholarly_documents(value["mainEntity"])


DOI_TEXT = re.compile(r"(?i)^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/\S+)$")


def ld_doi(article):
    values = article.get("identifier", [])
    if not isinstance(values, list):
        values = [values]
    for value in [*values, article.get("@id"), article.get("url")]:
        if isinstance(value, dict):
            value = value.get("value")
        if isinstance(value, str) and (match := DOI_TEXT.fullmatch(value.strip())):
            return match[1]
    return None


def ld_venue(article):
    container = article.get("isPartOf")
    for _ in range(4):
        if not isinstance(container, dict):
            break
        if container.get("@type") in ("Periodical", "Journal"):
            return container.get("name")
        container = container.get("isPartOf")
    return None


def from_html(contents):
    parser = ArticleMetadata()
    parser.feed(contents)
    tags = parser.tags
    highwire_title = tags.get("citation_title") or tags.get("bepress_citation_title")
    articles = [(article, line) for document, line in parser.scripts for article in scholarly_documents(document)]
    if highwire_title:
        titles = {value.strip().casefold() for value, _ in highwire_title}
        if len(titles) != 1:
            return {"records": [], "publisher_metadata": "missing"}
        title = highwire_title[0][0].strip().casefold()
        same_title = [(item, line) for item, line in articles
                      if str(item.get("headline") or item.get("name")).strip().casefold() == title]
        articles = same_title
    # An ambiguous JSON-LD page can still be read through its article-specific
    # meta tags without taking details from unrelated article objects.
    article, json_line = articles[0] if len(articles) == 1 else ({}, None)
    has_article_metadata = bool(highwire_title or article or ((tags.get("prism.doi") or tags.get("dc.identifier"))
                                                              and (tags.get("dc.title") or tags.get("dcterms.title"))))
    if not has_article_metadata:
        return {"records": [], "publisher_metadata": "missing"}
    record = {"provider": "Publisher HTML", "publisher_fields": {}}

    def tagged(field, names, multiple=False):
        for key in names:
            values = tags.get(key)
            if not values:
                continue
            if multiple:
                record[field] = list(dict.fromkeys(value for value, _ in values))
                locations = [{"tag": key, "line": line} for _, line in values]
            else:
                record[field] = values[0][0]
                locations = [{"tag": key, "line": values[0][1]}]
            record["publisher_fields"][field] = locations
            return

    tagged("title", ("citation_title", "bepress_citation_title", "dc.title", "dcterms.title"))
    tagged("authors", ("citation_author", "bepress_citation_author", "dc.creator", "dcterms.creator"), multiple=True)
    tagged("year", ("citation_publication_date", "citation_date", "citation_online_date", "prism.publicationdate",
                    "dcterms.issued", "dc.date"))
    tagged("venue", ("citation_journal_title", "bepress_citation_journal_title", "prism.publicationname"))
    tagged("doi", ("citation_doi", "bepress_citation_doi", "prism.doi", "dc.identifier"))
    if "doi" in record and DOI_TEXT.fullmatch(record["doi"].strip()) is None:
        del record["doi"]
        record["publisher_fields"].pop("doi", None)
    tagged("language", ("citation_language", "dc.language"))
    tagged("abstract", ("citation_abstract", "bepress_citation_abstract", "dcterms.abstract"))
    ld_fields = {
        "title": ("headline", article.get("headline") or article.get("name")),
        "authors": ("author", article.get("author")),
        "year": ("datePublished", article.get("datePublished")),
        "venue": ("isPartOf", ld_venue(article)),
        "doi": ("identifier", ld_doi(article)),
        "abstract": ("abstract", article.get("abstract")),
        "language": ("inLanguage", article.get("inLanguage")),
    }
    for key, (field, value) in ld_fields.items():
        if value and key not in record:
            record[key] = value
            record["publisher_fields"][key] = [{"json_ld": field, "line": json_line}]
    if "abstract" not in record:
        descriptions = ("dc.description",) + (("og:description",) if tags.get("og:type", [("", 0)])[0][0] == "article" else ())
        tagged("summary", descriptions)
        if "summary" not in record and isinstance(article.get("description"), str):
            record["summary"] = article["description"]
            record["publisher_fields"]["summary"] = [{"json_ld": "description", "line": json_line}]
    if tags.get("citation_arxiv_id"):
        identifier, line = tags["citation_arxiv_id"][0]
        record.update(id="arXiv:" + identifier, venue="arXiv", type="preprint")
        for field in ("venue", "type"):
            record["publisher_fields"][field] = [{"tag": "citation_arxiv_id", "line": line}]
    if parser.canonical:
        record["url"], line = parser.canonical
        record["publisher_fields"]["url"] = [{"tag": "link[rel=canonical]", "line": line}]
    if tags.get("citation_arxiv_id") and tags.get("og:url"):
        identifier = tags["citation_arxiv_id"][0][0]
        url, line = tags["og:url"][0]
        parsed = urlsplit(url)
        if parsed.hostname in ("arxiv.org", "www.arxiv.org") and re.fullmatch(
            r"/abs/" + re.escape(identifier) + r"v[1-9][0-9]*", parsed.path
        ):
            record["url"] = url
            record["record_id"] = "arXiv:" + parsed.path.removeprefix("/abs/")
            record["publisher_fields"]["url"] = [{"tag": "og:url", "line": line}]
    if "type" not in record and "venue" in record and (tags.get("citation_journal_title") or article):
        record["type"] = "journal-article"
        record["publisher_fields"]["type"] = record["publisher_fields"]["venue"]
    return {"records": [record] if "title" in record else [], "publisher_metadata": "found"}
