"""Shared primitives for the citation-tracking Skill.

The module deliberately uses only the Python standard library.  It provides
deterministic identifiers, conservative text normalisation and small helpers
that every other module shares.  No network access is performed here.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

# ---------------------------------------------------------------------------
# Text


_WS = re.compile(r"\s+")
_TAG = re.compile(r"<[^>]+>")
_DOI_BODY = r"10\.\d{4,9}/[^\s<>\"'“”]+"
DOI_TEXT = re.compile(r"(?i)(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*|\b)(" + _DOI_BODY + r")")
ARXIV_TEXT = re.compile(r"(?i)\barxiv\s*:\s*(\d{4}\.\d{4,5})(?:v\d+)?")
_YEAR = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")


def plain(value):
    """Return a single clean string without changing the source semantics."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        for item in value:
            text = plain(item)
            if text:
                return text
        return ""
    if isinstance(value, dict):
        for key in ("value", "name", "title", "text"):
            if key in value:
                text = plain(value[key])
                if text:
                    return text
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00a0", " ").replace("\u200b", "")
    return _WS.sub(" ", text).strip()


def folded(value):
    return plain(value).casefold()


def strip_tags(value):
    return plain(_TAG.sub(" ", plain(value)))


_SPECIAL_FOLDS = str.maketrans({
    "ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "đ": "d", "Đ": "d",
    "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "þ": "th", "Þ": "th",
    "ð": "d", "Ð": "d", "ß": "ss",
})


def _fold_marks(text):
    text = unicodedata.normalize("NFKD", text)
    return "".join(char for char in text if not unicodedata.combining(char))


def normalized_title(value):
    """Aggressive but deterministic title key used only for candidate matching."""
    text = strip_tags(value)
    text = _fold_marks(text).translate(_SPECIAL_FOLDS).casefold()
    text = re.sub(r"^\[?\s*(?:preprint|accepted manuscript|early access)\s*\]?\s*", "", text)
    text = re.sub(r"\s*\[?\s*(?:preprint|accepted manuscript)\s*\]?\s*$", "", text)
    text = re.sub(r"[^\w\s]+", " ", text, flags=re.UNICODE)
    text = re.sub(r"^(?:a|an|the)\s+", "", text)
    return _WS.sub(" ", text).strip()


def normalized_author(value):
    text = _fold_marks(plain(value)).translate(_SPECIAL_FOLDS).casefold()
    text = re.sub(r"\b(?:jr|sr|ii|iii|iv)\.?\b", " ", text)
    text = re.sub(r"[^\w\s]+", " ", text)
    return _WS.sub(" ", text).strip()


def author_family(value):
    """Best-effort family name; used as a conservative identity signal."""
    text = plain(value)
    if not text:
        return ""
    if "," in text:
        family = text.split(",", 1)[0]
    else:
        tokens = [token for token in re.split(r"\s+", text) if token]
        if not tokens:
            return ""
        # Drop a trailing initial such as "J." or "J"
        family = tokens[-1]
        if re.fullmatch(r"(?:[A-Z]\.?){1,3}", family) and len(tokens) > 1:
            family = tokens[-2]
    return normalized_author(family)


def author_given_initial(value):
    text = plain(value)
    if not text:
        return ""
    if "," in text:
        given = text.split(",", 1)[1]
    else:
        tokens = [token for token in re.split(r"\s+", text) if token]
        if len(tokens) > 1 and re.fullmatch(r"(?:[A-Z]\.?){1,3}", tokens[-1]):
            given = tokens[-1]
        else:
            given = " ".join(tokens[:-1]) if len(tokens) > 1 else ""
    match = re.search(r"[A-Za-z\u4e00-\u9fff]", given)
    return match.group(0).casefold() if match else ""


def authors_key(value):
    return tuple(normalized_author(item) for item in (value or []) if plain(item))


def names(value):
    """Normalise common author containers to a de-duplicated list of strings."""
    output = []
    if value is None:
        return output
    if isinstance(value, str):
        for part in re.split(r"\s*(?:;|\band\b|&)\s*", value):
            if plain(part):
                output.append(plain(part))
    elif isinstance(value, dict):
        family = plain(value.get("family") or value.get("surname") or value.get("lastName"))
        given = plain(value.get("given") or value.get("firstName"))
        if family:
            output.append((given + " " + family).strip())
        else:
            for key in ("author", "authors", "name", "contributor", "string-name"):
                if key in value:
                    output.extend(names(value[key]))
    elif isinstance(value, (list, tuple)):
        for item in value:
            output.extend(names(item))
    else:
        text = plain(value)
        if text:
            output.append(text)
    cleaned = []
    for name in output:
        name = re.sub(r"\s*,?\s*et al\.?$", "", name.strip(), flags=re.I).strip()
        if name:
            cleaned.append(name)
    return unique(cleaned)


def unique(items):
    seen = set()
    output = []
    for item in items:
        if isinstance(item, Path):
            key = str(item)
        elif isinstance(item, (str, int, float, tuple)):
            key = item
        else:
            key = json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
        if key in seen:
            continue
        seen.add(key)
        output.append(item)
    return output


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def extract_year(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 1800 <= value <= 2100 else None
    if isinstance(value, dict):
        for key in ("year", "date-parts", "value", "date"):
            if key in value:
                found = extract_year(value[key])
                if found:
                    return found
        return None
    if isinstance(value, (list, tuple)):
        if value and isinstance(value[0], (list, tuple)):
            return extract_year(value[0][0] if value[0] else None)
        return extract_year(value[0] if value else None)
    match = _YEAR.search(plain(value))
    return int(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# Identifiers


def doi(value):
    """Return a lower-case bare DOI, or an empty string."""
    text = plain(value)
    if not text:
        return ""
    match = DOI_TEXT.search(text)
    if not match:
        return ""
    result = unquote(match.group(1)).strip()
    result = result.rstrip(".,;:)]}'\"")
    result = result.replace("\\", "")
    return result.casefold() if result.startswith("10.") else ""


def doi_url(value):
    identifier = doi(value)
    return "https://doi.org/" + identifier if identifier else ""


def doi_from_text(value):
    return doi(value)


def pmid(value):
    text = plain(value)
    match = re.fullmatch(r"(?:(?:pmid|med)\s*:?\s*)?(\d{4,9})", text, re.I)
    if match:
        return match.group(1)
    match = re.search(r"(?:pubmed\.ncbi\.nlm\.nih\.gov/|(?:pmid|med)\s*:?\s*)(\d{4,9})", text, re.I)
    return match.group(1) if match else ""


def pmcid(value):
    text = plain(value)
    match = re.search(r"(?:PMC\s*:?\s*)?(PMC?\d{3,9})", text, re.I)
    return match.group(1).upper() if match else ""


def openalex_id(value):
    text = plain(value)
    if not text:
        return ""
    match = re.search(r"(?:openalex\.org/)?(W\d{6,})", text, re.I)
    return match.group(1).upper() if match else ""


def arxiv_id(value):
    text = plain(value)
    match = ARXIV_TEXT.search(text) or re.fullmatch(r"(\d{4}\.\d{4,5})(?:v\d+)?", text)
    if match:
        return match.group(1)
    identifier = doi(text)
    if identifier.startswith("10.48550/arxiv."):
        return identifier.split("arxiv.", 1)[1].split("v", 1)[0]
    return ""


def namespaced(raw, namespace=""):
    text = plain(raw)
    if not text:
        return ""
    if ":" in text and text.split(":", 1)[0].upper() in ("MED", "PMC", "AGR", "CBA", "PPR", "PAT", "DOI"):
        return text
    prefix = plain(namespace).upper()
    if prefix in ("MED", "PMC", "AGR", "CBA", "PPR", "PAT"):
        return prefix + ":" + text
    return text


def is_doi_like(value):
    return bool(doi(value))


def canonical_id(identifier):
    """Return a namespaced work id from a DOI, PMID, PMCID, arXiv id or title."""
    identifier = plain(identifier)
    if not identifier:
        return ""
    if identifier.casefold().startswith("doi:"):
        identifier = identifier[4:]
    if (identifier_value := doi(identifier)):
        return "doi:" + identifier_value
    if (identifier_value := pmcid(identifier)):
        return "pmcid:" + identifier_value
    match = re.fullmatch(r"(?:pmid:)?(\d{4,9})", identifier, re.I)
    if match:
        return "pmid:" + match.group(1)
    if (identifier_value := arxiv_id(identifier)):
        return "arxiv:" + identifier_value
    if re.fullmatch(r"W\d{6,}", identifier, re.I):
        return "openalex:" + identifier.upper()
    if identifier.casefold().startswith("openalex:"):
        return "openalex:" + identifier.split(":", 1)[1].upper()
    if identifier.casefold().startswith("arxiv:"):
        return "arxiv:" + identifier.split(":", 1)[1].split("v", 1)[0]
    if identifier.casefold().startswith("pmcid:"):
        return "pmcid:" + identifier.split(":", 1)[1].upper()
    if identifier.casefold().startswith("work:"):
        return identifier
    return ""


# ---------------------------------------------------------------------------
# Determinism / files


def sha1_short(value, length=12):
    return hashlib.sha1(plain(value).encode("utf-8")).hexdigest()[:length]


def stable_key(*parts):
    return sha1_short("\u241f".join(plain(part) for part in parts), 16)


def escape_pointer(part):
    return str(part).replace("~", "~0").replace("/", "~1")


def json_pointer(document, pointer):
    if not pointer:
        return document
    if isinstance(pointer, str) and not pointer.startswith("/"):
        return None
    branch = document
    for raw_part in pointer.split("/")[1:]:
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(branch, list):
            try:
                branch = branch[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(branch, dict) and part in branch:
            branch = branch[part]
        else:
            return None
    return branch


def json_dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def source_fingerprint(path):
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        return {"path": str(path), "error": str(exc)}
    return {
        "path": str(path),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def ensure_text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)
