#!/usr/bin/env python3
"""Shared helpers for the research file ledger Skill.

Pure standard library, Python 3.9+, no network.  Everything here is
deterministic: the same inputs produce byte-identical JSON/CSV output (apart
from timestamps and run ids, which are confined to the journal and the
``generated_at`` field).
"""

from __future__ import annotations

import csv
import errno
import hashlib
import json
import os
import re
import stat
import tempfile
import time
import unicodedata
from pathlib import Path

SKILL_NAME = "research-file-ledger"
SKILL_VERSION = "1.0.1"
CHUNK = 1 << 20

# Windows reserved device names, harmless on POSIX but a portability bug.
RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5",
    "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5",
    "LPT6", "LPT7", "LPT8", "LPT9",
}

MAGIC_TABLE = (
    (b"%PDF-", "pdf", "documents"),
    (b"\x89PNG\r\n\x1a\n", "png", "images"),
    (b"\xff\xd8\xff", "jpeg", "images"),
    (b"GIF87a", "gif", "images"),
    (b"GIF89a", "gif", "images"),
    (b"II*\x00", "tiff", "images"),
    (b"MM\x00*", "tiff", "images"),
    (b"PK\x03\x04", "zip", "archives"),
    (b"PK\x05\x06", "zip", "archives"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole", "documents"),
    (b"\x1f\x8b", "gzip", "archives"),
    (b"7z\xbc\xaf\x27\x1c", "7z", "archives"),
    (b"Rar!\x1a\x07", "rar", "archives"),
    (b"\x7fELF", "elf", "other"),
    (b"SQLite format 3\x00", "sqlite", "data"),
    (b"\x89HDF\r\n\x1a\n", "hdf5", "data"),
    (b"CDF\x01", "netcdf", "data"),
    (b"CDF\x02", "netcdf", "data"),
    (b"PAR1", "parquet", "data"),
    (b"BZh", "bzip2", "archives"),
    (b"\xfd7zXZ\x00", "xz", "archives"),
)


# ---------------------------------------------------------------------------
# Time


def utc_now() -> str:
    """ISO-8601 UTC timestamp with a trailing Z (no deprecated utcnow)."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def utc_stamp() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def iso_from_epoch(value: float | None) -> str | None:
    if value is None:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(value)))
    except (OverflowError, OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# JSON / CSV / text IO


def json_read(path: str | os.PathLike, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError) as exc:
        if default is None:
            raise
        return default


def safe_text(text):
    """Replace lone surrogates so invalid-UTF-8 names cannot abort a run."""
    if not isinstance(text, str):
        return text
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-8", "replace").decode("utf-8")


def safe_hex(text):
    """Keep the original bytes of a non-UTF-8 path for traceability."""
    try:
        text.encode("utf-8")
        return None
    except (UnicodeEncodeError, AttributeError):
        try:
            return os.fsencode(text).hex()
        except Exception:
            return None


def json_dumps(value, indent: int = 2) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=indent, sort_keys=False,
                      default=_json_default)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = text.encode("utf-8", "replace").decode("utf-8")
    return text


def _json_default(value):
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (set, tuple)):
        return list(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def json_write(path: str | os.PathLike, value, indent: int = 2) -> str:
    path = Path(path)
    ensure_dir(path.parent)
    payload = json_dumps(value, indent=indent)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(payload + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return str(path)


def text_write(path: str | os.PathLike, text: str) -> str:
    path = Path(path)
    ensure_dir(path.parent)
    path.write_text(safe_text(text), encoding="utf-8", newline="\n")
    return str(path)


def read_text_tolerant(path: str | os.PathLike, limit: int = 0) -> str:
    """Read a text file trying UTF-8, UTF-8-BOM then GB18030.

    ``limit`` > 0 reads at most that many bytes (used for content sniffing).
    """
    data = Path(path).read_bytes()
    if limit:
        data = data[:limit]
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def csv_write(path: str | os.PathLike, header, rows) -> str:
    """Write a UTF-8-BOM CSV so spreadsheet tools open Chinese correctly."""
    path = Path(path)
    ensure_dir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow([safe_text(str(cell)) if cell is not None else ""
                         for cell in header])
        for row in rows:
            writer.writerow([safe_text(str(cell)) if cell is not None else ""
                             for cell in row])
    os.replace(tmp, path)
    return str(path)


def append_jsonl(path: str | os.PathLike, record) -> str:
    path = Path(path)
    ensure_dir(path.parent)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json_dumps(record, indent=None) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return str(path)


# ---------------------------------------------------------------------------
# Hashing


def sha256_file(path: str | os.PathLike, chunk: int = CHUNK) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
            total += len(block)
    return digest.hexdigest(), total


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(safe_text(text).encode("utf-8")).hexdigest()


def fingerprint(stat_result) -> str:
    """Cheap identity for the hash cache: size + mtime + inode."""
    return "%d:%d:%d" % (stat_result.st_size, int(stat_result.st_mtime_ns),
                         int(stat_result.st_ino))


def run_fingerprint(pairs) -> str:
    """Stable digest over (target_relpath, sha256) pairs."""
    payload = "\n".join("%s\t%s" % (path, digest) for path, digest in sorted(pairs))
    return sha256_text(payload)


# ---------------------------------------------------------------------------
# Paths and names


def ensure_dir(path: str | os.PathLike) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def within(path: str | os.PathLike, root: str | os.PathLike) -> bool:
    """True when ``path`` is inside ``root`` after lexical normalisation.

    Symlinks are deliberately not resolved: the pipeline never follows them,
    so a symlinked directory must not be treated as inside the library.
    """
    try:
        child = os.path.abspath(os.fspath(path))
        parent = os.path.abspath(os.fspath(root))
        return os.path.commonpath([child, parent]) == parent
    except (ValueError, OSError):
        return False


def ext_of(name: str) -> str:
    lower = name.lower()
    for compound in (".tar.gz", ".tar.bz2", ".tar.xz", ".fa.gz", ".fq.gz"):
        if lower.endswith(compound):
            return compound
    suffix = Path(lower).suffix
    return suffix


def ext_class(ext: str) -> str:
    return ext.lstrip(".") or "noext"


def sanitize_component(name: str, max_bytes: int = 180,
                       replacement: str = "_") -> str:
    """Make one path component safe while keeping CJK text readable."""
    text = safe_text(unicodedata.normalize("NFC", str(name)))
    text = "".join(ch for ch in text if ch >= " " and ch != "\x7f")
    for char in '/\\:*?"<>|':
        text = text.replace(char, replacement)
    text = re.sub(r"\s+", " ", text).strip()
    text = text.rstrip(". ")
    if not text:
        text = "_"
    stem, dot, suffix = text.rpartition(".")
    if dot and stem and stem.upper() in RESERVED_NAMES:
        text = stem + "_" + dot + suffix
    elif text.upper() in RESERVED_NAMES:
        text += "_"
    encoded = text.encode("utf-8", "replace")
    if len(text.encode("utf-8", "replace")) > max_bytes:
        stem, dot, suffix = text.rpartition(".")
        keep_suffix = "." + suffix if dot and len(suffix) <= 16 else ""
        budget = max_bytes - len(keep_suffix.encode("utf-8"))
        if budget <= 0:
            text = encoded[:max_bytes].decode("utf-8", "ignore").rstrip(". ")
        else:
            stem_part = (stem + dot) if keep_suffix else text
            stem_part = safe_text(stem_part).encode("utf-8", "replace")[:budget].decode("utf-8", "ignore")
            text = stem_part.rstrip(". ") + keep_suffix
        if not text:
            text = "_"
    return text


def sanitize_relative(relpath: str) -> tuple[str, bool]:
    """Sanitise every component of a relative path; report whether it changed."""
    parts = [part for part in str(relpath).split("/") if part not in ("", ".")]
    cleaned = [sanitize_component(part) for part in parts]
    return "/".join(cleaned), (cleaned != parts)


def mode_string(mode: int) -> str:
    return "0o%03o" % (stat.S_IMODE(mode),)


def human_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return ("%d %s" % (value, unit)) if unit == "B" else ("%.1f %s" % (value, unit))
        value /= 1024.0
    return "%d B" % size


def safe_relpath(path: str | os.PathLike, root: str | os.PathLike) -> str:
    return os.path.relpath(os.fspath(path), os.fspath(root)).replace(os.sep, "/")


# ---------------------------------------------------------------------------
# Small utilities


def as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def clamp(value, low, high):
    return max(low, min(high, value))


def first(iterable, default=None):
    for item in iterable:
        return item
    return default


def deep_get(data, dotted, default=None):
    current = data
    for part in str(dotted).split("."):
        if not part:
            continue
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return default
    return current


def unique(seq):
    seen = set()
    out = []
    for item in seq:
        marker = json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
        if marker not in seen:
            seen.add(marker)
            out.append(item)
    return out


def dir_size_hint(path: str | os.PathLike) -> int:
    total = 0
    for entry in os.scandir(path):
        try:
            total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total


def utf8_len(text: str) -> int:
    return len(safe_text(text).encode("utf-8"))


def now_epoch() -> float:
    return time.time()


def errno_name(exc: BaseException) -> str:
    code = getattr(exc, "errno", None)
    if code is None:
        return type(exc).__name__
    try:
        return errno.errorcode.get(code, str(code))
    except Exception:
        return str(code)
