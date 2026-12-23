from __future__ import annotations

from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pydantic import BaseModel, Field
from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_LITERATURE_FILE_BYTES = 15 * 1024 * 1024  # 15 MB
DEFAULT_LITERATURE_CHAR_BUDGET = 60_000
SUPPORTED_LITERATURE_EXTENSIONS = frozenset({".txt", ".md", ".pdf", ".docx"})


class ExtractedDoc(BaseModel):
    """In-memory text extracted from a single literature file."""

    filename: str
    text: str
    original_chars: int = Field(..., ge=0)
    tables_extracted: int = Field(default=0, ge=0)
    file_format: str


class BudgetedDoc(BaseModel):
    """Per-document result after fair multi-file character budget allocation."""

    filename: str
    original_chars: int = Field(..., ge=0)
    included_chars: int = Field(..., ge=0)
    was_truncated: bool
    tables_extracted: int = Field(default=0, ge=0)
    included_text: str


def _format_docx_table(table: Table) -> str:
    """Format a Word table as clean pipe-delimited markdown rows."""
    formatted_rows: list[list[str]] = []
    for row in table.rows:
        cells = [" ".join(cell.text.split()).replace("|", "\\|") for cell in row.cells]
        if any(cell for cell in cells):
            formatted_rows.append(cells)

    if not formatted_rows:
        return ""

    col_count = max(len(row) for row in formatted_rows)
    padded_rows = [row + [""] * (col_count - len(row)) for row in formatted_rows]

    lines = ["| " + " | ".join(padded_rows[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(col_count)) + " |")
    for data_row in padded_rows[1:]:
        lines.append("| " + " | ".join(data_row) + " |")
    return "\n".join(lines)


def _extract_docx_with_tables(content: bytes) -> tuple[str, int]:
    """Extract paragraphs and tables from a .docx file in exact document order."""
    try:
        document = Document(BytesIO(content))
    except (BadZipFile, KeyError, ValueError, OSError) as exc:
        raise ValueError("Unable to read .docx file. Ensure it is a valid Word document.") from exc

    blocks: list[str] = []
    tables_extracted = 0

    body = document.element.body
    if body is None:
        return "", 0

    for child in body.iterchildren():
        if isinstance(child, CT_P):
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            if text:
                blocks.append(text)
        elif isinstance(child, CT_Tbl):
            table = Table(child, document)
            table_md = _format_docx_table(table)
            if table_md:
                tables_extracted += 1
                blocks.append(table_md)

    return "\n\n".join(blocks), tables_extracted


def _extract_pdf_text(content: bytes) -> str:
    try:
        reader = PdfReader(BytesIO(content))
        pages: list[str] = []
        for page in reader.pages:
            page_text = (page.extract_text() or "").strip()
            if page_text:
                pages.append(page_text)
        return "\n\n".join(pages)
    except (PdfReadError, ValueError, KeyError, OSError) as exc:
        raise ValueError("Unable to read .pdf file. Ensure it is a valid, unencrypted PDF.") from exc


def extract_document_text(filename: str, content: bytes) -> ExtractedDoc:
    """Extract text (including Word tables) from .txt, .md, .pdf, or .docx in memory."""
    safe_name = Path(filename or "untitled").name
    suffix = Path(safe_name).suffix.lower()

    if suffix not in SUPPORTED_LITERATURE_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_LITERATURE_EXTENSIONS))
        raise ValueError(
            f"Unsupported literature file format '{suffix or '(none)'}' for '{safe_name}'. "
            f"Supported formats: {supported}."
        )

    if len(content) > MAX_LITERATURE_FILE_BYTES:
        raise ValueError(
            f"File '{safe_name}' exceeds the 15 MB maximum literature file size limit."
        )

    tables_extracted = 0
    if suffix in {".txt", ".md"}:
        extracted_text = (
            content.decode("utf-8", errors="replace")
            .replace("\r\n", "\n")
            .replace("\r", "\n")
            .strip()
        )
    elif suffix == ".pdf":
        extracted_text = _extract_pdf_text(content)
    elif suffix == ".docx":
        extracted_text, tables_extracted = _extract_docx_with_tables(content)
    else:  # pragma: no cover - guarded by SUPPORTED_LITERATURE_EXTENSIONS
        raise ValueError(f"Unsupported literature file format: {suffix}")

    return ExtractedDoc(
        filename=safe_name,
        text=extracted_text,
        original_chars=len(extracted_text),
        tables_extracted=tables_extracted,
        file_format=suffix.lstrip("."),
    )


def allocate_literature_budget(
    docs: list[ExtractedDoc],
    total_char_budget: int = DEFAULT_LITERATURE_CHAR_BUDGET,
) -> list[BudgetedDoc]:
    """Allocate a total character budget fairly across multiple documents via water-filling.

    Each document receives an equal share first; unused characters from shorter documents
    are redistributed evenly among longer documents so no single large paper starves others.
    """
    if isinstance(total_char_budget, bool) or not isinstance(total_char_budget, int) or total_char_budget < 0:
        raise ValueError("total_char_budget must be a non-negative integer.")

    if not docs:
        return []

    lengths = [len(doc.text) for doc in docs]
    allocations = [0] * len(docs)
    remaining_budget = total_char_budget
    active_indices = [idx for idx, length in enumerate(lengths) if length > 0]

    while active_indices and remaining_budget > 0:
        equal_share = remaining_budget // len(active_indices)
        if equal_share == 0:
            for idx in active_indices[:remaining_budget]:
                allocations[idx] += 1
            remaining_budget = 0
            break

        next_active: list[int] = []
        for idx in active_indices:
            need = lengths[idx] - allocations[idx]
            grant = min(need, equal_share)
            allocations[idx] += grant
            remaining_budget -= grant
            if allocations[idx] < lengths[idx]:
                next_active.append(idx)
        active_indices = next_active

    results: list[BudgetedDoc] = []
    for doc, limit in zip(docs, allocations):
        included_text = doc.text[:limit]
        included_chars = len(included_text)
        results.append(
            BudgetedDoc(
                filename=doc.filename,
                original_chars=doc.original_chars,
                included_chars=included_chars,
                was_truncated=included_chars < doc.original_chars,
                tables_extracted=doc.tables_extracted,
                included_text=included_text,
            )
        )
    return results


def combine_budgeted_literature(docs: list[BudgetedDoc]) -> str:
    """Join budgeted literature extracts into a single structured text block."""
    sections: list[str] = []
    for doc in docs:
        status_note = "truncated" if doc.was_truncated else "complete"
        header = (
            f"=== Source: {doc.filename} "
            f"({doc.included_chars}/{doc.original_chars} chars, {status_note}"
            f"{f', {doc.tables_extracted} table(s)' if doc.tables_extracted else ''}) ==="
        )
        sections.append(f"{header}\n{doc.included_text}".strip())
    return "\n\n".join(sections)
