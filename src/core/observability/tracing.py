"""Distributed tracing and hierarchical per-stage span instrumentation (Pillar 5: Observability).

Provides `start_span(name, stage=None, **attributes)` to time internal operations across
Cloud Storage synchronization, PDF chunking, Vertex AI embedding/chat calls, ChromaDB
retrieval, and Model Armor guardrails, recording completed spans and stage latencies into
`src.core.observability.state` and batch-exporting spans to Google Cloud Trace via a
thread-safe cached `TraceServiceClient` at request completion (`flush_request_spans`).
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from src.core.config import get_google_cloud_project, is_cloud_trace_enabled
from src.core.context import (
    generate_span_id,
    get_active_span_id,
    get_request_context,
    get_request_id,
    get_service_name,
    get_trace_id,
    scrub_query_fields,
    set_active_span_id,
)
from src.core.logger import setup_logging
from src.core.observability.state import record_span

logger = setup_logging(name="observability.tracing")

_MAX_CLOUD_TRACE_ATTRIBUTES = 32
_MAX_CLOUD_TRACE_KEY_CHARS = 128
_MAX_CLOUD_TRACE_VALUE_CHARS = 256
_MAX_BATCH_WRITE_SPANS = 500

_span_listeners: List[Callable[[Dict[str, Any]], None]] = []

_trace_client_lock = threading.Lock()
_trace_client: Optional[Any] = None
_trace_import_warned: bool = False


def _get_trace_client() -> Optional[Any]:
    """Returns a thread-safe cached Google Cloud `TraceServiceClient` instance.

    Lazily imports `google.cloud.trace_v2` and initializes a single shared gRPC client per
    process. Logs a one-time warning if `google-cloud-trace` is unavailable or fails to
    initialize when Cloud Trace export is enabled.

    Returns:
        Cached `trace_v2.TraceServiceClient` instance, or `None` if unavailable.
    """
    global _trace_client, _trace_import_warned
    if _trace_client is not None:
        return _trace_client

    with _trace_client_lock:
        if _trace_client is not None:
            return _trace_client
        try:
            from google.cloud import trace_v2  # type: ignore[import-untyped]

            _trace_client = trace_v2.TraceServiceClient()
            return _trace_client
        except ImportError as exc:
            if not _trace_import_warned:
                _trace_import_warned = True
                logger.warning(
                    f"google-cloud-trace is not installed; Cloud Trace span export disabled: {exc}"
                )
            return None
        except Exception as exc:
            if not _trace_import_warned:
                _trace_import_warned = True
                logger.warning(f"Failed to initialize Google Cloud Trace client: {exc}")
            return None


def reset_trace_client() -> None:
    """Resets the cached `TraceServiceClient` singleton and import warning state (for tests)."""
    global _trace_client, _trace_import_warned
    with _trace_client_lock:
        _trace_client = None
        _trace_import_warned = False


def register_span_listener(listener: Callable[[Dict[str, Any]], None]) -> Callable[[], None]:
    """Registers an in-process callback invoked with every completed span record (for unit tests).

    Args:
        listener: Callable accepting a completed span dictionary.

    Returns:
        Unregister function that removes `listener` when called.
    """
    _span_listeners.append(listener)

    def _unregister() -> None:
        """Removes `listener` from the active span listener list."""
        if listener in _span_listeners:
            _span_listeners.remove(listener)

    return _unregister


def _build_span_attributes(trace_v2_module: Any, span_record: Dict[str, Any]) -> Any:
    """Maps scrubbed span attributes into a bounded `trace_v2.Span.Attributes` message.

    Enforces Cloud Trace limits (`<= 32` attributes per span, `<= 128` key chars, and
    `<= 256` string value chars) while scrubbing any raw query/prompt fields.

    Args:
        trace_v2_module: Imported `google.cloud.trace_v2` module or mock double.
        span_record: Completed span dictionary containing `attributes` and optional `stage`.

    Returns:
        `trace_v2.Span.Attributes` protobuf wrapper.
    """
    raw_attrs = span_record.get("attributes") or {}
    scrubbed = scrub_query_fields(raw_attrs)
    stage = str(span_record.get("stage") or "").strip()
    if stage and "stage" not in scrubbed and len(scrubbed) < _MAX_CLOUD_TRACE_ATTRIBUTES:
        scrubbed["stage"] = stage

    attribute_map: Dict[str, Any] = {}
    for raw_key, raw_value in scrubbed.items():
        if len(attribute_map) >= _MAX_CLOUD_TRACE_ATTRIBUTES:
            break
        key_str = str(raw_key)[:_MAX_CLOUD_TRACE_KEY_CHARS]
        if not key_str or raw_value is None:
            continue

        if isinstance(raw_value, bool):
            attribute_map[key_str] = trace_v2_module.AttributeValue(bool_value=raw_value)
        elif isinstance(raw_value, int):
            attribute_map[key_str] = trace_v2_module.AttributeValue(int_value=raw_value)
        else:
            val_str = str(raw_value)[:_MAX_CLOUD_TRACE_VALUE_CHARS]
            attribute_map[key_str] = trace_v2_module.AttributeValue(
                string_value=trace_v2_module.TruncatableString(value=val_str)
            )

    return trace_v2_module.Span.Attributes(attribute_map=attribute_map)


def _build_error_status(span_record: Dict[str, Any]) -> Optional[Any]:
    """Builds a Cloud Trace error `Status` payload when `span_record['status'] == 'error'`.

    Args:
        span_record: Completed span dictionary.

    Returns:
        `google.rpc.status_pb2.Status` (or dict fallback when `google.rpc` is absent) for
        error spans, or `None` for non-error spans.
    """
    if span_record.get("status") != "error":
        return None
    attrs = span_record.get("attributes") or {}
    error_message = str(attrs.get("error_type") or "error")[:_MAX_CLOUD_TRACE_VALUE_CHARS]
    try:
        from google.rpc import code_pb2, status_pb2  # type: ignore[import-untyped]

        return status_pb2.Status(
            code=int(getattr(code_pb2, "INTERNAL", 13)),
            message=error_message,
        )
    except ImportError:
        return {"code": 13, "message": error_message}


def _build_trace_span_pb(
    trace_v2_module: Any,
    timestamp_pb2_module: Any,
    project_id: str,
    span_record: Dict[str, Any],
) -> Any:
    """Constructs a `google.cloud.trace_v2.Span` protobuf message from a completed span record.

    Args:
        trace_v2_module: Imported `google.cloud.trace_v2` module or mock double.
        timestamp_pb2_module: Imported `google.protobuf.timestamp_pb2` module or mock double.
        project_id: Target GCP project ID owning the trace.
        span_record: Completed span dictionary recorded by `start_span`.

    Returns:
        Populated `trace_v2.Span` message ready for `create_span` or `batch_write_spans`.
    """
    trace_id = str(span_record.get("trace_id") or "").strip()
    span_id = str(span_record["span_id"])
    span_name = f"projects/{project_id}/traces/{trace_id}/spans/{span_id}"

    start_dt = datetime.fromisoformat(span_record["start_time"])
    end_dt = datetime.fromisoformat(span_record["end_time"])
    start_pb = timestamp_pb2_module.Timestamp()
    start_pb.FromDatetime(start_dt)
    end_pb = timestamp_pb2_module.Timestamp()
    end_pb.FromDatetime(end_dt)

    span_kwargs: Dict[str, Any] = {
        "name": span_name,
        "span_id": span_id,
        "parent_span_id": str(span_record.get("parent_span_id") or ""),
        "display_name": trace_v2_module.TruncatableString(
            value=str(span_record["name"])[:128]
        ),
        "start_time": start_pb,
        "end_time": end_pb,
        "attributes": _build_span_attributes(trace_v2_module, span_record),
    }

    error_status = _build_error_status(span_record)
    if error_status is not None:
        span_kwargs["status"] = error_status

    return trace_v2_module.Span(**span_kwargs)


def _export_span_to_cloud_trace(span_record: Dict[str, Any]) -> None:
    """Best-effort single-span export to Google Cloud Trace v2 using the cached client.

    Args:
        span_record: Completed span dictionary containing `span_id`, `trace_id`,
            `start_time`, `end_time`, `name`, `status`, and `attributes`.
    """
    project_id = get_google_cloud_project()
    trace_id = str(span_record.get("trace_id") or "").strip()
    if not project_id or not trace_id or not is_cloud_trace_enabled():
        return

    client = _get_trace_client()
    if client is None:
        return

    try:
        from google.cloud import trace_v2  # type: ignore[import-untyped]
        from google.protobuf import timestamp_pb2  # type: ignore[import-untyped]

        span_pb = _build_trace_span_pb(trace_v2, timestamp_pb2, project_id, span_record)
        client.create_span(request=span_pb)
    except Exception as exc:
        logger.warning(
            f"Cloud Trace span export failed for '{span_record.get('name')}': {exc}"
        )


def flush_request_spans() -> int:
    """Exports all unexported spans collected on `RequestContext` in a single `batch_write_spans` call.

    Executes synchronously at request completion while Cloud Run request CPU is still active
    (`cpu_idle = true` safe), avoiding per-span gRPC overhead and post-response CPU throttling.
    Safe to call multiple times per request; already-flushed spans are not re-sent.

    Returns:
        Number of spans successfully submitted to Cloud Trace (`0` when disabled, missing
        `project_id`/`trace_id`, empty, or when export fails).
    """
    ctx = get_request_context()
    if ctx is None:
        return 0

    project_id = get_google_cloud_project()
    if not project_id or not is_cloud_trace_enabled():
        return 0

    with ctx.lock:
        all_spans = list(ctx.data.get("spans") or [])
        flushed_idx = int(ctx.data.get("flushed_span_count", 0))
        pending_spans = [dict(item) for item in all_spans[flushed_idx:]]
        ctx.data["flushed_span_count"] = len(all_spans)

    exportable_spans = [
        item for item in pending_spans if str(item.get("trace_id") or "").strip()
    ]
    if not exportable_spans:
        return 0

    client = _get_trace_client()
    if client is None:
        return 0

    try:
        from google.cloud import trace_v2  # type: ignore[import-untyped]
        from google.protobuf import timestamp_pb2  # type: ignore[import-untyped]

        span_pbs = [
            _build_trace_span_pb(trace_v2, timestamp_pb2, project_id, rec)
            for rec in exportable_spans
        ]
        parent_name = f"projects/{project_id}"
        for idx in range(0, len(span_pbs), _MAX_BATCH_WRITE_SPANS):
            chunk = span_pbs[idx : idx + _MAX_BATCH_WRITE_SPANS]
            client.batch_write_spans(name=parent_name, spans=chunk)
        return len(span_pbs)
    except Exception as exc:
        logger.warning(
            f"Cloud Trace batch_write_spans failed for {len(exportable_spans)} span(s): {exc}"
        )
        return 0


@contextmanager
def start_span(
    name: str,
    stage: Optional[str] = None,
    **attributes: Any,
) -> Iterator[Dict[str, Any]]:
    """Context manager that times a pipeline operation and records a hierarchical span.

    Automatically links to the active parent `span_id` on `RequestContext`, updates
    `active_span_id` for the duration of the block so nested spans form a tree, and
    records the completed span and per-stage latency in `src.core.observability.state`.
    When inside an active `RequestContext`, spans are batched and flushed once at request
    completion via `flush_request_spans()`. Outside a request context, spans fall back to
    single-span best-effort export when Cloud Trace is enabled.

    Args:
        name: Dot-namespaced operation name (e.g., `'agent.model_call'`, `'ingest.split_pdfs'`).
        stage: Optional pipeline stage key (`'gcs_sync'`, `'chunking'`, `'embedding'`,
            `'retrieval'`, `'input_guard'`, `'llm'`, `'output_guard'`).
        **attributes: Initial structured metadata attributes to attach to the span.

    Yields:
        Mutable span context dictionary (`span["attributes"]` can be updated inside the block).
    """
    span_id = generate_span_id()
    parent_span_id = get_active_span_id()
    has_ctx = get_request_context() is not None
    if has_ctx:
        set_active_span_id(span_id)

    start_dt = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    span_context: Dict[str, Any] = {
        "name": name,
        "span_id": span_id,
        "parent_span_id": parent_span_id,
        "stage": stage or "",
        "status": "ok",
        "attributes": dict(attributes),
    }

    try:
        yield span_context
    except Exception as exc:
        span_context["status"] = "error"
        span_context["attributes"]["error_type"] = type(exc).__name__
        raise
    finally:
        duration_ms = round(max(0.0, (time.perf_counter() - t0) * 1000.0), 2)
        end_dt = datetime.now(timezone.utc)
        if has_ctx:
            set_active_span_id(parent_span_id)

        clean_attrs = scrub_query_fields(span_context.get("attributes") or {})
        completed_record: Dict[str, Any] = {
            "name": name,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "trace_id": get_trace_id(),
            "request_id": get_request_id(),
            "service": get_service_name(),
            "stage": span_context.get("stage") or "",
            "status": span_context.get("status") or "ok",
            "duration_ms": duration_ms,
            "start_time": start_dt.isoformat(),
            "end_time": end_dt.isoformat(),
            "attributes": clean_attrs,
        }

        record_span(completed_record)

        for listener in list(_span_listeners):
            try:
                listener(dict(completed_record))
            except Exception as exc:
                logger.warning(f"Span listener callback failed: {exc}")

        if not has_ctx:
            _export_span_to_cloud_trace(completed_record)


__all__ = [
    "flush_request_spans",
    "register_span_listener",
    "reset_trace_client",
    "start_span",
]
