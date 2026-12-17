import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import api
from tantra import insightflow, rajya, sarathi, core, bucket


@pytest.mark.parametrize("case", ["blocked", "healthy", "missing", "cycle", "invalid"])
def test_preview_isolated(monkeypatch, case):
    forbidden = Mock(side_effect=AssertionError("Unexpected dispatch"))
    for module, name in [(api, "run_tantra_pipeline"), (insightflow, "emit"),
                         (rajya, "consume"), (sarathi, "enforce"),
                         (core, "execute"), (bucket, "write")]:
        monkeypatch.setattr(module, name, forbidden)
    data = json.loads((Path(__file__).parents[1] / "sample_input.json").read_text())
    if case == "healthy":
        for row in data["constraint_results"]:
            row.update(is_valid=True, unsatisfied_dependencies=[])
        data["propagation_results"] = []
    elif case == "missing":
        data["propagation_results"] = []
    elif case == "cycle":
        data["tasks"][0]["depends_on"] = ["T3"]
    elif case == "invalid":
        data = {}
    with TestClient(api.app) as client:
        response = client.post("/api/v1/analysis/preview", json=data)
    forbidden.assert_not_called()
    if case in ("blocked", "healthy"):
        assert response.status_code == 200
        result = response.json()
        assert result["trace_id"] == data["trace_id"]
        assert result["execution_id"] == data["execution_id"]
        assert result["root_cause"] == ("T1" if case == "blocked" else None)
        assert result["severity"] == ("HIGH" if case == "blocked" else "LOW")
    else:
        assert response.status_code == 422
        assert response.json()["reason"] == "INVALID_PREVIEW_INPUT"
