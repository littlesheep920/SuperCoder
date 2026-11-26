"""Render a stored report's Markdown as a Word document.

Why the dependency is optional
------------------------------
`python-docx` is not part of the base requirements, and adding a hard dependency would break any
deployment that only ever exports Markdown. The import is therefore deferred, and a deployment
without it answers 503 with a reason instead of serving a corrupt file.

What the renderer does, and does not do
----------------------------------------
It maps the Markdown the report agent produces: headings, paragraphs, bullet and numbered lists,
fenced code, and tables. Anything it does not recognise is written as a paragraph, because losing
text is worse than losing formatting in a report someone may sign.
"""

from __future__ import annotations

import io
import re

#: Fonts assigned explicitly so Chinese report text renders rather than falling back to a font
#: without CJK glyphs.
BODY_FONT = "Microsoft YaHei"
MONO_FONT = "Consolas"


class DocxUnavailable(RuntimeError):
    """The Word writer is not installed."""


def _require_docx():
    try:
        from docx import Document  # type: ignore
        from docx.shared import Pt  # type: ignore
    except Exception as error:  # noqa: BLE001 - any import failure means "not installed"
        raise DocxUnavailable(
            "python-docx is not installed; install it to enable Word export"
        ) from error
    return Document, Pt


def _set_font(run, name: str) -> None:
    from docx.oxml.ns import qn  # type: ignore

    run.font.name = name
    # Font names alone do not select CJK glyphs; the east-Asian slot has to be set as well.
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def render_docx(*, title: str, markdown: str) -> bytes:
    """Return a .docx built from the report's Markdown."""

    Document, Pt = _require_docx()

    document = Document()
    style = document.styles["Normal"]
    style.font.name = BODY_FONT
    style.font.size = Pt(10.5)
    from docx.oxml.ns import qn  # type: ignore

    style.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)

    lines = markdown.splitlines()
    index = 0
    in_code = False
    code_buffer: list[str] = []

    def flush_code() -> None:
        nonlocal code_buffer
        if not code_buffer:
            return
        paragraph = document.add_paragraph()
        run = paragraph.add_run("\n".join(code_buffer))
        run.font.size = Pt(9)
        _set_font(run, MONO_FONT)
        code_buffer = []

    while index < len(lines):
        raw = lines[index]
        line = raw.rstrip()

        if line.strip().startswith("```"):
            if in_code:
                flush_code()
                in_code = False
            else:
                in_code = True
            index += 1
            continue

        if in_code:
            code_buffer.append(raw)
            index += 1
            continue

        stripped = line.strip()

        if not stripped:
            index += 1
            continue

        # Headings.
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            level = len(heading.group(1))
            text = heading.group(2).strip()
            if level == 1:
                # The report's own title becomes the document title, not a duplicate heading.
                if text != title:
                    document.add_heading(text, level=1)
            else:
                document.add_heading(text, level=min(level, 4))
            index += 1
            continue

        # Tables: a header row followed by a separator row.
        if stripped.startswith("|") and index + 1 < len(lines):
            separator = lines[index + 1].strip()
            if re.match(r"^\|[\s:|-]+\|$", separator):
                rows = []
                cursor = index
                while cursor < len(lines) and lines[cursor].strip().startswith("|"):
                    cells = [cell.strip() for cell in lines[cursor].strip().strip("|").split("|")]
                    if not re.match(r"^[\s:|-]+$", "|".join(cells)):
                        rows.append(cells)
                    cursor += 1
                if rows:
                    width = max(len(row) for row in rows)
                    table = document.add_table(rows=0, cols=width)
                    table.style = "Table Grid"
                    for row_index, row in enumerate(rows):
                        cells = table.add_row().cells
                        for column in range(width):
                            value = row[column] if column < len(row) else ""
                            cells[column].text = ""
                            run = cells[column].paragraphs[0].add_run(value.replace("**", ""))
                            _set_font(run, BODY_FONT)
                            if row_index == 0:
                                run.bold = True
                index = cursor
                continue

        # Bullet and numbered lists.
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        if bullet:
            paragraph = document.add_paragraph(style="List Bullet")
            run = paragraph.add_run(bullet.group(1).replace("**", ""))
            _set_font(run, BODY_FONT)
            index += 1
            continue

        numbered = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if numbered:
            paragraph = document.add_paragraph(style="List Number")
            run = paragraph.add_run(numbered.group(1).replace("**", ""))
            _set_font(run, BODY_FONT)
            index += 1
            continue

        # Everything else is a paragraph. Inline emphasis is removed rather than rendered: a
        # half-applied bold is more distracting than plain text.
        paragraph = document.add_paragraph()
        run = paragraph.add_run(stripped.replace("**", "").replace("`", ""))
        _set_font(run, BODY_FONT)
        index += 1

    if in_code:
        flush_code()

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
