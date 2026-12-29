import io
import json
from unittest.mock import Mock

import pytest

from tantra import insightflow as flow


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(flow, "INSIGHTFLOW_LIVE_INTEGRATION", True)
    monkeypatch.setattr(flow, "INSIGHT_CLIENT_ID", "test-client")
    monkeypatch.setattr(flow, "INSIGHTFLOW_TOKEN", "test-token")
    client = Mock()
    monkeypatch.setattr(flow.urllib.request, "build_opener", lambda *_: client)
    return client


def response(**changes):
    data = dict(status="ingested", decision_id="run", audit_id="audit")
    data.update(changes)
    stream = io.BytesIO(json.dumps(data).encode())
    stream.status = 200
    return stream


@pytest.mark.parametrize("kind,root,expected", [
    ("FAILURE", None, "ANALYSIS_FAILED"),
    ("EXECUTION", "T1", "BLOCKED"),
    ("EXECUTION", None, "CLEAR"),
])
def test_contract(gateway, kind, root, expected):
    gateway.open.return_value = response()
    assert flow.send(dict(type=kind, root_cause=root, trace_id="raw",
                          execution_id="run"))["audit_id"] == "audit"
    req = gateway.open.call_args.args[0]
    assert req.get_header("X-insight-token") == "test-token"
    payload = json.loads(req.data)
    assert payload["decision"] == expected
    assert payload["trace_id"] == "raw"
    assert payload["client_id"] == "test-client"


@pytest.mark.parametrize("changes", [{"audit_id": ""}, {"decision_id": "other"}, {"status": "failed"}])
def test_invalid_receipt(gateway, changes):
    gateway.open.return_value = response(**changes)
    with pytest.raises(ValueError):
        flow.send(dict(type="EXECUTION", execution_id="run"))


def test_missing_token_stays_local(gateway, monkeypatch):
    monkeypatch.setattr(flow, "INSIGHTFLOW_TOKEN", "")
    flow.emit({"trace_id": "local"})
    assert flow.get_events()[-1]["trace_id"] == "local"
    gateway.open.assert_not_called()
    flow.clear()
