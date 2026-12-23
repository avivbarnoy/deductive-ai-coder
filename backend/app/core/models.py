from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CodingMode = Literal["single", "multi"]
UnitPreset = Literal[
    "short_survey_response",
    "social_media_post",
    "paragraph_excerpt",
    "custom",
]
CodesignMode = Literal["researcher_led", "hybrid_literature", "ai_assisted"]
PiiHandlingMode = Literal["no_pii_direct_upload", "pii_local_strip", "defer_to_stage2"]
WorkflowStageId = Literal["stage0", "stage1", "stage2", "stage3", "stage4"]

PROJECT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
FORBIDDEN_CODE_ID_CHARS = frozenset({",", ";", "\n", "\r"})
COGNITIVE_LOAD_THRESHOLD = 35


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_code_identifier(raw_value: str, field_label: str) -> str:
    if not isinstance(raw_value, str):
        raise ValueError(f"{field_label} must be a string.")
    if any(ch in FORBIDDEN_CODE_ID_CHARS for ch in raw_value):
        raise ValueError(
            f"{field_label} cannot contain commas, semicolons, or newlines."
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_value):
        raise ValueError(f"{field_label} cannot contain control characters.")
    cleaned = raw_value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} cannot be blank or whitespace-only.")
    if len(cleaned) > 64:
        raise ValueError(f"{field_label} must be at most 64 characters.")
    return cleaned


class CodeDefinition(BaseModel):
    """One deductive code in the researcher's codebook."""

    model_config = ConfigDict(extra="forbid")

    code_id: str = Field(
        ...,
        description="Stable code identifier (1..64 chars, no commas/semicolons/newlines).",
    )
    name: str = Field(..., description="Human-readable label for the code.")
    definition: str = ""
    include_when: str = ""
    exclude_when: str = ""
    examples: str = ""
    parent_id: str | None = None
    is_assignable: bool = True

    @field_validator("code_id", mode="before")
    @classmethod
    def _validate_code_id(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("code_id must be a string.")
        return _validate_code_identifier(value, "code_id")

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("name must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name cannot be blank or whitespace-only.")
        return cleaned

    @field_validator("definition", "include_when", "exclude_when", "examples", mode="before")
    @classmethod
    def _normalize_optional_text(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @field_validator("parent_id", mode="before")
    @classmethod
    def _normalize_parent_id(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("parent_id must be a string or None.")
        if not value.strip() and not any(ch in FORBIDDEN_CODE_ID_CHARS for ch in value):
            return None
        return _validate_code_identifier(value, "parent_id")


class ProtocolSnapshot(BaseModel):
    """Immutable-capable representation of a deductive coding protocol."""

    model_config = ConfigDict(extra="forbid")

    project_name: str = "Untitled coding project"
    research_question: str = ""
    unit_of_analysis: str = ""
    study_context: str = ""
    general_instructions: str = ""
    coding_mode: CodingMode = "single"
    allow_empty_multicode: bool = True
    allow_hierarchy: bool = False
    codes: list[CodeDefinition] = Field(default_factory=list)

    @field_validator(
        "project_name",
        "research_question",
        "unit_of_analysis",
        "study_context",
        "general_instructions",
        mode="before",
    )
    @classmethod
    def _strip_text_fields(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @model_validator(mode="after")
    def _validate_protocol(self) -> ProtocolSnapshot:
        # Enforce allow_empty_multicode semantics for single vs. multi coding mode.
        if self.coding_mode == "single":
            if "allow_empty_multicode" in self.model_fields_set and self.allow_empty_multicode:
                raise ValueError(
                    "allow_empty_multicode must be False when coding_mode is 'single'."
                )
            self.allow_empty_multicode = False

        # 1. Reject duplicate code IDs.
        seen_ids: set[str] = set()
        duplicates: set[str] = set()
        for code in self.codes:
            if code.code_id in seen_ids:
                duplicates.add(code.code_id)
            seen_ids.add(code.code_id)
        if duplicates:
            raise ValueError(f"Duplicate code_id values: {', '.join(sorted(duplicates))}")

        # 2. Enforce hierarchy rules and detect cycles.
        if not self.allow_hierarchy:
            with_parents = [code.code_id for code in self.codes if code.parent_id is not None]
            if with_parents:
                raise ValueError(
                    "parent_id is not allowed when allow_hierarchy is False "
                    f"(found on: {', '.join(with_parents)})."
                )
            non_assignable = [code.code_id for code in self.codes if not code.is_assignable]
            if non_assignable:
                raise ValueError(
                    "Non-assignable grouping codes require allow_hierarchy=True "
                    f"(found on: {', '.join(non_assignable)})."
                )
        else:
            parent_map: dict[str, str | None] = {
                code.code_id: code.parent_id for code in self.codes
            }
            for code in self.codes:
                if code.parent_id is None:
                    continue
                if code.parent_id == code.code_id:
                    raise ValueError(f"Code '{code.code_id}' cannot be its own parent.")
                if code.parent_id not in parent_map:
                    raise ValueError(
                        f"Parent code '{code.parent_id}' for '{code.code_id}' does not exist."
                    )

            # Full directed-graph cycle detection (catches 2-node, 3-node, and N-node cycles).
            # State: 0 = unvisited, 1 = visiting (on current recursion path), 2 = verified acyclic.
            state: dict[str, int] = {code_id: 0 for code_id in parent_map}
            for start_id in parent_map:
                if state[start_id] != 0:
                    continue
                path: list[str] = []
                path_index: dict[str, int] = {}
                curr: str | None = start_id
                while curr is not None:
                    curr_state = state[curr]
                    if curr_state == 1:
                        cycle_start = path_index[curr]
                        cycle_chain = " -> ".join([*path[cycle_start:], curr])
                        raise ValueError(f"Hierarchy cycle detected: {cycle_chain}")
                    if curr_state == 2:
                        break
                    state[curr] = 1
                    path_index[curr] = len(path)
                    path.append(curr)
                    curr = parent_map[curr]
                for node in path:
                    state[node] = 2

        return self

    @property
    def assignable_codes(self) -> list[CodeDefinition]:
        return [code for code in self.codes if code.is_assignable]

    @property
    def cognitive_load_warning(self) -> str | None:
        count = len(self.assignable_codes)
        if count <= COGNITIVE_LOAD_THRESHOLD:
            return None
        return (
            f"This codebook contains {count} assignable codes. "
            "For human coder reliability and manageable cognitive load, consider keeping active "
            "codebooks to 30–35 codes or grouping related codes into families "
            "(O'Connor & Joffe, 2020)."
        )

    def validate_for_freeze(self) -> None:
        """Validate stricter readiness constraints before freezing an immutable version."""
        assignable_count = len(self.assignable_codes)
        if self.coding_mode == "single" and assignable_count < 2:
            raise ValueError(
                "Freezing a protocol in 'single' mode requires at least 2 assignable codes "
                "(is_assignable=True)."
            )
        if self.coding_mode == "multi" and assignable_count < 1:
            raise ValueError(
                "Freezing a protocol in 'multi' mode requires at least 1 assignable code "
                "(is_assignable=True)."
            )

    def canonical_json(self) -> str:
        """Return deterministic canonical JSON representation for cryptographic hashing."""
        payload = self.model_dump(mode="json")
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def compute_hash(self) -> str:
        """Return SHA-256 hex digest of the canonical snapshot JSON."""
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    def snapshot_hash(self) -> str:
        """Alias for compute_hash() returning the SHA-256 hex digest of canonical snapshot JSON."""
        return self.compute_hash()


class Stage0DatasetSummary(BaseModel):
    """Privacy-safe dataset metadata ONLY. Never stores raw participant text or rows."""

    model_config = ConfigDict(extra="forbid")

    filename_stem: str = Field(..., min_length=1, max_length=256)
    file_format: str = Field(..., min_length=1, max_length=32)
    total_rows: int = Field(..., ge=0)
    text_column_name: str = Field(..., min_length=1, max_length=256)
    context_column_names: list[str] = Field(default_factory=list)
    pii_stripped_locally: bool = False
    inline_pii_warnings_count: int = Field(default=0, ge=0)
    inline_pii_acknowledged: bool = False

    @field_validator("filename_stem", mode="before")
    @classmethod
    def _clean_filename_stem(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("filename_stem must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("filename_stem cannot be blank.")
        if "/" in cleaned or "\\" in cleaned:
            raise ValueError("filename_stem must not contain path separators.")
        return cleaned

    @field_validator("file_format", mode="before")
    @classmethod
    def _clean_file_format(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("file_format must be a string.")
        cleaned = value.strip().lower().lstrip(".")
        if not cleaned:
            raise ValueError("file_format cannot be blank.")
        return cleaned

    @field_validator("text_column_name", mode="before")
    @classmethod
    def _clean_text_column_name(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("text_column_name must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("text_column_name cannot be blank.")
        return cleaned

    @field_validator("context_column_names", mode="before")
    @classmethod
    def _clean_context_columns(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("context_column_names must be a list of column names.")
        deduped: list[str] = []
        seen: set[str] = set()
        for item in value:
            cleaned = str(item).strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                deduped.append(cleaned)
        return deduped


class Stage0Intake(BaseModel):
    """Stage 0 triage decisions and privacy-safe dataset summary."""

    model_config = ConfigDict(extra="forbid")

    unit_preset: UnitPreset = "short_survey_response"
    custom_unit_description: str = ""
    codesign_mode: CodesignMode = "hybrid_literature"
    pii_handling_mode: PiiHandlingMode = "pii_local_strip"
    dataset_summary: Stage0DatasetSummary | None = None
    completed_at: datetime | None = None

    @field_validator("custom_unit_description", mode="before")
    @classmethod
    def _strip_custom_unit(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip()


class DecisionLogEntry(BaseModel):
    """Structured audit entry recorded for the Methodological Appendix."""

    model_config = ConfigDict(extra="forbid")

    entry_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    timestamp_utc: datetime = Field(default_factory=utc_now)
    stage: WorkflowStageId
    category: str = Field(..., min_length=1, max_length=128)
    summary: str = Field(..., min_length=1, max_length=500)
    rationale: str = ""

    @field_validator("entry_id", "category", "summary", mode="before")
    @classmethod
    def _strip_required(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Field must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned

    @field_validator("rationale", mode="before")
    @classmethod
    def _strip_rationale(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip()


class ProtocolVersion(BaseModel):
    """Frozen, cryptographically hashed protocol version."""

    model_config = ConfigDict(extra="forbid")

    version_id: str = Field(..., min_length=1, max_length=64)
    created_at_utc: datetime = Field(default_factory=utc_now)
    note: str = ""
    snapshot: ProtocolSnapshot
    snapshot_hash: str = ""

    @field_validator("version_id", mode="before")
    @classmethod
    def _strip_version_id(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("version_id must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("version_id cannot be blank.")
        return cleaned

    @field_validator("note", mode="before")
    @classmethod
    def _strip_note(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @model_validator(mode="after")
    def _ensure_snapshot_hash(self) -> ProtocolVersion:
        expected = self.snapshot.compute_hash()
        if not self.snapshot_hash:
            self.snapshot_hash = expected
        elif self.snapshot_hash != expected:
            raise ValueError("snapshot_hash does not match canonical ProtocolSnapshot content.")
        return self


class ResearchProject(BaseModel):
    """Portable, privacy-safe research project state (never persists raw participant data)."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(default_factory=lambda: f"proj_{uuid4().hex[:12]}")
    created_at_utc: datetime = Field(default_factory=utc_now)
    updated_at_utc: datetime = Field(default_factory=utc_now)
    stage0: Stage0Intake = Field(default_factory=Stage0Intake)
    draft_snapshot: ProtocolSnapshot = Field(default_factory=ProtocolSnapshot)
    draft_dirty: bool = False
    active_version_id: str | None = None
    versions: list[ProtocolVersion] = Field(default_factory=list)
    decision_log: list[DecisionLogEntry] = Field(default_factory=list)

    @field_validator("project_id", mode="before")
    @classmethod
    def _validate_project_id(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("project_id must be a string.")
        cleaned = value.strip()
        if not cleaned or PROJECT_ID_PATTERN.fullmatch(cleaned) is None:
            raise ValueError(
                "project_id must be 1–128 characters starting with an ASCII letter or digit "
                "and containing only ASCII letters, digits, hyphens, or underscores."
            )
        return cleaned

    @model_validator(mode="after")
    def _validate_versions(self) -> ResearchProject:
        version_ids = [version.version_id for version in self.versions]
        if len(version_ids) != len(set(version_ids)):
            raise ValueError("Duplicate version_id values in project versions.")
        if self.active_version_id is not None and self.active_version_id not in set(version_ids):
            raise ValueError("active_version_id does not reference an existing ProtocolVersion.")

        active_version = self.get_active_version()
        if active_version is not None:
            self.draft_dirty = self.draft_snapshot.snapshot_hash() != active_version.snapshot_hash
        return self

    def freeze_current_draft(self, note: str = "") -> ProtocolVersion:
        """Freeze the current working draft into an immutable hashed ProtocolVersion."""
        self.draft_snapshot.validate_for_freeze()
        candidate_hash = self.draft_snapshot.snapshot_hash()
        active_version = self.get_active_version()
        if active_version is not None and active_version.snapshot_hash == candidate_hash:
            raise ValueError(
                "Working draft has no changes compared to the active frozen version."
            )

        snapshot_copy = self.draft_snapshot.model_copy(deep=True)
        existing_ids = {v.version_id for v in self.versions}
        next_num = len(self.versions) + 1
        version_id = f"v{next_num}"
        while version_id in existing_ids:
            next_num += 1
            version_id = f"v{next_num}"

        version = ProtocolVersion(
            version_id=version_id,
            note=note.strip(),
            snapshot=snapshot_copy,
            snapshot_hash=candidate_hash,
        )
        self.versions.append(version)
        self.active_version_id = version.version_id
        self.draft_dirty = False
        self.updated_at_utc = utc_now()
        return version

    def get_active_version(self) -> ProtocolVersion | None:
        if not self.active_version_id:
            return None
        return next(
            (version for version in self.versions if version.version_id == self.active_version_id),
            None,
        )
