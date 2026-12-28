import json
import logging
import time

from analyzer.analyze_blockage import analyze_and_recommend
from tantra import insightflow
from tantra.pipeline import dispatch

# Configure logging to suppress noisy external libraries, but keep our errors visible
logging.basicConfig(level=logging.WARNING)

def print_header(title: str):
    print(f"\n{'='*60}")
    print(f"[*] PHASE: {title}")
    print(f"{'='*60}")

def print_payload(name: str, payload: dict):
    print(f"\n>>> {name} PAYLOAD:")
    print(json.dumps(payload, indent=2))
    time.sleep(1) # Add a small delay for dramatic visual effect during the demo

def run_live_demo():
    print("\n" + "*"*60)
    print("      LIVE TANTRA PIPELINE END-TO-END DEMO      ")
    print("*"*60 + "\n")
    
    # 1. Incoming Data (from SANSKAR/SETU)
    print_header("SANSKAR / SETU (Input Generation)")
    input_data = {
        "execution_id": "demo-exec-555",
        "trace_id": "demo-live-trace-999",
        "tasks": [
            {"task_id": "T1", "depends_on": []},
            {"task_id": "T2", "depends_on": ["T1"]}
        ],
        "constraint_results": [
            {"task_id": "T2", "is_valid": False, "unsatisfied_dependencies": ["T1"]}
        ],
        "propagation_results": [
            {"task_id": "T2", "affected_tasks": ["T3", "T4"], "impact_score": 8}
        ]
    }
    print_payload("INCOMING SANSKAR ALERT", input_data)


    # 2. KESHAV (Analysis)
    print_header("KESHAV (Local Analyzer Layer)")
    keshav_output = analyze_and_recommend(input_data)
    print_payload("KESHAV ANALYSIS RESULT", keshav_output)
    
    if keshav_output.get("status") == "FAIL":
        print("\n[!] Pipeline stopped: KESHAV failed to analyze.")
        return

    # 3. InsightFlow (Background Observability)
    print_header("InsightFlow (Live Observability Stream)")
    print(f"[>] Asynchronously streaming event to: {insightflow.INSIGHTFLOW_EXTERNAL_URL}")
    insightflow.emit(keshav_output)
    print("[+] Emit triggered in background daemon thread. Pipeline continuing immediately!")


    print_header("Sarathi, RAJYA, Core and Bucket")
    approved, enforcement, result = dispatch(keshav_output, input_data["trace_id"])
    print_payload("Sarathi", enforcement)
    print_payload("RAJYA validated analysis", approved)
    print_payload("Core and Bucket delivery", result)


if __name__ == "__main__":
    run_live_demo()
