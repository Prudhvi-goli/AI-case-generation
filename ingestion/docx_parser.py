"""DOCX to structured Markdown converter preserving document element order."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph


def _clean_cell_text(text: str) -> str:
    return text.strip().replace("\n", " ").replace("|", "\\|")


def _table_to_markdown(table: Table) -> str:
    rows = [[_clean_cell_text(cell.text) for cell in row.cells] for row in table.rows]
    if not rows:
        return ""
    header = rows[0]
    sep = ["---"] * len(header)
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(sep) + " |"]
    for row in rows[1:]:
        padded = row + [""] * max(0, len(header) - len(row))
        lines.append("| " + " | ".join(padded[: len(header)]) + " |")
    return "\n".join(lines)


def _paragraph_to_markdown(paragraph: Paragraph) -> str:
    text = paragraph.text.strip()
    if not text:
        return ""
    style = (paragraph.style.name or "").lower() if paragraph.style else ""
    if "heading 1" in style:
        return f"# {text}"
    if "heading 2" in style:
        return f"## {text}"
    if "heading 3" in style:
        return f"### {text}"
    if "list" in style:
        return f"- {text}"
    return text


def parse_docx(raw_bytes: bytes) -> tuple[str, dict[str, Any]]:
    """Convert .docx bytes into structured Markdown and summary metadata."""
    doc = Document(BytesIO(raw_bytes))
    blocks: list[str] = []
    paragraphs = 0
    tables = 0

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            md = _paragraph_to_markdown(Paragraph(child, doc))
            if md:
                blocks.append(md)
                paragraphs += 1
        elif isinstance(child, CT_Tbl):
            md = _table_to_markdown(Table(child, doc))
            if md:
                blocks.append(md)
                tables += 1

    content = "\n\n".join(blocks).strip() or "(Empty Word document)"
    return content, {"paragraphs": paragraphs, "tables": tables}
