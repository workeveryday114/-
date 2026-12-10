"""Corroborate scholarly PDF title and self-DOI from the supplied first page."""

from pathlib import Path
import re
import subprocess
import unicodedata


DOI_BODY = r"10\.\d{4,9}/[^\s<>\[\]\"']+"
DOI_URL = re.compile(r"(?i)(?:https?://(?:dx\.)?doi\.org/|\bDOI\s*:\s*)(" + DOI_BODY + ")")
CITATION_HEADING = re.compile(r"(?im)^\s*(?:ACM Reference Format|Suggested Citation|How to cite)\s*:\s*$")
LINE_LIMIT = 240


def poppler(args, path):
    result = subprocess.run([*args, str(Path(path).resolve()), *(["-"] if args[0] == "pdftotext" else [])],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=12)
    if result.returncode:
        raise OSError("Poppler could not read the local PDF")
    return result.stdout


def comparison_text(value):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def citation_on_first_page(lines, title):
    wanted = comparison_text(title)
    for index, line in enumerate(lines):
        if not CITATION_HEADING.match(line):
            continue
        window = " ".join(lines[index + 1:index + 12])
        title_at = comparison_text(window).find(wanted)
        if title_at < 0:
            continue
        links = {match[1].rstrip(".,;").lower() for match in DOI_URL.finditer(window)}
        if len(links) != 1:
            continue
        year_match = re.search(r"\b((?:19|20)\d{2})\s+" + re.escape(wanted), comparison_text(window))
        metadata = {"doi": next(iter(links))}
        if year_match:
            metadata["year"] = year_match[1]
        venue_match = re.search(r"\bIn\s+(Proceedings of .*?)(?=\s+\([^)]*\)|[.;])", window)
        if venue_match:
            metadata["venue"] = venue_match[1].strip()
            metadata["type"] = "proceedings-article"
        return metadata, {"page": 1, "line_start": index + 1, "line_end": min(index + 12, len(lines)),
                          "basis": "printed self-citation"}
    return {}, {}


def read_pdf_metadata(path):
    try:
        info = poppler(["pdfinfo", "-enc", "UTF-8"], path)
        text = poppler(["pdftotext", "-enc", "UTF-8", "-f", "1", "-l", "1"], path)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return {"records": [], "pdf_metadata": "unreadable"}
    fields = dict(re.findall(r"(?m)^(Title|Author):\s*(.*?)\s*$", info))
    title = fields.get("Title", "").strip()
    lines = text.splitlines()[:LINE_LIMIT]
    # PDF metadata alone often contains a placeholder or a working title.
    title_at = comparison_text(" ".join(lines[:42])).find(comparison_text(title))
    if len(comparison_text(title)) < 8 or title_at < 0:
        return {"records": [], "pdf_metadata": "unconfirmed_title"}
    record = {"title": title, "provider": "Publisher PDF", "pdf_fields": {
        "title": [{"metadata_field": "Title", "page": 1, "line_start": 1, "line_end": min(len(lines), 42)}]
    }}
    if fields.get("Author"):
        authors = re.split(r"[,;]\s*(?:and\s+)?", fields["Author"])
        record["authors"] = [name.strip() for name in authors if name.strip()]
        record["pdf_fields"]["authors"] = [{"metadata_field": "Author"}]
    linked, anchor = citation_on_first_page(lines, title)
    record.update(linked)
    record["pdf_fields"].update({field: [anchor] for field in linked})
    return {"records": [record], "pdf_metadata": "found"}
