"""Structured compliance audit logging for InteractiveRAG (Pillar 4: Compliance & Governance).

Publishes PII-free, SHA-256 query-scrubbed audit records asynchronously via a bounded
background queue (`queue.Queue`) to Google Cloud Logging (`interactiverag-audit`)
with automatic Cloud Trace correlation, 0ms linger batch draining for Cloud Run `cpu_idle=true`,
lifespan/atexit flushing, and immediate stdout JSON fallback when disabled or saturated.
"""

import atexit
from collections import defaultdict
from datetime import datetime, timezone
import json
import queue
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple
import uuid

from google.cloud import logging as cloud_logging

from src.core.config import (
    DEFAULT_AUDIT_LOG_NAME,
    get_audit_batch_max_size,
    get_audit_log_name,
    get_audit_queue_maxsize,
    get_google_cloud_location,
    get_google_cloud_project,
    is_audit_cloud_logging_enabled,
)
from src.core.context import (
    get_request_context,
    get_service_name,
    hash_query,
    scrub_query_fields,
)
from src.core.logger import setup_logging

logger = setup_logging(name="compliance.audit")

_cloud_loggers: Dict[Tuple[str, str], Any] = {}
_cloud_loggers_lock = threading.Lock()
_audit_listeners: List[Callable[[Dict[str, Any]], None]] = []

_dispatcher_lock = threading.Lock()
_audit_queue: Optional[queue.Queue[Tuple[str, Any]]] = None
_worker_thread: Optional[threading.Thread] = None

_stats_lock = threading.Lock()
_overflow_fallback_count = 0
_publish_failure_count = 0

_ITEM_EVENT = "event"
_ITEM_FLUSH = "flush"
_ITEM_SHUTDOWN = "shutdown"


def _get_cloud_logger(project_id: str, log_name: str) -> Any:
    """Returns a cached `google.cloud.logging.Logger` writing to `projects/<project>/logs/<log_name>`.

    Args:
        project_id: GCP project identifier hosting the Cloud Logging bucket/sink.
        log_name: Logical audit log stream name (e.g., `'interactiverag-audit'`).

    Returns:
        Cached `google.cloud.logging.Logger` instance.
    """
    key = (project_id, log_name)
    cached = _cloud_loggers.get(key)
    if cached is not None:
        return cached

    with _cloud_loggers_lock:
        cached = _cloud_loggers.get(key)
        if cached is None:
            client = cloud_logging.Client(project=project_id)
            cached = client.logger(log_name)
            _cloud_loggers[key] = cached
        return cached


def _emit_stdout_fallback(record: Dict[str, Any]) -> None:
    """Writes a structured single-line `AUDIT_EVENT <json>` record to application stdout logs.

    Args:
        record: Complete PII-free audit event dictionary.
    """
    normalized_severity = str(record.get("severity") or "INFO").strip().upper()
    serialized = json.dumps(record, sort_keys=True, default=str)
    if normalized_severity in {"ERROR", "CRITICAL"}:
        logger.error(f"AUDIT_EVENT {serialized}")
    elif normalized_severity == "WARNING":
        logger.warning(f"AUDIT_EVENT {serialized}")
    else:
        logger.info(f"AUDIT_EVENT {serialized}")


def _publish_event_group(
    project_id: str,
    log_name: str,
    items: List[Tuple[Dict[str, Any], Dict[str, Any]]],
) -> None:
    """Publishes one or more audit events for `(project_id, log_name)` to Cloud Logging with stdout fallback.

    Uses `cloud_logger.log_struct()` for single items and `cloud_logger.batch()` for multi-item
    bursts to minimize RPC overhead without breaking single-call mock expectations.

    Args:
        project_id: Target GCP project ID.
        log_name: Target Cloud Logging stream name.
        items: List of `(record, log_kwargs)` pairs to publish.
    """
    global _publish_failure_count
    try:
        cloud_logger = _get_cloud_logger(project_id, log_name)
        if len(items) == 1:
            record, log_kwargs = items[0]
            cloud_logger.log_struct(record, **log_kwargs)
        else:
            with cloud_logger.batch() as batch:
                for record, log_kwargs in items:
                    batch.log_struct(record, **log_kwargs)
    except Exception as exc:
        with _stats_lock:
            _publish_failure_count += len(items)
        logger.warning(
            f"Cloud Logging publish failed for {len(items)} audit event(s) "
            f"(falling back to stdout JSON): {exc}"
        )
        for record, _ in items:
            _emit_stdout_fallback(record)


def _audit_worker_loop(work_queue: queue.Queue[Tuple[str, Any]]) -> None:
    """Background daemon loop draining and publishing queued audit records with 0ms linger.

    Args:
        work_queue: Bounded FIFO queue carrying event, flush, and shutdown control items.
    """
    shutting_down = False
    while not shutting_down:
        first_kind, first_payload = work_queue.get()
        processed_count = 1
        grouped_events: Dict[Tuple[str, str], List[Tuple[Dict[str, Any], Dict[str, Any]]]] = defaultdict(list)
        flush_events: List[threading.Event] = []

        def _handle_entry(kind: str, payload: Any) -> None:
            nonlocal shutting_down
            if kind == _ITEM_EVENT:
                project_id, log_name, record, log_kwargs = payload
                grouped_events[(project_id, log_name)].append((record, log_kwargs))
            elif kind == _ITEM_FLUSH:
                flush_events.append(payload)
            elif kind == _ITEM_SHUTDOWN:
                shutting_down = True

        try:
            _handle_entry(first_kind, first_payload)
            max_batch = max(1, get_audit_batch_max_size())
            # 0ms linger: immediately drain all currently queued items up to max_batch (or all on shutdown)
            while shutting_down or processed_count < max_batch:
                try:
                    next_kind, next_payload = work_queue.get_nowait()
                except queue.Empty:
                    break
                processed_count += 1
                _handle_entry(next_kind, next_payload)

            for (project_id, log_name), items in grouped_events.items():
                _publish_event_group(project_id, log_name, items)

            for evt in flush_events:
                evt.set()
        finally:
            for _ in range(processed_count):
                work_queue.task_done()


def _ensure_dispatcher_started() -> queue.Queue[Tuple[str, Any]]:
    """Lazily initializes the bounded audit queue and background daemon thread under lock.

    Returns:
        Active bounded `queue.Queue` feeding the background audit worker thread.
    """
    global _audit_queue, _worker_thread
    q = _audit_queue
    t = _worker_thread
    if q is not None and t is not None and t.is_alive():
        return q

    with _dispatcher_lock:
        if _audit_queue is None or _worker_thread is None or not _worker_thread.is_alive():
            if _audit_queue is None:
                _audit_queue = queue.Queue(maxsize=max(1, get_audit_queue_maxsize()))
            _worker_thread = threading.Thread(
                target=_audit_worker_loop,
                args=(_audit_queue,),
                name="audit-log-dispatcher",
                daemon=True,
            )
            _worker_thread.start()
        return _audit_queue


def flush_audit_events(timeout: float = 5.0) -> bool:
    """Blocks until all audit events enqueued prior to this call finish publishing.

    Args:
        timeout: Maximum seconds to wait for queued audit events to drain (defaults to `5.0`).

    Returns:
        True if all preceding audit events drained within `timeout` (or no worker was running),
        False if the flush barrier timed out or the queue remained saturated.
    """
    with _dispatcher_lock:
        q = _audit_queue
        t = _worker_thread

    if q is None or t is None or not t.is_alive():
        return True

    done_evt = threading.Event()
    wait_timeout = max(0.0, float(timeout))
    try:
        q.put((_ITEM_FLUSH, done_evt), timeout=wait_timeout)
    except queue.Full:
        return False
    return done_evt.wait(timeout=wait_timeout)


def shutdown_audit_dispatcher(timeout: float = 5.0) -> bool:
    """Flushes pending audit records and stops the background audit dispatcher thread cleanly.

    Args:
        timeout: Maximum seconds to wait for pending audit events and worker shutdown (defaults to `5.0`).

    Returns:
        True when the worker thread terminated cleanly within `timeout`, False otherwise.
    """
    global _audit_queue, _worker_thread
    with _dispatcher_lock:
        q = _audit_queue
        t = _worker_thread

    if q is None or t is None or not t.is_alive():
        with _dispatcher_lock:
            _audit_queue = None
            _worker_thread = None
        return True

    wait_timeout = max(0.0, float(timeout))
    try:
        q.put((_ITEM_SHUTDOWN, None), timeout=max(0.1, wait_timeout / 2.0))
    except queue.Full:
        logger.warning("Audit dispatcher queue full during shutdown; remaining events may not drain.")
        return False

    t.join(timeout=wait_timeout)
    stopped = not t.is_alive()
    if stopped:
        with _dispatcher_lock:
            if _worker_thread is t:
                _worker_thread = None
                _audit_queue = None
    return stopped


atexit.register(shutdown_audit_dispatcher)


def register_audit_listener(listener: Callable[[Dict[str, Any]], None]) -> Callable[[], None]:
    """Registers an in-process audit event observer and returns an unsubscribe function.

    Primarily used by compliance unit tests to inspect structured audit records synchronously.

    Args:
        listener: Callable invoked with a shallow copy of every emitted audit record dictionary.

    Returns:
        Zero-argument callable that removes `listener` when invoked.
    """
    _audit_listeners.append(listener)

    def _remove() -> None:
        """Unregisters the previously attached audit event listener."""
        if listener in _audit_listeners:
            _audit_listeners.remove(listener)

    return _remove


def emit_audit_event(
    event_type: str,
    *,
    severity: str = "INFO",
    uid: Optional[str] = None,
    status: str = "success",
    **fields: Any,
) -> Dict[str, Any]:
    """Emits a structured, PII-free compliance audit record to GCP Cloud Logging (`interactiverag-audit`).

    Automatically enriches the record with `request_id`, `trace_id`, `service`, `region`,
    `http_method`, `http_path`, and `uid` from the active `RequestContext`, scrubs any raw
    `query`/`prompt` keyword arguments into `query_sha256` + `query_chars`, invokes registered
    synchronous listeners on the caller thread, and dispatches Cloud Logging writes asynchronously
    via a bounded queue with immediate stdout JSON fallback when disabled or saturated.

    Args:
        event_type: Dot-namespaced event identifier (e.g., `'document.ingest'`, `'agent.query'`).
        severity: Cloud Logging severity level (`'INFO'`, `'WARNING'`, `'ERROR'`, `'CRITICAL'`).
        uid: Optional explicit tenant `uid` (falls back to context-bound `uid` if omitted).
        status: Outcome status label (`'success'`, `'blocked'`, `'denied'`, `'error'`, etc.).
        **fields: Additional structured metadata fields to attach to the audit payload.

    Returns:
        Complete structured audit record dictionary that was emitted.
    """
    global _overflow_fallback_count
    state = get_request_context()
    project_id = get_google_cloud_project()
    resolved_uid = uid or (state.uid if state is not None else None)
    request_id = state.request_id if state is not None else f"req-{uuid.uuid4().hex}"
    trace_id = state.trace_id if state is not None else ""
    service_name = state.service_name if state is not None else get_service_name()
    normalized_severity = (severity or "INFO").strip().upper()
    safe_fields = scrub_query_fields(fields)

    record: Dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "severity": normalized_severity,
        "status": status,
        "service": service_name,
        "region": get_google_cloud_location(),
        "request_id": request_id,
    }
    if trace_id:
        record["trace_id"] = trace_id
    if resolved_uid:
        record["uid"] = resolved_uid
    if state is not None and state.method:
        record["http_method"] = state.method
    if state is not None and state.path:
        record["http_path"] = state.path

    record.update(safe_fields)

    for listener in list(_audit_listeners):
        try:
            listener(dict(record))
        except Exception as listener_exc:
            logger.warning(f"Audit listener raised an exception: {listener_exc}")

    enqueued_for_gcp = False
    if project_id and is_audit_cloud_logging_enabled():
        log_kwargs: Dict[str, Any] = {"severity": normalized_severity}
        if trace_id:
            log_kwargs["trace"] = f"projects/{project_id}/traces/{trace_id}"
        try:
            work_queue = _ensure_dispatcher_started()
            work_queue.put_nowait(
                (_ITEM_EVENT, (project_id, get_audit_log_name(), record, log_kwargs))
            )
            enqueued_for_gcp = True
        except queue.Full:
            with _stats_lock:
                _overflow_fallback_count += 1
            logger.warning(
                f"Audit dispatcher queue full for event '{event_type}' "
                "(falling back immediately to stdout JSON)."
            )
        except Exception as exc:
            with _stats_lock:
                _publish_failure_count += 1
            logger.warning(
                f"Audit dispatcher enqueue failed for event '{event_type}' "
                f"(falling back to stdout JSON): {exc}"
            )

    if not enqueued_for_gcp:
        _emit_stdout_fallback(record)

    return record


__all__ = [
    "DEFAULT_AUDIT_LOG_NAME",
    "emit_audit_event",
    "flush_audit_events",
    "get_audit_log_name",
    "hash_query",
    "register_audit_listener",
    "shutdown_audit_dispatcher",
]
