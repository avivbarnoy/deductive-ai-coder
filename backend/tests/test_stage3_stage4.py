from __future__ import annotations

import hashlib
import io
import json
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd
import pyreadstat
from docx import Document
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.models import (
    CodeDefinition,
    CoDesignOption,
    CoDesignQuestionCard,
    ProposedProtocolPatch,
    ProtocolSnapshot,
    ResearchProject,
)
from app.main import create_app
from app.services.gemini_client import (
    CoDesignTurnResult,
    CodingCallResult,
    GroundingAttribution,
    LiteratureDiscoveryResult,
    LiteratureSuggestionItem,
)
from app.services.prompts import codesign_prompt_template_hash
from app.services.report_docx import APPROVED_METHODOLOGY_REFERENCES
from app.storage.sqlite_store import SQLiteStore


class _Stage3Stage4FakeGemini:
    is_configured = True

    def __init__(self) -> None:
        self.code_call_count = 0

    def suggest_literature_sources(
        self,
        research_topic: str,
        study_context: str = "",
        unit_of_analysis: str = "",
        model_override: str | None = None,
    ) -> LiteratureDiscoveryResult:
        return LiteratureDiscoveryResult(
            suggestions=[
                LiteratureSuggestionItem(
                    apa_citation=APPROVED_METHODOLOGY_REFERENCES["riffe_2024"],
                    title="Analyzing Media Messages",
                    url="https://doi.org/10.4324/9781003288428",
                    relevance_note="Standard content analysis handbook.",
                )
            ],
            search_queries=["deductive framing codebook"],
            grounding_attributions=[
                GroundingAttribution(
                    title="Routledge",
                    uri="https://doi.org/10.4324/9781003288428",
                    domain="doi.org",
                )
            ],
            model_name=model_override or "gemini-3.8-flash",
        )

    def run_codesign_turn(
        self,
        project: ResearchProject,
        researcher_selected_options: dict[str, str],
        researcher_note: str = "",
        approved_literature_text: str = "",
        approved_source_names: list[str] | None = None,
        model_override: str | None = None,
    ) -> CoDesignTurnResult:
        return CoDesignTurnResult(
            assistant_summary="Refined codebook to retain ECON and ENV while dropping LEGACY.",
            clarifying_questions=[
                CoDesignQuestionCard(
                    question_id="q1",
                    prompt="Confirm dropping legacy placeholder code?",
                    options=[
                        CoDesignOption(option_id="yes", label="Drop LEGACY", is_recommended=True),
                        CoDesignOption(option_id="no", label="Keep LEGACY"),
                    ],
                )
            ],
            proposed_patch=ProposedProtocolPatch(
                general_instructions="Assign the dominant frame.",
                coding_mode="single",
                allow_hierarchy=False,
                allow_empty_multicode=False,
                change_rationale="Removed LEGACY after pilot inspection.",
                codes=[
                    CodeDefinition(
                        code_id="ECON",
                        name="Economic Frame",
                        definition="Focuses on costs, taxes, or jobs.",
                        include_when="Mentions money, taxes, or employment.",
                        exclude_when="Environmental harm without economic framing.",
                        examples="Taxes will increase.",
                    ),
                    CodeDefinition(
                        code_id="ENV",
                        name="Environmental Frame",
                        definition="Focuses on emissions or ecosystems.",
                        include_when="Mentions carbon, pollution, or climate.",
                        exclude_when="Pure household budget commentary.",
                        examples="Carbon emissions must fall.",
                    ),
                ],
            ),
            model_name=model_override or "gemini-3.8-flash",
            prompt_template_hash=codesign_prompt_template_hash(),
        )

    def code_case(
        self,
        snapshot: ProtocolSnapshot,
        text: str,
        context: dict[str, str] | None = None,
        model_override: str | None = None,
    ) -> CodingCallResult:
        self.code_call_count += 1
        if "TRIGGER_ERROR" in text:
            return CodingCallResult(
                assigned_codes=[],
                assigned_labels=[],
                model_name=model_override or "gemini-3.8-flash",
                ai_error="Provider error: simulated transient outage",
            )
        chosen = "ECON" if "tax" in text.lower() else "ENV"
        label = next(c.name for c in snapshot.assignable_codes if c.code_id == chosen)
        return CodingCallResult(
            assigned_codes=[chosen],
            assigned_labels=[label],
            model_name=model_override or "gemini-3.8-flash",
            ai_error=None,
        )


def _extract_all_docx_text(docx_bytes: bytes) -> str:
    doc = Document(io.BytesIO(docx_bytes))
    parts: list[str] = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def test_stage3_blank_skip_quota_exhaustion_ai_error_and_stage4_outputs(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        APP_VERSION="0.2.0-beta.1",
        GIT_COMMIT_SHA="abc1234",
        STORAGE_BACKEND="sqlite",
        SQLITE_DB_PATH=str(tmp_path / "s34.sqlite3"),
        CORS_ORIGINS=[],
    )
    store = SQLiteStore(db_path=settings.SQLITE_DB_PATH)
    fake_gemini = _Stage3Stage4FakeGemini()
    app = create_app(settings=settings, store=store, gemini_service=fake_gemini)

    secret_participant_text = "PARTICIPANT_PRIVATE_SECRET_TEXT_998877 tax policy"
    secret_article_body = "RAW_ARTICLE_BODY_MUST_NEVER_BE_STORED_445566"

    with TestClient(app) as client:
        # Grant 7 quota rows: 4 for Stage 2 calibration + 3 for Stage 3 batch (then 4th exhausts quota!)
        store.create_invite(code="S34-TESTER", row_quota=7, label="End-to-End Tester")
        headers = {"X-Invite-Code": "S34-TESTER"}

        # Stage 0 + v1 (with LEGACY code that gets dropped in v2 to test Lacy et al. Rule B10 disclosure!)
        create_resp = client.post(
            "/api/projects",
            headers=headers,
            json={
                "project_id": "proj_full_e2e",
                "stage0": {
                    "unit_preset": "short_survey_response",
                    "codesign_mode": "hybrid_literature",
                    "pii_handling_mode": "pii_local_strip",
                    "dataset_summary": {
                        "filename_stem": "survey_wave1",
                        "file_format": "csv",
                        "total_rows": 100,
                        "text_column_name": "response_text",
                        "context_column_names": ["wave"],
                        "pii_stripped_locally": True,
                        "inline_pii_warnings_count": 1,
                        "inline_pii_acknowledged": True,
                    },
                },
                "draft_snapshot": {
                    "project_name": "End-to-End Framing Study",
                    "research_question": "How do citizens frame climate taxes?",
                    "unit_of_analysis": "Short open-ended survey response",
                    "coding_mode": "single",
                    "codes": [
                        {"code_id": "ECON", "name": "Economic Frame", "definition": "Costs."},
                        {"code_id": "ENV", "name": "Environmental Frame", "definition": "Climate."},
                        {"code_id": "LEGACY", "name": "Legacy Placeholder", "definition": "Will be dropped."},
                    ],
                },
            },
        )
        assert create_resp.status_code == 201

        # Freeze v1 (contains LEGACY)
        assert (
            client.post(
                "/api/stage1/freeze",
                headers=headers,
                json={"project_id": "proj_full_e2e", "note": "Initial v1"},
            ).status_code
            == 200
        )

        # Compartment A search + Compartment B literature approval + co-design turn dropping LEGACY
        assert (
            client.post(
                "/api/stage1/suggest-literature",
                headers=headers,
                json={"project_id": "proj_full_e2e", "research_topic": "climate framing"},
            ).status_code
            == 200
        )
        paper_hash = hashlib.sha256(secret_article_body.encode("utf-8")).hexdigest()
        assert (
            client.put(
                "/api/projects/proj_full_e2e",
                headers=headers,
                json={
                    "literature_sources": [
                        {
                            "filename": "theory_paper.pdf",
                            "sha256_hash": paper_hash,
                            "original_chars": len(secret_article_body),
                            "included_chars": len(secret_article_body),
                            "was_truncated": False,
                            "tables_extracted": 1,
                            "approved_for_codesign": True,
                        }
                    ]
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/stage1/codesign",
                headers=headers,
                json={
                    "project_id": "proj_full_e2e",
                    "researcher_note": "Drop LEGACY placeholder.",
                    "approved_sources": [
                        {
                            "sha256_hash": paper_hash,
                            "filename": "theory_paper.pdf",
                            "included_text": secret_article_body,
                        }
                    ],
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/stage1/resolve-proposal",
                headers=headers,
                json={
                    "project_id": "proj_full_e2e",
                    "turn_index": 1,
                    "action": "accept_all",
                    "rationale": "Adopted streamlined v2 codebook.",
                },
            ).status_code
            == 200
        )
        freeze_v2 = client.post(
            "/api/stage1/freeze",
            headers=headers,
            json={"project_id": "proj_full_e2e", "note": "v2 without LEGACY"},
        )
        assert freeze_v2.status_code == 200
        assert freeze_v2.json()["version"]["version_id"] == "v2"

        # Stage 2 calibration (consumes 4 quota rows -> 3 remaining)
        cal_resp = client.post(
            "/api/stage2/run-calibration",
            headers=headers,
            json={
                "project_id": "proj_full_e2e",
                "protocol_version_id": "v2",
                "cases": [
                    {"case_id": "C1", "text": "tax costs", "human1_codes": ["ECON"]},
                    {"case_id": "C2", "text": "tax hike", "human1_codes": ["ECON"]},
                    {"case_id": "C3", "text": "emissions rise", "human1_codes": ["ENV"]},
                    {"case_id": "C4", "text": "climate risk", "human1_codes": ["ENV"]},
                ],
                "include_human2": False,
                "include_second_ai": False,
                "phase": "formal_2b",
                "is_unseen_assessment": True,
                "total_corpus_n": 100,
                "sampling_method": "lacy_riffe_95",
                "sampling_seed": 42,
                "n_boot": 200,
            },
        )
        assert cal_resp.status_code == 200
        assert cal_resp.json()["remaining_quota"] == 3
        assert (
            client.post(
                "/api/stage2/record-decision",
                headers=headers,
                json={
                    "project_id": "proj_full_e2e",
                    "protocol_version_id": "v2",
                    "decision": "proceed_to_stage3",
                    "justification": "Perfect agreement on unseen formal sample.",
                },
            ).status_code
            == 200
        )

        # Stage 3:
        # (a) Blank row skips Gemini and deducts ZERO quota (remains 3)
        calls_before_blank = fake_gemini.code_call_count
        blank_resp = client.post(
            "/api/stage3/code-unit",
            headers=headers,
            json={"project_id": "proj_full_e2e", "case_id": "CASE_0001", "text": "   \n  "},
        )
        assert blank_resp.status_code == 200
        blank_body = blank_resp.json()
        assert blank_body["skipped_blank"] is True
        assert blank_body["ai_error"] == "Blank text; not sent to model"
        assert blank_body["remaining_quota"] == 3
        assert fake_gemini.code_call_count == calls_before_blank

        # (b) Normal coded row deducts 1 quota (remaining 2)
        ok_resp = client.post(
            "/api/stage3/code-unit",
            headers=headers,
            json={
                "project_id": "proj_full_e2e",
                "case_id": "CASE_0002",
                "text": secret_participant_text,
            },
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["assigned_codes"] == ["ECON"]
        assert ok_resp.json()["ai_error"] is None
        assert ok_resp.json()["remaining_quota"] == 2

        # (c) Provider error captured cleanly in ai_error without crashing (remaining 1)
        err_resp = client.post(
            "/api/stage3/code-unit",
            headers=headers,
            json={
                "project_id": "proj_full_e2e",
                "case_id": "CASE_0003",
                "text": "TRIGGER_ERROR on this row",
            },
        )
        assert err_resp.status_code == 200
        assert err_resp.json()["assigned_codes"] == []
        assert "simulated transient outage" in err_resp.json()["ai_error"]
        assert err_resp.json()["remaining_quota"] == 1

        # (d) Consume final 1 row (remaining 0), then next row returns HTTP 403 BEFORE calling Gemini
        last_ok = client.post(
            "/api/stage3/code-unit",
            headers=headers,
            json={"project_id": "proj_full_e2e", "case_id": "CASE_0004", "text": "emissions"},
        )
        assert last_ok.status_code == 200
        assert last_ok.json()["remaining_quota"] == 0

        calls_before_403 = fake_gemini.code_call_count
        exhausted = client.post(
            "/api/stage3/code-unit",
            headers=headers,
            json={"project_id": "proj_full_e2e", "case_id": "CASE_0005", "text": "overflow"},
        )
        assert exhausted.status_code == 403
        assert "quota exhausted" in exhausted.json()["detail"].lower()
        assert fake_gemini.code_call_count == calls_before_403

        # (e) Finalize Stage 3 run
        fin_resp = client.post(
            "/api/stage3/finalize-run",
            headers=headers,
            json={
                "project_id": "proj_full_e2e",
                "protocol_version_id": "v2",
                "model_name": "gemini-3.8-flash",
                "text_column": "response_text",
                "context_columns": ["wave"],
                "calibration_merge_policy": "uniform_ai",
                "total_rows": 4,
                "coded_ok_rows": 2,
                "blank_skipped_rows": 1,
                "ai_error_rows": 1,
                "code_distribution_counts": {"ECON": 1, "ENV": 1},
            },
        )
        assert fin_resp.status_code == 200
        assert fin_resp.json()["project"]["current_stage"] == 4

        # Stage 4: audit.json zero-PII & provenance verification
        audit_resp = client.get("/api/stage4/projects/proj_full_e2e/audit.json", headers=headers)
        assert audit_resp.status_code == 200
        audit_str = audit_resp.text
        audit_data = audit_resp.json()
        assert audit_data["app_version"] == "0.2.0-beta.1"
        assert audit_data["git_commit_sha"] == "abc1234"
        assert audit_data["active_version_id"] == "v2"
        assert len(audit_data["protocol_version_history"]) == 2
        assert audit_data["stage1"]["literature_sources_metadata"][0]["sha256_hash"] == paper_hash
        assert secret_participant_text not in audit_str
        assert secret_article_body not in audit_str

        # Stage 4: report.docx verifies Part 1 + Part 2, dropped LEGACY code, zero PII, zero unapproved citations
        docx_resp = client.get("/api/stage4/projects/proj_full_e2e/report.docx", headers=headers)
        assert docx_resp.status_code == 200
        docx_text = _extract_all_docx_text(docx_resp.content)
        assert "Part 1: Executive & Plain-Language Study Summary" in docx_text
        assert "Part 2: Analysis Methodological Appendix / Supplemental Material" in docx_text
        assert "2.1 System & Reproducibility Provenance" in docx_text
        assert "2.2 Stage 0 Triage & Responsible Data Handling" in docx_text
        assert "2.3 Stage 1 Protocol Development & Complete Frozen Codebook" in docx_text
        assert "2.4 Stage 2 Calibration & Intercoder Reliability Assessment" in docx_text
        assert "2.5 Stage 3 Full-Dataset Coding Summary" in docx_text
        assert "2.6 Methodological References (APA 7)" in docx_text
        assert "Dropped or Superseded Prior-Version Codes" in docx_text
        assert "LEGACY" in docx_text
        assert paper_hash[:16] in docx_text
        assert secret_participant_text not in docx_text
        assert secret_article_body not in docx_text

        # Confirm EVERY APA 7 reference paragraph in Section 2.6 is strictly from APPROVED_METHODOLOGY_REFERENCES
        parsed_doc = Document(io.BytesIO(docx_resp.content))
        in_refs = False
        ref_paragraphs: list[str] = []
        for p in parsed_doc.paragraphs:
            txt = p.text.strip()
            if txt == "2.6 Methodological References (APA 7)":
                in_refs = True
                continue
            if in_refs and txt:
                ref_paragraphs.append(txt)
        assert len(ref_paragraphs) >= 4
        approved_values = set(APPROVED_METHODOLOGY_REFERENCES.values())
        for ref_line in ref_paragraphs:
            assert ref_line in approved_values, f"Unapproved reference in .docx: {ref_line}"

        # Stage 4: Dataset export (.csv, .xlsx, .sav) + server-side PII guardrail in pii_local_strip mode
        pii_blocked = client.post(
            "/api/stage4/export-dataset",
            headers=headers,
            json={
                "project_id": "proj_full_e2e",
                "format": "sav",
                "rows": [
                    {
                        "CASE_ID": "CASE_0001",
                        "email": "alice@example.org",
                        "AI_Code": "ECON",
                    }
                ],
            },
        )
        assert pii_blocked.status_code == 400
        assert "local pii stripping" in pii_blocked.json()["detail"].lower()

        stripped_rows = [
            {
                "CASE_ID": "CASE_0001",
                "AI_Code": "ECON",
                "AI_Code_Label": "Economic Frame",
                "AI_Protocol_Version": "v2",
                "AI_Model": "gemini-3.8-flash",
                "AI_Error": "",
            },
            {
                "CASE_ID": "CASE_0002",
                "AI_Code": "ENV",
                "AI_Code_Label": "Environmental Frame",
                "AI_Protocol_Version": "v2",
                "AI_Model": "gemini-3.8-flash",
                "AI_Error": "",
            },
        ]
        for fmt in ("csv", "xlsx", "sav"):
            exp_resp = client.post(
                "/api/stage4/export-dataset",
                headers=headers,
                json={
                    "project_id": "proj_full_e2e",
                    "format": fmt,
                    "rows": stripped_rows,
                    "filename_stem": "stripped_coded",
                },
            )
            assert exp_resp.status_code == 200
            if fmt == "sav":
                mapping = json.loads(exp_resp.headers["X-SPSS-Column-Mapping"])
                assert "CASE_ID" in mapping
                with tempfile.NamedTemporaryFile(delete=False, suffix=".sav") as tmp:
                    tmp_path_sav = Path(tmp.name)
                    tmp.write(exp_resp.content)
                try:
                    df_sav, _meta = pyreadstat.read_sav(str(tmp_path_sav))
                    assert len(df_sav) == 2
                finally:
                    tmp_path_sav.unlink(missing_ok=True)
            elif fmt == "xlsx":
                df_xl = pd.read_excel(io.BytesIO(exp_resp.content), engine="openpyxl")
                assert len(df_xl) == 2
            else:
                df_csv = pd.read_csv(io.BytesIO(exp_resp.content))
                assert len(df_csv) == 2
