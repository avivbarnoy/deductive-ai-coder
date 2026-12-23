from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

from app.core.config import Settings
from app.core.models import (
    CoDesignQuestionCard,
    ProposedProtocolPatch,
    ProtocolSnapshot,
    ResearchProject,
)
from app.services.prompts import (
    build_codesign_prompt,
    build_coding_prompt,
    build_explanation_prompt,
    build_literature_discovery_prompt,
    build_refinement_prompt,
    codesign_prompt_template_hash,
)

TRANSIENT_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
TRANSIENT_STATUS_NAMES = frozenset({"RESOURCE_EXHAUSTED", "UNAVAILABLE", "DEADLINE_EXCEEDED"})


class GeminiNotConfiguredError(RuntimeError):
    """Raised when Gemini API calls are attempted without GEMINI_API_KEY configured."""


class GeminiServiceError(RuntimeError):
    """Raised when Gemini returns an invalid or unrecoverable provider response."""


class LiteratureSuggestionItem(BaseModel):
    """One APA 7 scholarly suggestion discovered via Compartment A live Google Search."""

    apa_citation: str
    title: str
    url: str
    relevance_note: str = ""


class GroundingAttribution(BaseModel):
    """Web grounding attribution returned by Google Search tool metadata."""

    title: str
    uri: str
    domain: str = ""


class LiteratureDiscoveryResult(BaseModel):
    """Result payload for Stage 1 Compartment A live Google Search discovery."""

    suggestions: list[LiteratureSuggestionItem] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    grounding_attributions: list[GroundingAttribution] = Field(default_factory=list)
    model_name: str


class CoDesignTurnResult(BaseModel):
    """Structured result of a single Stage 1 AI co-design interaction turn."""

    assistant_summary: str
    clarifying_questions: list[CoDesignQuestionCard] = Field(default_factory=list)
    proposed_patch: ProposedProtocolPatch | None = None
    model_name: str
    prompt_template_hash: str


class CodingCallResult(BaseModel):
    """Result of coding a single analysis unit in an isolated Gemini API call."""

    assigned_codes: list[str] = Field(default_factory=list)
    assigned_labels: list[str] = Field(default_factory=list)
    model_name: str
    raw_response_text: str = ""
    ai_error: str | None = None


class CaseExplanationResult(BaseModel):
    """On-demand Stage 2 protocol-grounded case explanation."""

    explanation: str
    model_name: str


class RefinementProposalResult(BaseModel):
    """Stage 2 disagreement-driven codebook refinement proposal."""

    assistant_summary: str
    proposed_patch: ProposedProtocolPatch
    model_name: str


def validate_and_normalize_assigned_codes(
    raw_codes: Any,
    snapshot: ProtocolSnapshot,
) -> tuple[list[str], list[str]]:
    """Apply conservative exact/case-insensitive assignable code_id cleanup ONLY.

    Zero fuzzy matching and zero matching against human-readable code names/labels.
    Raises ValueError on any unknown ID, non-assignable header, or mode cardinality violation.
    """
    if not isinstance(raw_codes, list):
        raise ValueError("Model response field 'assigned_codes' must be a JSON list of code_id strings.")

    assignable = snapshot.assignable_codes
    if not assignable:
        raise ValueError("Protocol snapshot contains no assignable codes.")

    lower_to_canonical = {code.code_id.lower(): code.code_id for code in assignable}
    canonical_to_name = {code.code_id: code.name for code in assignable}
    non_assignable_lower = {
        code.code_id.lower(): code.code_id for code in snapshot.codes if not code.is_assignable
    }

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_codes:
        if not isinstance(item, str):
            raise ValueError(f"Non-string code entry returned by model: {item!r}")
        token = item.strip()
        if not token:
            raise ValueError("Blank code_id string returned by model.")
        lower_token = token.lower()
        if lower_token in lower_to_canonical:
            canonical = lower_to_canonical[lower_token]
            if canonical not in seen:
                seen.add(canonical)
                cleaned.append(canonical)
        elif lower_token in non_assignable_lower:
            raise ValueError(
                f"Model returned non-assignable grouping header '{non_assignable_lower[lower_token]}'."
            )
        else:
            raise ValueError(f"Model returned unknown or out-of-schema code_id '{token}'.")

    if snapshot.coding_mode == "single":
        if len(cleaned) != 1:
            raise ValueError(
                f"Single-code mode requires exactly 1 valid assignable code_id; received {len(cleaned)}."
            )
    else:
        if not cleaned and not snapshot.allow_empty_multicode:
            raise ValueError(
                "Multi-code protocol disallows empty assignments (allow_empty_multicode=False), "
                "but model returned an empty code list."
            )

    labels = [canonical_to_name[cid] for cid in cleaned]
    return cleaned, labels


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from model output, safely stripping optional markdown fences."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Model returned an empty response.")

    # Strip ```json ... ``` fences if present
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("Model response did not contain a valid JSON object.")
        parsed = json.loads(text[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError("Expected top-level JSON object from model.")
    return parsed


def _build_thinking_config(level: str | None) -> types.ThinkingConfig | None:
    if not level:
        return None
    mapping = {
        "minimal": types.ThinkingLevel.MINIMAL,
        "low": types.ThinkingLevel.LOW,
        "medium": types.ThinkingLevel.MEDIUM,
        "high": types.ThinkingLevel.HIGH,
    }
    enum_val = mapping.get(level.strip().lower())
    if enum_val is None:
        return None
    return types.ThinkingConfig(thinking_level=enum_val)


def _is_transient_provider_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if isinstance(code, int) and code in TRANSIENT_HTTP_CODES:
        return True
    status = getattr(exc, "status", None)
    if isinstance(status, str) and status.upper() in TRANSIENT_STATUS_NAMES:
        return True
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    return False


def _codesign_response_json_schema() -> dict[str, Any]:
    code_def_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "code_id": {"type": "string"},
            "name": {"type": "string"},
            "definition": {"type": "string"},
            "include_when": {"type": "string"},
            "exclude_when": {"type": "string"},
            "examples": {"type": "string"},
            "parent_id": {"type": ["string", "null"]},
            "is_assignable": {"type": "boolean"},
        },
        "required": ["code_id", "name"],
    }
    patch_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "general_instructions": {"type": "string"},
            "coding_mode": {"type": "string", "enum": ["single", "multi"]},
            "allow_hierarchy": {"type": "boolean"},
            "allow_empty_multicode": {"type": "boolean"},
            "codes": {"type": "array", "items": code_def_schema},
            "change_rationale": {"type": "string"},
        },
        "required": ["coding_mode", "codes", "change_rationale"],
    }
    option_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "option_id": {"type": "string"},
            "label": {"type": "string"},
            "description": {"type": "string"},
            "is_recommended": {"type": "boolean"},
        },
        "required": ["option_id", "label"],
    }
    card_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "question_id": {"type": "string"},
            "prompt": {"type": "string"},
            "options": {"type": "array", "items": option_schema, "minItems": 2, "maxItems": 5},
            "allow_custom_text": {"type": "boolean"},
        },
        "required": ["question_id", "prompt", "options"],
    }
    return {
        "type": "object",
        "properties": {
            "assistant_summary": {"type": "string"},
            "clarifying_questions": {"type": "array", "items": card_schema, "maxItems": 3},
            "proposed_patch": {"anyOf": [patch_schema, {"type": "null"}]},
        },
        "required": ["assistant_summary", "clarifying_questions", "proposed_patch"],
    }


def _refinement_response_json_schema() -> dict[str, Any]:
    full_schema = _codesign_response_json_schema()
    patch_schema = full_schema["properties"]["proposed_patch"]["anyOf"][0]
    return {
        "type": "object",
        "properties": {
            "assistant_summary": {"type": "string"},
            "proposed_patch": patch_schema,
        },
        "required": ["assistant_summary", "proposed_patch"],
    }


def _extract_grounding_metadata(response: Any) -> tuple[list[str], list[GroundingAttribution]]:
    """Safely extract web search queries and grounded web URIs/titles from response metadata."""
    queries: list[str] = []
    attributions: list[GroundingAttribution] = []
    seen_uris: set[str] = set()

    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        gm = getattr(candidate, "grounding_metadata", None)
        if gm is None:
            continue
        for q in getattr(gm, "web_search_queries", None) or []:
            q_str = str(q).strip()
            if q_str and q_str not in queries:
                queries.append(q_str)
        for chunk in getattr(gm, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            if web is None:
                continue
            uri = str(getattr(web, "uri", "") or "").strip()
            title = str(getattr(web, "title", "") or "").strip()
            domain = str(getattr(web, "domain", "") or "").strip()
            if uri and uri not in seen_uris:
                seen_uris.add(uri)
                attributions.append(
                    GroundingAttribution(
                        title=title or domain or uri,
                        uri=uri,
                        domain=domain,
                    )
                )
    return queries, attributions


class GeminiService:
    """Stateless wrapper around the official google-genai SDK with clean DI for offline testing.

    Every coding call executes an isolated stateless `models.generate_content` request with zero
    server-side conversation storage (`store=False` semantics) and exponential-backoff retry on
    transient 429/503 provider responses.
    """

    def __init__(
        self,
        settings: Settings,
        client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_retries: int = 3,
        base_backoff_seconds: float = 0.75,
    ) -> None:
        self._settings = settings
        self._client = client
        self._sleep = sleep_fn
        self._max_retries = max(1, max_retries)
        self._base_backoff_seconds = base_backoff_seconds

    @property
    def is_configured(self) -> bool:
        return self._client is not None or self._settings.gemini_configured

    def _get_client(self) -> Any:
        if self._client is None:
            if not self._settings.gemini_configured or self._settings.GEMINI_API_KEY is None:
                raise GeminiNotConfiguredError(
                    "GEMINI_API_KEY is not configured on this server."
                )
            self._client = genai.Client(
                api_key=self._settings.GEMINI_API_KEY.get_secret_value().strip()
            )
        return self._client

    def _generate_with_retry(
        self,
        *,
        model: str,
        contents: str,
        config: types.GenerateContentConfig,
    ) -> Any:
        client = self._get_client()
        last_exc: Exception | None = None
        for attempt in range(self._max_retries):
            try:
                return client.models.generate_content(
                    model=model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < self._max_retries and _is_transient_provider_error(exc):
                    self._sleep(self._base_backoff_seconds * (2**attempt))
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def suggest_literature_sources(
        self,
        research_topic: str,
        study_context: str = "",
        unit_of_analysis: str = "",
        model_override: str | None = None,
    ) -> LiteratureDiscoveryResult:
        """Compartment A live Google Search APA 7 literature discovery."""
        model_name = (model_override or self._settings.GEMINI_CODESIGN_MODEL).strip()
        system_instruction, user_prompt = build_literature_discovery_prompt(
            research_topic=research_topic,
            study_context=study_context,
            unit_of_analysis=unit_of_analysis,
        )
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.2,
            tools=[types.Tool(google_search=types.GoogleSearch())],
        )

        try:
            response = self._generate_with_retry(
                model=model_name,
                contents=user_prompt,
                config=config,
            )
        except GeminiNotConfiguredError:
            raise
        except (genai_errors.APIError, Exception) as exc:
            raise GeminiServiceError(f"Gemini literature search failed: {exc}") from exc

        queries, attributions = _extract_grounding_metadata(response)
        raw_text = str(getattr(response, "text", "") or "").strip()

        suggestions: list[LiteratureSuggestionItem] = []
        try:
            payload = _extract_json_object(raw_text)
            raw_items = payload.get("suggestions", [])
            if isinstance(raw_items, list):
                for item in raw_items:
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title", "")).strip()
                    apa = str(item.get("apa_citation", "")).strip()
                    url = str(item.get("url", "")).strip()
                    relevance = str(item.get("relevance_note", "")).strip()
                    if (title or apa) and url.startswith(("http://", "https://")):
                        suggestions.append(
                            LiteratureSuggestionItem(
                                apa_citation=apa or title,
                                title=title or apa,
                                url=url,
                                relevance_note=relevance,
                            )
                        )
        except ValueError:
            suggestions = []

        # Fallback: if model returned grounded chunks without valid JSON, surface verified chunks directly
        if not suggestions and attributions:
            for attr in attributions[:8]:
                suggestions.append(
                    LiteratureSuggestionItem(
                        apa_citation=f"{attr.title}. {attr.uri}",
                        title=attr.title,
                        url=attr.uri,
                        relevance_note="Grounded web result returned by Google Search. Verify full bibliographic metadata before citing.",
                    )
                )

        return LiteratureDiscoveryResult(
            suggestions=suggestions,
            search_queries=queries,
            grounding_attributions=attributions,
            model_name=model_name,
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
        """Execute one Stage 1 Compartment B structured co-design turn."""
        model_name = (model_override or self._settings.GEMINI_CODESIGN_MODEL).strip()
        system_instruction, user_prompt = build_codesign_prompt(
            project=project,
            researcher_selected_options=researcher_selected_options,
            researcher_note=researcher_note,
            approved_literature_text=approved_literature_text,
            approved_source_names=approved_source_names,
        )
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.2,
            response_mime_type="application/json",
            response_json_schema=_codesign_response_json_schema(),
            thinking_config=_build_thinking_config(self._settings.GEMINI_THINKING_LEVEL),
        )

        try:
            response = self._generate_with_retry(
                model=model_name,
                contents=user_prompt,
                config=config,
            )
            payload = _extract_json_object(str(getattr(response, "text", "") or ""))
        except GeminiNotConfiguredError:
            raise
        except Exception as exc:
            raise GeminiServiceError(f"Gemini co-design request failed: {exc}") from exc

        assistant_summary = str(payload.get("assistant_summary", "")).strip()
        if not assistant_summary:
            raise GeminiServiceError("Gemini co-design response was missing assistant_summary.")

        cards: list[CoDesignQuestionCard] = []
        for raw_card in (payload.get("clarifying_questions") or [])[:3]:
            try:
                cards.append(CoDesignQuestionCard.model_validate(raw_card))
            except ValidationError as exc:
                raise GeminiServiceError(f"Invalid clarifying question card from model: {exc}") from exc

        proposed_patch: ProposedProtocolPatch | None = None
        raw_patch = payload.get("proposed_patch")
        if raw_patch is not None:
            try:
                proposed_patch = ProposedProtocolPatch.model_validate(raw_patch)
                # Also validate applying the patch onto a copy of the project's draft snapshot
                project.draft_snapshot.model_copy(
                    update={
                        "general_instructions": proposed_patch.general_instructions,
                        "coding_mode": proposed_patch.coding_mode,
                        "allow_hierarchy": proposed_patch.allow_hierarchy,
                        "allow_empty_multicode": proposed_patch.allow_empty_multicode,
                        "codes": proposed_patch.codes,
                    }
                )
            except ValidationError as exc:
                raise GeminiServiceError(
                    f"Proposed codebook patch failed ProtocolSnapshot validation: {exc}"
                ) from exc

        return CoDesignTurnResult(
            assistant_summary=assistant_summary,
            clarifying_questions=cards,
            proposed_patch=proposed_patch,
            model_name=model_name,
            prompt_template_hash=codesign_prompt_template_hash(),
        )

    def code_case(
        self,
        snapshot: ProtocolSnapshot,
        text: str,
        context: dict[str, str] | None = None,
        model_override: str | None = None,
    ) -> CodingCallResult:
        """Code one single unit in an isolated stateless Gemini call with strict schema enforcement."""
        model_name = (model_override or self._settings.GEMINI_DEFAULT_MODEL).strip()
        assignable_ids = [code.code_id for code in snapshot.assignable_codes]
        if not assignable_ids:
            return CodingCallResult(
                assigned_codes=[],
                assigned_labels=[],
                model_name=model_name,
                ai_error="Protocol snapshot has no assignable codes.",
            )

        system_instruction, user_prompt = build_coding_prompt(
            snapshot=snapshot,
            response_text=text,
            contextual_data=context,
        )
        coding_schema: dict[str, Any] = {
            "type": "object",
            "properties": {
                "assigned_codes": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": assignable_ids,
                    },
                }
            },
            "required": ["assigned_codes"],
        }
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=self._settings.GEMINI_CODING_TEMPERATURE,
            response_mime_type="application/json",
            response_json_schema=coding_schema,
            thinking_config=_build_thinking_config(self._settings.GEMINI_THINKING_LEVEL),
        )

        try:
            response = self._generate_with_retry(
                model=model_name,
                contents=user_prompt,
                config=config,
            )
        except GeminiNotConfiguredError:
            raise
        except Exception as exc:
            return CodingCallResult(
                assigned_codes=[],
                assigned_labels=[],
                model_name=model_name,
                ai_error=f"Provider error: {exc}",
            )

        raw_text = str(getattr(response, "text", "") or "").strip()
        try:
            payload = _extract_json_object(raw_text)
            assigned_codes, assigned_labels = validate_and_normalize_assigned_codes(
                payload.get("assigned_codes"),
                snapshot,
            )
        except ValueError as exc:
            return CodingCallResult(
                assigned_codes=[],
                assigned_labels=[],
                model_name=model_name,
                raw_response_text=raw_text,
                ai_error=f"Coding validation error: {exc}",
            )

        return CodingCallResult(
            assigned_codes=assigned_codes,
            assigned_labels=assigned_labels,
            model_name=model_name,
            raw_response_text=raw_text,
            ai_error=None,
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
        """Generate an on-demand protocol-grounded explanation for one calibration case."""
        model_name = (model_override or self._settings.GEMINI_CODESIGN_MODEL).strip()
        system_instruction, user_prompt = build_explanation_prompt(
            snapshot=snapshot,
            response_text=response_text,
            assigned_codes=assigned_codes,
            question=question,
            contextual_data=contextual_data,
        )
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.1,
            thinking_config=_build_thinking_config(self._settings.GEMINI_THINKING_LEVEL),
        )

        try:
            response = self._generate_with_retry(
                model=model_name,
                contents=user_prompt,
                config=config,
            )
        except GeminiNotConfiguredError:
            raise
        except Exception as exc:
            raise GeminiServiceError(f"Gemini explanation request failed: {exc}") from exc

        explanation = str(getattr(response, "text", "") or "").strip()
        if not explanation:
            raise GeminiServiceError("Gemini returned an empty case explanation.")
        return CaseExplanationResult(explanation=explanation, model_name=model_name)

    def propose_disagreement_refinement(
        self,
        snapshot: ProtocolSnapshot,
        disagreement_cases_text: str,
        researcher_guidance: str = "",
        model_override: str | None = None,
    ) -> RefinementProposalResult:
        """Propose a validated ProposedProtocolPatch from ALL Stage 2 disagreement cases."""
        model_name = (model_override or self._settings.GEMINI_CODESIGN_MODEL).strip()
        system_instruction, user_prompt = build_refinement_prompt(
            snapshot=snapshot,
            disagreement_cases_text=disagreement_cases_text,
            researcher_guidance=researcher_guidance,
        )
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.2,
            response_mime_type="application/json",
            response_json_schema=_refinement_response_json_schema(),
            thinking_config=_build_thinking_config(self._settings.GEMINI_THINKING_LEVEL),
        )

        try:
            response = self._generate_with_retry(
                model=model_name,
                contents=user_prompt,
                config=config,
            )
            payload = _extract_json_object(str(getattr(response, "text", "") or ""))
            assistant_summary = str(payload.get("assistant_summary", "")).strip()
            if not assistant_summary:
                raise ValueError("Missing assistant_summary in refinement response.")
            proposed_patch = ProposedProtocolPatch.model_validate(payload.get("proposed_patch"))
        except GeminiNotConfiguredError:
            raise
        except Exception as exc:
            raise GeminiServiceError(f"Gemini refinement proposal failed: {exc}") from exc

        return RefinementProposalResult(
            assistant_summary=assistant_summary,
            proposed_patch=proposed_patch,
            model_name=model_name,
        )


def get_gemini_service(request_app_state: Any) -> GeminiService:
    """Resolve the active GeminiService from FastAPI app.state (creating lazily if absent)."""
    service = getattr(request_app_state, "gemini_service", None)
    if service is None:
        service = GeminiService(settings=request_app_state.settings)
        request_app_state.gemini_service = service
    return service
