"""Shared, dependency-free helpers for the source-linked KB QA Skill.

Everything here is deterministic and offline.  The module deliberately avoids
third-party imports so the same code runs under the minimal Harness image and
under a developer's environment.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# Basic IO


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def read_json(path: str | os.PathLike, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def json_dumps(value: Any, indent: int = 2) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent, default=str)


def write_json(path: str | os.PathLike, value: Any, indent: int = 2) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json_dumps(value, indent=indent) + "\n", encoding="utf-8")
    tmp.replace(target)


def write_text(path: str | os.PathLike, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(target)


def append_jsonl(path: str | os.PathLike, records: Iterable[dict]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def sha256_file(path: str | os.PathLike, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def sha1_short(value: str, length: int = 12) -> str:
    return hashlib.sha1((value or "").encode("utf-8", "replace")).hexdigest()[:length]


def stable_id(prefix: str, *parts: Any, length: int = 10) -> str:
    raw = "\x1f".join(str(part) for part in parts)
    return f"{prefix}{hashlib.sha1(raw.encode('utf-8', 'replace')).hexdigest()[:length]}"


def size_human(num: int | float) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


# ---------------------------------------------------------------------------
# Text normalisation


_WS = re.compile(r"\s+")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    text = _CTRL.sub(" ", text)
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return text.strip()


def collapse_ws(value: str) -> str:
    return _WS.sub(" ", normalize_text(value)).strip()


def normalize_for_hash(value: str) -> str:
    text = normalize_text(value).casefold()
    text = re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE)
    return text


def strip_tags(value: str) -> str:
    return re.sub(r"<[^>]+>", " ", value or "")


def safe_unicode(value: str) -> str:
    return (value or "").encode("utf-8", "replace").decode("utf-8")


def truncate(value: str, limit: int, suffix: str = "…") -> str:
    text = value or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(suffix))].rstrip() + suffix


def sql_like(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip())


# ---------------------------------------------------------------------------
# Sentences and paragraphs


_ABBREV = frozenset(
    "e.g i.e et al vs fig figs eq eqs ref refs no nos dr prof mr mrs ms st approx ca cf".split()
)
_SENT_END = re.compile(r"(?<=[。！？!?；;])|(?<=[.])(?=\s+[A-Z0-9\u4e00-\u9fff])")


def split_sentences(text: str, max_len: int = 420) -> list[dict]:
    """Split text into sentence spans while preserving exact offsets.

    The splitter is deliberately conservative: it keeps decimals, common
    abbreviations and inline citations inside one sentence, and it never
    invents text.  Very long sentences are split at commas/semicolons so a
    citation quote stays readable.
    """
    text = text or ""
    spans: list[tuple[int, int]] = []
    start = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char in "。！？!?；;":
            end = index + 1
            while end < length and text[end] in "”’」』":
                end += 1
            if end < length and text[end] in "，、":
                index = end
                continue
            spans.append((start, end))
            start = end
            index = end - 1
        elif char == "." and index + 1 < length:
            nxt = text[index + 1]
            if nxt.isspace():
                prefix = text[max(0, index - 12):index].strip().rstrip(".").lower()
                last = re.split(r"[\s(]", prefix)[-1] if prefix else ""
                # Single-letter temperature/unit endings ("4 C.", "pH 7.")
                # are sentence ends, not initials.  Only treat "a"/"i" as
                # likely initials.
                is_abbrev = last in _ABBREV or last in ("a", "i")
                if last == "ms" and re.search(r"\d\s+ms$", text[max(0,index-16):index],re.I):
                    is_abbrev = False
                if not is_abbrev:
                    end = index + 1
                    spans.append((start, end))
                    start = end
        index += 1
    if start < length:
        spans.append((start, length))

    output: list[dict] = []
    for start, end in spans:
        raw = text[start:end]
        if not raw.strip():
            continue
        # Split overlong sentences at safe punctuation, keeping offsets.
        if len(raw) > max_len:
            sub_start = start
            for match in re.finditer(r"[，,、]\s*", raw):
                cut = start + match.end()
                if cut - sub_start >= max_len // 2:
                    output.append(_sentence_record(text, sub_start, cut))
                    sub_start = cut
            if sub_start < end:
                output.append(_sentence_record(text, sub_start, end))
        else:
            output.append(_sentence_record(text, start, end))
    return [item for item in output if item["text"]]


def _sentence_record(text: str, start: int, end: int) -> dict:
    raw = text[start:end]
    lead = len(raw) - len(raw.lstrip())
    trail = len(raw) - len(raw.rstrip())
    clean_start = start + lead
    clean_end = end - trail
    return {
        "text": text[clean_start:clean_end],
        "start": clean_start,
        "end": clean_end,
        "raw": text[start:end],
    }


def split_paragraphs(text: str) -> list[dict]:
    """Split on blank lines, keeping line/char offsets in the original text."""
    text = text or ""
    output: list[dict] = []
    pattern = re.compile(r"\n[ \t]*\n+")
    position = 0
    for match in pattern.finditer(text):
        chunk = text[position:match.start()]
        if chunk.strip():
            output.append(_paragraph_record(text, position, match.start()))
        position = match.end()
    if position < len(text) and text[position:].strip():
        output.append(_paragraph_record(text, position, len(text)))
    return output


def _paragraph_record(text: str, start: int, end: int) -> dict:
    raw = text[start:end]
    lead = len(raw) - len(raw.lstrip())
    trail = len(raw) - len(raw.rstrip())
    clean_start = start + lead
    clean_end = end - trail
    return {
        "text": text[clean_start:clean_end],
        "start": clean_start,
        "end": clean_end,
        "line_start": text.count("\n", 0, clean_start) + 1,
        "line_end": text.count("\n", 0, clean_end) + 1,
    }


# ---------------------------------------------------------------------------
# Tokenisation / retrieval primitives


_WORD = re.compile(r"[A-Za-z][A-Za-z0-9._%+\-/]*|\d+(?:[.,]\d+)*|[A-Za-z]*[\u3400-\u9fff]+|[\u3400-\u9fff]+")
_CJK = re.compile(r"[\u3400-\u9fff]")
_CJK_STOP = frozenset("的了和与及或对在为由将以从中是与其这该个们把被让使而但也就都还又很更最可可能需需要应应该")


def tokenize(value: str, keep_numbers: bool = True) -> list[str]:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    output: list[str] = []
    for match in _WORD.finditer(text):
        token = match.group(0)
        if _CJK.search(token):
            chars = [char for char in token if _CJK.match(char)]
            for char in chars:
                if char not in _CJK_STOP:
                    output.append(char)
            for index in range(len(chars) - 1):
                pair = chars[index:index + 2]
                if not (set(pair) & _CJK_STOP):
                    output.append("".join(pair))
            continue
        if token.isdecimal() or re.fullmatch(r"\d+(?:[.,]\d+)*", token):
            if keep_numbers:
                output.append(token.replace(",", ""))
            continue
        token = token.strip("._-/")
        if len(token) < 2:
            continue
        output.append(stem(token))
    return output


def stem(word: str) -> str:
    if len(word) <= 4:
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is", "as")):
        return word[:-1]
    if word.endswith("ing") and len(word) > 6:
        return word[:-3]
    if word.endswith("ed") and len(word) > 5:
        return word[:-2]
    return word


STOP_WORDS = frozenset(
    """
    a an and are as at be been being but by can could did do does doing for from
    had has have having he her here hers him his how i if in into is it its just
    me more most my no nor not of on once only or other our out over own same she
    should so some such than that the their them then there these they this those
    through to too under until up very was we were what when where which while who
    whom why will with would you your about above after again against all am any
    because before below between both each few further himself herself itself
    myself ourselves themselves yourself yourselves also may might must shall
    using used use via per within without among across during before after
    """.split()
)


def content_terms(value: str) -> list[str]:
    return [token for token in tokenize(value) if token not in STOP_WORDS]


def term_set(value: str) -> set[str]:
    return set(content_terms(value))


def term_coverage(terms: Iterable[str], text_terms: set[str]) -> float:
    wanted = [term for term in terms if term not in STOP_WORDS]
    if not wanted:
        return 0.0
    hit = sum(1 for term in wanted if term in text_terms)
    return hit / len(wanted)


def jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 0.0
    return len(left & right) / len(left | right)


def shingles(value: str, width: int = 5) -> set[str]:
    tokens = tokenize(value)
    if len(tokens) <= width:
        return {" ".join(tokens)} if tokens else set()
    return {" ".join(tokens[index:index + width]) for index in range(len(tokens) - width + 1)}


def minhash_signature(value: str, size: int = 64) -> list[int]:
    import struct
    if size<=0:
        return []
    tokens=shingles(value)
    if not tokens:
        return [0]*size
    # SHA-256 has only eight 32-bit words. SHAKE provides all requested slots.
    words=struct.Struct(f">{size}I")
    signature=[2**32-1]*size
    for token in tokens:
        digest=hashlib.shake_256(token.encode("utf-8","replace")).digest(words.size)
        for index,part in enumerate(words.unpack(digest)):
            if part<signature[index]:
                signature[index]=part
    return signature


def signature_similarity(left: list[int], right: list[int]) -> float:
    if len(left)!=len(right) or not any(left) or not any(right):
        return 0.0
    return sum(1 for a, b in zip(left, right) if a == b) / len(left)


# ---------------------------------------------------------------------------
# Dates / versions / numbers


_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
_DATE = re.compile(r"\b(19\d{2}|20\d{2})[-_./年]?(\d{1,2})[-_./月]?(\d{1,2})?日?\b")


def extract_year(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and 1900 <= int(value) <= 2100:
        return int(value)
    match = _YEAR.search(str(value))
    return int(match.group(1)) if match else None


def parse_date(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    match = _DATE.search(text)
    if match:
        year, month, day = match.group(1), match.group(2), match.group(3) or "1"
        try:
            return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
        except ValueError:
            return None
    if re.fullmatch(r"\d{8}", text):
        try:
            return f"{text[:4]}-{text[4:6]}-{text[6:]}"
        except ValueError:
            return None
    return None


_VERSION_TOKEN = re.compile(
    r"(?i)(?:^|[-_. ])(?P<kind>v|ver|version|rev|revision|draft|old|new|"
    r"第|初稿|草稿|修订|终稿|定稿)\s*(?P<num>\d{1,3})(?P<suffix>(?:\.\d{1,3})*)(?!\.\d)(?=$|[-_. 版稿])"
)
_CN_VERSION = re.compile(r"第([一二三四五六七八九十百零〇\d]{1,3})版|([一二三四五六七八九十]{1,3})稿")


def version_token(value: str) -> dict | None:
    """Return a comparable version descriptor from a name, or None.

    Examples: ``proposal_v2.md`` -> ``{"label":"v2","number":2}``;
    ``方案-第三版.docx`` -> ``{"label":"第三版","number":3}``;
    ``manuscript_final.pdf`` -> ``{"label":"final","rank":90}``.
    """
    text = unicodedata.normalize("NFKC", value or "")
    lowered = text.casefold()
    match = _VERSION_TOKEN.search(lowered)
    if match:
        number = int(match.group("num"))
        kind = (match.group("kind") or "").casefold()
        rank = 50
        label = f"v{number}" + match.group("suffix")
        if kind in ("final", "定稿", "终稿") or "final" in lowered:
            label = "final"
            rank = 90
        elif kind in ("draft", "草稿", "初稿"):
            label = f"draft{number}"
            rank = 10 + number
        elif kind in ("old",):
            label = f"old{number}"
            rank = number
        elif kind in ("rev", "revision", "修订"):
            label = f"rev{number}"
            rank = 30 + number
        else:
            rank = 40 + number
        return {"label": label, "number": number, "rank": rank, "kind": kind or "version",
                "suffix": tuple(int(n) for n in match.group("suffix").split(".") if n)}
    cn = _CN_VERSION.search(text)
    if cn:
        raw = cn.group(1) or cn.group(2)
        number = _cn_number(raw)
        if number is not None:
            return {"label": f"第{raw}版", "number": number, "rank": 40 + number, "kind": "version"}
    if re.search(r"(?i)(?:^|[-_. ])(final|latest|current)(?:$|[-_. ])", lowered):
        return {"label": "final", "number": 999, "rank": 90, "kind": "final"}
    return None


def _cn_number(raw: str) -> int | None:
    if raw.isdigit():
        return int(raw)
    digits = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6,
              "七": 7, "八": 8, "九": 9, "十": 10}
    if raw in digits:
        return digits[raw]
    if raw.startswith("十") and len(raw) == 2 and raw[1] in digits:
        return 10 + digits[raw[1]]
    if len(raw) == 2 and raw[0] in digits and raw[1] == "十":
        return digits[raw[0]] * 10
    return None


_NUMBER = re.compile(r"(?<![A-Za-z0-9])(\d+(?:[.,]\d+)?)(?:\s*%|\s*(?:人|例|名|周|天|月|年|次|组|个|mg|kg|ml|mm|cm|hz|khz|mhz|°c))?", re.I)


def extract_numbers(value: str) -> list[dict]:
    output = []
    for match in _NUMBER.finditer(value or ""):
        raw = match.group(1).replace(",", "")
        try:
            number = float(raw)
        except ValueError:
            continue
        output.append({"raw": match.group(0), "value": number, "start": match.start(), "end": match.end()})
    return output


# ---------------------------------------------------------------------------
# Paths and process


def relpath(path: str | os.PathLike, root: str | os.PathLike) -> str:
    try:
        return os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    except ValueError:
        return os.path.abspath(path)


def is_relative_to(path: str | os.PathLike, root: str | os.PathLike) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def safe_filename(value: str, fallback: str = "file") -> str:
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", value or "").strip(" .")
    return name[:180] or fallback


def which(name: str) -> str | None:
    return shutil.which(name)


def run_command(args: list[str], timeout: int = 30, cwd: str | None = None) -> dict:
    try:
        completed = subprocess.run(
            args, capture_output=True, timeout=timeout, cwd=cwd,
            text=True, encoding="utf-8", errors="replace",
        )
        return {
            "ok": completed.returncode == 0,
            "returncode": completed.returncode,
            "stdout": completed.stdout or "",
            "stderr": completed.stderr or "",
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc)}


def file_mode(mode: int) -> str:
    return f"{mode & 0o777:04o}"


def permission_scope(mode: int) -> str:
    if mode & 0o004:
        return "world-readable"
    if mode & 0o040:
        return "group-readable"
    if mode & 0o400:
        return "owner-only"
    return "not-readable"


def mime_of(path: str) -> str:
    import mimetypes
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"


def extension_of(path: str) -> str:
    suffix = Path(path).suffix.lower()
    return suffix or "(none)"


# ---------------------------------------------------------------------------
# List helpers


def as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def unique(items: Iterable[Any]) -> list:
    output = []
    seen = set()
    for item in items:
        key = item if isinstance(item, (str, int, float, bool, tuple)) else json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        output.append(item)
    return output


def first_nonempty(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (list, dict)) and not value:
            continue
        return value
    return None


def deep_get(data: Any, path: str, default: Any = None) -> Any:
    branch = data
    for part in path.split("."):
        if isinstance(branch, dict) and part in branch:
            branch = branch[part]
        else:
            return default
    return branch


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    try:
        return max(low, min(high, float(value)))
    except (TypeError, ValueError):
        return low


def rrf(rank: int, k: int = 60) -> float:
    return 1.0 / (k + max(1, rank))


def confidence_from_score(score: float, coverage: float, evidence_count: int) -> float:
    raw = 0.45 * clamp(score / 12.0) + 0.35 * clamp(coverage) + 0.20 * clamp(evidence_count / 3.0)
    return round(clamp(raw), 3)
