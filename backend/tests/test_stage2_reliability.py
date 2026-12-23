from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.models import (
    CodeDefinition,
    ProposedProtocolPatch,
    ProtocolSnapshot,
    ProtocolVersion,
)
from app.main import create_app
from app.services.data_io import (
    build_coder2_workbook_bytes,
    parse_human_coding_sheet_bytes,
)
from app.services.gemini_client import (
    CaseExplanationResult,
    CodingCallResult,
    RefinementProposalResult,
)
from app.services.reliability import (
    bootstrap_alpha_ci,
    classify_alpha_decision_band,
    compute_calibration_reliability,
    compute_cohen_kappa_with_ci,
    compute_gwet_ac1,
    compute_krippendorff_alpha_nominal,
    compute_percent_agreement,
    draw_calibration_subsample,
    recommend_calibration_sample_size,
)
from app.storage.sqlite_store import SQLiteStore


# ---------------------------------------------------------------------------
# 1. Published Textbook Vectors: Riffe et al. (2024), Neuendorf (2017), Gwet (2008)
# ---------------------------------------------------------------------------


def test_riffe_2024_table_7_3_sample_sizes_and_subsampling() -> None:
    expected = {
        100: 51,
        250: 72,
        500: 84,
        1000: 92,
        5000: 99,
        10000: 100,
    }
    for total_n, expected_n in expected.items():
        rec = recommend_calibration_sample_size(total_n=total_n, method="lacy_riffe_95")
        assert rec.recommended_n == expected_n, f"Mismatch at N={total_n}"
        assert rec.is_census is False

    # Census when total_n <= 50
    census = recommend_calibration_sample_size(total_n=35, method="lacy_riffe_95")
    assert census.recommended_n == 35
    assert census.is_census is True

    # 10-20% heuristic bounded to [50, 300]
    pct_mid = recommend_calibration_sample_size(total_n=1000, method="pct_10_20", pct=0.15)
    assert pct_mid.recommended_n == 150
    pct_cap = recommend_calibration_sample_size(total_n=5000, method="pct_10_20", pct=0.15)
    assert pct_cap.recommended_n == 300
    pct_floor = recommend_calibration_sample_size(total_n=120, method="pct_10_20", pct=0.10)
    assert pct_floor.recommended_n == 50

    # Phase 2A pilot vs. Phase 2B strictly unseen subsample
    pilot = draw_calibration_subsample(total_n=250, sample_n=25, seed=7, phase="pilot_2a")
    assert len(pilot.selected_indices) == 25
    assert pilot.assessment_status == "quick_pilot"
    assert pilot.is_unseen_assessment is False

    formal = draw_calibration_subsample(
        total_n=250,
        sample_n=72,
        seed=7,
        excluded_indices=pilot.selected_indices,
        phase="formal_2b",
    )
    assert len(formal.selected_indices) == 72
    assert formal.is_unseen_assessment is True
    assert formal.assessment_status == "unseen_formal_assessment"
    assert set(pilot.selected_indices).isdisjoint(set(formal.selected_indices))

    # Re-testing same rows flags iterative_development_evidence
    retest = draw_calibration_subsample(
        total_n=250,
        sample_n=25,
        seed=7,
        excluded_indices=pilot.selected_indices,
        phase="formal_2b",
        retest_same_rows=True,
    )
    assert retest.is_unseen_assessment is False
    assert retest.assessment_status == "iterative_development_evidence"


def test_neuendorf_box_6_2_exact_vector() -> None:
    # 10 units, 3 nominal categories (A, B, C):
    # Coder 1 marginals = (4, 4, 2); Coder 2 marginals = (2, 4, 4); 7 agreements, 3 disagreements.
    # Exact textbook values: PA_O = 0.70, Cohen's kappa = 19/34, Krippendorff's alpha = 25/44.
    coder1 = ["A", "A", "B", "B", "B", "B", "C", "C", "A", "A"]
    coder2 = ["A", "A", "B", "B", "B", "B", "C", "C", "C", "C"]
    # Adjust 1 unit so disagreements = 3 while keeping marginals (4,4,2) & (2,4,4):
    # Agreements: 2 A, 3 B, 2 C = 7; Disagreements: (A,B), (A,C), (B,C) -> C1=(4,4,2), C2=(2,4,4)!
    coder1 = ["A", "A", "B", "B", "B", "C", "C", "A", "A", "B"]
    coder2 = ["A", "A", "B", "B", "B", "C", "C", "B", "C", "C"]
    units = [[a, b] for a, b in zip(coder1, coder2)]

    pa = compute_percent_agreement(units)
    kappa_res = compute_cohen_kappa_with_ci(coder1, coder2, categories=["A", "B", "C"])
    alpha = compute_krippendorff_alpha_nominal(units)

    assert pa == pytest.approx(0.70, abs=1e-12)
    assert kappa_res.kappa == pytest.approx(19 / 34, abs=1e-12)
    assert alpha == pytest.approx(25 / 44, abs=1e-12)
    assert kappa_res.se is not None and kappa_res.se > 0
    assert kappa_res.ci_lower is not None and kappa_res.ci_upper is not None


def test_gwet_2008_table_3_and_rare_category_paradox_vectors() -> None:
    # Gwet (2008) Table 3: [[118, 5], [2, 0]] (N=125)
    # Expected: p_a = 0.944, kappa = -0.0234, AC1 = 0.9408
    c1 = ["P"] * 118 + ["P"] * 5 + ["N"] * 2
    c2 = ["P"] * 118 + ["N"] * 5 + ["P"] * 2
    units = [[a, b] for a, b in zip(c1, c2)]

    pa = compute_percent_agreement(units)
    kappa_res = compute_cohen_kappa_with_ci(c1, c2, categories=["P", "N"])
    ac1 = compute_gwet_ac1(units, num_categories=2)

    assert pa == pytest.approx(0.944, abs=1e-6)
    assert kappa_res.kappa == pytest.approx(-0.0234, abs=1e-4)
    assert ac1 == pytest.approx(0.9408, abs=1e-4)

    # Rare-category paradox: [[0, 5], [0, 95]] (N=100)
    # Expected: alpha = -4/195, AC1 = 0.9474, positive_agreement = 0.0, skew warning triggered
    snap = ProtocolSnapshot(
        project_name="Rare Category Check",
        coding_mode="single",
        codes=[
            CodeDefinition(code_id="POS", name="Positive"),
            CodeDefinition(code_id="NEG", name="Negative"),
        ],
    )
    h1 = [["POS"]] * 5 + [["NEG"]] * 95
    ai = [["NEG"]] * 100
    report = compute_calibration_reliability(
        snapshot=snap,
        case_ids=[f"CASE_{i:03d}" for i in range(1, 101)],
        coder_ratings={"Human 1": h1, "AI 1": ai},
        human_coder_names=["Human 1"],
        ai_coder_names=["AI 1"],
        n_boot=400,
        seed=123,
    )
    assert report.primary_alpha == pytest.approx(-4 / 195, abs=1e-12)
    assert report.gwet_ac1 == pytest.approx(0.9474, abs=1e-4)
    assert report.specific_agreement["POS"] == pytest.approx(0.0, abs=1e-12)
    assert report.skew_or_rarity_warning is True
    assert report.decision_band == "insufficient_or_undefined"


def test_3_coder_missing_data_alpha_bootstrap_and_human_baseline_parity() -> None:
    # 3 coders with missing entries (m_u varies between 2 and 3, plus one unit with <2 ratings ignored)
    snap = ProtocolSnapshot(
        project_name="Three Coder Study",
        coding_mode="single",
        codes=[
            CodeDefinition(code_id="ECON", name="Economic"),
            CodeDefinition(code_id="ENV", name="Environmental"),
            CodeDefinition(code_id="OTHER", name="Other"),
        ],
    )
    case_ids = [f"C{i}" for i in range(1, 11)]
    h1: list[list[str] | None] = [
        ["ECON"], ["ECON"], ["ENV"], ["ENV"], ["OTHER"],
        ["ECON"], ["ENV"], ["OTHER"], ["ECON"], ["ENV"],
    ]
    h2: list[list[str] | None] = [
        ["ECON"], ["ECON"], ["ENV"], ["ENV"], ["OTHER"],
        ["ECON"], ["ENV"], ["OTHER"], ["ENV"], ["ENV"],
    ]
    # Simulate 2 AI errors on C9 and C10
    ai1: list[list[str] | None] = [
        ["ECON"], ["ECON"], ["ENV"], ["ENV"], ["OTHER"],
        ["ECON"], ["ENV"], ["OTHER"], None, None,
    ]
    ai_errs = {cid: (cid in {"C9", "C10"}) for cid in case_ids}

    report = compute_calibration_reliability(
        snapshot=snap,
        case_ids=case_ids,
        coder_ratings={"Human 1": h1, "Human 2": h2, "AI 1": ai1},
        human_coder_names=["Human 1", "Human 2"],
        ai_coder_names=["AI 1"],
        ai_error_flags_by_case=ai_errs,
        n_boot=500,
        seed=99,
    )
    assert report.n_attempted == 10
    assert report.n_usable == 10  # C9 & C10 still have 2 human ratings
    assert report.n_ai_error == 2
    assert report.primary_alpha is not None and report.primary_alpha > 0.80
    assert report.decision_band == "meets_standard_target"
    # Human-human baseline parity exposes BOTH all-rows alpha AND ai-usable-subset alpha
    assert report.human_human_alpha_all is not None
    assert report.human_human_alpha_ai_usable is not None
    assert report.human_human_alpha_ai_usable > report.human_human_alpha_all
    assert len(report.pairwise_comparisons) == 3

    # Verify bootstrap sparse warning triggers when variance collapses
    const_units = [["A", "A"]] * 10
    boot_const = bootstrap_alpha_ci(const_units, n_boot=200, seed=1)
    assert boot_const.undefined_draw_rate == pytest.approx(1.0)
    assert boot_const.sparse_bootstrap_warning is True

    # Decision band boundary verification
    assert classify_alpha_decision_band(0.800) == "meets_standard_target"
    assert classify_alpha_decision_band(0.7999) == "tentative_exploratory"
    assert classify_alpha_decision_band(0.700) == "tentative_exploratory"
    assert classify_alpha_decision_band(0.667) == "marginal_tentative_floor"
    assert classify_alpha_decision_band(0.666) == "insufficient_or_undefined"
    assert classify_alpha_decision_band(None) == "insufficient_or_undefined"


def test_multicode_binary_alpha_and_dual_empty_jaccard_separation() -> None:
    snap = ProtocolSnapshot(
        project_name="Multi-Code Study",
        coding_mode="multi",
        allow_empty_multicode=True,
        codes=[
            CodeDefinition(code_id="ECON", name="Economic"),
            CodeDefinition(code_id="ENV", name="Environmental"),
        ],
    )
    # 4 non-empty units (2 exact matches, 2 partial overlap J=0.5) + 4 dual-empty ("No code applies")
    case_ids = [f"M{i}" for i in range(1, 9)]
    h1: list[list[str] | None] = [
        ["ECON"],
        ["ENV"],
        ["ECON", "ENV"],
        ["ECON", "ENV"],
        [],
        [],
        [],
        [],
    ]
    ai: list[list[str] | None] = [
        ["ECON"],
        ["ENV"],
        ["ECON"],
        ["ENV"],
        [],
        [],
        [],
        [],
    ]

    report = compute_calibration_reliability(
        snapshot=snap,
        case_ids=case_ids,
        coder_ratings={"Human 1": h1, "AI 1": ai},
        human_coder_names=["Human 1"],
        ai_coder_names=["AI 1"],
        n_boot=400,
        seed=42,
    )
    assert report.coding_mode == "multi"
    assert report.n_dual_empty == 4
    assert report.n_non_empty_units == 4
    # Exact-set agreement: 6 / 8 = 0.75
    assert report.exact_set_agreement == pytest.approx(0.75, abs=1e-12)
    # Mean Jaccard on NON-EMPTY units ONLY: (1 + 1 + 0.5 + 0.5) / 4 = 0.75 (NOT inflated by dual-empty!)
    assert report.mean_jaccard_non_empty == pytest.approx(0.75, abs=1e-12)
    # Mean Jaccard across ALL units (dual-empty = 1.0): (1+1+0.5+0.5+1+1+1+1)/8 = 0.875
    assert report.mean_jaccard_all_units == pytest.approx(0.875, abs=1e-12)
    assert len(report.per_code_results) == 2
    for pc in report.per_code_results:
        assert pc.krippendorff_alpha is not None
        assert pc.gwet_ac1 is not None
        assert pc.positive_agreement is not None
        assert pc.negative_agreement is not None
        assert pc.confusion_matrix is not None


# ---------------------------------------------------------------------------
# 2. Coder-2 Excel Workbook Roundtrip (Single >255-char list & Multi Mode)
# ---------------------------------------------------------------------------


def test_coder2_workbook_roundtrip_single_and_multi_modes() -> None:
    # Single mode with 30 long code IDs (>255 total chars) verifies hidden Tab 1 range validation
    long_codes = [
        CodeDefinition(code_id=f"CATEGORY_LONG_CODE_{i:02d}", name=f"Long Category {i}")
        for i in range(1, 31)
    ]
    single_snap = ProtocolSnapshot(
        project_name="Long Single Codebook",
        coding_mode="single",
        codes=long_codes,
    )
    single_ver = ProtocolVersion(version_id="v1", snapshot=single_snap)
    cases = [
        {"case_id": "CASE_0001", "text": "Response one", "context": {"wave": "1"}},
        {"case_id": "CASE_0002", "text": "Response two", "context": {"wave": "2"}},
        {"case_id": "CASE_0003", "text": "Response three", "context": {"wave": "1"}},
    ]
    wb_bytes = build_coder2_workbook_bytes(single_ver, cases)
    wb = openpyxl.load_workbook(io.BytesIO(wb_bytes))
    assert wb.sheetnames == ["Frozen_Codebook", "Coding_Sheet"]
    ws_sheet = wb["Coding_Sheet"]
    # Confirm Excel DataValidation references Frozen_Codebook hidden range (not >255 char literal)
    assert len(ws_sheet.data_validations.dataValidation) == 1
    formula = ws_sheet.data_validations.dataValidation[0].formula1
    assert "Frozen_Codebook!$AA$2:$AA$31" in formula

    # Fill Coder_Code (col 4 because Context is col 3): valid, out-of-schema, blank
    ws_sheet.cell(row=2, column=4, value="CATEGORY_LONG_CODE_01")
    ws_sheet.cell(row=3, column=4, value="INVALID_CODE_XYZ")
    ws_sheet.cell(row=4, column=4, value=None)
    filled_buf = io.BytesIO()
    wb.save(filled_buf)

    parsed_single = parse_human_coding_sheet_bytes("coder2.xlsx", filled_buf.getvalue(), single_snap)
    assert parsed_single.ratings_by_case_id["CASE_0001"] == ["CATEGORY_LONG_CODE_01"]
    assert parsed_single.ratings_by_case_id["CASE_0002"] is None
    assert len(parsed_single.out_of_schema_entries) == 1
    assert parsed_single.missing_case_ids == ["CASE_0003"]

    # Multi-code workbook roundtrip (CODE_<id> binary cols + No_Code_Applies)
    multi_snap = ProtocolSnapshot(
        project_name="Multi Codebook",
        coding_mode="multi",
        allow_empty_multicode=True,
        codes=[
            CodeDefinition(code_id="ECON", name="Economic"),
            CodeDefinition(code_id="ENV", name="Environmental"),
        ],
    )
    multi_ver = ProtocolVersion(version_id="v1", snapshot=multi_snap)
    m_bytes = build_coder2_workbook_bytes(multi_ver, cases[:2])
    m_wb = openpyxl.load_workbook(io.BytesIO(m_bytes))
    m_ws = m_wb["Coding_Sheet"]
    # Headers: Case_ID(1), Text(2), Context(3), CODE_ECON(4), CODE_ENV(5), No_Code_Applies(6), Coder_Notes(7)
    m_ws.cell(row=2, column=4, value=1)
    m_ws.cell(row=2, column=5, value=1)
    m_ws.cell(row=2, column=6, value=0)
    m_ws.cell(row=3, column=4, value=0)
    m_ws.cell(row=3, column=5, value=0)
    m_ws.cell(row=3, column=6, value=1)
    m_buf = io.BytesIO()
    m_wb.save(m_buf)

    parsed_multi = parse_human_coding_sheet_bytes("multi.xlsx", m_buf.getvalue(), multi_snap)
    assert parsed_multi.ratings_by_case_id["CASE_0001"] == ["ECON", "ENV"]
    assert parsed_multi.ratings_by_case_id["CASE_0002"] == []

    # Comma-separated CSV import also supported in multi mode
    csv_bytes = b"Case_ID,Coder_Codes\nCASE_0001,\"ECON, ENV\"\nCASE_0002,No code applies\n"
    parsed_csv = parse_human_coding_sheet_bytes("multi.csv", csv_bytes, multi_snap)
    assert parsed_csv.ratings_by_case_id["CASE_0001"] == ["ECON", "ENV"]
    assert parsed_csv.ratings_by_case_id["CASE_0002"] == []


# ---------------------------------------------------------------------------
# 3. Stage 2 Endpoints: PII Link Guard, Token Lifecycle, Calibration & Gate
# ---------------------------------------------------------------------------


class _Stage2FakeGeminiService:
    is_configured = True

    def __init__(self) -> None:
        self.refinement_disagreement_text: str = ""
        self.code_calls = 0

    def code_case(
        self,
        snapshot: ProtocolSnapshot,
        text: str,
        context: dict[str, str] | None = None,
        model_override: str | None = None,
    ) -> CodingCallResult:
        self.code_calls += 1
        chosen = "ECON" if "tax" in text.lower() or "cost" in text.lower() else "ENV"
        name = next(c.name for c in snapshot.assignable_codes if c.code_id == chosen)
        return CodingCallResult(
            assigned_codes=[chosen],
            assigned_labels=[name],
            model_name=model_override or "gemini-3.8-flash",
        )

    def explain_case(
        self,
        snapshot: ProtocolSnapshot,
        response_text: str,
        assigned_codes: list[str],
        question: str = "",
        contextual_data: dict[str, str] | None = None,
        model_override: str | None = None,
    ) -> CaseExplanationResult:
        return CaseExplanationResult(
            explanation=f"Assigned {assigned_codes} based on frozen protocol boundaries.",
            model_name=model_override or "gemini-3.8-flash",
        )

    def propose_disagreement_refinement(
        self,
        snapshot: ProtocolSnapshot,
        disagreement_cases_text: str,
        researcher_guidance: str = "",
        model_override: str | None = None,
    ) -> RefinementProposalResult:
        self.refinement_disagreement_text = disagreement_cases_text
        return RefinementProposalResult(
            assistant_summary="Clarified ECON vs ENV boundaries across all disagreements.",
            proposed_patch=ProposedProtocolPatch(
                general_instructions=snapshot.general_instructions,
                coding_mode=snapshot.coding_mode,
                allow_hierarchy=snapshot.allow_hierarchy,
                allow_empty_multicode=snapshot.allow_empty_multicode,
                codes=[c.model_copy(update={"exclude_when": "Refined boundary."}) for c in snapshot.codes],
                change_rationale="Added sharper exclusion boundaries.",
            ),
            model_name=model_override or "gemini-3.8-flash",
        )


def test_stage2_pii_link_block_token_lifecycle_calibration_and_gate(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        STORAGE_BACKEND="sqlite",
        SQLITE_DB_PATH=str(tmp_path / "stage2.sqlite3"),
        CORS_ORIGINS=[],
    )
    store = SQLiteStore(db_path=settings.SQLITE_DB_PATH)
    fake_gemini = _Stage2FakeGeminiService()
    app = create_app(settings=settings, store=store, gemini_service=fake_gemini)

    with TestClient(app) as client:
        store.create_invite(code="S2-OWNER", row_quota=200, label="Stage 2 Tester")
        headers = {"X-Invite-Code": "S2-OWNER"}

        # 1. Project with pii_local_strip BLOCKS shareable Coder-2 links with HTTP 400
        p_strip = client.post(
            "/api/projects",
            headers=headers,
            json={
                "project_id": "proj_pii_strip",
                "stage0": {"pii_handling_mode": "pii_local_strip"},
                "draft_snapshot": {
                    "project_name": "PII Stripped Project",
                    "coding_mode": "single",
                    "codes": [
                        {"code_id": "ECON", "name": "Economic"},
                        {"code_id": "ENV", "name": "Environmental"},
                    ],
                },
            },
        )
        assert p_strip.status_code == 201
        assert (
            client.post(
                "/api/stage1/freeze",
                headers=headers,
                json={"project_id": "proj_pii_strip", "note": "v1"},
            ).status_code
            == 200
        )
        blocked_link = client.post(
            "/api/stage2/coder2-link",
            headers=headers,
            json={
                "project_id": "proj_pii_strip",
                "cases": [{"case_id": "CASE_0001", "text": "Sensitive local case"}],
            },
        )
        assert blocked_link.status_code == 400
        assert "offline 2-tab excel workbook" in blocked_link.json()["detail"].lower()

        # 2. Project with no_pii_direct_upload supports full Coder-2 link lifecycle + purge
        p_clean = client.post(
            "/api/projects",
            headers=headers,
            json={
                "project_id": "proj_clean_s2",
                "stage0": {"pii_handling_mode": "no_pii_direct_upload"},
                "draft_snapshot": {
                    "project_name": "Clean Public Corpus",
                    "coding_mode": "single",
                    "codes": [
                        {"code_id": "ECON", "name": "Economic"},
                        {"code_id": "ENV", "name": "Environmental"},
                    ],
                },
            },
        )
        assert p_clean.status_code == 201
        assert (
            client.post(
                "/api/stage1/freeze",
                headers=headers,
                json={"project_id": "proj_clean_s2", "note": "v1"},
            ).status_code
            == 200
        )

        link_resp = client.post(
            "/api/stage2/coder2-link",
            headers=headers,
            json={
                "project_id": "proj_clean_s2",
                "cases": [
                    {"case_id": "CASE_0001", "text": "Tax burden rises."},
                    {"case_id": "CASE_0002", "text": "Emissions fall rapidly."},
                ],
            },
        )
        assert link_resp.status_code == 200
        token = link_resp.json()["token"]
        assert len(token) >= 32

        # Public unauthenticated GET & POST submit (NO X-Invite-Code header, ZERO Gemini calls)
        pub_get = client.get(f"/api/public/coder2/{token}")
        assert pub_get.status_code == 200
        assert len(pub_get.json()["cases"]) == 2
        assert fake_gemini.code_calls == 0

        pub_submit = client.post(
            f"/api/public/coder2/{token}/submit",
            json={
                "coder_label": "Co-Coder B",
                "submitted_codes": {"CASE_0001": ["ECON"], "CASE_0002": ["ENV"]},
            },
        )
        assert pub_submit.status_code == 200
        assert pub_submit.json()["cases_submitted"] == 2
        assert fake_gemini.code_calls == 0

        # Owner retrieves submitted codes and then purges cases_json
        owner_get = client.get(f"/api/stage2/coder2-link/{token}", headers=headers)
        assert owner_get.status_code == 200
        assert owner_get.json()["submitted"] is True
        assert owner_get.json()["submitted_codes"]["CASE_0001"] == ["ECON"]

        purge_resp = client.delete(f"/api/stage2/coder2-link/{token}", headers=headers)
        assert purge_resp.status_code == 200
        assert purge_resp.json()["purged_at_utc"] is not None
        assert purge_resp.json()["case_count"] == 0
        # Public link now returns HTTP 410 Gone
        assert client.get(f"/api/public/coder2/{token}").status_code == 410

        # 3. Calibration run consumes quota, records privacy-safe history (NO raw text stored!)
        cal_cases = [
            {"case_id": "C1", "text": "Tax policy costs money", "human1_codes": ["ECON"]},
            {"case_id": "C2", "text": "Tax burden on firms", "human1_codes": ["ECON"]},
            {"case_id": "C3", "text": "Emissions threaten reefs", "human1_codes": ["ENV"]},
            # Intentional disagreement on C4 to test refinement & gate justification!
            {"case_id": "C4", "text": "Emissions from factories", "human1_codes": ["ECON"]},
        ]
        cal_resp = client.post(
            "/api/stage2/run-calibration",
            headers=headers,
            json={
                "project_id": "proj_clean_s2",
                "cases": cal_cases,
                "include_human2": False,
                "include_second_ai": False,
                "phase": "formal_2b",
                "is_unseen_assessment": True,
                "total_corpus_n": 100,
                "sampling_method": "lacy_riffe_95",
                "sampling_seed": 42,
                "n_boot": 300,
            },
        )
        assert cal_resp.status_code == 200
        cal_body = cal_resp.json()
        assert cal_body["remaining_quota"] == 196  # 4 cases consumed 4 quota rows
        assert len(cal_body["disagreements"]) == 1
        assert cal_body["disagreements"][0]["case_id"] == "C4"
        # Verify zero raw participant text persisted in stored project JSON
        stored_meta = store.get_project("proj_clean_s2", owner_invite_code="S2-OWNER")
        assert stored_meta is not None
        assert "Tax policy costs money" not in str(stored_meta.project_data)

        # 4. Suggest refinements sends ALL 25 disagreements (ZERO silent 20-row truncation!)
        many_disagreements = [
            {
                "case_id": f"DIS_{i:02d}",
                "text": f"Disagreement text number {i}",
                "coder_assignments": {"Human 1": ["ECON"], "AI 1": ["ENV"]},
            }
            for i in range(1, 26)
        ]
        ref_resp = client.post(
            "/api/stage2/suggest-refinements",
            headers=headers,
            json={
                "project_id": "proj_clean_s2",
                "disagreements": many_disagreements,
            },
        )
        assert ref_resp.status_code == 200
        assert ref_resp.json()["disagreements_analyzed_count"] == 25
        assert "DIS_25" in fake_gemini.refinement_disagreement_text

        # 5. Stage 2 gate rejects proceed_to_stage3 without justification when alpha < 0.800
        gate_missing = client.post(
            "/api/stage2/record-decision",
            headers=headers,
            json={
                "project_id": "proj_clean_s2",
                "decision": "proceed_to_stage3",
                "justification": "",
            },
        )
        assert gate_missing.status_code == 422

        gate_ok = client.post(
            "/api/stage2/record-decision",
            headers=headers,
            json={
                "project_id": "proj_clean_s2",
                "decision": "proceed_to_stage3",
                "justification": "Exploratory pilot; proceeding with documented limitation.",
            },
        )
        assert gate_ok.status_code == 200
        assert gate_ok.json()["stage2_approved_version_id"] == "v1"
        assert gate_ok.json()["current_stage"] == 3

        # 6. 3-run repeatability check succeeds and flags 0 unstable cases on deterministic fake AI
        rep_resp = client.post(
            "/api/stage2/repeatability-check",
            headers=headers,
            json={
                "project_id": "proj_clean_s2",
                "cases": [
                    {"case_id": "C1", "text": "Tax policy costs money"},
                    {"case_id": "C3", "text": "Emissions threaten reefs"},
                ],
                "n_runs": 3,
            },
        )
        assert rep_resp.status_code == 200
        assert rep_resp.json()["repeatability"]["exact_stability_rate"] == pytest.approx(1.0)
        assert rep_resp.json()["repeatability"]["unstable_case_ids"] == []
