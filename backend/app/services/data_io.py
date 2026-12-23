from __future__ import annotations

import io
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
import pandas as pd
import pyreadstat
from pandas.errors import EmptyDataError, ParserError
from pydantic import BaseModel, Field

from app.core.models import ProtocolSnapshot, ProtocolVersion

MAX_TABULAR_FILE_BYTES = 25 * 1024 * 1024  # 25 MB
SUPPORTED_TABULAR_EXTENSIONS = frozenset({".csv", ".xlsx", ".sav"})

SPSS_RESERVED_KEYWORDS = frozenset(
    {"ALL", "AND", "BY", "EQ", "GE", "GT", "LE", "LT", "NE", "NOT", "OR", "TO", "WITH"}
)

IDENTIFIER_SINGLE_TOKENS = frozenset(
    {
        "name",
        "fullname",
        "firstname",
        "lastname",
        "surname",
        "middlename",
        "email",
        "phone",
        "telephone",
        "mobile",
        "cell",
        "cellphone",
        "ssn",
        "bsn",
        "passport",
        "address",
        "street",
        "postcode",
        "zipcode",
        "dob",
        "birthdate",
        "birthday",
        "username",
        "userid",
        "studentid",
        "employeeid",
        "patientid",
        "participantid",
        "respondentid",
        "nationalid",
        "taxid",
        "mrn",
        "orcid",
        "handle",
        "ip",
        "ipaddress",
        "linkedin",
        "instagram",
        "signature",
    }
)

IDENTIFIER_TOKEN_PAIRS = frozenset(
    {
        ("first", "name"),
        ("last", "name"),
        ("full", "name"),
        ("middle", "name"),
        ("given", "name"),
        ("family", "name"),
        ("participant", "name"),
        ("respondent", "name"),
        ("student", "name"),
        ("author", "name"),
        ("user", "name"),
        ("e", "mail"),
        ("email", "address"),
        ("phone", "number"),
        ("mobile", "number"),
        ("contact", "number"),
        ("student", "id"),
        ("employee", "id"),
        ("patient", "id"),
        ("participant", "id"),
        ("respondent", "id"),
        ("user", "id"),
        ("member", "id"),
        ("customer", "id"),
        ("national", "id"),
        ("tax", "id"),
        ("social", "security"),
        ("date", "birth"),
        ("birth", "date"),
        ("ip", "address"),
        ("street", "address"),
        ("home", "address"),
        ("postal", "code"),
        ("zip", "code"),
        ("twitter", "handle"),
        ("social", "handle"),
    }
)

TEXT_COLUMN_KEYWORDS = (
    "response_text",
    "open_ended",
    "open_text",
    "response",
    "verbatim",
    "verbatims",
    "comment",
    "comments",
    "excerpt",
    "transcript",
    "statement",
    "utterance",
    "post_text",
    "tweet_text",
    "post",
    "tweet",
    "message",
    "feedback",
    "answer",
    "essay",
    "narrative",
    "quote",
    "speech",
    "review",
    "abstract",
    "article",
    "body",
    "content",
    "description",
    "text",
)


def _tokenize_column_name(column_name: str) -> list[str]:
    """Split snake_case, kebab-case, spaces, and camelCase into lowercase alphanumeric tokens."""
    with_spaces = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(column_name))
    with_spaces = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", with_spaces)
    return [tok.lower() for tok in re.findall(r"[A-Za-z0-9]+", with_spaces) if tok]


def looks_like_identifier_column(column_name: str) -> bool:
    """Return True when a column header likely holds direct or indirect personal identifiers."""
    tokens = _tokenize_column_name(column_name)
    if not tokens:
        return False

    token_set = set(tokens)
    joined = "".join(tokens)

    if joined in IDENTIFIER_SINGLE_TOKENS:
        return True

    if any(tok in IDENTIFIER_SINGLE_TOKENS for tok in tokens):
        # Avoid flagging clearly non-personal compound labels such as "project_name" or "file_name"
        if token_set == {"project", "name"} or token_set == {"file", "name"} or token_set == {"dataset", "name"}:
            return False
        if "name" in token_set and not (token_set & {"first", "last", "full", "middle", "given", "family", "participant", "respondent", "student", "user", "author", "person"}):
            if len(tokens) > 1 and tokens[-1] == "name" and tokens[0] in {"column", "sheet", "code", "study", "model", "category", "topic", "brand", "company", "organization", "org", "country", "city", "platform", "source", "channel"}:
                return False
        return True

    for first, second in IDENTIFIER_TOKEN_PAIRS:
        if first in token_set and second in token_set:
            return True

    return False


def preferred_text_column(
    columns: Sequence[str],
    df: pd.DataFrame | None = None,
) -> str | None:
    """Recommend the most likely qualitative text column from a list of column names."""
    col_list = [str(col) for col in columns]
    if not col_list:
        return None

    non_id_cols = [col for col in col_list if not looks_like_identifier_column(col)]
    candidates = non_id_cols if non_id_cols else col_list

    # Priority 1: Keyword matching on column names
    best_keyword_col: str | None = None
    best_keyword_rank: int | None = None
    for col in candidates:
        tokens = _tokenize_column_name(col)
        normalized = "_".join(tokens)
        token_set = set(tokens)
        for rank, keyword in enumerate(TEXT_COLUMN_KEYWORDS):
            if normalized == keyword or keyword in token_set or (
                "_" in keyword and keyword in normalized
            ):
                if best_keyword_rank is None or rank < best_keyword_rank:
                    best_keyword_rank = rank
                    best_keyword_col = col
                break

    if best_keyword_col is not None:
        return best_keyword_col

    # Priority 2: Longest average non-empty string length if DataFrame is provided
    if df is not None and not df.empty:
        best_len_col: str | None = None
        best_avg_len = -1.0
        for col in candidates:
            if col not in df.columns:
                continue
            series = df[col]
            if not (pd.api.types.is_string_dtype(series) or series.dtype == object):
                continue
            non_null = series.dropna().astype(str).str.strip()
            non_empty = non_null[non_null != ""]
            if non_empty.empty:
                continue
            avg_len = float(non_empty.str.len().mean())
            if avg_len > best_avg_len:
                best_avg_len = avg_len
                best_len_col = col
        if best_len_col is not None:
            return best_len_col

    return candidates[0]


def read_tabular_bytes(filename: str, content: bytes) -> pd.DataFrame:
    """Parse .csv, .xlsx, or .sav bytes into a DataFrame without persisting participant rows."""
    safe_name = Path(filename or "dataset").name
    suffix = Path(safe_name).suffix.lower()

    if suffix not in SUPPORTED_TABULAR_EXTENSIONS:
        raise ValueError(
            f"Unsupported dataset format '{suffix or '(none)'}'. "
            "Supported dataset formats are .csv, .xlsx, and .sav."
        )

    if len(content) > MAX_TABULAR_FILE_BYTES:
        raise ValueError(
            f"File '{safe_name}' exceeds the 25 MB maximum tabular dataset size limit."
        )

    if not content:
        raise ValueError(f"File '{safe_name}' is empty.")

    if suffix == ".csv":
        df = _read_csv_bytes(content)
    elif suffix == ".xlsx":
        try:
            df = pd.read_excel(io.BytesIO(content), engine="openpyxl")
        except Exception as exc:
            raise ValueError(
                f"Unable to parse Excel workbook '{safe_name}'. Ensure it is a valid .xlsx file."
            ) from exc
    elif suffix == ".sav":
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".sav") as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(content)
            df, _meta = pyreadstat.read_sav(str(tmp_path))
        except Exception as exc:
            raise ValueError(
                f"Unable to parse SPSS file '{safe_name}'. Ensure it is a valid .sav file."
            ) from exc
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
    else:  # pragma: no cover - guarded above
        raise ValueError(f"Unsupported dataset format: {suffix}")

    if len(df.columns) == 0:
        raise ValueError(f"File '{safe_name}' contains no columns.")

    df.columns = [str(col) for col in df.columns]
    return df


def _read_csv_bytes(content: bytes) -> pd.DataFrame:
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return pd.read_csv(io.BytesIO(content), encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        except (EmptyDataError, ParserError, ValueError) as exc:
            raise ValueError(f"Unable to parse CSV file: {exc}") from exc
    raise ValueError(f"Unable to decode CSV file: {last_error}")


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    """Serialize a DataFrame to UTF-8 BOM CSV bytes for reliable Excel compatibility."""
    return df.to_csv(index=False).encode("utf-8-sig")


def to_xlsx_bytes(df: pd.DataFrame, sheet_name: str = "coded_data") -> bytes:
    """Serialize a DataFrame to .xlsx workbook bytes using openpyxl."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
    return output.getvalue()


def _safe_spss_name(name: str, used_lower: set[str]) -> str:
    """Map an arbitrary column name to a unique, SPSS-compliant variable identifier.

    SPSS rejects leading '#', '$', digits, and reserved keywords; leading character must
    match ^[A-Za-z@] and empty sanitized names receive unique VAR_1, VAR_2, ... fallbacks.
    """
    raw = str(name).strip()
    candidate = re.sub(r"[^A-Za-z0-9_@]", "_", raw)
    candidate = re.sub(r"_+", "_", candidate).strip("_")

    if not candidate:
        counter = 1
        while f"var_{counter}" in used_lower:
            counter += 1
        fallback = f"VAR_{counter}"
        used_lower.add(fallback.lower())
        return fallback

    if not re.match(r"^[A-Za-z@]", candidate):
        candidate = f"v_{candidate}"
    if candidate.upper() in SPSS_RESERVED_KEYWORDS:
        candidate = f"v_{candidate}"
    candidate = candidate[:64].rstrip("_")
    if not candidate or not re.match(r"^[A-Za-z@]", candidate):
        candidate = "VAR_1"

    base = candidate
    counter = 2
    while candidate.lower() in used_lower:
        suffix = f"_{counter}"
        candidate = (base[: 64 - len(suffix)].rstrip("_") or "VAR") + suffix
        counter += 1
    used_lower.add(candidate.lower())
    return candidate


def to_sav_bytes(df: pd.DataFrame) -> tuple[bytes, dict[str, str]]:
    """Serialize a DataFrame to SPSS .sav bytes and return (payload, column_name_mapping)."""
    used_lower: set[str] = set()
    mapping = {str(col): _safe_spss_name(str(col), used_lower) for col in df.columns}
    sav_df = df.rename(columns=mapping).copy()

    # Convert object/string columns uniformly to plain Python strings so pyreadstat writes cleanly
    # across both pandas 2.x (object) and pandas 3.x (StringDtype).
    for col in sav_df.columns:
        series = sav_df[col]
        if pd.api.types.is_string_dtype(series) or series.dtype == object:
            sav_df[col] = series.fillna("").astype(str)

    labels = {mapping[str(col)]: f"Original column: {col}" for col in df.columns}
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".sav") as tmp:
            tmp_path = Path(tmp.name)
        pyreadstat.write_sav(sav_df, str(tmp_path), column_labels=labels)
        payload = tmp_path.read_bytes()
        return payload, mapping
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def dataframe_preview_rows(
    df: pd.DataFrame,
    max_rows: int = 5,
    max_cell_chars: int = 500,
) -> list[dict[str, str]]:
    """Build a JSON-safe string preview of the top N rows without mutating the DataFrame."""
    preview: list[dict[str, str]] = []
    head_df = df.head(max_rows)
    for _, row in head_df.iterrows():
        record: dict[str, str] = {}
        for col in head_df.columns:
            val = row[col]
            if pd.isna(val):
                text = ""
            else:
                text = str(val)
                if len(text) > max_cell_chars:
                    text = text[: max_cell_chars - 1] + "…"
            record[str(col)] = text
        preview.append(record)
    return preview


class ParsedHumanSheetOutOfSchemaEntry(BaseModel):
    case_id: str
    raw_value: str
    reason: str


class ParsedHumanCodingSheet(BaseModel):
    ratings_by_case_id: dict[str, list[str] | None] = Field(default_factory=dict)
    missing_case_ids: list[str] = Field(default_factory=list)
    out_of_schema_entries: list[ParsedHumanSheetOutOfSchemaEntry] = Field(default_factory=list)
    total_rows: int = 0


def build_coder2_workbook_bytes(
    version: ProtocolVersion,
    cases: Sequence[dict[str, Any]],
) -> bytes:
    """Generate a pre-formatted 2-tab Coder-2 Excel (.xlsx) workbook with locked dropdowns.

    Tab 1 (`Frozen_Codebook`): Read-only reference table + hidden validation lists so >255-char
        code lists never break Excel's inline DataValidation formula limit.
    Tab 2 (`Coding_Sheet`): Case rows with strict dropdown validation for single or multi mode.
    """
    snapshot = version.snapshot
    assignable = snapshot.assignable_codes
    if not assignable:
        raise ValueError("Frozen protocol has no assignable codes for Coder-2 workbook export.")

    wb = openpyxl.Workbook()

    # -----------------------------------------------------------------------
    # Tab 1: Frozen_Codebook
    # -----------------------------------------------------------------------
    ws_cb = wb.active
    assert ws_cb is not None
    ws_cb.title = "Frozen_Codebook"

    header_fill = PatternFill(start_color="1E1B4B", end_color="1E1B4B", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    subhead_fill = PatternFill(start_color="EEF2FF", end_color="EEF2FF", fill_type="solid")
    bold_font = Font(bold=True)
    wrap_top = Alignment(vertical="top", wrap_text=True)

    meta_rows = [
        ("Project Name", snapshot.project_name),
        ("Protocol Version", version.version_id),
        ("Snapshot SHA-256", version.snapshot_hash),
        ("Unit of Analysis", snapshot.unit_of_analysis),
        ("Coding Mode", snapshot.coding_mode),
        ("Allow Empty Multi-Code", "Yes" if snapshot.allow_empty_multicode else "No"),
        ("General Instructions", snapshot.general_instructions or "(None)"),
    ]
    for r_idx, (label, val) in enumerate(meta_rows, start=1):
        c1 = ws_cb.cell(row=r_idx, column=1, value=label)
        c2 = ws_cb.cell(row=r_idx, column=2, value=val)
        c1.font = bold_font
        c1.fill = subhead_fill
        c2.alignment = wrap_top

    table_start_row = len(meta_rows) + 2
    cb_headers = [
        "Code ID",
        "Name",
        "Parent ID",
        "Assignable",
        "Definition",
        "Include When",
        "Exclude When",
        "Examples",
    ]
    for c_idx, title in enumerate(cb_headers, start=1):
        cell = ws_cb.cell(row=table_start_row, column=c_idx, value=title)
        cell.font = header_font
        cell.fill = header_fill

    for offset, code in enumerate(snapshot.codes, start=1):
        r = table_start_row + offset
        values = [
            code.code_id,
            code.name,
            code.parent_id or "",
            "Yes" if code.is_assignable else "No (Header)",
            code.definition,
            code.include_when,
            code.exclude_when,
            code.examples,
        ]
        for c_idx, v in enumerate(values, start=1):
            cell = ws_cb.cell(row=r, column=c_idx, value=v)
            cell.alignment = wrap_top

    # Hidden helper ranges on Tab 1 for Excel Data Validation (avoids 255-char inline limit)
    ws_cb.cell(row=1, column=27, value="_ASSIGNABLE_CODES")
    for idx, code in enumerate(assignable, start=2):
        ws_cb.cell(row=idx, column=27, value=code.code_id)
    ws_cb.cell(row=1, column=28, value="_BINARY_FLAG")
    ws_cb.cell(row=2, column=28, value=0)
    ws_cb.cell(row=3, column=28, value=1)
    ws_cb.column_dimensions["AA"].hidden = True
    ws_cb.column_dimensions["AB"].hidden = True

    cb_widths = {1: 18, 2: 26, 3: 16, 4: 14, 5: 40, 6: 36, 7: 36, 8: 36}
    for col_idx, width in cb_widths.items():
        ws_cb.column_dimensions[get_column_letter(col_idx)].width = width
    ws_cb.protection.sheet = True

    # -----------------------------------------------------------------------
    # Tab 2: Coding_Sheet
    # -----------------------------------------------------------------------
    ws_sheet = wb.create_sheet(title="Coding_Sheet")
    has_context = any(bool(case.get("context")) for case in cases)

    sheet_headers = ["Case_ID", "Text"]
    if has_context:
        sheet_headers.append("Context")

    if snapshot.coding_mode == "single":
        sheet_headers.extend(["Coder_Code", "Coder_Notes"])
    else:
        for code in assignable:
            sheet_headers.append(f"CODE_{code.code_id}")
        if snapshot.allow_empty_multicode:
            sheet_headers.append("No_Code_Applies")
        sheet_headers.append("Coder_Notes")

    for c_idx, h in enumerate(sheet_headers, start=1):
        cell = ws_sheet.cell(row=1, column=c_idx, value=h)
        cell.font = header_font
        cell.fill = header_fill

    for r_idx, case in enumerate(cases, start=2):
        ws_sheet.cell(row=r_idx, column=1, value=str(case.get("case_id", f"CASE_{r_idx - 1:04d}")))
        text_cell = ws_sheet.cell(row=r_idx, column=2, value=str(case.get("text", "")))
        text_cell.alignment = wrap_top
        if has_context:
            ctx = case.get("context") or {}
            if isinstance(ctx, dict):
                ctx_str = "; ".join(
                    f"{k}: {v}" for k, v in ctx.items() if str(v).strip()
                )
            else:
                ctx_str = str(ctx)
            ctx_cell = ws_sheet.cell(row=r_idx, column=3, value=ctx_str)
            ctx_cell.alignment = wrap_top

    last_data_row = max(2, len(cases) + 1)
    if snapshot.coding_mode == "single":
        code_col_idx = sheet_headers.index("Coder_Code") + 1
        code_col_letter = get_column_letter(code_col_idx)
        assignable_end_row = len(assignable) + 1
        dv = DataValidation(
            type="list",
            formula1=f"=Frozen_Codebook!$AA$2:$AA${assignable_end_row}",
            allow_blank=True,
        )
        dv.error = "Select a valid assignable Code ID from the Frozen_Codebook tab."
        dv.errorTitle = "Invalid Code ID"
        ws_sheet.add_data_validation(dv)
        dv.add(f"{code_col_letter}2:{code_col_letter}{last_data_row}")
    else:
        dv_bin = DataValidation(
            type="list",
            formula1="=Frozen_Codebook!$AB$2:$AB$3",
            allow_blank=True,
        )
        dv_bin.error = "Enter 1 (code applies) or 0 (code does not apply)."
        dv_bin.errorTitle = "Binary 0/1 Expected"
        ws_sheet.add_data_validation(dv_bin)
        for col_name in sheet_headers:
            if col_name.startswith("CODE_") or col_name == "No_Code_Applies":
                col_idx = sheet_headers.index(col_name) + 1
                col_letter = get_column_letter(col_idx)
                dv_bin.add(f"{col_letter}2:{col_letter}{last_data_row}")

    ws_sheet.column_dimensions["A"].width = 16
    ws_sheet.column_dimensions["B"].width = 64
    if has_context:
        ws_sheet.column_dimensions["C"].width = 32
    for c_idx in range(4 if has_context else 3, len(sheet_headers) + 1):
        ws_sheet.column_dimensions[get_column_letter(c_idx)].width = 20
    ws_sheet.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse_binary_cell(val: Any) -> bool | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).strip().lower()
    if not s:
        return None
    if s in {"1", "1.0", "true", "yes", "y", "x"}:
        return True
    if s in {"0", "0.0", "false", "no", "n"}:
        return False
    raise ValueError(f"Expected 0 or 1, got '{val}'.")


def parse_human_coding_sheet_bytes(
    filename: str,
    content: bytes,
    snapshot: ProtocolSnapshot,
) -> ParsedHumanCodingSheet:
    """Parse an uploaded .xlsx or .csv human coding sheet against a frozen ProtocolSnapshot."""
    safe_name = Path(filename or "coding_sheet").name
    suffix = Path(safe_name).suffix.lower()
    if suffix not in {".xlsx", ".csv"}:
        raise ValueError("Human coding sheet must be a .xlsx or .csv file.")
    if not content:
        raise ValueError(f"Human coding sheet '{safe_name}' is empty.")

    if suffix == ".csv":
        df = _read_csv_bytes(content)
    else:
        try:
            excel_file = pd.ExcelFile(io.BytesIO(content), engine="openpyxl")
            target_sheet = (
                "Coding_Sheet"
                if "Coding_Sheet" in excel_file.sheet_names
                else excel_file.sheet_names[0]
            )
            df = pd.read_excel(excel_file, sheet_name=target_sheet)
        except Exception as exc:
            raise ValueError(f"Could not parse Excel coding sheet '{safe_name}': {exc}") from exc

    if df.empty or len(df.columns) == 0:
        raise ValueError(f"Coding sheet '{safe_name}' contains no rows.")

    df.columns = [str(c).strip() for c in df.columns]
    col_lower_map = {c.lower(): c for c in df.columns}

    case_id_col = (
        col_lower_map.get("case_id")
        or col_lower_map.get("caseid")
        or col_lower_map.get("id")
        or df.columns[0]
    )

    assignable = snapshot.assignable_codes
    assignable_lower = {c.code_id.lower(): c.code_id for c in assignable}

    ratings_by_case: dict[str, list[str] | None] = {}
    missing_ids: list[str] = []
    out_of_schema: list[ParsedHumanSheetOutOfSchemaEntry] = []

    if snapshot.coding_mode == "single":
        code_col = (
            col_lower_map.get("coder_code")
            or col_lower_map.get("human_code")
            or col_lower_map.get("code")
            or col_lower_map.get("code_id")
            or col_lower_map.get("coder_codes")
        )
        if code_col is None:
            raise ValueError(
                "Could not find a 'Coder_Code' (or 'Human_Code' / 'Code') column in single-code sheet."
            )

        for _, row in df.iterrows():
            case_id = str(row[case_id_col]).strip()
            if not case_id or case_id.lower() == "nan":
                continue
            raw_val = row[code_col]
            if raw_val is None or (isinstance(raw_val, float) and pd.isna(raw_val)):
                ratings_by_case[case_id] = None
                missing_ids.append(case_id)
                continue
            token = str(raw_val).strip()
            if not token:
                ratings_by_case[case_id] = None
                missing_ids.append(case_id)
                continue
            canonical = assignable_lower.get(token.lower())
            if canonical is None:
                ratings_by_case[case_id] = None
                out_of_schema.append(
                    ParsedHumanSheetOutOfSchemaEntry(
                        case_id=case_id,
                        raw_value=token,
                        reason=f"'{token}' is not an assignable code_id in the frozen protocol.",
                    )
                )
            else:
                ratings_by_case[case_id] = [canonical]

        return ParsedHumanCodingSheet(
            ratings_by_case_id=ratings_by_case,
            missing_case_ids=missing_ids,
            out_of_schema_entries=out_of_schema,
            total_rows=len(ratings_by_case),
        )

    # Multi-code mode: detect CODE_<code_id> binary columns OR single comma/semicolon Coder_Codes col
    binary_code_cols: dict[str, str] = {}
    for col in df.columns:
        if col.upper().startswith("CODE_"):
            suffix_id = col[5:].strip()
            canonical = assignable_lower.get(suffix_id.lower())
            if canonical is not None:
                binary_code_cols[canonical] = col

    no_code_col = col_lower_map.get("no_code_applies")
    single_list_col = (
        col_lower_map.get("coder_codes")
        or col_lower_map.get("human_codes")
        or col_lower_map.get("coder_code")
        or col_lower_map.get("codes")
    )

    if not binary_code_cols and single_list_col is None:
        raise ValueError(
            "Multi-code sheet must include either 'CODE_<code_id>' binary columns or a "
            "'Coder_Codes' column with comma/semicolon-separated code IDs."
        )

    for _, row in df.iterrows():
        case_id = str(row[case_id_col]).strip()
        if not case_id or case_id.lower() == "nan":
            continue

        if binary_code_cols:
            selected: list[str] = []
            any_filled = False
            row_invalid = False
            for canonical_id, col_name in binary_code_cols.items():
                try:
                    parsed_flag = _parse_binary_cell(row[col_name])
                except ValueError as exc:
                    row_invalid = True
                    out_of_schema.append(
                        ParsedHumanSheetOutOfSchemaEntry(
                            case_id=case_id,
                            raw_value=str(row[col_name]),
                            reason=f"Column '{col_name}': {exc}",
                        )
                    )
                    continue
                if parsed_flag is not None:
                    any_filled = True
                    if parsed_flag:
                        selected.append(canonical_id)

            explicit_no_code = False
            if no_code_col is not None:
                try:
                    nc_flag = _parse_binary_cell(row[no_code_col])
                    if nc_flag is not None:
                        any_filled = True
                        explicit_no_code = bool(nc_flag)
                except ValueError as exc:
                    row_invalid = True
                    out_of_schema.append(
                        ParsedHumanSheetOutOfSchemaEntry(
                            case_id=case_id,
                            raw_value=str(row[no_code_col]),
                            reason=f"Column '{no_code_col}': {exc}",
                        )
                    )

            if row_invalid:
                ratings_by_case[case_id] = None
            elif not any_filled:
                ratings_by_case[case_id] = None
                missing_ids.append(case_id)
            elif explicit_no_code and selected:
                ratings_by_case[case_id] = None
                out_of_schema.append(
                    ParsedHumanSheetOutOfSchemaEntry(
                        case_id=case_id,
                        raw_value=f"No_Code_Applies=1 + {selected}",
                        reason="Row marks both No_Code_Applies=1 and positive code(s).",
                    )
                )
            elif not selected and not snapshot.allow_empty_multicode:
                ratings_by_case[case_id] = None
                out_of_schema.append(
                    ParsedHumanSheetOutOfSchemaEntry(
                        case_id=case_id,
                        raw_value="[]",
                        reason="Empty multi-code assignment is disallowed by this protocol.",
                    )
                )
            else:
                ratings_by_case[case_id] = selected
        else:
            assert single_list_col is not None
            raw_val = row[single_list_col]
            if raw_val is None or (isinstance(raw_val, float) and pd.isna(raw_val)):
                ratings_by_case[case_id] = None
                missing_ids.append(case_id)
                continue
            raw_str = str(raw_val).strip()
            if not raw_str:
                ratings_by_case[case_id] = None
                missing_ids.append(case_id)
                continue
            if raw_str.lower() in {"none", "no_code", "no code", "no code applies", "[]"}:
                if snapshot.allow_empty_multicode:
                    ratings_by_case[case_id] = []
                else:
                    ratings_by_case[case_id] = None
                    out_of_schema.append(
                        ParsedHumanSheetOutOfSchemaEntry(
                            case_id=case_id,
                            raw_value=raw_str,
                            reason="Empty multi-code assignment is disallowed by this protocol.",
                        )
                    )
                continue

            tokens = [t.strip() for t in re.split(r"[,;]", raw_str) if t.strip()]
            selected = []
            seen: set[str] = set()
            row_invalid = False
            for tok in tokens:
                canonical = assignable_lower.get(tok.lower())
                if canonical is None:
                    row_invalid = True
                    out_of_schema.append(
                        ParsedHumanSheetOutOfSchemaEntry(
                            case_id=case_id,
                            raw_value=tok,
                            reason=f"'{tok}' is not an assignable code_id in the frozen protocol.",
                        )
                    )
                elif canonical not in seen:
                    seen.add(canonical)
                    selected.append(canonical)
            ratings_by_case[case_id] = None if row_invalid else selected

    return ParsedHumanCodingSheet(
        ratings_by_case_id=ratings_by_case,
        missing_case_ids=missing_ids,
        out_of_schema_entries=out_of_schema,
        total_rows=len(ratings_by_case),
    )
