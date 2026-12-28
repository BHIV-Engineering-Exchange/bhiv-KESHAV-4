"""Explicit live smoke test. Running this file appends one permanent record."""
import uuid

from tantra import bucket


if __name__ == "__main__":
    key = "keshav-test-" + uuid.uuid4().hex
    receipt = bucket.write({"trace_id": key, "executed": False},
                           {"trace_id": key, "execution_id": key, "test": True})
    if not receipt or receipt["status"] != "stored":
        raise SystemExit(f"Bucket write unverified: {receipt}")
    print("Verified by read-back", receipt)
