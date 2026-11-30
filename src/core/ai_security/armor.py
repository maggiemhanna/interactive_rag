"""Google Cloud Model Armor and Cloud DLP screening for prompts, chunks, ingestion, and outputs (Pillar 3: AI Security).

Provides regional, fail-closed runtime inspection across four RAG stages:
1. **Input Screening (`screen_user_prompt`)**: Blocks prompt injection / jailbreak attempts,
   malicious URIs, RAI violations, and CSAM before invoking Vertex AI Gemini.
2. **Ingestion PII Redaction (`sanitize_ingestion_texts`)**: Masks sensitive PII/secrets in
   extracted document page text via Model Armor SDP prior to chunking and vector embedding.
3. **Retrieval Inspection (`screen_chunk_text`, `sanitize_chunk_text`, `sanitize_retrieved_documents`)**:
   Evaluates retrieved chunks via `sanitize_user_prompt` to quarantine indirect prompt injection,
   malicious URIs, CSAM, and optional RAI matches while masking residual SDP `[INFO_TYPE]` spans.
4. **Output Filtering (`sanitize_model_output`)**: Screens final LLM answers and redacts any
   residual sensitive data prior to JSON or SSE emission.
"""

from concurrent.futures import ThreadPoolExecutor
import contextvars
from dataclasses import dataclass
import os
import re
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

from google.cloud import modelarmor_v1
from langchain_core.documents import Document

from src.core.ai_security.safety import (
    INTERNAL_ERROR_MESSAGE,
    PROMPT_BLOCKED_MESSAGE,
    SAFETY_REFUSAL_MESSAGE,
)
from src.core.compliance.audit import emit_audit_event
from src.core.compliance.residency import validate_gcp_region
from src.core.compliance.state import (
    mark_model_armor_active,
    mark_pii_filtered,
    record_guardrail_action,
)
from src.core.config import (
    get_google_cloud_project,
    get_model_armor_location,
    get_model_armor_template_id,
    is_chunk_block_on_rai_enabled,
    is_cloud_run,
    is_model_armor_fail_closed,
)
from src.core.logger import setup_logging

logger = setup_logging(name="ai_security.armor")

_INGEST_SEGMENT_MAX_CHARS = 32768

_TEMPLATE_PATH_RE = re.compile(
    r"^projects/(?P<project>[^/]+)/locations/(?P<location>[^/]+)/templates/(?P<template>[^/]+)$"
)

_client_lock = threading.Lock()
_model_armor_clients: Dict[str, modelarmor_v1.ModelArmorClient] = {}


class SecurityScreeningUnavailableError(RuntimeError):
    """Raised when `MODEL_ARMOR_FAIL_CLOSED=true` and Model Armor or Cloud DLP screening is unavailable."""

    def __init__(self, message: str, reason: str = "model_armor_unavailable") -> None:
        """Initializes the fail-closed screening unavailability exception.

        Args:
            message: Diagnostic description logged server-side (never exposed raw to clients).
            reason: Machine-readable audit reason code (e.g., `'missing_model_armor_config'`, `'model_armor_error'`).
        """
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class ScreeningDecision:
    """Structured outcome returned by Model Armor prompt screening and output sanitization.

    Attributes:
        allowed: True when the text may proceed; False when blocked by policy or error.
        text: Sanitized/de-identified text when `allowed=True`, or refusal text when `allowed=False`.
        blocked_reason: Machine-readable identifier of the primary blocking filter, if blocked.
        redacted: True when Cloud DLP / SDP replaced sensitive spans with `[INFO_TYPE]` tokens.
        triggered_filters: Tuple of `(filter_name, action, details_tuple)` entries triggered on this call.
    """

    allowed: bool
    text: str
    blocked_reason: Optional[str] = None
    redacted: bool = False
    triggered_filters: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = ()


def _resolve_model_armor_target() -> Optional[Tuple[str, str]]:
    """Resolves `(template_resource_name, location)` for Model Armor, or `None` when unconfigured.

    Accepts either a full resource path (`projects/.../locations/.../templates/...`) or a short
    template ID combined with `GOOGLE_CLOUD_PROJECT` and `MODEL_ARMOR_LOCATION`, enforcing single-region
    data residency on the resolved location.

    Returns:
        Tuple of `(full_template_name, validated_gcp_region)`, or `None` if `MODEL_ARMOR_TEMPLATE_ID` is empty.

    Raises:
        ValueError: If the template location is `'global'` or a multi-region identifier.
        RuntimeError: If a short template ID is provided without `GOOGLE_CLOUD_PROJECT`.
    """
    raw_template = get_model_armor_template_id()
    if not raw_template:
        return None

    match = _TEMPLATE_PATH_RE.match(raw_template)
    if match:
        return raw_template, validate_gcp_region(match.group("location"))

    project = get_google_cloud_project()
    location = validate_gcp_region(get_model_armor_location())
    if not project:
        raise RuntimeError(
            "GOOGLE_CLOUD_PROJECT must be set when MODEL_ARMOR_TEMPLATE_ID is a short template ID."
        )
    return f"projects/{project}/locations/{location}/templates/{raw_template}", location


def _get_model_armor_client(location: str) -> modelarmor_v1.ModelArmorClient:
    """Returns a cached regional `ModelArmorClient` bound to `modelarmor.<location>.rep.googleapis.com`.

    Args:
        location: Validated single-region GCP identifier (e.g., `'us-central1'`).

    Returns:
        Thread-safe cached `modelarmor_v1.ModelArmorClient` for `location`.
    """
    client = _model_armor_clients.get(location)
    if client is not None:
        return client

    with _client_lock:
        client = _model_armor_clients.get(location)
        if client is None:
            endpoint = f"modelarmor.{location}.rep.googleapis.com"
            client = modelarmor_v1.ModelArmorClient(
                client_options={"api_endpoint": endpoint}
            )
            _model_armor_clients[location] = client
            logger.info(f"Initialized ModelArmorClient for regional endpoint '{endpoint}'.")
        return client


def _has_proto_field(msg: Any, field_name: str) -> bool:
    """Safely checks whether a proto-plus message or test double populates `field_name`.

    Args:
        msg: Protobuf / proto-plus message wrapper or mock object.
        field_name: Name of the submessage field to check.

    Returns:
        True when `field_name` is present and non-None on `msg`.
    """
    if "_pb" in getattr(msg, "__dict__", {}):
        return field_name in msg
    try:
        if field_name in msg:
            return True
    except TypeError:
        pass
    val = getattr(msg, field_name, None)
    return val is not None


def _extract_matched_rai_types(rai_res: Any) -> Tuple[str, ...]:
    """Extracts matched Responsible AI subcategory names from a Model Armor `RaiFilterResult`.

    Handles both explicit `entry.filter_type` enum values and live Model Armor map responses
    where `entry.filter_type` defaults to `RAI_FILTER_TYPE_UNSPECIFIED` and the subcategory
    identifier is carried in the `rai_filter_type_results` map key (e.g., `'hate_speech'`,
    `'harassment'`, `'sexually_explicit'`, `'dangerous'`).

    Args:
        rai_res: `modelarmor_v1.RaiFilterResult` message from `filter_results`.

    Returns:
        Sorted deduplicated tuple of matched category names (e.g., `('DANGEROUS', 'HARASSMENT')`).
    """
    match_found = modelarmor_v1.FilterMatchState.MATCH_FOUND
    type_results = getattr(rai_res, "rai_filter_type_results", None) or {}
    matched: List[str] = []
    if hasattr(type_results, "items"):
        for key, entry in type_results.items():
            if getattr(entry, "match_state", None) == match_found:
                ft = getattr(entry, "filter_type", None)
                ft_name = (getattr(ft, "name", None) or "").strip().upper()
                if ft_name in {"", "RAI_FILTER_TYPE_UNSPECIFIED", "0", "NONE"}:
                    ft_name = str(key).strip().upper()
                if ft_name and ft_name not in {"RAI_FILTER_TYPE_UNSPECIFIED", "0", "NONE"}:
                    matched.append(ft_name)
    return tuple(sorted(set(matched)))


def _inspect_sanitization_result(
    sanitization_result: Any,
    original_text: str,
    block_message_for_pi: str,
) -> ScreeningDecision:
    """Evaluates per-filter Model Armor results, blocking threats while preserving SDP de-identified text.

    Args:
        sanitization_result: `modelarmor_v1.SanitizationResult` returned by Model Armor.
        original_text: Unmodified input prompt or model output string.
        block_message_for_pi: User-facing refusal string used if prompt-injection or URI filters match.

    Returns:
        `ScreeningDecision` describing whether the text is allowed, redacted, or blocked.
    """
    match_found = modelarmor_v1.FilterMatchState.MATCH_FOUND
    filter_results = getattr(sanitization_result, "filter_results", None) or {}

    pi_matched = False
    uri_matched = False
    rai_matched = False
    rai_types: List[str] = []
    csam_matched = False
    deidentified_text: Optional[str] = None
    sdp_inspect_only_matched = False

    for filter_result in filter_results.values():
        if _has_proto_field(filter_result, "pi_and_jailbreak_filter_result"):
            pi_res = filter_result.pi_and_jailbreak_filter_result
            if getattr(pi_res, "match_state", None) == match_found:
                pi_matched = True

        if _has_proto_field(filter_result, "malicious_uri_filter_result"):
            uri_res = filter_result.malicious_uri_filter_result
            if getattr(uri_res, "match_state", None) == match_found:
                uri_matched = True

        if _has_proto_field(filter_result, "rai_filter_result"):
            rai_res = filter_result.rai_filter_result
            if getattr(rai_res, "match_state", None) == match_found:
                rai_matched = True
                rai_types.extend(_extract_matched_rai_types(rai_res))

        if _has_proto_field(filter_result, "csam_filter_filter_result"):
            csam_res = filter_result.csam_filter_filter_result
            if getattr(csam_res, "match_state", None) == match_found:
                csam_matched = True

        if _has_proto_field(filter_result, "sdp_filter_result"):
            sdp_res = filter_result.sdp_filter_result
            if _has_proto_field(sdp_res, "deidentify_result"):
                deid = sdp_res.deidentify_result
                if getattr(deid, "match_state", None) == match_found:
                    candidate = getattr(getattr(deid, "data", None), "text", None)
                    if candidate is not None:
                        deidentified_text = candidate
            elif _has_proto_field(sdp_res, "inspect_result"):
                insp = sdp_res.inspect_result
                if getattr(insp, "match_state", None) == match_found:
                    sdp_inspect_only_matched = True

    triggered: List[Tuple[str, str, Tuple[str, ...]]] = []
    if pi_matched:
        triggered.append(("pi_and_jailbreak", "blocked", ()))
    if uri_matched:
        triggered.append(("malicious_uri", "blocked", ()))
    if rai_matched:
        triggered.append(("rai", "blocked", tuple(sorted(set(rai_types)))))
    if csam_matched:
        triggered.append(("csam", "blocked", ()))
    if deidentified_text is not None and deidentified_text != original_text:
        triggered.append(("sdp", "redacted", ()))
    elif sdp_inspect_only_matched and deidentified_text is None:
        triggered.append(("sdp", "blocked", ()))

    blocking_filters = [flt for flt, act, _ in triggered if act == "blocked"]
    if blocking_filters:
        primary_reason = blocking_filters[0]
        refusal_text = (
            block_message_for_pi
            if primary_reason in {"pi_and_jailbreak", "malicious_uri"}
            else SAFETY_REFUSAL_MESSAGE
        )
        return ScreeningDecision(
            allowed=False,
            text=refusal_text,
            blocked_reason=primary_reason,
            triggered_filters=tuple(triggered),
        )

    if deidentified_text is not None:
        return ScreeningDecision(
            allowed=True,
            text=deidentified_text,
            redacted=(deidentified_text != original_text),
            triggered_filters=tuple(triggered),
        )

    # Fallback if top-level match_found was set without populated per-filter details
    if getattr(sanitization_result, "filter_match_state", None) == match_found:
        return ScreeningDecision(
            allowed=False,
            text=block_message_for_pi,
            blocked_reason="model_armor_policy",
            triggered_filters=(("model_armor_policy", "blocked", ()),),
        )

    return ScreeningDecision(allowed=True, text=original_text)


def ensure_screening_available(
    *,
    stage: Optional[str] = None,
    audit_event_type: str = "security.screening_unavailable",
    fail_closed: Optional[bool] = None,
    **audit_fields: Any,
) -> Optional[Tuple[str, str]]:
    """Resolves the Model Armor target and enforces fail-closed availability when configured.

    Called prior to opening SSE streams and reused across prompt, ingestion, retrieval chunk,
    and output screening functions so missing or invalid Model Armor configuration fails closed
    immediately with HTTP 503 (`SecurityScreeningUnavailableError`).

    Args:
        stage: Optional pipeline stage (`'input'`, `'ingest'`, `'retrieval'`, or `'output'`)
            recorded in guardrail actions when fail-closed configuration is missing or invalid.
        audit_event_type: Structured audit event name emitted when screening is unavailable.
        fail_closed: Optional explicit fail-closed override; defaults to `is_model_armor_fail_closed()`.
        **audit_fields: Additional PII-free metadata fields included in the audit event.

    Returns:
        Tuple of `(full_template_name, validated_gcp_region)`, or `None` when
        `MODEL_ARMOR_TEMPLATE_ID` is unset and fail-closed mode is disabled.

    Raises:
        SecurityScreeningUnavailableError: If fail-closed mode is active and
            `MODEL_ARMOR_TEMPLATE_ID` is unset or misconfigured.
        ValueError: If fail-closed mode is disabled and the configured location is invalid.
        RuntimeError: If fail-closed mode is disabled and `GOOGLE_CLOUD_PROJECT` is missing for a short ID.
    """
    effective_fail_closed = (
        is_model_armor_fail_closed() if fail_closed is None else bool(fail_closed)
    )
    try:
        target = _resolve_model_armor_target()
    except Exception as e:
        if not effective_fail_closed:
            raise
        logger.error(f"Invalid Model Armor configuration with MODEL_ARMOR_FAIL_CLOSED=true: {e}")
        if stage:
            record_guardrail_action("invalid_model_armor_config", "blocked", stage=stage)
        emit_audit_event(
            audit_event_type,
            severity="ERROR",
            status="screening_unavailable",
            reason="invalid_model_armor_config",
            **audit_fields,
        )
        raise SecurityScreeningUnavailableError(
            "Model Armor configuration is invalid while MODEL_ARMOR_FAIL_CLOSED=true.",
            reason="invalid_model_armor_config",
        ) from e

    if target is None:
        if effective_fail_closed:
            logger.error(
                "MODEL_ARMOR_TEMPLATE_ID is unset with MODEL_ARMOR_FAIL_CLOSED=true; failing closed."
            )
            if stage:
                record_guardrail_action("missing_model_armor_config", "blocked", stage=stage)
            emit_audit_event(
                audit_event_type,
                severity="ERROR",
                status="screening_unavailable",
                reason="missing_model_armor_config",
                **audit_fields,
            )
            raise SecurityScreeningUnavailableError(
                "MODEL_ARMOR_TEMPLATE_ID is unset while MODEL_ARMOR_FAIL_CLOSED=true.",
                reason="missing_model_armor_config",
            )
        if is_cloud_run():
            logger.warning(
                f"MODEL_ARMOR_TEMPLATE_ID is unset in Cloud Run; skipping Model Armor {stage or 'security'} check."
            )
        return None

    return target


def screen_user_prompt(prompt: str) -> ScreeningDecision:
    """Screens an incoming user prompt via Google Cloud Model Armor (`sanitize_user_prompt`).

    Records per-request guardrail actions and PII-free SHA-256 audit events when a prompt
    is blocked or when Model Armor encounters a runtime failure.

    Args:
        prompt: Validated user prompt string prior to LLM invocation.

    Returns:
        `ScreeningDecision` indicating whether the prompt is allowed or blocked.

    Raises:
        SecurityScreeningUnavailableError: When `MODEL_ARMOR_FAIL_CLOSED=true` and Model Armor
            is unconfigured or returns an upstream API error.
    """
    fail_closed = is_model_armor_fail_closed()
    target = ensure_screening_available(
        stage="input",
        audit_event_type="security.prompt_screening_error",
        prompt=prompt,
    )
    if target is None:
        return ScreeningDecision(allowed=True, text=prompt)

    template_name, location = target
    try:
        client = _get_model_armor_client(location)
        request = modelarmor_v1.SanitizeUserPromptRequest(
            name=template_name,
            user_prompt_data=modelarmor_v1.DataItem(text=prompt),
        )
        response = client.sanitize_user_prompt(request=request)
        mark_model_armor_active(True)
        decision = _inspect_sanitization_result(
            sanitization_result=response.sanitization_result,
            original_text=prompt,
            block_message_for_pi=PROMPT_BLOCKED_MESSAGE,
        )
        for flt, act, details in decision.triggered_filters:
            record_guardrail_action(flt, act, stage="input", details=list(details))
        if decision.redacted:
            mark_pii_filtered(True)
        if not decision.allowed:
            logger.warning(
                f"Model Armor blocked user prompt (reason={decision.blocked_reason})."
            )
            emit_audit_event(
                "security.prompt_blocked",
                severity="WARNING",
                status="blocked",
                reason=decision.blocked_reason,
                prompt=prompt,
            )
        return decision
    except SecurityScreeningUnavailableError:
        raise
    except Exception as e:
        logger.error(f"Model Armor prompt screening failed: {e}")
        record_guardrail_action("model_armor_error", "blocked", stage="input")
        emit_audit_event(
            "security.prompt_screening_error",
            severity="ERROR",
            status="screening_unavailable" if fail_closed else "error",
            reason="model_armor_error",
            prompt=prompt,
        )
        if fail_closed:
            raise SecurityScreeningUnavailableError(
                "Model Armor prompt screening failed.",
                reason="model_armor_error",
            ) from e
        return ScreeningDecision(
            allowed=False,
            text=INTERNAL_ERROR_MESSAGE,
            blocked_reason="model_armor_error",
            triggered_filters=(("model_armor_error", "blocked", ()),),
        )


def sanitize_model_output(
    output_text: str,
    user_prompt: Optional[str] = None,
) -> ScreeningDecision:
    """Screens and redacts PII/secrets in LLM output via Model Armor + Cloud DLP (`sanitize_model_response`).

    Args:
        output_text: Candidate final response text generated by the LLM.
        user_prompt: Optional original user prompt supplied to Model Armor for context.

    Returns:
        `ScreeningDecision` containing clean/redacted text or a policy refusal message.

    Raises:
        SecurityScreeningUnavailableError: When `MODEL_ARMOR_FAIL_CLOSED=true` and Model Armor
            or Cloud DLP is unconfigured or returns an upstream API error.
    """
    if not output_text or not output_text.strip():
        return ScreeningDecision(allowed=True, text=output_text)

    output_len = len(output_text)
    fail_closed = is_model_armor_fail_closed()
    target = ensure_screening_available(
        stage="output",
        audit_event_type="security.output_screening_error",
        output_chars=output_len,
    )
    if target is None:
        return ScreeningDecision(allowed=True, text=output_text)

    template_name, location = target
    try:
        client = _get_model_armor_client(location)
        request_kwargs: Dict[str, Any] = {
            "name": template_name,
            "model_response_data": modelarmor_v1.DataItem(text=output_text),
        }
        if user_prompt:
            request_kwargs["user_prompt"] = user_prompt

        request = modelarmor_v1.SanitizeModelResponseRequest(**request_kwargs)
        response = client.sanitize_model_response(request=request)
        mark_model_armor_active(True)
        decision = _inspect_sanitization_result(
            sanitization_result=response.sanitization_result,
            original_text=output_text,
            block_message_for_pi=SAFETY_REFUSAL_MESSAGE,
        )
        for flt, act, details in decision.triggered_filters:
            record_guardrail_action(flt, act, stage="output", details=list(details))
        if not decision.allowed:
            logger.warning(
                f"Model Armor blocked model response (reason={decision.blocked_reason})."
            )
            emit_audit_event(
                "security.output_blocked",
                severity="WARNING",
                status="blocked",
                reason=decision.blocked_reason,
                output_chars=output_len,
            )
        elif decision.redacted:
            logger.info("Model Armor + Cloud DLP redacted sensitive data in model response.")
            mark_pii_filtered(True)
            emit_audit_event(
                "security.output_dlp_redacted",
                severity="INFO",
                status="redacted",
                output_chars=output_len,
            )
        return decision
    except SecurityScreeningUnavailableError:
        raise
    except Exception as e:
        logger.error(f"Model Armor output sanitization failed: {e}")
        record_guardrail_action("model_armor_error", "blocked", stage="output")
        emit_audit_event(
            "security.output_screening_error",
            severity="ERROR",
            status="screening_unavailable" if fail_closed else "error",
            reason="model_armor_error",
            output_chars=output_len,
        )
        if fail_closed:
            raise SecurityScreeningUnavailableError(
                "Model Armor output sanitization failed.",
                reason="model_armor_error",
            ) from e
        return ScreeningDecision(
            allowed=False,
            text=INTERNAL_ERROR_MESSAGE,
            blocked_reason="model_armor_error",
            triggered_filters=(("model_armor_error", "blocked", ()),),
        )


def _extract_sdp_deidentified_text(
    sanitization_result: Any,
    original_text: str,
) -> str:
    """Extracts Cloud DLP `[INFO_TYPE]`-masked text from `sdp_filter_result` while preserving surrounding chunk text.

    Fails closed by raising `RuntimeError` if SDP execution was skipped or matched sensitive
    data under an inspect-only template without returning de-identified text.

    Args:
        sanitization_result: `modelarmor_v1.SanitizationResult` returned for a retrieved chunk.
        original_text: Unmodified retrieved document chunk text.

    Returns:
        De-identified chunk text with `[INFO_TYPE]` placeholders, or `original_text` when no PII matched.

    Raises:
        RuntimeError: If SDP execution was skipped or matched PII without de-identification output.
    """
    match_found = modelarmor_v1.FilterMatchState.MATCH_FOUND
    exec_skipped = modelarmor_v1.FilterExecutionState.EXECUTION_SKIPPED
    filter_results = getattr(sanitization_result, "filter_results", None) or {}

    for filter_result in filter_results.values():
        if not _has_proto_field(filter_result, "sdp_filter_result"):
            continue

        sdp_res = filter_result.sdp_filter_result
        if _has_proto_field(sdp_res, "deidentify_result"):
            deid = sdp_res.deidentify_result
            if getattr(deid, "execution_state", None) == exec_skipped:
                raise RuntimeError("Model Armor SDP de-identification execution was skipped.")
            if getattr(deid, "match_state", None) == match_found:
                candidate = getattr(getattr(deid, "data", None), "text", None)
                if candidate is None:
                    raise RuntimeError(
                        "Model Armor SDP matched sensitive data without returning de-identified text."
                    )
                return candidate
            return original_text

        if _has_proto_field(sdp_res, "inspect_result"):
            insp = sdp_res.inspect_result
            if getattr(insp, "execution_state", None) == exec_skipped:
                raise RuntimeError("Model Armor SDP inspection execution was skipped.")
            if getattr(insp, "match_state", None) == match_found:
                raise RuntimeError(
                    "Model Armor SDP matched sensitive data without a de-identify template configured."
                )
            return original_text

    return original_text


def _call_sanitize_user_prompt(
    template_name: str,
    location: str,
    text: str,
) -> Any:
    """Invokes regional Model Armor `sanitize_user_prompt` on `text` and marks screening active.

    Args:
        template_name: Fully qualified Model Armor template resource name.
        location: Validated single-region GCP identifier.
        text: Untrusted prompt, chunk, or page text to inspect.

    Returns:
        `SanitizeUserPromptResponse` returned by the Model Armor client.
    """
    client = _get_model_armor_client(location)
    request = modelarmor_v1.SanitizeUserPromptRequest(
        name=template_name,
        user_prompt_data=modelarmor_v1.DataItem(text=text),
    )
    response = client.sanitize_user_prompt(request=request)
    mark_model_armor_active(True)
    return response


def _inspect_chunk_sanitization_result(
    sanitization_result: Any,
    original_text: str,
) -> ScreeningDecision:
    """Evaluates Model Armor `sanitize_user_prompt` filters for a retrieved RAG chunk.

    Fails closed (`RuntimeError`) if `pi_and_jailbreak`, `malicious_uri`, or `sdp` execution
    was skipped, or if SDP matched PII under an inspect-only template. Quarantines chunks
    (`allowed=False`) matching `pi_and_jailbreak`, `malicious_uri`, `csam`, or (when
    `CHUNK_BLOCK_ON_RAI=true`) `rai`, and returns SDP de-identified text for clean chunks.

    Args:
        sanitization_result: `modelarmor_v1.SanitizationResult` returned for the chunk.
        original_text: Raw text content of the retrieved document chunk.

    Returns:
        `ScreeningDecision` indicating whether the chunk is allowed (and SDP-masked) or quarantined.

    Raises:
        RuntimeError: When mandatory chunk filters had `EXECUTION_SKIPPED` or inspect-only SDP output.
    """
    match_found = modelarmor_v1.FilterMatchState.MATCH_FOUND
    exec_skipped = modelarmor_v1.FilterExecutionState.EXECUTION_SKIPPED
    filter_results = getattr(sanitization_result, "filter_results", None) or {}

    pi_matched = False
    uri_matched = False
    csam_matched = False
    rai_matched = False
    rai_types: List[str] = []

    for filter_result in filter_results.values():
        if _has_proto_field(filter_result, "pi_and_jailbreak_filter_result"):
            pi_res = filter_result.pi_and_jailbreak_filter_result
            if getattr(pi_res, "execution_state", None) == exec_skipped:
                raise RuntimeError("Model Armor prompt-injection chunk screening was skipped.")
            if getattr(pi_res, "match_state", None) == match_found:
                pi_matched = True

        if _has_proto_field(filter_result, "malicious_uri_filter_result"):
            uri_res = filter_result.malicious_uri_filter_result
            if getattr(uri_res, "execution_state", None) == exec_skipped:
                raise RuntimeError("Model Armor malicious-URI chunk screening was skipped.")
            if getattr(uri_res, "match_state", None) == match_found:
                uri_matched = True

        if _has_proto_field(filter_result, "csam_filter_filter_result"):
            csam_res = filter_result.csam_filter_filter_result
            if getattr(csam_res, "match_state", None) == match_found:
                csam_matched = True

        if _has_proto_field(filter_result, "rai_filter_result"):
            rai_res = filter_result.rai_filter_result
            if getattr(rai_res, "match_state", None) == match_found:
                rai_matched = True
                rai_types.extend(_extract_matched_rai_types(rai_res))

    deidentified_text = _extract_sdp_deidentified_text(
        sanitization_result=sanitization_result,
        original_text=original_text,
    )

    triggered: List[Tuple[str, str, Tuple[str, ...]]] = []
    if pi_matched:
        triggered.append(("pi_and_jailbreak", "quarantined", ()))
    if uri_matched:
        triggered.append(("malicious_uri", "quarantined", ()))
    if csam_matched:
        triggered.append(("csam", "quarantined", ()))
    if rai_matched and is_chunk_block_on_rai_enabled():
        triggered.append(("rai", "quarantined", tuple(sorted(set(rai_types)))))
    if deidentified_text != original_text:
        triggered.append(("sdp", "redacted", ()))

    quarantine_reasons = [flt for flt, act, _ in triggered if act == "quarantined"]
    if quarantine_reasons:
        return ScreeningDecision(
            allowed=False,
            text="",
            blocked_reason=quarantine_reasons[0],
            redacted=False,
            triggered_filters=tuple(triggered),
        )

    if not filter_results and getattr(sanitization_result, "filter_match_state", None) == match_found:
        return ScreeningDecision(
            allowed=False,
            text="",
            blocked_reason="model_armor_policy",
            redacted=False,
            triggered_filters=(("model_armor_policy", "quarantined", ()),),
        )

    return ScreeningDecision(
        allowed=True,
        text=deidentified_text,
        redacted=(deidentified_text != original_text),
        triggered_filters=tuple(triggered),
    )


def screen_chunk_text(
    chunk_text: str,
    *,
    fail_closed: Optional[bool] = None,
) -> ScreeningDecision:
    """Screens a retrieved document chunk via Model Armor `sanitize_user_prompt` (PI, URI, CSAM, SDP).

    Detects indirect prompt injections, malicious URIs, and CSAM in retrieved Chroma chunks
    while masking sensitive spans with `[INFO_TYPE]` placeholders via Cloud DLP / SDP.

    Args:
        chunk_text: Raw text content of a single retrieved Chroma `Document` chunk.
        fail_closed: Optional override for fail-closed error handling; defaults to `is_model_armor_fail_closed()`.

    Returns:
        `ScreeningDecision` with `allowed=True` and sanitized text, or `allowed=False` when quarantined.

    Raises:
        SecurityScreeningUnavailableError: If fail-closed mode is active and Model Armor / Cloud DLP
            is unconfigured, skipped, or returns an upstream API error.
        RuntimeError: If fail-closed mode is disabled, Model Armor is configured, and chunk screening fails.
    """
    if not chunk_text or not chunk_text.strip():
        return ScreeningDecision(allowed=True, text=chunk_text)

    chunk_len = len(chunk_text)
    effective_fail_closed = (
        is_model_armor_fail_closed() if fail_closed is None else bool(fail_closed)
    )
    target = ensure_screening_available(
        stage="retrieval",
        audit_event_type="security.chunk_screening_error",
        fail_closed=effective_fail_closed,
        chunk_chars=chunk_len,
    )
    if target is None:
        return ScreeningDecision(allowed=True, text=chunk_text)

    template_name, location = target
    try:
        response = _call_sanitize_user_prompt(template_name, location, chunk_text)
        decision = _inspect_chunk_sanitization_result(
            sanitization_result=response.sanitization_result,
            original_text=chunk_text,
        )
        if decision.allowed and decision.redacted:
            logger.info("Model Armor + Cloud DLP masked sensitive infoTypes in retrieved document chunk.")
            mark_pii_filtered(True)
            record_guardrail_action("sdp", "redacted", stage="retrieval")
            emit_audit_event(
                "security.chunk_dlp_masked",
                severity="INFO",
                status="redacted",
                chunk_chars=chunk_len,
            )
        return decision
    except SecurityScreeningUnavailableError:
        raise
    except Exception as e:
        logger.error(f"Model Armor chunk screening failed: {e}")
        emit_audit_event(
            "security.chunk_screening_error",
            severity="ERROR",
            status="screening_unavailable" if effective_fail_closed else "error",
            reason="model_armor_error",
            chunk_chars=chunk_len,
        )
        if effective_fail_closed:
            raise SecurityScreeningUnavailableError(
                "Model Armor chunk sanitization failed (model_armor_error).",
                reason="model_armor_error",
            ) from e
        raise RuntimeError("Model Armor chunk sanitization failed (model_armor_error).") from e


def sanitize_chunk_text(
    chunk_text: str,
    *,
    fail_closed: Optional[bool] = None,
) -> str:
    """Screens and sanitizes a retrieved document chunk, returning `""` if quarantined.

    Args:
        chunk_text: Raw text content of a single retrieved Chroma `Document` chunk.
        fail_closed: Optional override for fail-closed error handling.

    Returns:
        SDP-sanitized chunk string when allowed, or `""` when quarantined by threat filters.

    Raises:
        SecurityScreeningUnavailableError: If fail-closed mode is active and Model Armor is unavailable.
        RuntimeError: If fail-closed mode is disabled, Model Armor is configured, and screening fails.
    """
    decision = screen_chunk_text(chunk_text, fail_closed=fail_closed)
    if not decision.allowed:
        reason = decision.blocked_reason or "model_armor_policy"
        details = next(
            (list(dtl) for flt, _, dtl in decision.triggered_filters if flt == reason),
            [],
        )
        record_guardrail_action(reason, "quarantined", stage="retrieval", details=details)
        emit_audit_event(
            "security.chunk_blocked",
            severity="WARNING",
            status="quarantined",
            reason=reason,
            chunk_chars=len(chunk_text),
        )
        return ""
    return decision.text


def _run_concurrent_with_context(
    fn: Any,
    items: Sequence[Any],
    max_workers: int = 8,
) -> List[Any]:
    """Executes `fn(item)` over `items` concurrently while propagating active `contextvars`.

    Args:
        fn: Single-argument callable executed per item.
        items: Sequence of inputs to process.
        max_workers: Upper bound on concurrent worker threads (defaults to `8`).

    Returns:
        List of results in the same order as `items`.
    """
    if not items:
        return []
    if len(items) == 1:
        return [fn(items[0])]
    worker_count = min(len(items), max_workers)
    contexts = [contextvars.copy_context() for _ in items]
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        return list(
            executor.map(
                lambda pair: pair[0].run(fn, pair[1]),
                zip(contexts, items),
            )
        )


def sanitize_retrieved_documents(
    docs: List[Any],
    *,
    fail_closed: Optional[bool] = None,
) -> List[Any]:
    """Screens retrieved `Document` chunks concurrently, quarantining poisoned chunks and masking PII.

    Propagates active `contextvars` into worker threads so `request_id`, `uid`, `pii_filtered`,
    and `guardrail_actions` correlate accurately back to the parent HTTP request. Chunks matching
    prompt-injection, malicious-URI, CSAM, or (when configured) RAI filters are dropped from the
    returned list and logged via `security.chunk_blocked` without plaintext content.

    Args:
        docs: List of LangChain `Document` objects returned by Chroma similarity search.
        fail_closed: Optional override for fail-closed error handling; defaults to `is_model_armor_fail_closed()`.

    Returns:
        Filtered list of clean `Document` instances with sensitive spans replaced by `[INFO_TYPE]` tokens.

    Raises:
        SecurityScreeningUnavailableError: When fail-closed mode is active and Model Armor / Cloud DLP
            is unconfigured, skipped, or unavailable.
    """
    target = ensure_screening_available(stage="retrieval", fail_closed=fail_closed)
    if not docs:
        return []
    if target is None:
        return list(docs)

    raw_texts = [doc.page_content or "" for doc in docs]
    decisions = _run_concurrent_with_context(
        lambda txt: screen_chunk_text(txt, fail_closed=fail_closed),
        raw_texts,
        max_workers=8,
    )

    safe_docs: List[Any] = []
    for doc, raw_text, decision in zip(docs, raw_texts, decisions):
        metadata = dict(getattr(doc, "metadata", None) or {})
        if not decision.allowed:
            raw_source = str(metadata.get("source") or "unknown").strip()
            safe_source = os.path.basename(raw_source.replace("\\", "/")) or raw_source or "unknown"
            page = metadata.get("page") if metadata.get("page") is not None else metadata.get("page_label")
            reason = decision.blocked_reason or "model_armor_policy"
            details = next(
                (list(dtl) for flt, _, dtl in decision.triggered_filters if flt == reason),
                [],
            )
            logger.warning(
                f"Quarantined retrieved chunk from '{safe_source}' (page={page}, reason={reason})."
            )
            record_guardrail_action(reason, "quarantined", stage="retrieval", details=details)
            emit_audit_event(
                "security.chunk_blocked",
                severity="WARNING",
                status="quarantined",
                reason=reason,
                source=safe_source,
                page=page,
                chunk_chars=len(raw_text),
            )
            continue
        safe_docs.append(Document(page_content=decision.text, metadata=metadata))

    return safe_docs


def _split_oversized_text(text: str, max_chars: int = _INGEST_SEGMENT_MAX_CHARS) -> List[str]:
    """Splits oversized extracted page text into segments `<= max_chars` along whitespace boundaries.

    Preserves exact characters (including delimiters) so `"".join(segments) == text` and avoids
    splitting tokens such as email addresses or SSNs across segment boundaries when whitespace exists.

    Args:
        text: Extracted page text string.
        max_chars: Maximum segment length in characters (defaults to `32768`).

    Returns:
        Ordered list of text segments covering `text`.
    """
    if len(text) <= max_chars:
        return [text]

    segments: List[str] = []
    start = 0
    total_len = len(text)
    while start < total_len:
        end = min(start + max_chars, total_len)
        if end < total_len:
            split_nl = text.rfind("\n", start, end)
            split_sp = text.rfind(" ", start, end)
            split_at = max(split_nl, split_sp)
            if split_at > start:
                end = split_at + 1
        segments.append(text[start:end])
        start = end
    return segments


def _redact_ingestion_segment(
    segment: str,
    template_name: str,
    location: str,
    effective_fail_closed: bool,
) -> str:
    """De-identifies PII in a single page segment via Model Armor SDP (`sanitize_user_prompt`).

    Ignores RAI matches on benign documents while enforcing fail-closed SDP execution checks.

    Args:
        segment: Text segment `<= 32KB` from an extracted PDF page.
        template_name: Fully qualified Model Armor template resource name.
        location: Validated single-region GCP identifier.
        effective_fail_closed: Whether failures raise `SecurityScreeningUnavailableError` (HTTP 503).

    Returns:
        SDP de-identified text segment (or original text when no PII matched).

    Raises:
        SecurityScreeningUnavailableError: If fail-closed mode is enabled and SDP fails or is skipped.
        RuntimeError: If fail-closed mode is disabled and Model Armor screening fails.
    """
    if not segment or not segment.strip():
        return segment

    seg_len = len(segment)
    try:
        response = _call_sanitize_user_prompt(template_name, location, segment)
        return _extract_sdp_deidentified_text(
            sanitization_result=response.sanitization_result,
            original_text=segment,
        )
    except SecurityScreeningUnavailableError:
        raise
    except Exception as e:
        logger.error(f"Model Armor ingestion PII redaction failed: {e}")
        emit_audit_event(
            "security.ingest_screening_error",
            severity="ERROR",
            status="screening_unavailable" if effective_fail_closed else "error",
            reason="model_armor_error",
            text_chars=seg_len,
        )
        if effective_fail_closed:
            raise SecurityScreeningUnavailableError(
                "Model Armor ingestion PII screening failed (model_armor_error).",
                reason="model_armor_error",
            ) from e
        raise RuntimeError(
            "Model Armor ingestion PII screening failed (model_armor_error)."
        ) from e


def sanitize_ingestion_texts(
    texts: Sequence[str],
    *,
    fail_closed: Optional[bool] = None,
) -> Tuple[List[str], int]:
    """Redacts sensitive PII in extracted document page texts via Model Armor SDP prior to chunking.

    Splits oversized pages (`> 32KB`) safely on whitespace boundaries, executes Model Armor
    SDP checks concurrently (`max_workers=8`) with `contextvars` propagation, and skips
    screening cleanly during unconfigured local development (`MODEL_ARMOR_TEMPLATE_ID=""`
    and `fail_closed=False`).

    Args:
        texts: Sequence of extracted per-page document text strings prior to splitting/embedding.
        fail_closed: Optional override for fail-closed availability enforcement.

    Returns:
        Tuple `(sanitized_texts, redacted_count)` where `sanitized_texts` aligns 1:1 with `texts`
        and `redacted_count` is the number of pages modified by SDP redaction.

    Raises:
        SecurityScreeningUnavailableError: When fail-closed mode is active and Model Armor / Cloud DLP
            is unconfigured, skipped, uses an inspect-only template, or fails upstream.
        RuntimeError: When fail-closed mode is disabled, Model Armor is configured, and screening fails.
    """
    if not texts:
        return [], 0

    effective_fail_closed = (
        is_model_armor_fail_closed() if fail_closed is None else bool(fail_closed)
    )
    target = ensure_screening_available(
        stage="ingest",
        audit_event_type="security.ingest_screening_error",
        fail_closed=effective_fail_closed,
    )
    if target is None:
        return [str(t) for t in texts], 0

    template_name, location = target

    # Flatten pages into <=32KB segments so large pages respect Model Armor RPC limits
    page_segment_slices: List[Tuple[int, int]] = []
    flat_segments: List[str] = []
    for raw_text in texts:
        normalized = str(raw_text)
        segs = _split_oversized_text(normalized)
        start_idx = len(flat_segments)
        flat_segments.extend(segs)
        page_segment_slices.append((start_idx, len(flat_segments)))

    non_empty_indices = [idx for idx, seg in enumerate(flat_segments) if seg.strip()]
    sanitized_segments = list(flat_segments)
    if non_empty_indices:
        redacted_results = _run_concurrent_with_context(
            lambda seg: _redact_ingestion_segment(
                seg, template_name, location, effective_fail_closed
            ),
            [flat_segments[idx] for idx in non_empty_indices],
            max_workers=8,
        )
        for seg_idx, redacted_seg in zip(non_empty_indices, redacted_results):
            sanitized_segments[seg_idx] = redacted_seg

    sanitized_texts: List[str] = []
    redacted_count = 0
    for raw_text, (start_idx, end_idx) in zip(texts, page_segment_slices):
        joined = "".join(sanitized_segments[start_idx:end_idx])
        if joined != str(raw_text):
            redacted_count += 1
        sanitized_texts.append(joined)

    if redacted_count > 0:
        mark_pii_filtered(True)
        record_guardrail_action("sdp", "redacted", stage="ingest")

    return sanitized_texts, redacted_count


__all__ = [
    "ScreeningDecision",
    "SecurityScreeningUnavailableError",
    "ensure_screening_available",
    "sanitize_chunk_text",
    "sanitize_ingestion_texts",
    "sanitize_model_output",
    "sanitize_retrieved_documents",
    "screen_chunk_text",
    "screen_user_prompt",
]
