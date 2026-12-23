from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.core.models import (
    CodeDefinition,
    CoDesignOption,
    CoDesignQuestionCard,
    LiteratureSourceRecord,
    ProposedProtocolPatch,
    ProtocolSnapshot,
    ResearchProject,
)
from app.main import create_app
from app.services.gemini_client import (
    CoDesignTurnResult,
    GeminiService,
    GroundingAttribution,
    LiteratureDiscoveryResult,
    LiteratureSuggestionItem,
    validate_and_normalize_assigned_codes,
)
from app.services.prompts import (
    PROMPT_TEMPLATE_VERSION,
    build_codesign_prompt,
    build_coding_prompt,
    build_explanation_prompt,
    build_literature_discovery_prompt,
    build_refinement_prompt,
    codesign_prompt_template_hash,
    coding_prompt_template_hash,
)
from app.services.text_extract import extract_document_text
from app.storage.sqlite_store import SQLiteStore


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "_env_file": None,
        "STORAGE_BACKEND": "sqlite",
        "SQLITE_DB_PATH": str(tmp_path / "stage1.sqlite3"),
        "CORS_ORIGINS": [],
        "GEMINI_API_KEY": None,
        "MAX_STAGE1_AI_CALLS_PER_PROJECT": 60,
    }
    defaults.update(overrides)
    return Settings(**defaults)


class _DeterministicFakeGeminiService:
    """Offline deterministic GeminiService stand-in for Stage 1 API tests."""

    is_configured = True

    def __init__(self) -> None:
        self.search_calls: list[dict[str, Any]] = []
        self.codesign_calls: list[dict[str, Any]] = []

    def suggest_literature_sources(
        self,
        research_topic: str,
        study_context: str = "",
        unit_of_analysis: str = "",
        model_override: str | None = None,
    ) -> LiteratureDiscoveryResult:
        self.search_calls.append(
            {
                "research_topic": research_topic,
                "study_context": study_context,
                "unit_of_analysis": unit_of_analysis,
            }
        )
        return LiteratureDiscoveryResult(
            suggestions=[
                LiteratureSuggestionItem(
                    apa_citation="Riffe, D., Lacy, S., Watson, B. R., & Lovejoy, J. (2024). Analyzing media messages (5th ed.). Routledge.",
                    title="Analyzing Media Messages",
                    url="https://doi.org/10.4324/9781003288428",
                    relevance_note="Core textbook reference for deductive content analysis protocol design.",
                )
            ],
            search_queries=["deductive content analysis framing codebook"],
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
        self.codesign_calls.append(
            {
                "selected_options": researcher_selected_options,
                "researcher_note": researcher_note,
                "approved_literature_text": approved_literature_text,
                "approved_source_names": approved_source_names or [],
                "prior_turn_count": len(project.stage1_transcript),
            }
        )
        patch = ProposedProtocolPatch(
            general_instructions="Assign the single dominant frame present in the unit.",
            coding_mode="single",
            allow_hierarchy=False,
            allow_empty_multicode=False,
            change_rationale="Added Economic, Environmental, and Residual Other frames.",
            codes=[
                CodeDefinition(
                    code_id="ECON",
                    name="Economic Frame",
                    definition="Focuses on financial costs, taxes, budgets, or employment.",
                    include_when="Explicit mention of prices, taxes, jobs, or fiscal budgets.",
                    exclude_when="Mentions environment without economic cost/benefit framing.",
                    examples="This tax will hurt small businesses.",
                ),
                CodeDefinition(
                    code_id="ENV",
                    name="Environmental Frame",
                    definition="Focuses on emissions, climate risk, or ecological conservation.",
                    include_when="Explicit mention of carbon emissions, pollution, or ecosystems.",
                    exclude_when="Discusses energy bills strictly as household cost.",
                    examples="We must cut emissions to protect coastal ecosystems.",
                ),
                CodeDefinition(
                    code_id="OTHER",
                    name="Other / Unclear",
                    definition="Residual fallback when neither economic nor environmental frames apply.",
                    include_when="Off-topic or ambiguous units.",
                    exclude_when="Clear economic or environmental focus.",
                    examples="No comment.",
                ),
            ],
        )
        card = CoDesignQuestionCard(
            question_id="q_granularity",
            prompt="Should economic costs and job impacts stay in one combined Economic frame?",
            options=[
                CoDesignOption(
                    option_id="combined",
                    label="Keep combined Economic Frame",
                    description="Higher reliability with fewer overlapping categories.",
                    is_recommended=True,
                ),
                CoDesignOption(
                    option_id="split",
                    label="Split Costs vs. Jobs",
                    description="Finer granularity if your research question separates labor impacts.",
                    is_recommended=False,
                ),
            ],
            allow_custom_text=True,
        )
        return CoDesignTurnResult(
            assistant_summary="Drafted a 3-category mutually exclusive protocol with a residual fallback.",
            clarifying_questions=[card],
            proposed_patch=patch,
            model_name=model_override or "gemini-3.8-flash",
            prompt_template_hash=codesign_prompt_template_hash(),
        )


# ---------------------------------------------------------------------------
# A1. .txt / .md Parser Hardening & File Hashing
# ---------------------------------------------------------------------------


def test_text_extract_utf16_bom_bomless_binary_rejection_and_sha256() -> None:
    # UTF-16 with BOM (LE and BE)
    text = "Deductive codebook notes on framing categories."
    utf16_le_bom = text.encode("utf-16")
    doc_bom = extract_document_text("notes_bom.txt", utf16_le_bom)
    assert doc_bom.text == text
    assert doc_bom.sha256_hash == hashlib.sha256(utf16_le_bom).hexdigest()
    assert len(doc_bom.sha256_hash) == 64

    # BOM-less UTF-16 LE & UTF-16 BE
    utf16_le_raw = text.encode("utf-16-le")
    doc_le = extract_document_text("notes_le.md", utf16_le_raw)
    assert doc_le.text == text
    assert doc_le.sha256_hash == hashlib.sha256(utf16_le_raw).hexdigest()

    utf16_be_raw = text.encode("utf-16-be")
    doc_be = extract_document_text("notes_be.txt", utf16_be_raw)
    assert doc_be.text == text
    assert doc_be.sha256_hash == hashlib.sha256(utf16_be_raw).hexdigest()

    # Non-UTF-16 binary with NUL byte -> rejected
    with pytest.raises(ValueError, match="File appears to be binary or unreadable text"):
        extract_document_text("fake.txt", b"Header\x00BinaryPayload\x01\x02\x03")

    # High replacement-character ratio (>5% \ufffd) -> rejected
    bad_utf8 = b"ok " + (b"\x80\x81\x82\xff" * 4)
    with pytest.raises(ValueError, match="File appears to be binary or unreadable text"):
        extract_document_text("corrupt.md", bad_utf8)


# ---------------------------------------------------------------------------
# A2. Stage 1 Domain Models, Backward Compatibility & Readiness Advisories
# ---------------------------------------------------------------------------


def test_stage1_models_backward_compat_and_readiness_advisories() -> None:
    # Backward-compatible load of Milestone 2 JSON (no Stage 1 fields present)
    m2_payload = {
        "project_id": "proj_m2_legacy",
        "draft_snapshot": {
            "project_name": "Legacy Project",
            "coding_mode": "single",
            "codes": [
                {"code_id": "A", "name": "Alpha"},
                {"code_id": "B", "name": "Beta", "definition": "Has definition"},
            ],
        },
    }
    proj = ResearchProject.model_validate(m2_payload)
    assert proj.literature_sources == []
    assert proj.stage1_transcript == []
    assert proj.stage1_search_log == []
    assert proj.stage1_ai_calls_used == 0

    # Extra forbidden on LiteratureSourceRecord (blocks smuggling raw text)
    with pytest.raises(ValidationError):
        LiteratureSourceRecord(
            filename="paper.pdf",
            sha256_hash="a" * 64,
            original_chars=100,
            included_chars=100,
            raw_text="MUST BE FORBIDDEN",  # type: ignore[call-arg]
        )

    # CoDesignQuestionCard rejects >1 recommended option or <2 options
    with pytest.raises(ValidationError, match="at most one recommended"):
        CoDesignQuestionCard(
            question_id="q1",
            prompt="Pick one",
            options=[
                CoDesignOption(option_id="o1", label="One", is_recommended=True),
                CoDesignOption(option_id="o2", label="Two", is_recommended=True),
            ],
        )

    # Readiness advisories cover: missing definitions/rules, single-mode exhaustiveness, >35 load
    advisories = proj.readiness_advisories()
    adv_ids = {a.advisory_id for a in advisories}
    assert "incomplete_code_definitions" in adv_ids
    assert "single_mode_exhaustiveness" in adv_ids
    assert "cognitive_load_warning" not in adv_ids

    # Adding >35 fully documented codes including an Other code leaves only cognitive_load_warning
    full_codes = [
        CodeDefinition(
            code_id=f"C{i}",
            name=f"Code {i}",
            definition="Clear definition",
            include_when="Include rule",
            exclude_when="Exclude rule",
        )
        for i in range(1, 36)
    ] + [
        CodeDefinition(
            code_id="OTHER",
            name="Other",
            definition="Residual fallback",
            include_when="Does not fit C1..C35",
            exclude_when="Fits any main code",
        )
    ]
    big_proj = ResearchProject(
        draft_snapshot=ProtocolSnapshot(
            project_name="Big Study",
            coding_mode="single",
            codes=full_codes,
        )
    )
    big_adv_ids = {a.advisory_id for a in big_proj.readiness_advisories()}
    assert big_adv_ids == {"cognitive_load_warning"}


# ---------------------------------------------------------------------------
# A3. Prompt Builders & GeminiService (Code Validation, Retries, Search)
# ---------------------------------------------------------------------------


def test_prompts_and_conservative_code_validation() -> None:
    assert PROMPT_TEMPLATE_VERSION == "v2.0"
    assert len(coding_prompt_template_hash()) == 64
    assert len(codesign_prompt_template_hash()) == 64

    snap = ProtocolSnapshot(
        project_name="Hierarchy Study",
        coding_mode="single",
        allow_hierarchy=True,
        codes=[
            CodeDefinition(code_id="GRP_POL", name="Policy Group", is_assignable=False),
            CodeDefinition(
                code_id="ECON",
                name="Economic Frame",
                parent_id="GRP_POL",
                is_assignable=True,
                definition="Economic costs.",
            ),
            CodeDefinition(
                code_id="ENV",
                name="Environmental Frame",
                parent_id="GRP_POL",
                is_assignable=True,
                definition="Climate impact.",
            ),
        ],
    )
    sys_p, user_p = build_coding_prompt(snap, "Taxes will rise.", {"source": "editorial"})
    assert "VALID ASSIGNABLE CODE IDs:\nECON, ENV" in user_p
    assert "GRP_POL" in user_p
    assert "DO NOT ASSIGN" in user_p
    assert "editorial" in user_p
    assert "strict deductive" in sys_p.lower()

    # Exact & case-insensitive ID match works, deduplicating while preserving order
    codes, labels = validate_and_normalize_assigned_codes(["econ", "ECON"], snap)
    assert codes == ["ECON"]
    assert labels == ["Economic Frame"]

    # ZERO fuzzy matching to code names/labels
    with pytest.raises(ValueError, match="unknown or out-of-schema"):
        validate_and_normalize_assigned_codes(["Economic Frame"], snap)

    # Non-assignable grouping header rejected
    with pytest.raises(ValueError, match="non-assignable grouping header"):
        validate_and_normalize_assigned_codes(["GRP_POL"], snap)

    # Single-mode rejects >1 or 0
    with pytest.raises(ValueError, match="exactly 1"):
        validate_and_normalize_assigned_codes(["ECON", "ENV"], snap)

    # Multi-code respects allow_empty_multicode
    multi_allow = ProtocolSnapshot(
        project_name="Multi Allow",
        coding_mode="multi",
        allow_empty_multicode=True,
        codes=[CodeDefinition(code_id="ECON", name="Economic")],
    )
    assert validate_and_normalize_assigned_codes([], multi_allow) == ([], [])

    multi_disallow = ProtocolSnapshot(
        project_name="Multi Disallow",
        coding_mode="multi",
        allow_empty_multicode=False,
        codes=[CodeDefinition(code_id="ECON", name="Economic")],
    )
    with pytest.raises(ValueError, match="disallows empty assignments"):
        validate_and_normalize_assigned_codes([], multi_disallow)

    # Other prompt builders produce non-empty prompts cleanly
    proj = ResearchProject(draft_snapshot=snap)
    assert build_codesign_prompt(proj, {"q1": "o1"}, "Focus on framing")[1]
    assert build_explanation_prompt(snap, "Taxes rise", ["ECON"], "Why ECON?")[1]
    assert build_refinement_prompt(snap, "Case 1: human=ENV, ai=ECON", "Clarify overlap")[1]
    assert build_literature_discovery_prompt("climate framing")[1]


def test_gemini_service_retry_on_429_and_grounding_extraction(tmp_path: Path) -> None:
    class _TransientError(Exception):
        code = 429

    calls = {"count": 0}
    sleeps: list[float] = []

    class _FakeModels:
        def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
            calls["count"] += 1
            if calls["count"] == 1:
                raise _TransientError("Rate limit 429")
            if getattr(config, "tools", None):
                return SimpleNamespace(
                    text=json.dumps(
                        {
                            "suggestions": [
                                {
                                    "apa_citation": "Neuendorf, K. A. (2017). The content analysis guidebook.",
                                    "title": "The Content Analysis Guidebook",
                                    "url": "https://doi.org/10.4135/9781071873045",
                                    "relevance_note": "Standard content analysis reference.",
                                }
                            ]
                        }
                    ),
                    candidates=[
                        SimpleNamespace(
                            grounding_metadata=SimpleNamespace(
                                web_search_queries=["content analysis guidebook"],
                                grounding_chunks=[
                                    SimpleNamespace(
                                        web=SimpleNamespace(
                                            uri="https://doi.org/10.4135/9781071873045",
                                            title="SAGE Publications",
                                            domain="doi.org",
                                        )
                                    )
                                ],
                            )
                        )
                    ],
                )
            return SimpleNamespace(text='{"assigned_codes": ["ECON"]}')

    fake_client = SimpleNamespace(models=_FakeModels())
    settings = _make_settings(tmp_path)
    service = GeminiService(
        settings=settings,
        client=fake_client,
        sleep_fn=lambda d: sleeps.append(d),
        max_retries=3,
        base_backoff_seconds=0.5,
    )

    snap = ProtocolSnapshot(
        project_name="Retry Study",
        coding_mode="single",
        codes=[
            CodeDefinition(code_id="ECON", name="Economic"),
            CodeDefinition(code_id="ENV", name="Environmental"),
        ],
    )
    res = service.code_case(snap, "Budget deficit increases.")
    assert res.ai_error is None
    assert res.assigned_codes == ["ECON"]
    assert res.assigned_labels == ["Economic"]
    assert calls["count"] == 2
    assert sleeps == [0.5]

    search_res = service.suggest_literature_sources("content analysis")
    assert len(search_res.suggestions) == 1
    assert search_res.search_queries == ["content analysis guidebook"]
    assert len(search_res.grounding_attributions) == 1


# ---------------------------------------------------------------------------
# A4. Stage 1 Endpoints: Guards, Literature Firewall, Diff Resolution & Freeze
# ---------------------------------------------------------------------------


def test_stage1_endpoints_firewall_diff_resolution_and_freeze(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, MAX_STAGE1_AI_CALLS_PER_PROJECT=5)
    store = SQLiteStore(db_path=settings.SQLITE_DB_PATH)
    fake_gemini = _DeterministicFakeGeminiService()
    app = create_app(settings=settings, store=store, gemini_service=fake_gemini)

    with TestClient(app) as client:
        store.create_invite(code="S1-OWNER", row_quota=100, label="Owner")
        store.create_invite(code="S1-ZERO", row_quota=0, label="Zero Quota")
        headers = {"X-Invite-Code": "S1-OWNER"}

        # Create project
        create_resp = client.post(
            "/api/projects",
            headers=headers,
            json={
                "project_id": "proj_s1_flow",
                "project_name": "Climate Policy Framing",
                "stage0": {
                    "unit_preset": "short_survey_response",
                    "codesign_mode": "hybrid_literature",
                    "pii_handling_mode": "pii_local_strip",
                },
                "draft_snapshot": {
                    "project_name": "Climate Policy Framing",
                    "research_question": "What frames dominate public comments?",
                    "coding_mode": "single",
                    "codes": [],
                },
            },
        )
        assert create_resp.status_code == 201

        # 1. Compartment A live search NEVER mutates draft_snapshot or literature_sources
        search_resp = client.post(
            "/api/stage1/suggest-literature",
            headers=headers,
            json={
                "project_id": "proj_s1_flow",
                "research_topic": "Climate policy framing content analysis",
            },
        )
        assert search_resp.status_code == 200
        search_body = search_resp.json()
        assert len(search_body["suggestions"]) == 1
        assert search_body["project"]["draft_snapshot"]["codes"] == []
        assert search_body["project"]["literature_sources"] == []
        assert len(search_body["project"]["stage1_search_log"]) == 1
        assert search_body["stage1_ai_calls_used"] == 1

        # 2. Extract literature returns sha256_hash
        paper_bytes = b"Economic framing emphasizes costs and jobs. Environmental framing emphasizes emissions."
        paper_hash = hashlib.sha256(paper_bytes).hexdigest()
        ext_resp = client.post(
            "/api/files/extract-literature",
            headers=headers,
            files=[("files", ("framing_theory.txt", paper_bytes, "text/plain"))],
        )
        assert ext_resp.status_code == 200
        ext_doc = ext_resp.json()["documents"][0]
        assert ext_doc["sha256_hash"] == paper_hash

        # 3. Literature Firewall: unapproved source MUST be rejected with HTTP 400
        unregistered_resp = client.post(
            "/api/stage1/codesign",
            headers=headers,
            json={
                "project_id": "proj_s1_flow",
                "researcher_note": "Use this paper",
                "approved_sources": [
                    {
                        "sha256_hash": paper_hash,
                        "filename": "framing_theory.txt",
                        "included_text": ext_doc["included_text"],
                    }
                ],
            },
        )
        assert unregistered_resp.status_code == 400
        assert "firewall" in unregistered_resp.json()["detail"].lower()

        # Register source with approved_for_codesign=False -> STILL rejected with HTTP 400
        put_unapproved = client.put(
            "/api/projects/proj_s1_flow",
            headers=headers,
            json={
                "literature_sources": [
                    {
                        "filename": "framing_theory.txt",
                        "sha256_hash": paper_hash,
                        "original_chars": ext_doc["original_chars"],
                        "included_chars": ext_doc["included_chars"],
                        "was_truncated": False,
                        "tables_extracted": 0,
                        "approved_for_codesign": False,
                    }
                ]
            },
        )
        assert put_unapproved.status_code == 200
        assert (
            client.post(
                "/api/stage1/codesign",
                headers=headers,
                json={
                    "project_id": "proj_s1_flow",
                    "approved_sources": [
                        {
                            "sha256_hash": paper_hash,
                            "filename": "framing_theory.txt",
                            "included_text": ext_doc["included_text"],
                        }
                    ],
                },
            ).status_code
            == 400
        )

        # Explicitly approve source -> succeeds, and >65,000 chars is rejected with HTTP 400
        put_approved = client.put(
            "/api/projects/proj_s1_flow",
            headers=headers,
            json={
                "literature_sources": [
                    {
                        "filename": "framing_theory.txt",
                        "sha256_hash": paper_hash,
                        "original_chars": ext_doc["original_chars"],
                        "included_chars": ext_doc["included_chars"],
                        "was_truncated": False,
                        "tables_extracted": 0,
                        "approved_for_codesign": True,
                    }
                ]
            },
        )
        assert put_approved.status_code == 200
        assert put_approved.json()["literature_sources"][0]["approved_at_utc"] is not None

        too_long = client.post(
            "/api/stage1/codesign",
            headers=headers,
            json={
                "project_id": "proj_s1_flow",
                "approved_sources": [
                    {
                        "sha256_hash": paper_hash,
                        "filename": "framing_theory.txt",
                        "included_text": "X" * 65_001,
                    }
                ],
            },
        )
        assert too_long.status_code == 400

        # 4. Valid Compartment B co-design turn stores pending proposal WITHOUT mutating draft_snapshot
        cd_resp = client.post(
            "/api/stage1/codesign",
            headers=headers,
            json={
                "project_id": "proj_s1_flow",
                "researcher_note": "Draft initial frames from approved paper.",
                "approved_sources": [
                    {
                        "sha256_hash": paper_hash,
                        "filename": "framing_theory.txt",
                        "included_text": ext_doc["included_text"],
                    }
                ],
            },
        )
        assert cd_resp.status_code == 200
        cd_body = cd_resp.json()
        assert cd_body["turn"]["proposal_resolution"] == "pending"
        assert cd_body["turn"]["approved_source_hashes_used"] == [paper_hash]
        assert cd_body["project"]["draft_snapshot"]["codes"] == []  # NOT overwritten yet!

        # 5. Partially accept ONLY ECON + ENV (not OTHER)
        partial_resp = client.post(
            "/api/stage1/resolve-proposal",
            headers=headers,
            json={
                "project_id": "proj_s1_flow",
                "turn_index": 1,
                "action": "accept_selected",
                "selected_code_ids": ["ECON", "ENV"],
                "accept_protocol_settings": True,
                "rationale": "Testing selective diff acceptance first.",
            },
        )
        assert partial_resp.status_code == 200
        partial_proj = partial_resp.json()
        assert [c["code_id"] for c in partial_proj["draft_snapshot"]["codes"]] == ["ECON", "ENV"]
        assert partial_proj["stage1_transcript"][0]["proposal_resolution"] == "partially_accepted"
        assert any(
            entry["category"] == "codesign_proposal_resolution"
            for entry in partial_proj["decision_log"]
        )

        # 6. Freeze protocol via /api/stage1/freeze -> records snapshot_hash + prompt_template_hash
        freeze_resp = client.post(
            "/api/stage1/freeze",
            headers=headers,
            json={"project_id": "proj_s1_flow", "note": "Ready for Stage 2 calibration"},
        )
        assert freeze_resp.status_code == 200
        freeze_body = freeze_resp.json()
        assert freeze_body["version"]["version_id"] == "v1"
        assert freeze_body["version"]["prompt_template_hash"] == coding_prompt_template_hash()
        assert freeze_body["project"]["active_version_id"] == "v1"
        assert freeze_body["project"]["current_stage"] == 2

        # 7. Quota = 0 returns HTTP 403
        zero_proj = client.post(
            "/api/projects",
            headers={"X-Invite-Code": "S1-ZERO"},
            json={"project_id": "proj_zero_quota", "project_name": "Zero"},
        )
        assert zero_proj.status_code == 201
        assert (
            client.post(
                "/api/stage1/codesign",
                headers={"X-Invite-Code": "S1-ZERO"},
                json={"project_id": "proj_zero_quota"},
            ).status_code
            == 403
        )

        # 8. Exhaust MAX_STAGE1_AI_CALLS_PER_PROJECT -> HTTP 429
        for _ in range(3):
            r = client.post(
                "/api/stage1/suggest-literature",
                headers=headers,
                json={"project_id": "proj_s1_flow", "research_topic": "policy frames"},
            )
            assert r.status_code == 200
        cap_resp = client.post(
            "/api/stage1/codesign",
            headers=headers,
            json={"project_id": "proj_s1_flow"},
        )
        assert cap_resp.status_code == 429


def test_stage1_returns_503_when_gemini_api_key_missing(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, GEMINI_API_KEY=None)
    store = SQLiteStore(db_path=settings.SQLITE_DB_PATH)
    app = create_app(settings=settings, store=store)

    with TestClient(app) as client:
        store.create_invite(code="NO-KEY-TEST", row_quota=50)
        headers = {"X-Invite-Code": "NO-KEY-TEST"}
        assert (
            client.post(
                "/api/projects",
                headers=headers,
                json={"project_id": "proj_no_key", "project_name": "No Key"},
            ).status_code
            == 201
        )
        resp = client.post(
            "/api/stage1/codesign",
            headers=headers,
            json={"project_id": "proj_no_key"},
        )
        assert resp.status_code == 503
        assert (
            client.post(
                "/api/stage1/suggest-literature",
                headers=headers,
                json={"project_id": "proj_no_key", "research_topic": "climate frames"},
            ).status_code
            == 503
        )
