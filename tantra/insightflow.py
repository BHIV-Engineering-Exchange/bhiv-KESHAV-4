"""
InsightFlow — Observability Layer

Read-only. Emits structured events from KESHAV output.
Never mutates core output. Exposes traces, failures, and execution visibility.
Thread-safe: event list mutations are protected by a lock.
Bounded: retains at most MAX_EVENTS entries (oldest evicted first).

Streams live telemetry securely via an external API with verified ingestion receipts.
"""

from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import uuid4
import json
import logging
import os
import threading
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger("insightflow")

MAX_EVENTS = 10_000

INSIGHTFLOW_TOKEN = os.getenv("INSIGHTFLOW_TOKEN", "").strip()
INSIGHT_CLIENT_ID = os.getenv("INSIGHT_CLIENT_ID", "").strip()
INSIGHTFLOW_EXTERNAL_URL = os.getenv(
    "INSIGHTFLOW_EXTERNAL_URL",
    "https://niyantrankendra.blackholeinfiverse.com/api/insightflow/telemetry/ingest",
)
INSIGHTFLOW_LIVE_INTEGRATION = (
    os.environ.get("INSIGHTFLOW_LIVE_INTEGRATION", "true").lower() == "true"
)

_events: list[dict[str, Any]] = []
_lock = threading.Lock()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def send(event: dict[str, Any]) -> dict:
    """Send analysis telemetry only. A receipt does not assert Core execution."""
    if not INSIGHTFLOW_LIVE_INTEGRATION:
        raise RuntimeError("InsightFlow disabled")
    if not INSIGHT_CLIENT_ID or not INSIGHTFLOW_TOKEN:
        raise RuntimeError("Set INSIGHT_CLIENT_ID and INSIGHTFLOW_TOKEN")
    if urlsplit(INSIGHTFLOW_EXTERNAL_URL).scheme != "https":
        raise ValueError("InsightFlow ingestion requires HTTPS")

    failed = event["type"] == "FAILURE"
    decision = "ANALYSIS_FAILED" if failed else (
        "BLOCKED" if event.get("root_cause") else "CLEAR"
    )
    payload = {
        "event_type": "keshav_analysis",
        "decision_id": event.get("execution_id") or str(uuid4()),
        "client_id": INSIGHT_CLIENT_ID,
        "decision": decision,
        "timestamp": event.get("timestamp") or datetime.now(timezone.utc).isoformat(),
        "trace_id": event.get("trace_id") or None,
        "execution_id": event.get("execution_id"),
        "reason": event.get("reason") if failed else json.dumps({
            key: event.get(key) for key in
            ("root_cause", "resolution_signal", "impact_score", "severity")
        }, sort_keys=True),
    }
    req = urllib.request.Request(
        INSIGHTFLOW_EXTERNAL_URL, data=json.dumps(payload, allow_nan=False).encode(),
        headers={"Content-Type": "application/json", "X-Insight-Token": INSIGHTFLOW_TOKEN},
        method="POST",
    )
    with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as response:
        receipt = json.load(response)
        if (response.status != 200 or not isinstance(receipt, dict)
                or receipt.get("status") != "ingested"
                or receipt.get("decision_id") != payload["decision_id"]
                or not isinstance(receipt.get("audit_id"), str)
                or not receipt["audit_id"].strip()):
            raise ValueError("Invalid InsightFlow receipt")
    return receipt


_slots = threading.BoundedSemaphore(8)


def _stream_to_insightflow_async(event):
    try:
        receipt = send(event)
        logger.info("InsightFlow ingested decision=%s audit=%s",
                    receipt["decision_id"], receipt["audit_id"])
    except urllib.error.HTTPError as exc:
        logger.warning("InsightFlow ingestion failed HTTP %s", exc.code)
    except Exception as exc:
        logger.warning("InsightFlow unconfirmed (%s)", type(exc).__name__)
    finally:
        _slots.release()


def emit(keshav_output: dict[str, Any]) -> None:
    """
    Emit a structured observability event from KESHAV output.
    Read-only: does not modify keshav_output.
    """
    if keshav_output.get("status") == "FAIL":
        event = {
            "type": "FAILURE",
            "trace_id": keshav_output.get("trace_id", ""),
            "reason": keshav_output.get("reason"),
        }
        logger.warning("insightflow | %s", event)
    else:
        event = {
            "type": "EXECUTION",
            "trace_id": keshav_output.get("trace_id"),
            "root_cause": keshav_output.get("root_cause"),
            "impact_score": keshav_output.get("impact_score"),
            "severity": keshav_output.get("severity"),
            "resolution_signal": keshav_output.get("resolution_signal"),
        }
        logger.info("insightflow | %s", event)

    with _lock:
        if len(_events) >= MAX_EVENTS:
            _events.pop(0)
        _events.append(event)

    if not INSIGHTFLOW_LIVE_INTEGRATION:
        return
    if not INSIGHT_CLIENT_ID or not INSIGHTFLOW_TOKEN:
        logger.warning("InsightFlow local only: missing INSIGHT_CLIENT_ID or INSIGHTFLOW_TOKEN")
        return
    if not _slots.acquire(blocking=False):
        logger.warning("InsightFlow local only: delivery workers busy")
        return
    snapshot = dict(event, execution_id=keshav_output.get("execution_id"),
                    timestamp=keshav_output.get("timestamp"))
    try:
        threading.Thread(target=_stream_to_insightflow_async, args=(snapshot,), daemon=True).start()
    except RuntimeError:
        _slots.release()
        logger.warning("InsightFlow worker unavailable")


def get_events() -> list[dict]:
    """Return all emitted events (read-only copy)."""
    with _lock:
        return list(_events)


def get_failures() -> list[dict]:
    """Return only failure events."""
    with _lock:
        return [e for e in _events if e["type"] == "FAILURE"]


def clear() -> None:
    """Reset event log — for test isolation only."""
    with _lock:
        _events.clear()
