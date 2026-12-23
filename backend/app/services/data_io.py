from __future__ import annotations

import io
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path

import pandas as pd
import pyreadstat
from pandas.errors import EmptyDataError, ParserError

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
