import io
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
from tantra import bucket, bucket_delivery as delivery, core, rajya, sarathi


@pytest.fixture
def live(monkeypatch, tmp_path):
    monkeypatch.setenv("BUCKET_OUTBOX_PATH", str(tmp_path / "queue.db"))
    monkeypatch.setattr(bucket, "BUCKET_LIVE_INTEGRATION", True)
    monkeypatch.setattr(rajya, "RAJYA_LIVE_VALIDATION", True)
    monkeypatch.setattr(sarathi, "SARATHI_LIVE_ENFORCEMENT", True)
    bucket.clear()
    yield json.loads((Path(__file__).parents[1] / "sample_input.json").read_text())
    bucket.clear()


@pytest.mark.parametrize("deny", ["sarathi", "rajya", "none"])
def test_dispatch(live, monkeypatch, deny):
    calls = []
    stored = {}

    def remote(req, timeout):
        payload = json.loads(req.data)
        calls.append(req.full_url)
        if req.full_url == sarathi.SARATHI_EXTERNAL_URL:
            reply = {"trace_id": payload["trace_id"], "enforced": deny != "sarathi",
                     "action": "ENFORCE:" + payload["resolution_signal"]}
        else:
            assert payload["sarathi_execution_id"] == live["execution_id"]
            assert payload["enforcement_verdict"]["enforcement_decision"] == "ALLOW"
            reply = {"status": "REJECT" if deny == "rajya" else "EXECUTION_APPROVED"}
        return io.BytesIO(json.dumps(reply).encode())

    def storage(url, payload=None):
        calls.append(url)
        if url.endswith("/chain-state"):
            return {"chain_state": {"last_hash": "a"*64}}
        if payload:
            assert payload["parent_hash"] == "a"*64
            assert payload["artifact_type"] == "event_records"
            stored.update(payload)
            return {"success": True, "hash": "b"*64}
        return {"artifact": stored}

    monkeypatch.setattr(urllib.request, "urlopen", remote)
    monkeypatch.setattr(delivery, "request", storage)
    monkeypatch.setattr(core, "execute", lambda x: calls.append("core") or x)
    response = TestClient(api.app).post("/analyze", json=live)
    assert calls[0] == sarathi.SARATHI_EXTERNAL_URL
    if deny != "none":
        assert response.status_code == 400
        assert "core" not in calls and not stored
        return
    assert calls[1:3] == [rajya.RAJYA_EXTERNAL_URL, "core"]
    assert response.headers["X-Bucket-Delivery"] == "stored"
    assert calls[-1].endswith("/artifact/" + stored["artifact_id"])


def test_conflict_and_delayed_verification(live, monkeypatch):
    writes = []
    visible = False

    def storage(url, payload=None):
        if url.endswith("/chain-state"):
            return {"last_hash": ("b" if writes else "a")*64}
        if payload:
            writes.append(payload.copy())
            if len(writes) == 1:
                raise urllib.error.HTTPError(url, 409, "", {}, io.BytesIO(b"invalid parent_hash"))
            return {"success": True, "artifact_hash": "c"*64}
        if not visible:
            raise urllib.error.HTTPError(url, 404, "", {}, None)
        return writes[-1]

    monkeypatch.setattr(delivery, "request", storage)
    result = bucket.write({"trace_id": live["trace_id"]}, live)
    assert result["status"] == "pending"
    assert writes[0]["artifact_id"] == writes[1]["artifact_id"]
    assert writes[1]["parent_hash"] == "b"*64
    visible = True
    with delivery.database() as db:
        db.execute("UPDATE deliveries SET due=0")
    assert delivery.deliver(bucket.BUCKET_API_BASE) == "c"*64
    assert len(writes) == 2
    assert delivery.deliver(bucket.BUCKET_API_BASE) is None


def test_background_delivery(live, monkeypatch):
    import threading

    verified = threading.Event()
    record = {}

    def storage(url, payload=None):
        if url.endswith("/chain-state"):
            return {"last_hash": "a"*64}
        if payload:
            record.update(payload)
            return {"success": True, "hash": "b"*64}
        verified.set()
        return record

    monkeypatch.setattr(delivery, "request", storage)
    with TestClient(api.app):
        receipt = bucket.write({"trace_id": live["trace_id"]}, live)
        assert receipt["status"] == "pending"
        assert verified.wait(6)
        assert receipt["artifact_id"] == record["artifact_id"]


def test_live_no_action_skips_execution(live, monkeypatch):
    monkeypatch.setattr(sarathi, "enforce", lambda _: pytest.fail("unexpected dispatch"))
    live["constraint_results"] = []
    response = TestClient(api.app).post("/analyze", json=live)
    assert response.status_code == 200
    assert response.json()["resolution_signal"] is None
    assert "X-Bucket-Delivery" not in response.headers
