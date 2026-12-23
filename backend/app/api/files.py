from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel

from app.api.auth import require_active_invite
from app.services.data_io import (
    MAX_TABULAR_FILE_BYTES,
    dataframe_preview_rows,
    looks_like_identifier_column,
    preferred_text_column,
    read_tabular_bytes,
)
from app.services.text_extract import (
    DEFAULT_LITERATURE_CHAR_BUDGET,
    MAX_LITERATURE_FILE_BYTES,
    BudgetedDoc,
    ExtractedDoc,
    allocate_literature_budget,
    combine_budgeted_literature,
    extract_document_text,
)
from app.storage.base import InviteRecord

router = APIRouter(prefix="/api/files", tags=["files"])

MAX_LITERATURE_FILES = 10
MIN_CHAR_BUDGET = 1_000
MAX_CHAR_BUDGET = 200_000


class LiteratureExtractionResponse(BaseModel):
    total_char_budget: int
    total_included_chars: int
    documents: list[BudgetedDoc]
    combined_text: str
    persisted: bool = False


class TabularInspectResponse(BaseModel):
    filename_stem: str
    file_format: str
    total_rows: int
    columns: list[str]
    recommended_text_column: str | None
    identifier_warning_columns: list[str]
    preview_rows: list[dict[str, str]]
    persisted: bool = False


async def _read_bounded_upload(upload: UploadFile, max_bytes: int, label: str) -> bytes:
    """Read an UploadFile into memory while rejecting payloads above max_bytes."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"{label} exceeds the {max_bytes // (1024 * 1024)} MB maximum upload limit.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/extract-literature", response_model=LiteratureExtractionResponse)
async def extract_literature(
    files: list[UploadFile] = File(...),
    total_char_budget: int = Form(default=DEFAULT_LITERATURE_CHAR_BUDGET),
    _invite: InviteRecord = Depends(require_active_invite),
) -> LiteratureExtractionResponse:
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please upload between 1 and 10 literature files.",
        )
    if len(files) > MAX_LITERATURE_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"At most {MAX_LITERATURE_FILES} literature files may be uploaded at once.",
        )
    if total_char_budget < MIN_CHAR_BUDGET or total_char_budget > MAX_CHAR_BUDGET:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"total_char_budget must be between {MIN_CHAR_BUDGET} and {MAX_CHAR_BUDGET}.",
        )

    extracted_docs: list[ExtractedDoc] = []
    for upload in files:
        filename = upload.filename or "untitled"
        content = await _read_bounded_upload(
            upload,
            MAX_LITERATURE_FILE_BYTES,
            f"Literature file '{Path(filename).name}'",
        )
        try:
            extracted_docs.append(extract_document_text(filename, content))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    budgeted_docs = allocate_literature_budget(extracted_docs, total_char_budget=total_char_budget)
    total_included = sum(doc.included_chars for doc in budgeted_docs)
    combined = combine_budgeted_literature(budgeted_docs)

    return LiteratureExtractionResponse(
        total_char_budget=total_char_budget,
        total_included_chars=total_included,
        documents=budgeted_docs,
        combined_text=combined,
        persisted=False,
    )


@router.post("/inspect-tabular", response_model=TabularInspectResponse)
async def inspect_tabular(
    file: UploadFile = File(...),
    _invite: InviteRecord = Depends(require_active_invite),
) -> TabularInspectResponse:
    filename = file.filename or "dataset"
    safe_path = Path(filename)
    content = await _read_bounded_upload(
        file,
        MAX_TABULAR_FILE_BYTES,
        f"Dataset file '{safe_path.name}'",
    )
    try:
        df = read_tabular_bytes(safe_path.name, content)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    columns = [str(col) for col in df.columns]
    recommended = preferred_text_column(columns, df=df)
    identifier_warnings = [col for col in columns if looks_like_identifier_column(col)]
    preview = dataframe_preview_rows(df, max_rows=5)

    return TabularInspectResponse(
        filename_stem=safe_path.stem or "dataset",
        file_format=safe_path.suffix.lower().lstrip("."),
        total_rows=int(len(df)),
        columns=columns,
        recommended_text_column=recommended,
        identifier_warning_columns=identifier_warnings,
        preview_rows=preview,
        persisted=False,
    )
