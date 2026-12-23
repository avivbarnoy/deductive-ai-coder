from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pydantic import BaseModel, Field, model_validator
from pypdf import PdfReader

MAX_LITERATURE_FILE_BYTES = 15 * 1024 * 1024  # 15 MB
DEFAULT_LITERATURE_CHAR_BUDGET = 60_000
SUPPORTED_LITERATURE_EXTENSIONS = frozenset({".txt", ".md", ".pdf", ".docx"})


class ExtractedDoc(BaseModel):
    """In-memory text extracted from a single literature file."""

    filename: str
    sha256_hash: str = ""
    text: str
    original_chars: int = Field(..., ge=0)
    tables_extracted: int = Field(default=0, ge=0)
    file_format: str

    @model_validator(mode="after")
    def _ensure_sha256_hash(self) -> ExtractedDoc:
        if not self.sha256_hash:
            self.sha256_hash = hashlib.sha256(self.text.encode("utf-8")).hexdigest()
        else:
            normalized = self.sha256_hash.strip().lower()
            if len(normalized) != 64 or any(ch not in "0123456789abcdef" for ch in normalized):
                raise ValueError("sha256_hash must be a 64-character lowercase hex digest.")
            self.sha256_hash = normalized
        return self


class BudgetedDoc(BaseModel):
    """Per-document result after fair multi-file character budget allocation."""

    filename: str
    sha256_hash: str = Field(..., pattern=r"^[a-f0-9]{64}$")
    original_chars: int = Field(..., ge=0)
    included_chars: int = Field(..., ge=0)
    was_truncated: bool
    tables_extracted: int = Field(default=0, ge=0)
    included_text: str


def _format_docx_table(table: Table) -> str:
    """Format a Word table as clean pipe-delimited markdown rows, deduplicating merged cells."""
    formatted_rows: list[list[str]] = []
    for row in table.rows:
        seen_tcs: set[object] = set()
        cells: list[str] = []
        for cell in row.cells:
            tc = getattr(cell, "_tc", None)
            if tc is not None:
                if tc in seen_tcs:
                    continue
                seen_tcs.add(tc)
            cells.append(" ".join(cell.text.split()).replace("|", "\\|"))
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
        body = document.element.body
        if body is None:
            return "", 0

        blocks: list[str] = []
        tables_extracted = 0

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
    except Exception as exc:
        raise ValueError(f"Could not parse DOCX document: {exc}") from exc


def _extract_pdf_text(content: bytes) -> str:
    try:
        reader = PdfReader(BytesIO(content))
        pages: list[str] = []
        for page in reader.pages:
            page_text = (page.extract_text() or "").strip()
            if page_text:
                pages.append(page_text)
        return "\n\n".join(pages)
    except Exception as exc:
        raise ValueError(f"Could not parse PDF document: {exc}") from exc


def _decode_plain_text(content: bytes) -> str:
    """Decode plain text/markdown with UTF-16 BOM/BOM-less detection and binary junk rejection."""
    binary_error = "File appears to be binary or unreadable text"
    if not content:
        return ""

    decoded: str | None = None
    is_utf16 = False

    # 1. Detect UTF-16 BOMs first (before UTF-8) — excluding UTF-32 LE BOM (\xff\xfe\x00\x00)
    if content.startswith((b"\xff\xfe", b"\xfe\xff")) and not content.startswith(b"\xff\xfe\x00\x00"):
        is_utf16 = True
        try:
            decoded = content.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ValueError(binary_error) from exc
    elif len(content) >= 4 and len(content) % 2 == 0:
        # 2. Detect BOM-less UTF-16 by even/odd NUL byte ratios (>30% on one parity, <5% on opposite)
        pair_count = len(content) // 2
        even_null_ratio = content[0::2].count(0) / pair_count
        odd_null_ratio = content[1::2].count(0) / pair_count
        if odd_null_ratio > 0.30 and even_null_ratio < 0.05:
            is_utf16 = True
            try:
                decoded = content.decode("utf-16-le")
            except UnicodeDecodeError as exc:
                raise ValueError(binary_error) from exc
        elif even_null_ratio > 0.30 and odd_null_ratio < 0.05:
            is_utf16 = True
            try:
                decoded = content.decode("utf-16-be")
            except UnicodeDecodeError as exc:
                raise ValueError(binary_error) from exc

    if not is_utf16:
        # Reject non-UTF-16 files containing raw NUL bytes immediately.
        if b"\x00" in content:
            raise ValueError(binary_error)
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            decoded = content.decode("utf-8-sig", errors="replace")

    assert decoded is not None
    if "\x00" in decoded:
        raise ValueError(binary_error)
    if decoded and (decoded.count("\ufffd") / len(decoded)) > 0.05:
        raise ValueError(binary_error)

    return decoded.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()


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

    sha256_hash = hashlib.sha256(content).hexdigest()
    tables_extracted = 0
    if suffix in {".txt", ".md"}:
        extracted_text = _decode_plain_text(content)
    elif suffix == ".pdf":
        extracted_text = _extract_pdf_text(content)
    elif suffix == ".docx":
        extracted_text, tables_extracted = _extract_docx_with_tables(content)
    else:  # pragma: no cover - guarded by SUPPORTED_LITERATURE_EXTENSIONS
        raise ValueError(f"Unsupported literature file format: {suffix}")

    return ExtractedDoc(
        filename=safe_name,
        sha256_hash=sha256_hash,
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
                sha256_hash=doc.sha256_hash,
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
