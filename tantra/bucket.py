"""
Bucket — Truth Layer

Stores verifiable execution output. Write only on successful runs.
Fail-closed: rejects writes if trace_id is missing.
Read-only retrieval for verification.
Thread-safe: all mutations are protected by a lock.
Bounded: retains at most MAX_ENTRIES entries (oldest evicted first).

Integrates with an external append-only Bucket service using cryptographic hash chaining.
"""

import datetime
import logging
import os
import threading
import uuid

from . import bucket_delivery

logger = logging.getLogger("bucket")
MAX_ENTRIES = 50_000
BUCKET_API_BASE = os.getenv("BUCKET_EXTERNAL_URL", os.getenv(
    "BUCKET_SERVICE_URL", "http://163.128.209.18:8012")).rstrip("/")
if not BUCKET_API_BASE.endswith("/bucket"):
    BUCKET_API_BASE += "/bucket"

BUCKET_LIVE_INTEGRATION = (
    os.environ.get("BUCKET_LIVE_INTEGRATION", "true").lower() == "true"
)

_store: dict[str, dict] = {}
_insertion_order: list[str] = []
_lock = threading.Lock()


def _write_external(trace_id, core_output, keshav_output):
    artifact = {
        "artifact_id": str(uuid.uuid4()),
        "trace_id": trace_id,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(
            timespec="milliseconds").replace("+00:00", "Z"),
        "schema_version": "1.0.0",
        "source_module_id": "keshav_pipeline",
        "artifact_type": "event_records",
        "payload": {
            "pipeline": "TANTRA",
            "stage": "core_submission",
            "execution_id": keshav_output.get("execution_id"),
            "keshav_output": keshav_output,
            "core_output": core_output,
            "run_mode": "LIVE_CORE" if "core_response" in core_output else "SIMULATED_CORE_LIVE_BUCKET",
            "core_response_received": "core_response" in core_output,
        },
    }
    bucket_delivery.enqueue(BUCKET_API_BASE, artifact)
    key = artifact["artifact_id"]
    receipt = None
    if not bucket_delivery.worker_running():
        receipt = bucket_delivery.deliver(BUCKET_API_BASE, key)
    return {"artifact_id": key, "hash": receipt, "status": "stored" if receipt else "pending"}


def write(core_output: dict, keshav_output: dict) -> dict | None:
    """
    Persist execution truth. Raises ValueError on missing trace_id (fail-closed).
    No write on failure — caller must not invoke this on failed runs.
    """
    trace_id = core_output.get("trace_id")
    if not trace_id:
        raise ValueError("Bucket: missing trace_id — write rejected")

    if keshav_output.get("trace_id", trace_id) != trace_id:
        raise ValueError("Bucket trace mismatch")
    delivery = None
    if BUCKET_LIVE_INTEGRATION:
        delivery = _write_external(trace_id, core_output, keshav_output)

    with _lock:
        if trace_id not in _store:
            if len(_store) >= MAX_ENTRIES:
                oldest = _insertion_order.pop(0)
                _store.pop(oldest, None)
            _insertion_order.append(trace_id)
        _store[trace_id] = {
            "trace_id": trace_id,
            "keshav_output": keshav_output,
            "core_output": core_output,
        }
        if delivery:
            _store[trace_id]["bucket_delivery"] = delivery
    logger.info("bucket | write trace_id=%s", trace_id)
    return delivery


def read(trace_id: str) -> dict | None:
    """Retrieve stored truth by trace_id. Returns None if not found."""
    with _lock:
        return _store.get(trace_id)


def clear() -> None:
    """Reset store — for test isolation only."""
    with _lock:
        _store.clear()
        _insertion_order.clear()


def all_trace_ids() -> list[str]:
    """Return all stored trace_ids."""
    with _lock:
        return list(_store.keys())
