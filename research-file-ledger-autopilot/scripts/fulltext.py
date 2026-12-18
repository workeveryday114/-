#!/usr/bin/env python3
"""Extract searchable text from research files, with explicit failure states.

PDF text comes from ``pdftotext`` when available; if the text layer is empty,
an optional OCR fallback uses ``pdftoppm`` + ``tesseract`` only if both are
installed.  When neither path yields text the file is recorded as ``no_text``
instead of being silently ignored.  Office files are read as OOXML zip members,
so the core extraction stays pure standard library.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from lib_core import ext_of, ensure_dir, json_write
from metadata import read_xlsx_table

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl",
    ".xml", ".yaml", ".yml", ".py", ".r", ".m", ".tex", ".log", ".ini",
    ".cfg", ".html", ".htm", ".srt", ".sql", ".bib",
}
NS_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
DEFAULT_MAX_CHARS = 2_000_000
DEFAULT_MAX_FILE_BYTES = 200 * 1024 * 1024
DEFAULT_PDF_TIMEOUT = 90


def _decode(data):
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _clip(text, max_chars):
    if text is None:
        return None, False
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def _plain(path, max_chars):
    data = Path(path).read_bytes()
    if b"\x00" in data[:8192]:
        return None, False
    text = _decode(data)
    return _clip(text, max_chars)


def _docx(path, max_chars):
    with zipfile.ZipFile(path) as archive:
        names = ["word/document.xml"] + sorted(
            name for name in archive.namelist()
            if name.startswith("word/header") or name.startswith("word/footer"))
        chunks = []
        for name in names:
            try:
                root = ET.fromstring(archive.read(name))
            except (KeyError, ET.ParseError):
                continue
            for paragraph in root.iter(NS_W + "p"):
                text = "".join(node.text or "" for node in paragraph.iter(NS_W + "t"))
                if text:
                    chunks.append(text)
        return _clip("\n".join(chunks), max_chars)


def _pptx(path, max_chars):
    with zipfile.ZipFile(path) as archive:
        names = sorted(
            name for name in archive.namelist()
            if name.startswith("ppt/slides/slide") and name.endswith(".xml"))
        chunks = []
        for name in names:
            try:
                root = ET.fromstring(archive.read(name))
            except (KeyError, ET.ParseError):
                continue
            text = "".join(node.text or "" for node in root.iter(NS_A + "t"))
            if text:
                chunks.append(text)
        return _clip("\n".join(chunks), max_chars)


def _xlsx(path, max_chars):
    rows = read_xlsx_table(path)
    text = "\n".join(" | ".join(str(cell) for cell in row) for row in rows if row)
    return _clip(text, max_chars)


def _pdf(path, max_chars, timeout):
    binary = shutil.which("pdftotext")
    if not binary:
        return None, False, "pdftotext_unavailable"
    attempts = [
        [binary, "-layout", "-enc", "UTF-8", str(path), "-"],
        [binary, "-enc", "UTF-8", str(path), "-"],
    ]
    error = None
    for command in attempts:
        try:
            process = subprocess.run(command, capture_output=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            error = "pdftotext_failed:%s" % type(exc).__name__
            continue
        if process.returncode != 0:
            error = "pdftotext_exit_%s" % process.returncode
            continue
        text = _decode(process.stdout).strip()
        if text:
            return _clip(text, max_chars)[0], _clip(text, max_chars)[1], None
        error = "no_text_layer"
    return None, False, error


def _ocr_pdf(path, max_chars, config):
    """Optional OCR; returns (text, truncated, error)."""
    if not config.get("ocr", True):
        return None, False, "ocr_disabled"
    tesseract = shutil.which("tesseract")
    pdftoppm = shutil.which("pdftoppm")
    if not tesseract or not pdftoppm:
        return None, False, "ocr_unavailable"
    pages = int(config.get("ocr_pages") or 5)
    timeout = int(config.get("ocr_timeout") or 60)
    dpi = int(config.get("ocr_dpi") or 150)
    with tempfile.TemporaryDirectory() as directory:
        prefix = os.path.join(directory, "page")
        try:
            render = subprocess.run(
                [pdftoppm, "-f", "1", "-l", str(pages), "-r", str(dpi),
                 "-png", str(path), prefix],
                capture_output=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, False, "pdf_render_failed:%s" % type(exc).__name__
        if render.returncode != 0:
            return None, False, "pdf_render_exit_%s" % render.returncode
        texts = []
        for image in sorted(Path(directory).glob("*.png")):
            try:
                process = subprocess.run(
                    [tesseract, str(image), "stdout"],
                    capture_output=True, timeout=timeout)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if process.returncode == 0:
                text = _decode(process.stdout).strip()
                if text:
                    texts.append(text)
        if texts:
            text, truncated = _clip("\n".join(texts), max_chars)
            return text, truncated, None
    return None, False, "ocr_no_text"


def extract_text(path, extension, policy=None):
    """Return (text, method, status, error, truncated)."""
    config = (policy or {}).get("content") or {}
    max_chars = int(config.get("max_chars") or DEFAULT_MAX_CHARS)
    max_bytes = int(config.get("max_file_bytes") or DEFAULT_MAX_FILE_BYTES)
    timeout = int(config.get("pdf_timeout") or DEFAULT_PDF_TIMEOUT)
    extension = (extension or ext_of(str(path))).lower()
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "none", "error", "stat_failed:%s" % type(exc).__name__, False
    if size > max_bytes:
        return None, "none", "skipped", "file_too_large", False
    try:
        if extension == ".pdf":
            text, truncated, error = _pdf(path, max_chars, timeout)
            if text is None:
                ocr_text, ocr_truncated, ocr_error = _ocr_pdf(path, max_chars, config)
                if ocr_text:
                    return ocr_text, "tesseract_ocr", "extracted", None, ocr_truncated
                if ocr_error:
                    error = (error + "+" if error else "") + ocr_error
                return None, "none", "no_text", error, False
            return text, "pdftotext", "extracted", None, truncated
        if extension == ".docx":
            text, truncated = _docx(path, max_chars)
            return text, "docx_xml", "extracted" if text else "no_text", None, truncated
        if extension == ".pptx":
            text, truncated = _pptx(path, max_chars)
            return text, "pptx_xml", "extracted" if text else "no_text", None, truncated
        if extension == ".xlsx":
            text, truncated = _xlsx(path, max_chars)
            return text, "xlsx_cells", "extracted" if text else "no_text", None, truncated
        if extension in TEXT_EXTENSIONS:
            text, truncated = _plain(path, max_chars)
            return text, "text", "extracted" if text else "no_text", None, truncated
        if size <= 4 * 1024 * 1024:
            text, truncated = _plain(path, max_chars)
            if text:
                return text, "sniffed_text", "extracted", None, truncated
        return None, "none", "skipped", "unsupported_extension", False
    except (OSError, zipfile.BadZipFile, ET.ParseError, ValueError) as exc:
        return None, "none", "error", type(exc).__name__, False


def extract_library(ingested, work_dir, policy=None):
    """Extract text for every ingested file and write per-digest text files.

    Returns rows for the SQLite content index plus aggregate statistics.  The
    same digest is extracted once; duplicate aliases share the text.
    """
    config = (policy or {}).get("content") or {}
    max_chars = int(config.get("max_chars") or DEFAULT_MAX_CHARS)
    text_dir = os.path.join(work_dir, "fulltext")
    ensure_dir(text_dir)
    rows = []
    stats = {"files": 0, "extracted": 0, "no_text": 0, "skipped": 0,
             "errors": 0, "chars": 0, "truncated": 0, "methods": {},
             "ocr_available": bool(config.get("ocr", True)
                                   and shutil.which("tesseract")
                                   and shutil.which("pdftoppm"))}
    by_digest = {}
    uncertainties = []
    for item in ingested or []:
        source = item.get("source_relpath")
        target = item.get("target_abspath")
        digest = item.get("source_sha256")
        if not source or not target or not os.path.isfile(target):
            continue
        stats["files"] += 1
        if digest in by_digest:
            text, method, status, error, truncated = by_digest[digest]
        else:
            text, method, status, error, truncated = extract_text(
                target, ext_of(source), policy)
            by_digest[digest] = (text, method, status, error, truncated)
            if text:
                text_path = os.path.join(text_dir, (digest or "unknown") + ".txt")
                try:
                    Path(text_path).write_text(text, encoding="utf-8")
                except OSError:
                    pass
        if status == "extracted":
            stats["extracted"] += 1
            stats["chars"] += len(text or "")
            stats["methods"][method] = stats["methods"].get(method, 0) + 1
            if truncated:
                stats["truncated"] += 1
        elif status == "no_text":
            stats["no_text"] += 1
        elif status == "error":
            stats["errors"] += 1
        else:
            stats["skipped"] += 1
        rows.append({
            "source": source, "sha256": digest, "target": item.get("target_relpath"),
            "text": text or "", "method": method, "status": status,
            "error": error, "chars": len(text or ""), "truncated": bool(truncated),
        })
    if stats["no_text"] or stats["errors"]:
        uncertainties.append({
            "kind": "content_no_text",
            "message": "有 %d 个文件没有可检索文本（%d 个失败）；PDF 已尝试可选 OCR（需要 tesseract/pdftoppm，未安装则跳过），扫描件/加密 PDF 仅能登记，不能作为检索问答证据"
                       % (stats["no_text"], stats["errors"]),
        })
    if stats["skipped"]:
        uncertainties.append({
            "kind": "content_skipped",
            "message": "有 %d 个文件未做正文抽取（类型不支持、过大或未启用）"
                       % stats["skipped"],
        })
    return {"rows": rows, "stats": stats, "text_dir": text_dir,
            "uncertainties": uncertainties}
