from __future__ import annotations

import io
import tomllib
import zipfile
from pathlib import Path

import pandas as pd
import pytest
from docx import Document
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.core.config import Settings
from app.core.models import (
    CodeDefinition,
    DecisionLogEntry,
    ProtocolSnapshot,
    ProtocolVersion,
    ResearchProject,
    Stage0DatasetSummary,
    Stage0Intake,
)
from app.main import create_app
from app.services.data_io import (
    looks_like_identifier_column,
    preferred_text_column,
    read_tabular_bytes,
    to_csv_bytes,
    to_sav_bytes,
    to_xlsx_bytes,
)
from app.services.text_extract import (
    MAX_LITERATURE_FILE_BYTES,
    ExtractedDoc,
    allocate_literature_budget,
    extract_document_text,
)
from app.storage.base import (
    ProjectAccessDeniedError,
    ProjectMetadata,
    ProjectNotFoundError,
    StorageBackend,
    StorageError,
)
from app.storage.firestore_store import FirestoreStore
from app.storage.sqlite_store import SQLiteStore
from tests.test_scaffold import FakeFirestoreClient


def _make_settings(
    tmp_path: Path,
    *,
    bootstrap_invite_code: str | None = None,
    bootstrap_invite_quota: int = 5000,
    db_name: str = "m2_test.sqlite3",
) -> Settings:
    return Settings(
        _env_file=None,
        APP_VERSION="0.2.0-alpha.2",
        GIT_COMMIT_SHA="m2test",
        STORAGE_BACKEND="sqlite",
        SQLITE_DB_PATH=str(tmp_path / db_name),
        FRONTEND_DIST_DIR=str(tmp_path / "nonexistent_dist"),
        BOOTSTRAP_INVITE_CODE=bootstrap_invite_code,
        BOOTSTRAP_INVITE_QUOTA=bootstrap_invite_quota,
    )


def _make_minimal_pdf_bytes(text: str) -> bytes:
    """Create a real valid in-memory PDF containing a selectable text stream."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)

    font_dict = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font_dict)
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
    )

    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content_stream = DecodedStreamObject()
    content_stream.set_data(f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1"))
    content_ref = writer._add_object(content_stream)
    page[NameObject("/Contents")] = content_ref

    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_docx_with_table_bytes() -> bytes:
    """Create a real in-memory .docx containing both paragraphs and a multi-row codebook table."""
    doc = Document()
    doc.add_paragraph("Section 1: Theoretical Framework for Framing Analysis")

    table = doc.add_table(rows=3, cols=3)
    headers = ["Code ID", "Category Name", "Operational Definition"]
    for idx, label in enumerate(headers):
        table.rows[0].cells[idx].text = label

    rows = [
        ("ECON", "Economic Frame", "Highlights costs, jobs, or fiscal trade-offs."),
        ("ENV", "Environmental Frame", "Highlights emissions, ecosystems, or climate risk."),
    ]
    for r_idx, row_vals in enumerate(rows, start=1):
        for c_idx, val in enumerate(row_vals):
            table.rows[r_idx].cells[c_idx].text = val

    doc.add_paragraph("Section 2: Disambiguation Rules for Edge Cases")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Core Domain Models & ProtocolSnapshot v2 Validation
# ---------------------------------------------------------------------------


def test_code_definition_id_trimming_and_forbidden_character_rejection() -> None:
    valid = CodeDefinition(
        code_id="  ECON_1  ",
        name="  Economic Impact  ",
        definition="  Mentions financial costs.  ",
        examples="  'This will raise household utility bills.'  ",
    )
    assert valid.code_id == "ECON_1"
    assert valid.name == "Economic Impact"
    assert valid.definition == "Mentions financial costs."
    assert valid.examples == "'This will raise household utility bills.'"
    assert valid.is_assignable is True

    for bad_id in ["", "   ", "A,1", "A;1", "A1\nB1", "A1\r", "A\t1", "X" * 65]:
        with pytest.raises(ValidationError):
            CodeDefinition(code_id=bad_id, name="Valid Name")

    with pytest.raises(ValidationError):
        CodeDefinition(code_id="VALID", name="   ")


def test_protocol_snapshot_single_multi_hierarchy_and_allow_empty_multicode() -> None:
    c1 = CodeDefinition(code_id="A", name="Alpha")
    c2 = CodeDefinition(code_id="B", name="Beta")

    # Default single mode automatically sets allow_empty_multicode=False
    single = ProtocolSnapshot(project_name="Single Study", coding_mode="single", codes=[c1, c2])
    assert single.coding_mode == "single"
    assert single.allow_empty_multicode is False

    # Explicit allow_empty_multicode=True in single mode is rejected
    with pytest.raises(ValidationError, match="allow_empty_multicode"):
        ProtocolSnapshot(
            project_name="Invalid Single",
            coding_mode="single",
            allow_empty_multicode=True,
            codes=[c1, c2],
        )

    # Multi mode defaults to allow_empty_multicode=True and also accepts False
    multi_default = ProtocolSnapshot(project_name="Multi Study", coding_mode="multi", codes=[c1])
    assert multi_default.allow_empty_multicode is True

    multi_non_empty = ProtocolSnapshot(
        project_name="Multi Strict",
        coding_mode="multi",
        allow_empty_multicode=False,
        codes=[c1],
    )
    assert multi_non_empty.allow_empty_multicode is False

    # Duplicate code_id rejected
    with pytest.raises(ValidationError, match="Duplicate code_id"):
        ProtocolSnapshot(
            project_name="Dup Study",
            codes=[CodeDefinition(code_id="A", name="One"), CodeDefinition(code_id="A", name="Two")],
        )

    # parent_id rejected when allow_hierarchy=False
    with pytest.raises(ValidationError, match="allow_hierarchy is False"):
        ProtocolSnapshot(
            project_name="Flat Study",
            allow_hierarchy=False,
            codes=[
                CodeDefinition(code_id="P", name="Parent"),
                CodeDefinition(code_id="C", name="Child", parent_id="P"),
            ],
        )

    # Valid hierarchy with non-assignable grouping header and assignable children
    hierarchical = ProtocolSnapshot(
        project_name="Tree Study",
        coding_mode="single",
        allow_hierarchy=True,
        codes=[
            CodeDefinition(code_id="GRP_1", name="Group Header", is_assignable=False),
            CodeDefinition(code_id="C1", name="Child 1", parent_id="GRP_1", is_assignable=True),
            CodeDefinition(code_id="C2", name="Child 2", parent_id="GRP_1", is_assignable=True),
        ],
    )
    assert len(hierarchical.codes) == 3
    assert [c.code_id for c in hierarchical.assignable_codes] == ["C1", "C2"]


def test_protocol_snapshot_rejects_missing_parent_self_cycle_and_multinode_cycles() -> None:
    # Missing parent
    with pytest.raises(ValidationError, match="does not exist"):
        ProtocolSnapshot(
            project_name="Missing Parent",
            allow_hierarchy=True,
            codes=[CodeDefinition(code_id="A", name="Alpha", parent_id="NONEXISTENT")],
        )

    # Self-cycle: A -> A
    with pytest.raises(ValidationError, match="own parent"):
        ProtocolSnapshot(
            project_name="Self Cycle",
            allow_hierarchy=True,
            codes=[CodeDefinition(code_id="A", name="Alpha", parent_id="A")],
        )

    # 2-node cycle: A -> B -> A
    with pytest.raises(ValidationError, match="cycle"):
        ProtocolSnapshot(
            project_name="Two Node Cycle",
            allow_hierarchy=True,
            codes=[
                CodeDefinition(code_id="A", name="Alpha", parent_id="B"),
                CodeDefinition(code_id="B", name="Beta", parent_id="A"),
            ],
        )

    # 3-node cycle: A -> B -> C -> A
    with pytest.raises(ValidationError, match="cycle"):
        ProtocolSnapshot(
            project_name="Three Node Cycle",
            allow_hierarchy=True,
            codes=[
                CodeDefinition(code_id="A", name="Alpha", parent_id="B"),
                CodeDefinition(code_id="B", name="Beta", parent_id="C"),
                CodeDefinition(code_id="C", name="Gamma", parent_id="A"),
            ],
        )


def test_protocol_freezing_assignable_counts_hash_and_cognitive_load_warning() -> None:
    # Empty draft allowed in ResearchProject during Stage 0/1 setup
    project = ResearchProject()
    assert project.draft_snapshot.codes == []

    # Freezing empty draft in single mode fails (needs >= 2 assignable codes)
    with pytest.raises(ValueError, match="at least 2 assignable codes"):
        project.freeze_current_draft("Too early")

    # 1 assignable + 2 grouping-only headers still fails in single mode
    project.draft_snapshot = ProtocolSnapshot(
        project_name="Hierarchy Freeze Test",
        coding_mode="single",
        allow_hierarchy=True,
        codes=[
            CodeDefinition(code_id="G1", name="Group 1", is_assignable=False),
            CodeDefinition(code_id="G2", name="Group 2", is_assignable=False),
            CodeDefinition(code_id="C1", name="Child 1", parent_id="G1", is_assignable=True),
        ],
    )
    with pytest.raises(ValueError, match="at least 2 assignable codes"):
        project.freeze_current_draft("Still only 1 assignable")

    # Adding second assignable child lets single-mode freeze succeed
    project.draft_snapshot = project.draft_snapshot.model_copy(
        update={
            "codes": [
                *project.draft_snapshot.codes,
                CodeDefinition(code_id="C2", name="Child 2", parent_id="G2", is_assignable=True),
            ]
        }
    )
    v1 = project.freeze_current_draft("Initial calibration protocol")
    assert v1.version_id == "v1"
    assert project.active_version_id == "v1"
    assert project.draft_dirty is False
    assert len(v1.snapshot_hash) == 64
    assert v1.snapshot_hash == v1.snapshot.compute_hash()

    # Deterministic hash across equivalent snapshot instances
    identical = ProtocolSnapshot.model_validate(v1.snapshot.model_dump())
    assert identical.compute_hash() == v1.snapshot_hash

    # Tampered snapshot_hash is rejected by ProtocolVersion
    with pytest.raises(ValidationError, match="snapshot_hash"):
        ProtocolVersion(
            version_id="v_bad",
            snapshot=v1.snapshot,
            snapshot_hash="0" * 64,
        )

    # Multi mode requires >= 1 assignable code
    multi_proj = ResearchProject(
        draft_snapshot=ProtocolSnapshot(
            project_name="Multi Project",
            coding_mode="multi",
            allow_hierarchy=True,
            codes=[CodeDefinition(code_id="G1", name="Header", is_assignable=False)],
        )
    )
    with pytest.raises(ValueError, match="at least 1 assignable code"):
        multi_proj.freeze_current_draft("No assignable codes")

    multi_proj.draft_snapshot = ProtocolSnapshot(
        project_name="Multi Project",
        coding_mode="multi",
        codes=[CodeDefinition(code_id="M1", name="Theme 1", is_assignable=True)],
    )
    mv1 = multi_proj.freeze_current_draft("Valid single-code multi")
    assert mv1.version_id == "v1"

    # Cognitive load warning: None at 35 assignable codes (even with extra non-assignable headers)
    codes_35 = [
        CodeDefinition(code_id=f"C{i}", name=f"Code {i}", is_assignable=True)
        for i in range(1, 36)
    ] + [
        CodeDefinition(code_id=f"H{i}", name=f"Header {i}", is_assignable=False)
        for i in range(1, 6)
    ]
    snap_35 = ProtocolSnapshot(project_name="Boundary 35", allow_hierarchy=True, codes=codes_35)
    assert snap_35.cognitive_load_warning is None

    # Cognitive load warning triggers at 36 assignable codes citing O'Connor & Joffe (2020)
    codes_36 = [*codes_35, CodeDefinition(code_id="C36", name="Code 36", is_assignable=True)]
    snap_36 = ProtocolSnapshot(project_name="Over 35", allow_hierarchy=True, codes=codes_36)
    assert snap_36.cognitive_load_warning is not None
    assert "O'Connor & Joffe (2020)" in snap_36.cognitive_load_warning or "O'Connor & Joffe, 2020" in snap_36.cognitive_load_warning


def test_flat_codebook_rejects_non_assignable_and_server_enforces_draft_dirty_and_duplicate_freeze(
    tmp_path: Path,
) -> None:
    # 1. Flat codebook rejects is_assignable=False
    with pytest.raises(ValidationError, match="Non-assignable grouping codes require allow_hierarchy=True"):
        ProtocolSnapshot(
            project_name="Flat With Header",
            allow_hierarchy=False,
            codes=[
                CodeDefinition(code_id="H1", name="Group Header", is_assignable=False),
                CodeDefinition(code_id="A1", name="Alpha", is_assignable=True),
            ],
        )

    # 2. freeze_current_draft rejects freezing an unchanged duplicate snapshot
    project = ResearchProject(
        draft_snapshot=ProtocolSnapshot(
            project_name="Freeze Dedup Study",
            coding_mode="single",
            codes=[
                CodeDefinition(code_id="A", name="Alpha"),
                CodeDefinition(code_id="B", name="Beta"),
            ],
        )
    )
    v1 = project.freeze_current_draft("Initial freeze")
    assert v1.version_id == "v1"
    assert project.draft_dirty is False
    with pytest.raises(ValueError, match="Working draft has no changes"):
        project.freeze_current_draft("Duplicate freeze")

    # 3. PUT /api/projects/{id} recomputes draft_dirty server-side even if client passes draft_dirty=False
    settings = _make_settings(tmp_path, db_name="draft_dirty.sqlite3")
    store = SQLiteStore(db_path=settings.SQLITE_DB_PATH)
    app = create_app(settings=settings, store=store)

    with TestClient(app) as client:
        store.create_invite(code="DIRTY-TESTER", row_quota=200)
        headers = {"X-Invite-Code": "DIRTY-TESTER"}

        initial_snapshot = {
            "project_name": "Dirty Tracking Study",
            "coding_mode": "single",
            "allow_empty_multicode": False,
            "allow_hierarchy": False,
            "codes": [
                {"code_id": "A", "name": "Alpha"},
                {"code_id": "B", "name": "Beta"},
            ],
        }
        create_resp = client.post(
            "/api/projects",
            headers=headers,
            json={"project_name": "Dirty Tracking Study", "draft_snapshot": initial_snapshot},
        )
        assert create_resp.status_code == 201
        project_id = create_resp.json()["project_id"]

        # Freeze v1
        freeze_resp = client.put(
            f"/api/projects/{project_id}",
            headers=headers,
            json={"freeze_note": "Freeze v1"},
        )
        assert freeze_resp.status_code == 200
        assert freeze_resp.json()["active_version_id"] == "v1"
        assert freeze_resp.json()["draft_dirty"] is False

        # Re-freezing unchanged draft returns 422
        dup_freeze = client.put(
            f"/api/projects/{project_id}",
            headers=headers,
            json={"freeze_note": "Unchanged duplicate"},
        )
        assert dup_freeze.status_code == 422

        # Modify draft while falsely sending draft_dirty=False -> server forces draft_dirty=True
        modified_snapshot = {
            **initial_snapshot,
            "codes": [
                {"code_id": "A", "name": "Alpha Revised"},
                {"code_id": "B", "name": "Beta"},
            ],
        }
        edit_resp = client.put(
            f"/api/projects/{project_id}",
            headers=headers,
            json={"draft_snapshot": modified_snapshot, "draft_dirty": False},
        )
        assert edit_resp.status_code == 200
        assert edit_resp.json()["draft_dirty"] is True

        # Reverting draft to match v1 recomputes draft_dirty=False
        revert_resp = client.put(
            f"/api/projects/{project_id}",
            headers=headers,
            json={"draft_snapshot": initial_snapshot, "draft_dirty": True},
        )
        assert revert_resp.status_code == 200
        assert revert_resp.json()["draft_dirty"] is False


# ---------------------------------------------------------------------------
# 2. Table-Aware Literature Extraction & Fair Multi-File Budgeting
# ---------------------------------------------------------------------------


def test_text_extract_docx_with_tables_pdf_txt_md_and_limits() -> None:
    docx_bytes = _make_docx_with_table_bytes()
    docx_doc = extract_document_text("codebook_paper.docx", docx_bytes)
    assert docx_doc.file_format == "docx"
    assert docx_doc.tables_extracted == 1
    assert "Section 1: Theoretical Framework" in docx_doc.text
    assert "| Code ID | Category Name | Operational Definition |" in docx_doc.text
    assert "| ECON | Economic Frame | Highlights costs, jobs, or fiscal trade-offs. |" in docx_doc.text
    assert "| ENV | Environmental Frame | Highlights emissions, ecosystems, or climate risk. |" in docx_doc.text
    # Confirm document order: Section 1 appears before table, Section 2 appears after table
    assert docx_doc.text.index("Section 1") < docx_doc.text.index("ECON") < docx_doc.text.index("Section 2")

    txt_doc = extract_document_text("notes.txt", b"Line 1\r\nLine 2")
    assert txt_doc.text == "Line 1\nLine 2"
    assert txt_doc.tables_extracted == 0

    md_doc = extract_document_text("guide.md", b"# Heading\n\nDefinition text.")
    assert md_doc.file_format == "md"
    assert "Definition text." in md_doc.text

    pdf_bytes = _make_minimal_pdf_bytes("Deductive coding anchor guideline")
    pdf_doc = extract_document_text("paper.pdf", pdf_bytes)
    assert pdf_doc.file_format == "pdf"
    assert "Deductive coding anchor guideline" in pdf_doc.text

    with pytest.raises(ValueError, match="Unsupported literature file format"):
        extract_document_text("malicious.exe", b"MZ...")

    with pytest.raises(ValueError, match="15 MB"):
        extract_document_text("huge.txt", b"a" * (MAX_LITERATURE_FILE_BYTES + 1))


def test_text_extract_malformed_docx_xml_merged_table_cells_and_text_encodings(
    tmp_path: Path,
) -> None:
    # 1. Malformed XML inside a ZIP with valid [Content_Types].xml and rels -> ValueError & HTTP 400 (not 500)
    malformed_buf = io.BytesIO()
    with zipfile.ZipFile(malformed_buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/>'
            "</Relationships>",
        )
        zf.writestr("word/document.xml", "<w:document><w:body><unclosed_tag>")
    malformed_docx_bytes = malformed_buf.getvalue()

    with pytest.raises(ValueError, match="Could not parse DOCX document"):
        extract_document_text("corrupt.docx", malformed_docx_bytes)

    settings = _make_settings(tmp_path, db_name="malformed_docx.sqlite3")
    store = SQLiteStore(db_path=settings.SQLITE_DB_PATH)
    app = create_app(settings=settings, store=store)
    with TestClient(app) as client:
        store.create_invite(code="PARSE-TESTER", row_quota=100)
        resp = client.post(
            "/api/files/extract-literature",
            headers={"X-Invite-Code": "PARSE-TESTER"},
            files=[
                (
                    "files",
                    (
                        "corrupt.docx",
                        malformed_docx_bytes,
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ),
                )
            ],
        )
        assert resp.status_code == 400
        assert "Could not parse DOCX document" in resp.json()["detail"]

        # Corrupt PDF also returns HTTP 400 (not 500)
        bad_pdf_resp = client.post(
            "/api/files/extract-literature",
            headers={"X-Invite-Code": "PARSE-TESTER"},
            files=[("files", ("corrupt.pdf", b"%PDF-1.4\n<<broken>>", "application/pdf"))],
        )
        assert bad_pdf_resp.status_code == 400
        assert "Could not parse PDF document" in bad_pdf_resp.json()["detail"]

    # 2. Horizontally merged cells in a .docx table are deduplicated cleanly
    merged_doc = Document()
    table = merged_doc.add_table(rows=2, cols=3)
    merged_header = table.rows[0].cells[0].merge(table.rows[0].cells[2])
    merged_header.text = "Merged Codebook Banner"
    table.rows[1].cells[0].text = "C1"
    table.rows[1].cells[1].text = "Policy Support"
    table.rows[1].cells[2].text = "Explicit endorsement."
    merged_buf = io.BytesIO()
    merged_doc.save(merged_buf)

    extracted_merged = extract_document_text("merged_table.docx", merged_buf.getvalue())
    assert extracted_merged.tables_extracted == 1
    assert extracted_merged.text.count("Merged Codebook Banner") == 1
    assert "| C1 | Policy Support | Explicit endorsement. |" in extracted_merged.text

    # 3. UTF-8 BOM, UTF-16, and binary junk decoding for .txt / .md
    utf8_bom_doc = extract_document_text("bom_utf8.txt", b"\xef\xbb\xbfClean UTF-8 text")
    assert utf8_bom_doc.text == "Clean UTF-8 text"
    assert "\ufeff" not in utf8_bom_doc.text

    utf16_bytes = "UTF-16 literature notes".encode("utf-16")
    utf16_doc = extract_document_text("notes_utf16.txt", utf16_bytes)
    assert utf16_doc.text == "UTF-16 literature notes"
    assert "\ufeff" not in utf16_doc.text

    with pytest.raises(ValueError, match="File appears to be binary or unreadable text"):
        extract_document_text("junk.txt", b"\x80\x81\x82\xff")


def test_allocate_literature_budget_water_filling_fairness() -> None:
    # Paper 1 is huge; Papers 2 & 3 are smaller -> Paper 1 MUST NOT starve Papers 2 & 3
    docs = [
        ExtractedDoc(filename="paper1_huge.pdf", text="A" * 50_000, original_chars=50_000, file_format="pdf"),
        ExtractedDoc(filename="paper2_short.docx", text="B" * 4_000, original_chars=4_000, tables_extracted=2, file_format="docx"),
        ExtractedDoc(filename="paper3_short.md", text="C" * 6_000, original_chars=6_000, file_format="md"),
    ]
    budgeted = allocate_literature_budget(docs, total_char_budget=20_000)

    assert budgeted[1].included_chars == 4_000
    assert budgeted[1].was_truncated is False
    assert budgeted[1].tables_extracted == 2

    assert budgeted[2].included_chars == 6_000
    assert budgeted[2].was_truncated is False

    # Unused chars from Papers 2 & 3 redistributed cleanly to Paper 1
    assert budgeted[0].included_chars == 10_000
    assert budgeted[0].was_truncated is True
    assert sum(doc.included_chars for doc in budgeted) == 20_000

    # When all 3 exceed equal share, each receives equal share (no starvation)
    large_docs = [
        ExtractedDoc(filename="p1.txt", text="X" * 40_000, original_chars=40_000, file_format="txt"),
        ExtractedDoc(filename="p2.txt", text="Y" * 30_000, original_chars=30_000, file_format="txt"),
        ExtractedDoc(filename="p3.txt", text="Z" * 20_000, original_chars=20_000, file_format="txt"),
    ]
    equal_budgeted = allocate_literature_budget(large_docs, total_char_budget=30_000)
    assert [d.included_chars for d in equal_budgeted] == [10_000, 10_000, 10_000]
    assert all(d.was_truncated is True for d in equal_budgeted)


# ---------------------------------------------------------------------------
# 3. Tabular I/O (.csv, .xlsx, .sav), SPSS Name Mapping & Column Heuristics
# ---------------------------------------------------------------------------


def test_data_io_csv_xlsx_sav_roundtrips_and_spss_mapping() -> None:
    df = pd.DataFrame(
        {
            "1st Question (Open)!": ["Support clean transit.", "Concerned about local taxes."],
            "AND": [1, 2],
            "Cohort Group": ["North", "South"],
            "cohort group": ["Wave1", "Wave2"],
        }
    )

    # CSV roundtrip
    csv_bytes = to_csv_bytes(df)
    csv_df = read_tabular_bytes("survey.csv", csv_bytes)
    assert list(csv_df.columns) == list(df.columns)
    assert len(csv_df) == 2
    assert csv_df.loc[0, "1st Question (Open)!"] == "Support clean transit."

    # XLSX roundtrip
    xlsx_bytes = to_xlsx_bytes(df)
    xlsx_df = read_tabular_bytes("survey.xlsx", xlsx_bytes)
    assert list(xlsx_df.columns) == list(df.columns)
    assert xlsx_df.loc[1, "1st Question (Open)!"] == "Concerned about local taxes."

    # SAV roundtrip + safe SPSS variable-name mapping
    sav_bytes, mapping = to_sav_bytes(df)
    assert mapping["1st Question (Open)!"].startswith("v_")
    assert mapping["AND"] == "v_AND"  # Reserved SPSS keyword safely prefixed
    # Case-insensitive duplicate disambiguated
    assert mapping["Cohort Group"].lower() != mapping["cohort group"].lower()

    sav_df = read_tabular_bytes("survey.sav", sav_bytes)
    assert len(sav_df) == 2
    assert set(sav_df.columns) == set(mapping.values())
    assert sav_df.loc[0, mapping["1st Question (Open)!"]] == "Support clean transit."


def test_to_sav_bytes_handles_reserved_leading_symbols_and_non_ascii_columns() -> None:
    tricky_df = pd.DataFrame(
        {
            "# of visits": [3, 5],
            "$budget": [120.5, 250.0],
            "é": ["First excerpt", "Second excerpt"],
            "ü": ["Extra A", "Extra B"],
        }
    )
    sav_bytes, mapping = to_sav_bytes(tricky_df)
    assert len(mapping) == 4
    assert len({name.lower() for name in mapping.values()}) == 4
    for spss_name in mapping.values():
        assert spss_name[0].isalpha() or spss_name[0] == "@"
        assert not spss_name.startswith("#")
        assert not spss_name.startswith("$")
    assert mapping["é"] == "VAR_1"
    assert mapping["ü"] == "VAR_2"

    roundtripped = read_tabular_bytes("tricky.sav", sav_bytes)
    assert len(roundtripped) == 2
    assert set(roundtripped.columns) == set(mapping.values())
    assert roundtripped.loc[0, mapping["é"]] == "First excerpt"


def test_data_io_identifier_and_preferred_text_column_detection() -> None:
    for id_col in [
        "full_name",
        "firstName",
        "email",
        "email_address",
        "student_id",
        "participant_id",
        "phone_number",
        "ip_address",
        "dob",
        "ssn",
        "username",
    ]:
        assert looks_like_identifier_column(id_col) is True, f"Expected identifier flag on {id_col}"

    for safe_col in [
        "response_text",
        "open_ended_comment",
        "description",
        "country",
        "wave",
        "project_name",
        "topic",
    ]:
        assert looks_like_identifier_column(safe_col) is False, f"Unexpected identifier flag on {safe_col}"

    cols = ["student_id", "full_name", "wave", "response_text", "country"]
    assert preferred_text_column(cols) == "response_text"
    assert preferred_text_column(["email", "notes_short", "open_ended"]) == "open_ended"


# ---------------------------------------------------------------------------
# 4. Storage Parity (`update_project`) & Bootstrap Invite Seeding
# ---------------------------------------------------------------------------


def test_update_project_parity_sqlite_and_mocked_firestore(tmp_path: Path) -> None:
    assert issubclass(ProjectNotFoundError, StorageError)
    assert issubclass(ProjectNotFoundError, KeyError)
    assert StorageBackend is not None

    sqlite_store = SQLiteStore(db_path=tmp_path / "parity.sqlite3")
    sqlite_store.initialize()
    firestore_store = FirestoreStore(client=FakeFirestoreClient())

    try:
        for store in (sqlite_store, firestore_store):
            # Missing project raises ProjectNotFoundError (StorageError + KeyError)
            missing = ProjectMetadata(
                project_id="does-not-exist",
                title="Missing",
                owner_invite_code="TESTER-A",
            )
            with pytest.raises(ProjectNotFoundError) as exc_info:
                store.update_project(missing, owner_invite_code="TESTER-A")
            assert isinstance(exc_info.value, KeyError)
            assert isinstance(exc_info.value, StorageError)

            # Create project owned by TESTER-A
            initial = ProjectMetadata(
                project_id="proj-alpha",
                title="Initial Title",
                owner_invite_code="TESTER-A",
                current_stage=0,
                project_data={"stage": 0},
            )
            created = store.create_project(initial)

            # Owner-filtered read blocks TESTER-B and allows TESTER-A
            assert store.get_project("proj-alpha", owner_invite_code="TESTER-B") is None
            assert store.get_project("proj-alpha", owner_invite_code="TESTER-A") is not None

            # TESTER-B cannot overwrite TESTER-A's project
            hijack = created.model_copy(
                update={"title": "Hijacked Title", "owner_invite_code": "TESTER-B"}
            )
            with pytest.raises(ProjectAccessDeniedError):
                store.update_project(hijack, owner_invite_code="TESTER-B")

            # Also rejected if payload keeps owner A but caller claims owner B
            with pytest.raises(ProjectAccessDeniedError):
                store.update_project(
                    created.model_copy(update={"title": "Cross-owner attempt"}),
                    owner_invite_code="TESTER-B",
                )

            # TESTER-A can cleanly update their own project
            updated = store.update_project(
                created.model_copy(
                    update={
                        "title": "Updated Study Title",
                        "current_stage": 1,
                        "protocol_version": "v1",
                        "project_data": {"stage": 1, "verified": True},
                    }
                ),
                owner_invite_code="TESTER-A",
            )
            assert updated.title == "Updated Study Title"
            assert updated.current_stage == 1
            assert updated.protocol_version == "v1"
            assert updated.project_data == {"stage": 1, "verified": True}
            assert updated.created_at == created.created_at
            assert updated.owner_invite_code == "TESTER-A"
    finally:
        sqlite_store.close()


def test_bootstrap_invite_code_idempotent_seeding(tmp_path: Path) -> None:
    # Disabled by default when unset
    settings_disabled = _make_settings(tmp_path, db_name="no_bootstrap.sqlite3")
    app_disabled = create_app(settings=settings_disabled)
    with TestClient(app_disabled) as client:
        resp = client.post("/api/auth/verify-invite", json={"invite_code": "LOCAL-DEV-2026"})
        assert resp.status_code == 401

    # Enabled when BOOTSTRAP_INVITE_CODE is configured
    settings_enabled = _make_settings(
        tmp_path,
        bootstrap_invite_code="LOCAL-DEV-2026",
        bootstrap_invite_quota=7500,
        db_name="bootstrap.sqlite3",
    )
    app1 = create_app(settings=settings_enabled)
    with TestClient(app1) as client:
        ok = client.post("/api/auth/verify-invite", json={"invite_code": "LOCAL-DEV-2026"})
        assert ok.status_code == 200
        assert ok.json()["row_quota"] == 7500
        assert ok.json()["remaining_rows"] == 7500
        app1.state.store.consume_quota("LOCAL-DEV-2026", 100)

    # Restarting a second time on the same DB is idempotent and keeps quota usage intact
    app2 = create_app(settings=settings_enabled)
    with TestClient(app2) as client:
        ok2 = client.post("/api/auth/verify-invite", json={"invite_code": "LOCAL-DEV-2026"})
        assert ok2.status_code == 200
        assert ok2.json()["rows_used"] == 100
        assert ok2.json()["remaining_rows"] == 7400


# ---------------------------------------------------------------------------
# 5. Authenticated Project & File APIs + Owner Isolation & Privacy Rejection
# ---------------------------------------------------------------------------


def test_projects_api_auth_owner_isolation_and_raw_row_rejection(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, db_name="projects_api.sqlite3")
    store = SQLiteStore(db_path=settings.SQLITE_DB_PATH)
    app = create_app(settings=settings, store=store)

    with TestClient(app) as client:
        store.create_invite(code="TESTER-A", row_quota=500, label="Tester A")
        store.create_invite(code="TESTER-B", row_quota=500, label="Tester B")
        store.create_invite(code="INACTIVE-X", row_quota=500, is_active=False)

        # Unauthenticated / invalid / inactive requests -> 401
        assert client.get("/api/projects").status_code == 401
        assert client.get("/api/projects", headers={"X-Invite-Code": "UNKNOWN-99"}).status_code == 401
        assert client.get("/api/projects", headers={"X-Invite-Code": "INACTIVE-X"}).status_code == 401
        assert client.post("/api/projects", json={}).status_code == 401

        # Raw participant rows are rejected at schema boundary (422)
        smuggle_top_level = client.post(
            "/api/projects",
            headers={"X-Invite-Code": "TESTER-A"},
            json={
                "project_name": "Leaking Attempt",
                "rows": [{"case_id": "CASE_0001", "text": "Sensitive participant quote"}],
            },
        )
        assert smuggle_top_level.status_code == 422

        smuggle_nested = client.post(
            "/api/projects",
            headers={"X-Invite-Code": "TESTER-A"},
            json={
                "project_name": "Nested Leak Attempt",
                "stage0": {
                    "unit_preset": "short_survey_response",
                    "codesign_mode": "hybrid_literature",
                    "pii_handling_mode": "pii_local_strip",
                    "dataset_summary": {
                        "filename_stem": "survey",
                        "file_format": "csv",
                        "total_rows": 10,
                        "text_column_name": "response",
                        "raw_rows": ["Alice said..."],
                    },
                },
            },
        )
        assert smuggle_nested.status_code == 422

        # Tester A creates a valid privacy-safe Stage 0 project
        stage0 = Stage0Intake(
            unit_preset="short_survey_response",
            codesign_mode="hybrid_literature",
            pii_handling_mode="pii_local_strip",
            dataset_summary=Stage0DatasetSummary(
                filename_stem="climate_survey",
                file_format="csv",
                total_rows=120,
                text_column_name="response_text",
                context_column_names=["wave"],
                pii_stripped_locally=True,
                inline_pii_warnings_count=2,
                inline_pii_acknowledged=True,
            ),
        )
        create_resp = client.post(
            "/api/projects",
            headers={"X-Invite-Code": "TESTER-A"},
            json={
                "project_name": "Climate Framing Study",
                "current_stage": 1,
                "stage0": stage0.model_dump(mode="json"),
                "decision_log": [
                    DecisionLogEntry(
                        stage="stage0",
                        category="pii_routing",
                        summary="Stripped identifiers locally in browser.",
                        rationale="Survey originally included email and student_id columns.",
                    ).model_dump(mode="json")
                ],
            },
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        project_id = created["project_id"]
        assert created["title"] == "Climate Framing Study"
        assert created["current_stage"] == 1
        assert created["stage0"]["dataset_summary"]["pii_stripped_locally"] is True

        # Tester A lists and fetches their project
        list_a = client.get("/api/projects", headers={"X-Invite-Code": "TESTER-A"})
        assert list_a.status_code == 200
        assert [p["project_id"] for p in list_a.json()["projects"]] == [project_id]

        get_a = client.get(f"/api/projects/{project_id}", headers={"X-Invite-Code": "TESTER-A"})
        assert get_a.status_code == 200
        assert get_a.json()["project_id"] == project_id

        # Tester B CANNOT list, read, or update Tester A's project
        list_b = client.get("/api/projects", headers={"X-Invite-Code": "TESTER-B"})
        assert list_b.status_code == 200
        assert list_b.json()["projects"] == []

        get_b = client.get(f"/api/projects/{project_id}", headers={"X-Invite-Code": "TESTER-B"})
        assert get_b.status_code in {403, 404}

        put_b = client.put(
            f"/api/projects/{project_id}",
            headers={"X-Invite-Code": "TESTER-B"},
            json={"current_stage": 3},
        )
        assert put_b.status_code in {403, 404}

        # Tester A updates their project cleanly
        put_a = client.put(
            f"/api/projects/{project_id}",
            headers={"X-Invite-Code": "TESTER-A"},
            json={
                "current_stage": 1,
                "draft_snapshot": {
                    "project_name": "Climate Framing Study (Revised)",
                    "coding_mode": "single",
                    "allow_empty_multicode": False,
                    "allow_hierarchy": False,
                    "codes": [
                        {"code_id": "ECON", "name": "Economic"},
                        {"code_id": "ENV", "name": "Environmental"},
                    ],
                },
            },
        )
        assert put_a.status_code == 200
        assert put_a.json()["title"] == "Climate Framing Study (Revised)"
        assert len(put_a.json()["draft_snapshot"]["codes"]) == 2


def test_files_api_literature_extraction_and_tabular_inspection(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, db_name="files_api.sqlite3")
    store = SQLiteStore(db_path=settings.SQLITE_DB_PATH)
    app = create_app(settings=settings, store=store)

    with TestClient(app) as client:
        store.create_invite(code="FILES-TESTER", row_quota=500)

        # Unauthenticated calls fail with 401
        docx_bytes = _make_docx_with_table_bytes()
        assert (
            client.post(
                "/api/files/extract-literature",
                files=[("files", ("paper.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/files/inspect-tabular",
                files={"file": ("data.csv", b"response\nHello", "text/csv")},
            ).status_code
            == 401
        )

        # Authenticated multi-file literature extraction with .docx table + large .txt
        lit_resp = client.post(
            "/api/files/extract-literature",
            headers={"X-Invite-Code": "FILES-TESTER"},
            data={"total_char_budget": "2000"},
            files=[
                ("files", ("large_paper.txt", ("L" * 5000).encode("utf-8"), "text/plain")),
                ("files", ("codebook.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
            ],
        )
        assert lit_resp.status_code == 200
        lit_body = lit_resp.json()
        assert lit_body["persisted"] is False
        assert lit_body["total_included_chars"] <= 2000
        assert len(lit_body["documents"]) == 2
        docx_meta = next(d for d in lit_body["documents"] if d["filename"] == "codebook.docx")
        large_meta = next(d for d in lit_body["documents"] if d["filename"] == "large_paper.txt")
        assert docx_meta["tables_extracted"] == 1
        assert docx_meta["was_truncated"] is False
        assert "Economic Frame" in docx_meta["included_text"]
        assert large_meta["was_truncated"] is True

        # Reject > 10 literature files
        too_many = [("files", (f"f{i}.txt", b"hello", "text/plain")) for i in range(11)]
        assert (
            client.post(
                "/api/files/extract-literature",
                headers={"X-Invite-Code": "FILES-TESTER"},
                files=too_many,
            ).status_code
            == 400
        )

        # Authenticated tabular inspection across .csv and .sav without saving raw rows
        sample_df = pd.DataFrame(
            {
                "email": [f"user{i}@example.org" for i in range(7)],
                "cohort": ["A", "B", "A", "B", "A", "B", "A"],
                "response_text": [f"Respondent excerpt number {i}" for i in range(7)],
            }
        )
        csv_resp = client.post(
            "/api/files/inspect-tabular",
            headers={"X-Invite-Code": "FILES-TESTER"},
            files={"file": ("pilot_data.csv", to_csv_bytes(sample_df), "text/csv")},
        )
        assert csv_resp.status_code == 200
        csv_body = csv_resp.json()
        assert csv_body["filename_stem"] == "pilot_data"
        assert csv_body["file_format"] == "csv"
        assert csv_body["total_rows"] == 7
        assert csv_body["recommended_text_column"] == "response_text"
        assert "email" in csv_body["identifier_warning_columns"]
        assert len(csv_body["preview_rows"]) == 5
        assert csv_body["persisted"] is False

        sav_bytes, _ = to_sav_bytes(sample_df)
        sav_resp = client.post(
            "/api/files/inspect-tabular",
            headers={"X-Invite-Code": "FILES-TESTER"},
            files={"file": ("pilot_data.sav", sav_bytes, "application/octet-stream")},
        )
        assert sav_resp.status_code == 200
        assert sav_resp.json()["file_format"] == "sav"
        assert sav_resp.json()["total_rows"] == 7
        assert sav_resp.json()["persisted"] is False

        # Confirm zero projects or raw rows were written to storage by file endpoints
        assert store.list_projects() == []


def test_milestone2_dependencies_consistent_between_requirements_and_pyproject() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    requirements_lines = {
        line.strip()
        for line in (backend_dir / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    pyproject = tomllib.loads((backend_dir / "pyproject.toml").read_text(encoding="utf-8"))
    project_deps = set(pyproject["project"]["dependencies"])
    assert requirements_lines == project_deps
    for pkg in ("pypdf", "python-docx", "pandas", "openpyxl", "pyreadstat", "python-multipart"):
        assert any(dep.startswith(f"{pkg}>=") for dep in requirements_lines)
