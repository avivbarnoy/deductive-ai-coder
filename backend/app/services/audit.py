from __future__ import annotations

from typing import Any

from app.core.config import Settings
from app.core.models import ResearchProject, utc_now


def build_audit_record(project: ResearchProject, settings: Settings) -> dict[str, Any]:
    """Assemble a complete, machine-readable, strictly PII-free JSON audit record.

    Raw participant text and raw uploaded literature article bodies are strictly excluded.
    """
    active_version = project.get_active_version()
    return {
        "schema_version": "2.0",
        "exported_at_utc": utc_now().isoformat(),
        "app_version": settings.APP_VERSION,
        "git_commit_sha": settings.GIT_COMMIT_SHA,
        "privacy_guarantee": {
            "raw_participant_text_stored": False,
            "raw_literature_bodies_stored": False,
            "inference_state_retention": (
                "Stateless 1-row isolated inference (store=False semantics); "
                "no cross-row conversation memory is persisted server-side."
            ),
        },
        "runtime_model_configuration": {
            "default_coding_model": settings.GEMINI_DEFAULT_MODEL,
            "codesign_model": settings.GEMINI_CODESIGN_MODEL,
            "secondary_calibration_model": settings.GEMINI_SECONDARY_MODEL,
            "coding_temperature": settings.GEMINI_CODING_TEMPERATURE,
            "thinking_level": settings.GEMINI_THINKING_LEVEL,
        },
        "project_id": project.project_id,
        "created_at_utc": project.created_at_utc.isoformat(),
        "updated_at_utc": project.updated_at_utc.isoformat(),
        "stage0": project.stage0.model_dump(mode="json"),
        "active_version_id": project.active_version_id,
        "active_protocol_version": (
            active_version.model_dump(mode="json") if active_version is not None else None
        ),
        "protocol_version_history": [v.model_dump(mode="json") for v in project.versions],
        "stage1": {
            "literature_sources_metadata": [
                src.model_dump(mode="json") for src in project.literature_sources
            ],
            "compartment_a_search_log": [
                entry.model_dump(mode="json") for entry in project.stage1_search_log
            ],
            "codesign_transcript": [
                turn.model_dump(mode="json") for turn in project.stage1_transcript
            ],
            "stage1_ai_calls_used": project.stage1_ai_calls_used,
        },
        "stage2": {
            "approved_version_id": project.stage2_approved_version_id,
            "gate_rationale": project.stage2_gate_rationale,
            "calibration_history": [
                run.model_dump(mode="json") for run in project.calibration_history
            ],
        },
        "stage3": {
            "batch_runs": [run.model_dump(mode="json") for run in project.batch_runs],
        },
        "decision_log": [entry.model_dump(mode="json") for entry in project.decision_log],
    }
