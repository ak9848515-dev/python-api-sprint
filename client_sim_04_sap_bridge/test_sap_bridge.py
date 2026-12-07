import httpx
import pytest
from fastapi.testclient import TestClient

from client_sim_04_sap_bridge import sap_bridge_server

VALID_HEADERS = {"X-API-Key": "malnad-sap-bridge-2026"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_sap_jobs.db")
    monkeypatch.setattr(sap_bridge_server, "DB_PATH", test_db)
    monkeypatch.setattr(sap_bridge_server, "SAP_ODATA_URL", "")
    monkeypatch.setenv("SAP_BRIDGE_API_KEY", "malnad-sap-bridge-2026")
    monkeypatch.delenv("SAP_ODATA_URL", raising=False)
    sap_bridge_server.init_db(test_db)
    return TestClient(sap_bridge_server.app)


def test_unauthorized_requests_blocked(client):
    assert client.get("/sap/jobs").status_code == 401
    assert client.post("/sap/orders/ingest", json={}, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.post("/sap/jobs/run-batch").status_code == 401
    assert client.post("/sap/jobs/retry-errors").status_code == 401


def test_ingest_normalizes_sap_fields_and_ignores_duplicates(client):
    payload = {
        "external_order_id": "WEB-1001",
        "customer_code": "45012",
        "sku": "slk-mys-01",
        "plant": "1100",
        "quantity": 25,
    }
    res = client.post("/sap/orders/ingest", json=payload, headers=VALID_HEADERS)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "scheduled"
    assert body["kunnr"] == "0000045012"
    assert body["matnr"] == "SLK-MYS-01"
    assert body["sap_segment"]["E1EDKA1"]["PARTN"] == "0000045012"

    dup = client.post("/sap/orders/ingest", json=payload, headers=VALID_HEADERS)
    assert dup.status_code == 200
    assert dup.json() == {"status": "duplicate_ignored", "external_order_id": "WEB-1001"}


def test_run_batch_processes_scheduled_orders(client):
    client.post(
        "/sap/orders/ingest",
        json={
            "external_order_id": "WEB-1002",
            "customer_code": "88901",
            "sku": "cot-gad-03",
            "plant": "1200",
            "quantity": 40,
        },
        headers=VALID_HEADERS,
    )

    batch_res = client.post("/sap/jobs/run-batch", headers=VALID_HEADERS)
    assert batch_res.status_code == 200
    assert batch_res.json() == {"selected": 1, "processed": 1, "errors": 0}

    jobs = client.get("/sap/jobs", headers=VALID_HEADERS).json()["jobs"]
    assert jobs[0]["job_status"] == "PROCESSED"
    assert jobs[0]["sap_doc_number"] == "SAP-SO-000001"


def test_failed_sap_dispatch_and_retry_errors(client, monkeypatch):
    client.post(
        "/sap/orders/ingest",
        json={
            "external_order_id": "WEB-1003",
            "customer_code": "77123",
            "sku": "slk-kan-09",
            "plant": "1000",
            "quantity": 15,
        },
        headers=VALID_HEADERS,
    )

    monkeypatch.setenv("SAP_ODATA_URL", "https://sap-gateway.example.test/sap/opu/odata/orders")

    def fake_post_down(url, json, timeout):
        req = httpx.Request("POST", url)
        return httpx.Response(503, json={"error": "SAP RFC gateway timeout"}, request=req)

    monkeypatch.setattr(sap_bridge_server.httpx, "post", fake_post_down)

    first_run = client.post("/sap/jobs/run-batch", headers=VALID_HEADERS)
    assert first_run.json() == {"selected": 1, "processed": 0, "errors": 1}

    jobs_after_fail = client.get("/sap/jobs", headers=VALID_HEADERS).json()["jobs"]
    assert jobs_after_fail[0]["job_status"] == "ERROR"
    assert jobs_after_fail[0]["error_detail"] is not None

    monkeypatch.delenv("SAP_ODATA_URL", raising=False)
    retry_run = client.post("/sap/jobs/retry-errors", headers=VALID_HEADERS)
    assert retry_run.status_code == 200
    assert retry_run.json() == {"selected": 1, "processed": 1, "errors": 0}

    jobs_after_retry = client.get("/sap/jobs", headers=VALID_HEADERS).json()["jobs"]
    assert jobs_after_retry[0]["job_status"] == "PROCESSED"
    assert jobs_after_retry[0]["error_detail"] is None
    assert jobs_after_retry[0]["sap_doc_number"] == "SAP-SO-000001"