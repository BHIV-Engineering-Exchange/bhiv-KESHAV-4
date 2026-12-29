"""Explicit, synchronous telemetry smoke test without Core or Bucket calls."""
from uuid import uuid4


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    from tantra.insightflow import send

    key = "keshav-smoke-" + uuid4().hex
    try:
        receipt = send({"type": "EXECUTION", "execution_id": key, "trace_id": key,
                        "root_cause": None, "impact_score": 0, "severity": "LOW"})
    except (RuntimeError, ValueError, OSError) as exc:
        raise SystemExit(f"InsightFlow unconfirmed: {exc}") from exc
    print("Verified decision", key, "audit", receipt["audit_id"])
