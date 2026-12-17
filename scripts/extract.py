"""Text extraction with exact locators and honest failure states.

The extractor never invents a text layer.  When a PDF has no text, it tries the
available OCR engine and marks every OCR block.  When an Office file cannot be
parsed, it records the error and returns no blocks.  Every block keeps enough
location information (page / paragraph / line / char span / sheet / row) for a
reader to go back to the original file.
"""

from __future__ import annotations

import csv
import email
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from common import (
    collapse_ws,
    mime_of,
    normalize_text,
    parse_date,
    run_command,
    sha1_short,
    split_paragraphs,
    split_sentences,
    truncate,
    which,
)

# Limits are deliberately generous for a research library but bounded so one
# pathological file cannot consume the whole 900-second run.
LIMITS = {
    "max_bytes": 50 * 1024 * 1024,
    "max_text_bytes": 20 * 1024 * 1024,
    "max_chars": 2_000_000,
    "max_pages_ocr": 20,
    "max_rows": 5000,
    "max_blocks": 20000,
    "ocr_dpi": 180,
}

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".rst", ".log", ".tex", ".bib", ".ris",
                 ".csv", ".tsv", ".json", ".jsonl", ".xml", ".html", ".htm", ".yaml",
                 ".yml", ".eml", ".srt", ".vtt", ".ini", ".cfg", ".conf"}
OFFICE_SUFFIXES = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
PDF_SUFFIXES = {".pdf"}


class LimitReached(Exception):
    pass


def extract_document(path: str | os.PathLike, limits: dict | None = None) -> dict:
    """Dispatch by extension and always return a serialisable result."""
    path = Path(path)
    limits = {**LIMITS, **(limits or {})}
    if not isinstance(limits.get("ocr_budget"), dict):
        limits["ocr_budget"] = {"pages": 0, "max": 60}
    suffix = path.suffix.lower()
    result = _empty_result(path)
    try:
        if path.is_symlink():
            result.update(status="denied", error="symlink_not_followed",
                          warnings=["symbolic links are recorded but never followed"])
            return result
        if path.stat().st_size > limits["max_bytes"]:
            result.update(status="error", error="file_too_large",
                          warnings=[f"size {path.stat().st_size} exceeds {limits['max_bytes']}"])
            return result
    except OSError as exc:
        result.update(status="error", error=f"stat_error:{exc}")
        return result

    try:
        if suffix in PDF_SUFFIXES:
            _extract_pdf(path, result, limits)
        elif suffix == ".docx":
            _extract_docx(path, result, limits)
        elif suffix in (".xlsx", ".xlsm"):
            _extract_xlsx(path, result, limits)
        elif suffix == ".pptx":
            _extract_pptx(path, result, limits)
        elif suffix in (".html", ".htm"):
            _extract_html(path, result, limits)
        elif suffix in (".csv", ".tsv"):
            _extract_csv(path, result, limits, "\t" if suffix == ".tsv" else ",")
        elif suffix in (".json", ".jsonl"):
            _extract_json(path, result, limits)
        elif suffix == ".xml":
            _extract_xml(path, result, limits)
        elif suffix == ".eml":
            _extract_eml(path, result, limits)
        elif suffix in IMAGE_SUFFIXES:
            _extract_image(path, result, limits)
        elif suffix in TEXT_SUFFIXES or _looks_textual(path):
            _extract_text(path, result, limits)
        else:
            _extract_binary_strings(path, result, limits)
    except PermissionError as exc:
        result.update(status="denied", error=f"permission_denied:{exc}")
    except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile) as exc:
        result.update(status="error", error=f"{type(exc).__name__}:{exc}")
    except Exception as exc:  # defensive: a parser bug must not kill the case
        result.update(status="error", error=f"{type(exc).__name__}:{exc}")

    _finalise(result, limits)
    return result


def _empty_result(path: Path) -> dict:
    return {
        "path": str(path),
        "name": path.name,
        "suffix": path.suffix.lower(),
        "mime": mime_of(str(path)),
        "status": "ok",
        "error": None,
        "blocks": [],
        "full_text": "",
        "pages": None,
        "metadata": {},
        "warnings": [],
        "ocr": False,
        "ocr_engine": None,
        "truncated": False,
        "chars": 0,
    }


def _finalise(result: dict, limits: dict) -> None:
    blocks = result.get("blocks") or []
    if len(blocks) > limits["max_blocks"]:
        result["blocks"] = blocks[:limits["max_blocks"]]
        result.setdefault("warnings", []).append(
            f"block_limit:{limits['max_blocks']} of {len(blocks)} kept")
        result["truncated"] = True
    if not result.get("full_text"):
        result["full_text"] = "\n\n".join(block.get("text", "") for block in result.get("blocks", []))
    if len(result["full_text"]) > limits["max_chars"]:
        result["full_text"] = result["full_text"][:limits["max_chars"]]
        result["truncated"] = True
        result.setdefault("warnings", []).append(f"text_truncated_at:{limits['max_chars']}")
    result["chars"] = len(result.get("full_text", ""))
    if result.get("status") == "ok" and not result.get("full_text", "").strip():
        result["status"] = "empty"
    if result.get("status") == "ok" and result.get("blocks"):
        result["status"] = "ocr" if result.get("ocr") else "ok"
    # Keep block text and full text consistent after truncation.
    if result.get("truncated"):
        total = 0
        kept = []
        for block in result.get("blocks", []):
            if total + len(block.get("text", "")) > limits["max_chars"]:
                break
            kept.append(block)
            total += len(block.get("text", ""))
        result["blocks"] = kept


# ---------------------------------------------------------------------------
# Block helper


class BlockBuilder:
    def __init__(self, result: dict, max_blocks: int = 20000):
        self.result = result
        self.blocks: list[dict] = result.setdefault("blocks", [])
        self.max_blocks = max_blocks
        self.index = 0

    def add(self, text: str, *, kind: str = "paragraph", locator: dict | None = None,
            section: str = "", ocr: bool = False, raw_text: str | None = None) -> dict | None:
        clean = text.strip() if raw_text is not None else normalize_text(text)
        if not clean:
            return None
        if self.index >= self.max_blocks:
            self.result["truncated"] = True
            return None
        self.index += 1
        block = {
            "block_id": f"B{self.index:04d}",
            "kind": kind,
            "text": clean,
            "raw_text": normalize_text(raw_text if raw_text is not None else text),
            "locator": locator or {},
            "section": section or "",
            "ocr": bool(ocr),
            "text_hash": sha1_short(clean, 16),
        }
        self.blocks.append(block)
        return block


def _page_blocks(builder: BlockBuilder, page_text: str, page: int, *, section: str = "",
                 ocr: bool = False) -> str:
    if ocr:
        paragraphs = []
        for index, line in enumerate(page_text.splitlines()):
            if line.strip():
                paragraphs.append({"text": line, "start": 0, "end": len(line),
                                   "line_start": index + 1, "line_end": index + 1})
    else:
        paragraphs = split_paragraphs(page_text)
    if not paragraphs:
        paragraphs = [{"text": page_text, "start": 0, "end": len(page_text),
                       "line_start": 1, "line_end": page_text.count("\n") + 1}]
    current_section = section
    for index, paragraph in enumerate(paragraphs, start=1):
        text = paragraph["text"]
        if _is_heading(text):
            current_section = _heading_text(text)
        builder.add(
            text,
            kind="heading" if _is_heading(text) else "paragraph",
            locator={
                "page": page,
                "paragraph": index,
                "line_start": paragraph.get("line_start"),
                "line_end": paragraph.get("line_end"),
                "char_start": paragraph.get("start"),
                "char_end": paragraph.get("end"),
            },
            section=current_section,
            ocr=ocr,
            raw_text=text,
        )
    return current_section


def _is_heading(text: str) -> bool:
    line = text.strip()
    if not line or len(line) > 120:
        return False
    if re.match(r"^(?:#{1,6}\s+|\d+(?:\.\d+)*[.)]?\s+|[IVX]+[.)]\s+)", line):
        return True
    if re.fullmatch(r"[A-Z][A-Z0-9 &/,\-]{2,60}", line):
        return True
    return bool(re.fullmatch(
        r"(?i)(abstract|summary|introduction|background|related work|methods?|materials? and methods?|"
        r"results?|discussion|conclusions?|limitations?|references|appendix|supplementary|"
        r"摘要|引言|背景|方法|材料与方法|结果|讨论|结论|局限|参考文献|附录|补充材料|"
        r"version notes?|change log|metadata|permissions?|access)",
        line.strip(" :："),
    ))


def _heading_text(text: str) -> str:
    return re.sub(r"^#{1,6}\s+", "", text.strip()).strip(" :：")


# ---------------------------------------------------------------------------
# PDF


def _pdf_info(path: Path) -> dict:
    info = {}
    if which("pdfinfo"):
        run = run_command(["pdfinfo", str(path)], timeout=30)
        if run["ok"]:
            for line in run["stdout"].splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    info[key.strip().casefold()] = value.strip()
    return info


def _extract_pdf(path: Path, result: dict, limits: dict) -> None:
    info = _pdf_info(path)
    result["pages"] = _safe_int(info.get("pages"))
    text = ""
    if which("pdftotext"):
        run = run_command(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"], timeout=90)
        if run["ok"]:
            text = run["stdout"] or ""
        else:
            result["warnings"].append(f"pdftotext_failed:{truncate(run['stderr'], 160)}")
    if not text.strip():
        # A PDF with only images.  OCR is honest: mark every block.
        if _ocr_pdf(path, result, limits):
            result["metadata"].update(_metadata_from_pdfinfo(info))
            return
        result["status"] = "no_text_layer"
        result["metadata"].update(_metadata_from_pdfinfo(info))
        result["warnings"].append("no_text_layer_and_no_ocr_engine")
        return

    pages = text.split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    result["pages"] = result["pages"] or len(pages)
    builder = BlockBuilder(result, limits["max_blocks"])
    section = ""
    for page_index, page_text in enumerate(pages, start=1):
        section = _page_blocks(builder, page_text, page_index, section=section)
        if len(result["full_text"]) + len(page_text) > limits["max_chars"]:
            result["truncated"] = True
            break
        result["full_text"] += page_text + ("\n\n" if page_index < len(pages) else "")
    result["metadata"].update(_metadata_from_pdfinfo(info))
    if not result["blocks"]:
        result["status"] = "empty"


def _metadata_from_pdfinfo(info: dict) -> dict:
    output = {}
    if info.get("title"):
        output["title"] = info["title"]
    if info.get("author"):
        output["authors"] = [part.strip() for part in re.split(r"[;,]", info["author"]) if part.strip()]
    if info.get("subject"):
        output["subject"] = info["subject"]
    if info.get("keywords"):
        output["keywords"] = [part.strip() for part in re.split(r"[;,]", info["keywords"]) if part.strip()]
    if info.get("creationdate"):
        output["created"] = info["creationdate"]
    if info.get("moddate"):
        output["modified"] = info["moddate"]
    if info.get("producer"):
        output["producer"] = info["producer"]
    if info.get("creator"):
        output["creator"] = info["creator"]
    return output


def _ocr_pdf(path: Path, result: dict, limits: dict) -> bool:
    page_count = result.get("pages") or 0
    if not page_count:
        info = _pdf_info(path)
        page_count = _safe_int(info.get("pages")) or 0
    if page_count <= 0 or not which("pdftoppm"):
        return False
    budget = limits.get("ocr_budget") or {"pages": 0, "max": 60}
    remaining = max(0, int(budget.get("max", 60)) - int(budget.get("pages", 0)))
    limit = min(page_count, limits["max_pages_ocr"], remaining)
    if limit <= 0:
        result["warnings"].append("ocr_budget_exhausted")
        result["status"] = "no_text_layer"
        return False
    budget["pages"] = int(budget.get("pages", 0)) + limit
    builder = BlockBuilder(result, limits["max_blocks"])
    section = ""
    with tempfile.TemporaryDirectory(prefix="kbqa-ocr-") as tmp:
        for page in range(1, limit + 1):
            prefix = os.path.join(tmp, f"page-{page}")
            render = run_command([
                "pdftoppm", "-f", str(page), "-l", str(page), "-r", str(limits["ocr_dpi"]),
                "-png", "-singlefile", str(path), prefix,
            ], timeout=90)
            image = prefix + ".png"
            if not render["ok"] or not os.path.exists(image):
                result["warnings"].append(f"pdf_render_failed:page={page}")
                continue
            lines, engine = _ocr_image(image)
            if not lines:
                result["warnings"].append(f"ocr_empty:page={page}")
                continue
            result["ocr"] = True
            result["ocr_engine"] = result["ocr_engine"] or engine
            page_text = "\n".join(lines)
            section = _page_blocks(builder, page_text, page, section=section, ocr=True)
            result["full_text"] += page_text + "\n\n"
    if limit < page_count:
        result["warnings"].append(f"ocr_pages_limited:{limit}/{page_count}")
        result["truncated"] = True
    if result["blocks"]:
        result["status"] = "ocr"
        return True
    return False


def _ocr_image(path: str) -> tuple[list[str], str | None]:
    # A uniform raster contains no glyphs. Avoid initializing OCR on blank scans.
    try:
        from PIL import Image
        with Image.open(path) as image:
            low, high = image.convert("L").getextrema()
            if low == high:
                return [], None
    except (ImportError, OSError, ValueError):
        pass
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
        engine = RapidOCR()
        output, _ = engine(path)
        lines = []
        if output:
            for item in output:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    text = item[1]
                elif isinstance(item, dict):
                    text = item.get("text") or item.get("txt") or ""
                else:
                    text = str(item)
                text = normalize_text(text)
                if text:
                    lines.append(text)
        if lines:
            return lines, "rapidocr_onnxruntime"
    except Exception:
        pass
    if which("tesseract"):
        run = run_command(["tesseract", path, "stdout", "-l", "eng+chi_sim"], timeout=120)
        if run["ok"] and run["stdout"].strip():
            return [line.strip() for line in run["stdout"].splitlines() if line.strip()], "tesseract"
    return [], None


# ---------------------------------------------------------------------------
# DOCX


W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DC_NS = "{http://purl.org/dc/elements/1.1/}"
DCTERMS_NS = "{http://purl.org/dc/terms/}"


def _zip_text(path: Path, name: str) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.read(name).decode("utf-8", "replace")
    except (KeyError, OSError, zipfile.BadZipFile):
        return None


def _core_properties(path: Path, prefix: str = "docProps/core.xml") -> dict:
    raw = _zip_text(path, prefix)
    if not raw:
        return {}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return {}
    output = {}
    mapping = {
        "title": "title", "subject": "subject", "creator": "authors", "description": "description",
        "keywords": "keywords", "created": "created", "modified": "modified",
        "lastModifiedBy": "modified_by", "category": "category",
    }
    for element in root.iter():
        tag = element.tag.split("}")[-1]
        if tag in mapping and (element.text or "").strip():
            value = normalize_text(element.text)
            if mapping[tag] == "authors":
                value = [part.strip() for part in re.split(r"[;,]", value) if part.strip()]
            elif mapping[tag] == "keywords":
                value = [part.strip() for part in re.split(r"[;,]", value) if part.strip()]
            output[mapping[tag]] = value
    return output


def _docx_paragraph_text(paragraph: ET.Element) -> str:
    parts = []
    for node in paragraph.iter():
        tag = node.tag.split("}")[-1]
        if tag == "t" and node.text:
            parts.append(node.text)
        elif tag == "tab":
            parts.append("\t")
        elif tag in ("br", "cr"):
            parts.append("\n")
    return "".join(parts)


def _docx_style(paragraph: ET.Element) -> str:
    style = paragraph.find(f"{W_NS}pPr/{W_NS}pStyle")
    if style is not None:
        return style.get(f"{W_NS}val", "") or ""
    return ""


def _extract_docx(path: Path, result: dict, limits: dict) -> None:
    raw = _zip_text(path, "word/document.xml")
    if not raw:
        result.update(status="error", error="docx_document_xml_missing")
        return
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        result.update(status="error", error=f"docx_xml_invalid:{exc}")
        return
    result["metadata"].update(_core_properties(path))
    builder = BlockBuilder(result, limits["max_blocks"])
    body = root.find(f"{W_NS}body")
    if body is None:
        body = root
    section = ""
    paragraph_index = 0
    table_index = 0
    for child in list(body):
        tag = child.tag.split("}")[-1]
        if tag == "p":
            paragraph_index += 1
            text = _docx_paragraph_text(child)
            if not text.strip():
                continue
            style = _docx_style(child)
            is_heading = style.casefold().startswith("heading") or style.casefold() in {
                "title", "subtitle", "heading1", "heading2", "heading3",
            }
            if is_heading:
                section = collapse_ws(text)
            builder.add(
                text,
                kind="heading" if is_heading else "paragraph",
                locator={"paragraph": paragraph_index, "style": style or None},
                section=section,
            )
        elif tag == "tbl":
            table_index += 1
            for row_index, row in enumerate(child.findall(f"{W_NS}tr"), start=1):
                cells = []
                for cell in row.findall(f"{W_NS}tc"):
                    cell_text = " ".join(
                        _docx_paragraph_text(paragraph)
                        for paragraph in cell.findall(f"{W_NS}p")
                    )
                    cells.append(collapse_ws(cell_text))
                if any(cells):
                    builder.add(
                        " | ".join(cells),
                        kind="table_row",
                        locator={"table": table_index, "row": row_index},
                        section=section,
                    )
    result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    if not result["blocks"]:
        result["status"] = "empty"


# ---------------------------------------------------------------------------
# XLSX


def _extract_xlsx(path: Path, result: dict, limits: dict) -> None:
    try:
        import openpyxl  # type: ignore
    except Exception:
        _extract_xlsx_zip(path, result, limits)
        return
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        result.update(status="error", error=f"xlsx_open_failed:{exc}")
        return
    try:
        props = workbook.properties
        for attr, field in (("title", "title"), ("creator", "authors"), ("subject", "subject"),
                            ("description", "description"), ("keywords", "keywords"),
                            ("created", "created"), ("modified", "modified")):
            value = getattr(props, attr, None)
            if value:
                result["metadata"][field] = [value] if field == "authors" else value
        builder = BlockBuilder(result, limits["max_blocks"])
        for sheet in workbook.worksheets:
            rows = 0
            header = []
            for row in sheet.iter_rows(values_only=True):
                rows += 1
                if rows > limits["max_rows"]:
                    result["truncated"] = True
                    result["warnings"].append(f"xlsx_rows_limited:{sheet.title}")
                    break
                values = ["" if value is None else str(value) for value in row]
                if not any(value.strip() for value in values):
                    continue
                if not header:
                    header = values
                    builder.add(" | ".join(values), kind="table_header",
                                locator={"sheet": sheet.title, "row": rows})
                    continue
                pairs = []
                for index, value in enumerate(values):
                    if not value.strip():
                        continue
                    label = header[index] if index < len(header) and header[index] else f"col{index + 1}"
                    pairs.append(f"{label}: {value}")
                builder.add(" | ".join(pairs) or " | ".join(values), kind="table_row",
                            locator={"sheet": sheet.title, "row": rows})
        result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    finally:
        try:
            workbook.close()
        except Exception:
            pass
    if not result["blocks"]:
        result["status"] = "empty"


def _extract_xlsx_zip(path: Path, result: dict, limits: dict) -> None:
    """Fallback parser for images without openpyxl: shared strings + sheet xml."""
    shared = []
    raw = _zip_text(path, "xl/sharedStrings.xml")
    if raw:
        try:
            root = ET.fromstring(raw)
            for item in root.iter():
                if item.tag.split("}")[-1] == "si":
                    shared.append("".join(node.text or "" for node in item.iter()
                                          if node.tag.split("}")[-1] == "t"))
        except ET.ParseError:
            pass
    # Resolve sheet labels through workbook relationships, including non-default order.
    import posixpath
    labels={}
    try:
        wb=ET.fromstring(_zip_text(path,"xl/workbook.xml") or "")
        rels=ET.fromstring(_zip_text(path,"xl/_rels/workbook.xml.rels") or "")
        targets={r.get("Id"):posixpath.normpath(posixpath.join("xl",r.get("Target",""))).lstrip("/")
                 for r in rels if r.get("TargetMode")!="External"}
        for sheet in wb.iter():
            if sheet.tag.split("}")[-1]=="sheet":
                key=next((v for k,v in sheet.attrib.items() if k.split("}")[-1]=="id"),None)
                if key in targets:
                    labels[targets[key]]=sheet.get("name")
    except ET.ParseError:
        result["warnings"].append("xlsx_sheet_names_unavailable")
    builder = BlockBuilder(result, limits["max_blocks"])
    with zipfile.ZipFile(path) as archive:
        sheets = sorted(name for name in archive.namelist()
                        if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name))
        for sheet_name in sheets:
            try:
                root = ET.fromstring(archive.read(sheet_name))
            except (ET.ParseError, KeyError):
                continue
            header={}
            rows=0
            for row in root.iter():
                if row.tag.split("}")[-1] != "row":
                    continue
                rows = _safe_int(row.get("r")) or rows+1
                if rows > limits["max_rows"]:
                    result["truncated"]=True
                    break
                cells={}
                for n,cell in enumerate(row,1):
                    if cell.tag.split("}")[-1] != "c":
                        continue
                    ref=re.match(r"[A-Za-z]+",cell.get("r",""))
                    col=0
                    if ref:
                        for c in ref[0].upper():
                            col=26*col+ord(c)-64
                    value=""
                    for node in cell:
                        if node.tag.split("}")[-1]=="v":
                            value=node.text or ""
                        elif node.tag.split("}")[-1]=="is":
                            value="".join(t.text or "" for t in node.iter() if t.tag.split("}")[-1]=="t")
                    if cell.get("t")=="s":
                        value=shared[int(value)] if value.isdigit() and int(value)<len(shared) else ""
                    if value.strip():
                        cells[col or n]=value
                if not cells:
                    continue
                locator={"sheet":labels.get(sheet_name) or Path(sheet_name).stem,"row":rows}
                if not header:
                    header=cells
                    builder.add(" | ".join(cells.values()),kind="table_header",locator=locator)
                else:
                    pairs=[f"{header.get(k) or 'col'+str(k)}: {v}" for k,v in cells.items()]
                    builder.add(" | ".join(pairs),kind="table_row",locator=locator)
    result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    if not result["blocks"]:
        result["status"] = "empty"


# ---------------------------------------------------------------------------
# PPTX


def _extract_pptx(path: Path, result: dict, limits: dict) -> None:
    result["metadata"].update(_core_properties(path))
    builder = BlockBuilder(result, limits["max_blocks"])
    with zipfile.ZipFile(path) as archive:
        slides = sorted(
            (name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
            key=lambda name: int(re.search(r"slide(\d+)", name).group(1)),
        )
        for slide_name in slides:
            number = int(re.search(r"slide(\d+)", slide_name).group(1))
            try:
                root = ET.fromstring(archive.read(slide_name))
            except (ET.ParseError, KeyError):
                continue
            texts = []
            for node in root.iter():
                if node.tag.split("}")[-1] == "t" and node.text:
                    texts.append(node.text)
            text = " ".join(collapse_ws(part) for part in texts if part.strip())
            if text:
                builder.add(text, kind="slide", locator={"slide": number})
    result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    if not result["blocks"]:
        result["status"] = "empty"


# ---------------------------------------------------------------------------
# HTML


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self.current: list[str] = []
        self.tag = ""
        self.skip = 0
        self.heading = ""
        self.title = ""
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "nav", "footer", "aside", "noscript"):
            self.skip += 1
            return
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").casefold()
            content = attrs.get("content")
            if name and content:
                self.meta[name] = content
        if tag == "title":
            self.tag = "title"
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush()
            self.heading = ""
            self.tag = tag
        elif tag in ("p", "li", "td", "th", "blockquote", "pre"):
            self._flush()
            self.tag = tag

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer", "aside", "noscript"):
            self.skip = max(0, self.skip - 1)
            return
        if tag == "title":
            self.tag = ""
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th",
                     "blockquote", "pre"):
            self._flush()
            self.tag = ""

    def handle_data(self, data):
        if self.skip or not data.strip():
            return
        if self.tag == "title":
            self.title += data
        else:
            self.current.append(data)

    def _flush(self):
        text = collapse_ws(" ".join(self.current))
        self.current = []
        if not text:
            return
        kind = "heading" if self.tag in ("h1", "h2", "h3", "h4", "h5", "h6") else "paragraph"
        if kind == "heading":
            self.heading = text
        self.blocks.append({"text": text, "kind": kind, "section": self.heading,
                            "tag": self.tag or None})


def _extract_html(path: Path, result: dict, limits: dict) -> None:
    raw = _read_text(path, limits)
    if not raw:
        result["status"] = "empty"
        return
    builder = BlockBuilder(result, limits["max_blocks"])
    try:
        from bs4 import BeautifulSoup  # type: ignore
        soup = BeautifulSoup(raw, "lxml")
        for tag in soup(["script", "style", "nav", "footer", "aside", "noscript"]):
            tag.decompose()
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        if title:
            result["metadata"]["title"] = collapse_ws(title)
        for meta in soup.find_all("meta"):
            name = (meta.get("name") or meta.get("property") or "").casefold()
            content = meta.get("content")
            if name and content:
                if name in ("author", "citation_author"):
                    result["metadata"].setdefault("authors", []).append(collapse_ws(content))
                elif name in ("citation_title", "dc.title", "og:title"):
                    result["metadata"].setdefault("title", collapse_ws(content))
                elif name in ("citation_publication_date", "citation_date", "dc.date"):
                    result["metadata"]["created"] = content
        section = ""
        for element in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li",
                                      "blockquote", "pre", "td", "th"]):
            text = collapse_ws(element.get_text(" ", strip=True))
            if not text:
                continue
            kind = "heading" if element.name.startswith("h") else "paragraph"
            if kind == "heading":
                section = text
            builder.add(text, kind=kind, locator={"tag": element.name}, section=section)
    except Exception:
        parser = _HTMLText()
        try:
            parser.feed(raw)
        except Exception:
            pass
        if parser.title:
            result["metadata"]["title"] = collapse_ws(parser.title)
        for block in parser.blocks:
            builder.add(block["text"], kind=block["kind"], section=block.get("section", ""))
    result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    if not result["blocks"]:
        result["status"] = "empty"


# ---------------------------------------------------------------------------
# CSV / TSV


def _extract_csv(path: Path, result: dict, limits: dict, delimiter: str) -> None:
    text = _read_text(path, limits)
    if text is None:
        result["status"] = "empty"
        return
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        result.update(status="error", error=f"csv_error:{exc}")
        return
    builder = BlockBuilder(result, limits["max_blocks"])
    header: list[str] = []
    for index, row in enumerate(rows, start=1):
        if index > limits["max_rows"]:
            result["truncated"] = True
            result["warnings"].append("csv_rows_limited")
            break
        values = [collapse_ws(value) for value in row]
        if not any(values):
            continue
        if not header:
            header = values
            builder.add(" | ".join(values), kind="table_header",
                        locator={"row": index, "columns": len(values)})
            continue
        pairs = []
        for col, value in enumerate(values):
            if not value:
                continue
            label = header[col] if col < len(header) and header[col] else f"col{col + 1}"
            pairs.append(f"{label}: {value}")
        builder.add(" | ".join(pairs) or " | ".join(values), kind="table_row",
                    locator={"row": index, "columns": len(values)})
    result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    if not result["blocks"]:
        result["status"] = "empty"


# ---------------------------------------------------------------------------
# JSON / JSONL


def _flatten_json(value: Any, pointer: str = "", depth: int = 0) -> list[tuple[str, str]]:
    if depth > 12:
        return [(pointer, truncate(json.dumps(value, ensure_ascii=False, default=str), 4000))]
    output: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{pointer}/{str(key).replace('~', '~0').replace('/', '~1')}"
            output.extend(_flatten_json(item, child, depth + 1))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            output.extend(_flatten_json(item, f"{pointer}/{index}", depth + 1))
    else:
        output.append((pointer or "/", str(value)))
    return output


def _extract_json(path: Path, result: dict, limits: dict) -> None:
    text = _read_text(path, limits)
    if text is None:
        result["status"] = "empty"
        return
    builder = BlockBuilder(result, limits["max_blocks"])
    if path.suffix.lower() == ".jsonl":
        records = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except ValueError:
                builder.add(line, kind="record")
        if records:
            for index, record in enumerate(records, start=1):
                flat = _flatten_json(record, f"/{index - 1}")
                content = "\n".join(f"{pointer}: {value}" for pointer, value in flat)
                builder.add(content, kind="record", locator={"record": index,
                                                             "json_pointer": f"/{index - 1}"})
    else:
        try:
            data = json.loads(text)
        except ValueError as exc:
            result.update(status="error", error=f"json_error:{exc}")
            return
        if isinstance(data, list):
            for index, item in enumerate(data, start=1):
                flat = _flatten_json(item, f"/{index - 1}")
                content = "\n".join(f"{pointer}: {value}" for pointer, value in flat)
                builder.add(content, kind="record", locator={"record": index,
                                                             "json_pointer": f"/{index - 1}"})
        elif isinstance(data, dict):
            # Treat a record list as records when the shape is obvious.
            list_key = next((key for key, value in data.items()
                             if isinstance(value, list) and value and isinstance(value[0], dict)), None)
            if list_key:
                for index, item in enumerate(data[list_key], start=1):
                    flat = _flatten_json(item, f"/{list_key}/{index - 1}")
                    content = "\n".join(f"{pointer}: {value}" for pointer, value in flat)
                    builder.add(content, kind="record",
                                locator={"record": index,
                                         "json_pointer": f"/{list_key}/{index - 1}"})
            else:
                for key, value in data.items():
                    flat = _flatten_json(value, f"/{key}")
                    content = "\n".join(f"{pointer}: {item}" for pointer, item in flat)
                    builder.add(content, kind="record", locator={"json_pointer": f"/{key}"})
        else:
            builder.add(str(data), kind="record")
        if isinstance(data, dict):
            for field in ("title", "author", "authors", "year", "doi", "description"):
                if data.get(field):
                    result["metadata"][field] = data[field]
    result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    if not result["blocks"]:
        result["status"] = "empty"


# ---------------------------------------------------------------------------
# XML


def _extract_xml(path: Path, result: dict, limits: dict) -> None:
    text = _read_text(path, limits)
    if text is None:
        result["status"] = "empty"
        return
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        # Not well-formed XML: fall back to a tag-stripped text read.
        stripped = re.sub(r"<[^>]+>", " ", text)
        _extract_plain_text(stripped, result, limits)
        return
    builder = BlockBuilder(result, limits["max_blocks"])
    section = ""

    def walk(node: ET.Element, path_parts: list[str]) -> None:
        nonlocal section
        tag = node.tag.split("}")[-1]
        parts = path_parts + [tag]
        text_value = collapse_ws("".join(node.itertext())) if len(list(node)) == 0 else ""
        if tag.casefold() in ("title", "article-title", "sec-title", "heading"):
            if text_value:
                section = text_value
                builder.add(text_value, kind="heading", locator={"xml_path": "/".join(parts)},
                            section=section)
        elif text_value:
            builder.add(text_value, kind="paragraph", locator={"xml_path": "/".join(parts)},
                        section=section)
        for child in list(node):
            walk(child, parts)

    walk(root, [])
    result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    if not result["blocks"]:
        result["status"] = "empty"


# ---------------------------------------------------------------------------
# EML / text / images / binary


def _extract_eml(path: Path, result: dict, limits: dict) -> None:
    raw = _read_text(path, limits)
    if raw is None:
        result["status"] = "empty"
        return
    try:
        message = email.message_from_string(raw)
    except Exception as exc:
        result.update(status="error", error=f"eml_error:{exc}")
        return
    result["metadata"]["title"] = message.get("Subject", "")
    if message.get("From"):
        result["metadata"]["authors"] = [message.get("From")]
    if message.get("Date"):
        result["metadata"]["created"] = message.get("Date")
    body = ""
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain":
                try:
                    body += part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8",
                                                                 "replace")
                except Exception:
                    continue
    else:
        try:
            body = message.get_payload(decode=True).decode(message.get_content_charset() or "utf-8",
                                                            "replace")
        except Exception:
            body = str(message.get_payload())
    _extract_plain_text(body, result, limits)


def _extract_text(path: Path, result: dict, limits: dict) -> None:
    text = _read_text(path, limits)
    if text is None:
        result["status"] = "empty"
        return
    _extract_plain_text(text, result, limits)


def _extract_plain_text(text: str, result: dict, limits: dict) -> None:
    builder = BlockBuilder(result, limits["max_blocks"])
    section = ""
    # Markdown headings and fenced code blocks get their own block type.
    in_fence = False
    fence_lines: list[str] = []
    for paragraph in split_paragraphs(text):
        block_text = paragraph["text"]
        lines = block_text.splitlines()
        first = lines[0].strip() if lines else ""
        if first.startswith("```"):
            if in_fence:
                fence_lines.append(block_text)
                builder.add("\n".join(fence_lines), kind="code",
                            locator={"line_start": paragraph["line_start"],
                                     "line_end": paragraph["line_end"]})
                fence_lines = []
                in_fence = False
            else:
                in_fence = True
            continue
        if in_fence:
            fence_lines.append(block_text)
            continue
        heading_match = re.match(r"^(#{1,6})\s+(.+)$", first)
        if heading_match and len(lines) == 1:
            section = heading_match.group(2).strip()
            builder.add(section, kind="heading",
                        locator={"line_start": paragraph["line_start"],
                                 "line_end": paragraph["line_end"],
                                 "char_start": paragraph["start"], "char_end": paragraph["end"]},
                        section=section, raw_text=block_text)
            continue
        builder.add(block_text, kind="paragraph",
                    locator={"line_start": paragraph["line_start"],
                             "line_end": paragraph["line_end"],
                             "char_start": paragraph["start"], "char_end": paragraph["end"]},
                    section=section, raw_text=block_text)
    if fence_lines:
        builder.add("\n".join(fence_lines), kind="code")
    result["full_text"] = "\n\n".join(block["text"] for block in result["blocks"])
    if not result["blocks"]:
        result["status"] = "empty"
    # Capture a YAML front-matter title/authors when it is unambiguous.
    front = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if front:
        for line in front.group(1).splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                key = key.strip().casefold()
                value = value.strip().strip("'\"")
                if key in ("title", "author", "authors", "year", "date", "doi", "version"):
                    result["metadata"].setdefault(key, value)


def _extract_image(path: Path, result: dict, limits: dict) -> None:
    lines, engine = _ocr_image(str(path))
    if not lines:
        result["status"] = "no_text_layer"
        result["warnings"].append("image_ocr_unavailable_or_empty")
        return
    builder = BlockBuilder(result, limits["max_blocks"])
    for index, line in enumerate(lines, start=1):
        builder.add(line, kind="ocr_line", locator={"page": 1, "line": index}, ocr=True)
    result["ocr"] = True
    result["ocr_engine"] = engine
    result["full_text"] = "\n".join(lines)
    result["status"] = "ocr"


def _extract_binary_strings(path: Path, result: dict, limits: dict) -> None:
    # Unknown binary formats are not silently treated as text.  We keep only
    # long printable runs as a *lead*, clearly marked, and never as a quote.
    try:
        data = path.read_bytes()[: min(path.stat().st_size, limits["max_text_bytes"])]
    except OSError as exc:
        result.update(status="error", error=f"read_error:{exc}")
        return
    runs = re.findall(rb"[\x20-\x7e]{20,}", data)
    if not runs:
        result.update(status="unsupported_binary", warnings=["no_printable_text"])
        return
    builder = BlockBuilder(result, limits["max_blocks"])
    for index, run in enumerate(runs[:200], start=1):
        text = run.decode("ascii", "replace")
        builder.add(text, kind="binary_string", locator={"string_run": index})
    result["status"] = "binary_strings"
    result["warnings"].append("binary_format_not_parsed; strings_are_leads_only")
    result["full_text"] = "\n".join(block["text"] for block in result["blocks"])


# ---------------------------------------------------------------------------
# Text helpers


def _read_text(path: Path, limits: dict) -> str | None:
    try:
        if path.stat().st_size > limits["max_text_bytes"]:
            data = path.read_bytes()[:limits["max_text_bytes"]]
        else:
            data = path.read_bytes()
    except OSError:
        raise
    if b"\x00" in data[:4096] and path.suffix.lower() not in TEXT_SUFFIXES:
        return None
    return _decode(data)


def _decode(data: bytes) -> str:
    best = None
    best_score = -1
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            text = data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        score = text.count("\ufffd") * -10 + sum(1 for char in text[:10000] if char.isprintable())
        if score > best_score:
            best, best_score = text, score
        if "\ufffd" not in text:
            break
    return (best or data.decode("utf-8", "replace")).replace("\r\n", "\n").replace("\r", "\n")


def _looks_textual(path: Path) -> bool:
    try:
        data = path.read_bytes()[:4096]
    except OSError:
        return False
    if not data:
        return True
    return b"\x00" not in data


def _safe_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Batch


def extract_all(files: list[dict], limits: dict | None = None,
                ocr_page_budget: int = 60) -> dict[str, dict]:
    output: dict[str, dict] = {}
    shared = {**LIMITS, **(limits or {}),
              "ocr_budget": {"pages": 0, "max": ocr_page_budget}}
    for item in files:
        if item.get("role") == "excluded" or item.get("role") == "control":
            continue
        if item.get("role") not in ("document", "admin"):
            continue
        if item.get("symlink") or os.path.islink(item["abs_path"]):
            output[item["abs_path"]] = {
                "path": item["abs_path"], "name": item.get("name"),
                "suffix": Path(item.get("name", "")).suffix.lower(),
                "mime": "inode/symlink", "status": "denied",
                "error": "symlink_not_followed", "blocks": [], "full_text": "",
                "pages": None, "metadata": {}, "warnings": ["symlink_not_followed"],
                "ocr": False, "ocr_engine": None, "truncated": False, "chars": 0,
            }
            continue
        output[item["abs_path"]] = extract_document(item["abs_path"], shared)
    return output
