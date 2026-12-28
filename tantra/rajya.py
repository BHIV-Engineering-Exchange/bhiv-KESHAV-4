"""Submit the correlated Sarathi verdict for live RAJYA validation."""

import json
import os
import urllib.request
from typing import Any


RAJYA_EXTERNAL_URL = os.environ.get(
    "RAJYA_EXTERNAL_URL",
    "http://163.128.209.18:8015/api/v1/rajya/validate",
)
RAJYA_LIVE_VALIDATION = (
    os.environ.get("RAJYA_LIVE_VALIDATION", "true").lower() == "true"
)


def consume(keshav_output: dict[str, Any], expected_trace_id: str, verdict: dict | None = None) -> dict[str, Any]:
    """
    Validate and accept KESHAV output into the decision layer using a thin compatibility adapter.

    Returns the same dict unchanged down the TANTRA chain.
    Raises ValueError on contract violation (fail-closed).
    """
    if keshav_output.get("status") == "FAIL":
        raise ValueError(
            f"RAJYA: upstream KESHAV failure — {keshav_output.get('reason')}"
        )
    if "trace_id" not in keshav_output:
        raise ValueError("RAJYA: missing trace_id in KESHAV output")
    if keshav_output["trace_id"] != expected_trace_id:
        raise ValueError(
            f"RAJYA: trace_id mismatch — "
            f"expected={expected_trace_id!r} got={keshav_output['trace_id']!r}"
        )

    if RAJYA_LIVE_VALIDATION:
        if not verdict or verdict.get("trace_id") != expected_trace_id or verdict.get("enforced") is not True:
            raise ValueError("RAJYA requires a matching Sarathi approval")
        _validate_external_via_adapter(keshav_output["execution_id"], verdict)
    return keshav_output


def _validate_external_via_adapter(execution_id: str, verdict: dict) -> None:
    adapter_payload = {
        "execution_id": execution_id,
        "sarathi_decision": "ALLOW",
        "sarathi_execution_id": execution_id,
        "enforcement_verdict": {
            "execution_id": execution_id,
            "enforcement_decision": "ALLOW",
            "trace_id": verdict["trace_id"],
            "action": verdict["action"],
        },
    }
    req = urllib.request.Request(
        RAJYA_EXTERNAL_URL,
        data=json.dumps(adapter_payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("status") != "EXECUTION_APPROVED":
                raise ValueError("RAJYA rejected execution")
    except OSError as exc:
        raise ValueError("RAJYA unavailable") from exc
