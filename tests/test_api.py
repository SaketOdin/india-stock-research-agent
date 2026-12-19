from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_settings

H = {"X-API-Key": "test-key"}


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(make_settings())) as c:
        yield c


def test_auth_required(client: TestClient) -> None:
    assert client.get("/v1/tickers").status_code == 401
    assert client.get("/v1/tickers", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/healthz").json() == {"status": "ok"}


def test_tickers_tools_metrics_peers(client: TestClient) -> None:
    assert client.get("/v1/tickers", headers=H).json()["tickers"][0] == "TCS"
    assert len(client.get("/v1/tools", headers=H).json()) == 6
    m = client.get("/v1/companies/tcs/metrics", headers=H).json()
    assert m["roce_pct"] == 61.13 and "NOT investment advice" in m["disclaimer"] and "SAMPLE" in m["data_notice"]
    assert client.get("/v1/companies/WIPRO/metrics", headers=H).status_code == 404
    p = client.get("/v1/peers", params={"tickers": "TCS,INFY"}, headers=H).json()
    assert p["ranks"]["roce_pct"] == {"TCS": 1, "INFY": 2}


def test_research_json_and_markdown(client: TestClient) -> None:
    r = client.post("/v1/research", json={"question": "Overview of Infosys"}, headers=H)
    body = r.json()
    assert r.status_code == 200 and body["status"] == "completed" and body["ticker"] == "INFY"
    assert body["validation"]["ok"] is True and body["sample_data"] is True
    md = client.post("/v1/research?format=markdown", json={"question": "x y z", "ticker": "ITC"}, headers=H)
    assert md.headers["content-type"].startswith("text/markdown")
    assert md.text.startswith("# Research note: ITC Ltd (ITC)")


def test_research_declines_advice(client: TestClient) -> None:
    body = client.post("/v1/research", json={"question": "What is the target price for Reliance?"},
                       headers=H).json()
    assert body["advice_request_declined"] is True
    assert body["note"]["advice_request_declined"] is True
    assert "does not give buy/sell/hold" in body["scope_notice"]


def _wait(client: TestClient, job_id: str) -> dict[str, Any]:
    deadline = time.time() + 10
    while time.time() < deadline:
        job = client.get(f"/v1/jobs/{job_id}", headers=H).json()
        if job["status"] in ("succeeded", "failed"):
            return dict(job)
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_background_job_with_sse_progress(client: TestClient) -> None:
    r = client.post("/v1/jobs", json={"tickers": ["TCS", "INFY", "ITC", "tcs"]}, headers=H)
    assert r.status_code == 202
    job = r.json()
    assert job["tickers"] == ["TCS", "INFY", "ITC"]  # normalised + de-duplicated
    final = _wait(client, job["id"])
    assert final["status"] == "succeeded"
    assert {t: v["status"] for t, v in final["results"].items()} == {
        "TCS": "completed", "INFY": "completed", "ITC": "completed"}

    events: list[str] = []
    with client.stream("GET", f"/v1/jobs/{job['id']}/events", headers=H) as stream:
        for line in stream.iter_lines():
            if line.startswith("event: "):
                events.append(line.removeprefix("event: "))
    assert events[0] == "job.queued" and events[-1] == "job.succeeded"
    assert events.count("ticker.finished") == 3 and "tool.called" in events

    # Resume after the 3rd event with Last-Event-ID: only the rest is replayed.
    with client.stream("GET", f"/v1/jobs/{job['id']}/events", headers={**H, "Last-Event-ID": "3"}) as stream:
        ids = [int(line.removeprefix("id: ")) for line in stream.iter_lines() if line.startswith("id: ")]
    assert ids[0] == 4

    note = client.get(f"/v1/jobs/{job['id']}/notes/infy", headers=H).json()
    assert note["note"]["ticker"] == "INFY"
    md = client.get(f"/v1/jobs/{job['id']}/notes/INFY?format=markdown", headers=H)
    assert "Citation check:** passed" in md.text
    assert client.get(f"/v1/jobs/{job['id']}/notes/RELIANCE", headers=H).status_code == 404
    assert client.get("/v1/jobs/job_missing", headers=H).status_code == 404


def test_job_validation(client: TestClient) -> None:
    assert client.post("/v1/jobs", json={"tickers": []}, headers=H).status_code == 422
    assert client.post("/v1/jobs", json={"tickers": ["../x"]}, headers=H).status_code == 422
    too_many = [f"T{i}" for i in range(21)]
    assert client.post("/v1/jobs", json={"tickers": too_many}, headers=H).status_code == 422


def test_csv_upload_requires_csv_source(client: TestClient) -> None:
    assert client.post("/v1/data/csv", content=b"x", headers=H).status_code == 409


def test_csv_upload_then_metrics() -> None:
    text = (Path(__file__).resolve().parents[1] / "examples" / "screener_export_SAMPLE.csv").read_bytes()
    with TestClient(create_app(make_settings(data_sources="csv"))) as c:
        up = c.post("/v1/data/csv", content=text, headers={**H, "Content-Type": "text/csv"})
        assert up.json() == {"loaded": 2, "tickers": ["SAMPLEA", "SAMPLEB"]}
        m = c.get("/v1/companies/SAMPLEA/metrics", headers=H).json()
        assert m["reported_by_source"]["pe"] == 22.4
        bad = c.post("/v1/data/csv", content=b"Name,CMP\nX,1\n", headers=H)
        assert bad.status_code == 422


def test_metrics_endpoint(client: TestClient) -> None:
    client.get("/v1/tickers", headers=H)
    text = client.get("/metrics").text
    assert "isra_http_requests_total" in text
    assert json.loads(client.get("/readyz").text)["ready"] is True
