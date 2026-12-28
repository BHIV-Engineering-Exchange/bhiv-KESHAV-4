"""Live dispatch validates Sarathi enforcement through RAJYA before Core and Bucket."""

from analyzer.analyze_blockage import analyze_and_recommend

from . import bucket, core, insightflow, rajya, sarathi


def run_tantra_pipeline(input_data: dict) -> dict:
    """
    Execute the full TANTRA chain for one input.

    Returns:
        {
            "trace_id":       str,
            "status":         "OK" | "FAIL",
            "keshav_output":  dict,
            "rajya_output":   dict | None,
            "sarathi_output": dict | None,
            "core_output":    dict | None,
            "error":          str | None,
        }

    On any failure: status=FAIL, error set, no Bucket write.
    """
    trace_id = input_data.get("trace_id", "") if isinstance(input_data, dict) else ""

    # ── KESHAV ────────────────────────────────────────────────────────────────
    keshav_output = analyze_and_recommend(input_data)
    insightflow.emit(keshav_output)

    if keshav_output.get("status") == "FAIL":
        return _fail(trace_id, keshav_output, "KESHAV returned FAIL")

    if not keshav_output["resolution_signal"] and rajya.RAJYA_LIVE_VALIDATION:
        return {"trace_id": trace_id, "status": "OK", "keshav_output": keshav_output,
                "rajya_output": None, "sarathi_output": None, "core_output": None, "error": None}

    try:
        rajya_output, sarathi_output, core_output = dispatch(keshav_output, trace_id)
    except Exception as exc:
        return _fail(trace_id, keshav_output, str(exc))

    return {
        "trace_id": trace_id,
        "status": "OK",
        "keshav_output": keshav_output,
        "rajya_output": rajya_output,
        "sarathi_output": sarathi_output,
        "core_output": core_output,
        "error": None,
    }


def _fail(trace_id: str, keshav_output: dict, error: str) -> dict:
    return {
        "trace_id": trace_id,
        "status": "FAIL",
        "keshav_output": keshav_output,
        "rajya_output": None,
        "sarathi_output": None,
        "core_output": None,
        "error": error,
    }


def dispatch(output: dict, trace_id: str) -> tuple[dict, dict, dict]:
    """Live RAJYA validates a real Sarathi decision before Core submission."""
    if output.get("status") == "FAIL" or not trace_id or output.get("trace_id") != trace_id:
        raise ValueError("Invalid analysis or trace")
    if rajya.RAJYA_LIVE_VALIDATION or sarathi.SARATHI_LIVE_ENFORCEMENT or core.CORE_LIVE_INTEGRATION:
        if not (rajya.RAJYA_LIVE_VALIDATION and sarathi.SARATHI_LIVE_ENFORCEMENT):
            raise ValueError("Live dispatch requires both Sarathi and RAJYA")
        signal = output.get("resolution_signal")
        if (not output.get("execution_id") or not output.get("root_cause")
                or signal != f"UNBLOCK_DEPENDENCY:{output['root_cause']}"):
            raise ValueError("No actionable recommendation")
        enforcement = sarathi.enforce(output)
        approved = rajya.consume(output, trace_id, enforcement)
    else:
        approved = rajya.consume(output, trace_id)
        enforcement = sarathi.enforce(approved)
    result = core.execute(enforcement)
    delivery = bucket.write(result, output)
    if delivery:
        result = {**result, "bucket_delivery": delivery}
    return approved, enforcement, result
