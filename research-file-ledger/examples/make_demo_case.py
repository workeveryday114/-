#!/usr/bin/env python3
"""Generate the messy demo library used by the Skill examples.

Everything here is synthetic and deterministic.  It deliberately contains the
nasty cases the task brief lists: duplicates under different names, two
versions of one report, a same-name/different-content pair, a 15-level path,
Chinese and control-character file names, an unreadable file and directory,
an oversize file, a broken symlink, an extension/content mismatch, a zero-byte
file, OS junk files, sidecar CSV/XLSX metadata, a manual override, and a ZIP
whose members include ``../`` and absolute paths.

    python3 examples/make_demo_case.py            # writes examples/demo-case
    python3 examples/make_demo_case.py --out /tmp/demo

The generated tree is not committed to the repository; regenerate it at will.
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import struct
import zipfile
import zlib

DEMO_CASE_ID = "demo-messy-lab-2024"
FIXED_ZIP_TIME = (2024, 1, 1, 0, 0, 0)


# ---------------------------------------------------------------------------
# Small binary builders


def png_bytes():
    def chunk(kind, payload):
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw = b"\x00\xff\x00\x00"
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def pdf_bytes(title, author, year):
    def escape(text):
        return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    content = b"BT /F1 14 Tf 72 720 Td (Synthetic demo PDF) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
         b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"),
        (b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n"
         + content + b"\nendstream"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ("<< /Title (%s) /Author (%s) /CreationDate (D:%s0512090000Z) "
         "/Producer (research-file-ledger demo) >>"
         % (escape(title), escape(author), year)).encode("latin-1"),
    ]
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % index).encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += ("xref\n0 %d\n" % (len(objects) + 1)).encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += ("%010d 00000 n \n" % offset).encode()
    out += ("trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, len(objects), xref_at)).encode()
    return bytes(out)


CORE_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>{title}</dc:title><dc:creator>{creator}</dc:creator><cp:lastModifiedBy>{creator}</cp:lastModifiedBy><dcterms:created xsi:type="dcterms:W3CDTF">{created}</dcterms:created></cp:coreProperties>"""

DOCX_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>"""

DOCX_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>"""

DOCX_DOCUMENT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"""


def docx_bytes(title, creator, created, text):
    import io
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        def add(name, payload):
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIME)
            archive.writestr(info, payload)
        add("[Content_Types].xml", DOCX_CONTENT_TYPES)
        add("_rels/.rels", DOCX_RELS)
        add("word/document.xml", DOCX_DOCUMENT.format(text=text))
        add("docProps/core.xml", CORE_XML.format(title=title, creator=creator,
                                                 created=created))
    return buffer.getvalue()


XLSX_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>"""

XLSX_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>"""

XLSX_WORKBOOK = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>"""

XLSX_WORKBOOK_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>"""


def _column(index):
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def xlsx_bytes(rows):
    import io
    buffer = io.BytesIO()
    cells = []
    for row_index, row in enumerate(rows, start=1):
        parts = []
        for column_index, value in enumerate(row):
            text = str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            parts.append('<c r="%s%d" t="inlineStr"><is><t>%s</t></is></c>'
                         % (_column(column_index), row_index, text))
        cells.append('<row r="%d">%s</row>' % (row_index, "".join(parts)))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetData>%s</sheetData></worksheet>' % "".join(cells))
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        def add(name, payload):
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIME)
            archive.writestr(info, payload)
        add("[Content_Types].xml", XLSX_CONTENT_TYPES)
        add("_rels/.rels", XLSX_RELS)
        add("xl/workbook.xml", XLSX_WORKBOOK)
        add("xl/_rels/workbook.xml.rels", XLSX_WORKBOOK_RELS)
        add("xl/worksheets/sheet1.xml", sheet)
    return buffer.getvalue()


def zip_bytes(members):
    import io
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members:
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, payload)
    return buffer.getvalue()


def deterministic_blob(size, seed=17):
    block = bytes(((index * seed) % 251) for index in range(4096))
    return (block * (size // len(block) + 1))[:size]


# ---------------------------------------------------------------------------
# Tree


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    if isinstance(data, bytes):
        with open(path, "wb") as handle:
            handle.write(data)
    else:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)


def build(root):
    if os.path.isdir(root):
        force_cleanup(root)
    os.makedirs(root, exist_ok=True)
    inbox = root

    # -- two versions of one report, plus a renamed duplicate of v2 ----------
    write(os.path.join(inbox, "实验数据", "结题报告_v1.docx"),
          docx_bytes("结题报告（初稿）", "张三", "2023-05-01T09:00:00Z",
                     "第一版结题报告，结论待补充。"))
    write(os.path.join(inbox, "报告", "结题报告_v2.docx"),
          docx_bytes("结题报告（终稿）", "张三", "2023-06-18T16:30:00Z",
                     "第二版结题报告，补充了 P1234 的紫外数据与误差分析。"))
    write(os.path.join(inbox, "报告", "备份", "结题报告_终稿副本.docx"),
          docx_bytes("结题报告（终稿）", "张三", "2023-06-18T16:30:00Z",
                     "第二版结题报告，补充了 P1234 的紫外数据与误差分析。"))

    # -- same name, different content, no version evidence ------------------
    write(os.path.join(inbox, "报告", "会议纪要.docx"),
          docx_bytes("组会纪要 2023-03", "李四", "2023-03-10T10:00:00Z",
                     "2023 年 3 月组会：讨论 P1234 的采集中断问题。"))
    write(os.path.join(inbox, "旧", "会议纪要.docx"),
          docx_bytes("组会纪要 2022-11", "李四", "2022-11-20T10:00:00Z",
                     "2022 年 11 月组会：确定 P1234 的样品清单。"))

    # -- raw data: one original, two renamed copies, a sidecar table --------
    uvvis = ("wavelength,absorbance\n"
             "200,0.112\n210,0.108\n220,0.121\n230,0.145\n240,0.160\n")
    write(os.path.join(inbox, "实验数据", "2023", "UV-Vis",
                       "P1234_2023_uvvis.csv"), uvvis)
    write(os.path.join(inbox, "实验数据", "备份",
                       "P1234_2023_uvvis - 副本.csv"), uvvis)
    write(os.path.join(inbox, "实验数据", "备份",
                       "P1234_2023_uvvis_副本2.csv"), uvvis)
    write(os.path.join(inbox, "实验数据", "2023", "UV-Vis", "原始",
                       "P1234_2023_uvvis_raw.csv"),
          "wavelength,counts\n200,10233\n210,9981\n220,11002\n")
    write(os.path.join(inbox, "实验数据", "2023", "UV-Vis", "metadata.csv"),
          "文件名,项目编号,年份,仪器型号,数据类型,作者\n"
          "P1234_2023_uvvis.csv,P1234,2022,Shimadzu UV-2600,紫外可见光谱,张三\n"
          "P1234_2023_uvvis_raw.csv,P1234,2022,Shimadzu UV-2600,原始计数,张三\n")
    write(os.path.join(inbox, "实验数据", "metadata.csv"),
          "文件名,项目编号,年份,仪器型号,数据类型,作者\n"
          "结题报告_v1.docx,P1234,2023,Shimadzu UV-2600,结题报告,张三\n")

    # -- paper with sidecar XLSX metadata and embedded PDF Info ------------
    write(os.path.join(inbox, "论文", "10.5555_j.demo.2023.001.pdf"),
          pdf_bytes("Source-linked QA over research libraries", "Zhang San", "2023"))
    write(os.path.join(inbox, "论文", "元数据.xlsx"),
          xlsx_bytes([
              ["文件名", "项目编号", "DOI", "作者"],
              ["10.5555_j.demo.2023.001.pdf", "P1234", "10.5555/j.demo.2023.001", "张三"],
          ]))

    # -- awkward names ------------------------------------------------------
    write(os.path.join(inbox, "特殊字符", "数据（最终版）#2 [修订].csv"),
          "sample,value\nA,1\nB,2\n")
    write(os.path.join(inbox, "特殊字符", "bad\x01name.txt"),
          "file name contains a control character\n")

    # -- deep path (15 levels), over the demo policy limit of 12 ----------
    deep = inbox
    for index in range(1, 16):
        deep = os.path.join(deep, "深层%02d" % index)
    write(os.path.join(deep, "深层说明.txt"),
          "这个文件在第 15 层目录，用于验证深层目录不会让扫描中断。\n")

    # -- unreadable file and unreadable directory --------------------------
    locked_file = os.path.join(inbox, "权限", "只读数据.csv")
    write(locked_file, "sample,value\nC,3\n")
    os.chmod(locked_file, 0o000)
    locked_dir = os.path.join(inbox, "权限", "locked")
    write(os.path.join(locked_dir, "内部说明.txt"), "目录不可读，扫描应记录并继续。\n")
    os.chmod(locked_dir, 0o000)

    # -- oversize (demo policy limit is 1 MiB) ------------------------------
    write(os.path.join(inbox, "大文件", "huge_raw.bin"), deterministic_blob(1536 * 1024))

    # -- symlinks -----------------------------------------------------------
    os.makedirs(os.path.join(inbox, "链接"), exist_ok=True)
    try:
        os.symlink(os.path.join("..", "实验数据", "2023", "UV-Vis",
                                "P1234_2023_uvvis.csv"),
                   os.path.join(inbox, "链接", "uvvis_link.csv"))
    except OSError:
        pass
    try:
        os.symlink(os.path.join("..", "不存在.txt"),
                   os.path.join(inbox, "链接", "broken_link.txt"))
    except OSError:
        pass

    # -- extension mismatch, zero byte, garbage PDF ------------------------
    write(os.path.join(inbox, "混杂", "其实是PNG的.pdf"), png_bytes())
    write(os.path.join(inbox, "混杂", "空文件.txt"), b"")
    write(os.path.join(inbox, "混杂", "损坏的.pdf"),
          b"NOT-A-PDF\n" + deterministic_blob(512, seed=7))

    # -- OS junk that the policy excludes but still records ---------------
    write(os.path.join(inbox, "混杂", ".DS_Store"), b"\x00\x00\x00\x01Bud1")
    write(os.path.join(inbox, "混杂", "~$临时.docx"), b"lock file")

    # -- archive with legitimate and hostile members ----------------------
    write(os.path.join(inbox, "压缩包", "补充材料.zip"), zip_bytes([
        ("补充数据.csv", "sample,value\nD,4\n"),
        ("docs/说明.md", "# 补充材料\n\n本包用于验证压缩包展开。\n"),
        ("../evil.txt", "path traversal must be rejected\n"),
        ("/abs/evil2.txt", "absolute path must be rejected\n"),
        ("docs/nested/deep/note.txt", "nested member\n"),
    ]))


def cleanup(root):
    """Remove a tree that may contain chmod-000 files and directories."""
    for folder, dirnames, filenames in os.walk(root, topdown=True):
        for name in dirnames + filenames:
            path = os.path.join(folder, name)
            try:
                os.chmod(path, 0o755 if name in dirnames else 0o644)
            except OSError:
                pass
    _rmtree_force(root)


def _rmtree_force(path):
    try:
        os.chmod(path, 0o755)
    except OSError:
        pass
    if os.path.islink(path) or not os.path.isdir(path):
        try:
            os.unlink(path)
        except OSError:
            pass
        return
    try:
        entries = os.listdir(path)
    except OSError:
        entries = []
    for name in entries:
        _rmtree_force(os.path.join(path, name))
    try:
        os.rmdir(path)
    except OSError:
        pass


def force_cleanup(root):
    cleanup(root)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="生成演示用混乱科研资料库")
    parser.add_argument("--out", default=os.path.join(here, "demo-case"),
                        help="输出目录（默认 examples/demo-case）")
    parser.add_argument("--reset", action="store_true", default=True,
                        help="先清理再生成（默认开启）")
    parser.add_argument("--keep", action="store_true", help="保留已有目录")
    args = parser.parse_args()
    inbox = os.path.join(args.out, "inbox")
    if args.keep and os.path.isdir(inbox):
        print("保留现有目录：%s" % inbox)
        return 0
    build(inbox)
    count = 0
    total = 0
    for folder, _dirs, files in os.walk(inbox):
        for name in files:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                continue
            try:
                total += os.path.getsize(path)
                count += 1
            except OSError:
                continue
    print(json_like({
        "case_id": DEMO_CASE_ID,
        "inbox": inbox,
        "files": count,
        "bytes": total,
        "note": "合成示例，仅用于验证调用；不是平台固定案例",
    }))
    return 0


def json_like(payload):
    import json
    return json.dumps(payload, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    raise SystemExit(main())
