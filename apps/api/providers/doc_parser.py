"""Safe text extraction for uploaded requirement documents (.md, .txt, .docx).

Pure Python standard library implementation — no heavy external parsing packages.
Enforces strict size caps on both raw upload bytes and decompressed ZIP XML
members so a malformed or hostile `.docx` cannot exhaust memory.
"""

from __future__ import annotations

import csv
import io
import pathlib
import zipfile
import xml.etree.ElementTree as ET

from ..domain.errors import ValidationError

__all__ = ["SUPPORTED_EXTENSIONS", "extract_text_from_upload"]

SUPPORTED_EXTENSIONS = frozenset(
    {".md", ".markdown", ".txt", ".docx", ".json", ".yaml", ".yml", ".log", ".csv"}
)
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MiB raw file limit
MAX_DOCX_XML_BYTES = 5 * 1024 * 1024  # 5 MiB uncompressed XML limit
MAX_EXTRACTED_CHARS = 100_000

_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W_P = f"{{{_WORD_NS}}}p"
_W_TBL = f"{{{_WORD_NS}}}tbl"
_W_TR = f"{{{_WORD_NS}}}tr"
_W_TC = f"{{{_WORD_NS}}}tc"
_W_T = f"{{{_WORD_NS}}}t"
_W_TAB = f"{{{_WORD_NS}}}tab"
_W_BR = f"{{{_WORD_NS}}}br"


def _decode_text(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValidationError(message="无法解码上传的文本文件，请保存为 UTF-8 格式后重试")


def _extract_paragraph_text(p_elem: ET.Element) -> str:
    parts: list[str] = []
    for node in p_elem.iter():
        if node.tag == _W_T and node.text:
            parts.append(node.text)
        elif node.tag == _W_TAB:
            parts.append("\t")
        elif node.tag == _W_BR:
            parts.append("\n")
    return "".join(parts).strip()


def _extract_table_markdown(tbl_elem: ET.Element) -> str:
    rows: list[list[str]] = []
    for tr in tbl_elem.findall(_W_TR):
        cells: list[str] = []
        for tc in tr.findall(_W_TC):
            cell_lines = [
                line
                for p in tc.findall(_W_P)
                for line in (_extract_paragraph_text(p),)
                if line
            ]
            cells.append(" / ".join(cell_lines).replace("|", "\\|"))
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    padded = [r + [""] * (width - len(r)) for r in rows]
    header = "| " + " | ".join(padded[0]) + " |"
    divider = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in padded[1:]]
    return "\n".join([header, divider, *body])


def _extract_docx(raw_bytes: bytes) -> str:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile as error:
        raise ValidationError(message="上传的 .docx 文件格式损坏，无法解析") from error

    with zf:
        if "word/document.xml" not in zf.namelist():
            raise ValidationError(message="上传的 .docx 缺少正文内容（word/document.xml）")
        info = zf.getinfo("word/document.xml")
        if info.file_size > MAX_DOCX_XML_BYTES:
            raise ValidationError(message=".docx 解压后的正文体积超过安全上限（5MB）")
        with zf.open(info, "r") as stream:
            xml_bytes = stream.read(MAX_DOCX_XML_BYTES + 1)
        if len(xml_bytes) > MAX_DOCX_XML_BYTES:
            raise ValidationError(message=".docx 解压后的正文体积超过安全上限（5MB）")

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as error:
        raise ValidationError(message="无法解析 .docx 的 XML 结构") from error

    body = root.find(f"{{{_WORD_NS}}}body")
    if body is None:
        return ""

    blocks: list[str] = []
    for child in body:
        if child.tag == _W_P:
            text = _extract_paragraph_text(child)
            if text:
                blocks.append(text)
        elif child.tag == _W_TBL:
            table_md = _extract_table_markdown(child)
            if table_md:
                blocks.append(table_md)
    return "\n\n".join(blocks)


def _extract_csv_markdown(raw_bytes: bytes) -> str:
    decoded = _decode_text(raw_bytes)
    reader = csv.reader(io.StringIO(decoded))
    rows = [[cell.strip().replace("|", "\\|").replace("\n", " ") for cell in r] for r in reader if any(c.strip() for c in r)]
    if not rows:
        return ""
    max_rows = 300
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    width = max(len(r) for r in rows)
    padded = [r + [""] * (width - len(r)) for r in rows]
    header = "| " + " | ".join(padded[0]) + " |"
    divider = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in padded[1:]]
    out = "\n".join([header, divider, *body])
    if truncated:
        out += f"\n\n...(CSV 行数较多，已截取前 {max_rows} 行)"
    return out


def extract_text_from_upload(filename: str, raw_bytes: bytes) -> str:
    """Extract clean UTF-8 text from an uploaded `.md`, `.txt`, `.log`, `.csv`, `.json`, or `.docx` file."""

    clean_name = (filename or "").strip()
    ext = pathlib.Path(clean_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValidationError(
            message=f"暂不支持该文件格式（{ext or '未知'}），请上传 .md / .txt / .log / .csv / .json / .docx 文件"
        )
    if len(raw_bytes) == 0:
        raise ValidationError(message="上传的文件为空")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValidationError(message="上传文件超过 2MB 上限，请精简后再上传")

    if ext == ".docx":
        text = _extract_docx(raw_bytes)
    elif ext == ".csv":
        text = _extract_csv_markdown(raw_bytes)
    else:
        text = _decode_text(raw_bytes)
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise ValidationError(message="未能从文件中提取到有效文字内容")
    if len(text) > MAX_EXTRACTED_CHARS:
        text = text[:MAX_EXTRACTED_CHARS] + "\n\n...(文档过长，已自动截断至 100,000 字符)"
    return text
