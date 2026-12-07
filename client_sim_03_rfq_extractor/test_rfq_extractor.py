import csv
import io
import httpx
import pytest
from fastapi.testclient import TestClient

from client_sim_03_rfq_extractor import rfq_server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_rfqs.db")
    monkeypatch.setattr(rfq_server, "DB_PATH", test_db)
    monkeypatch.setenv("LLM_EXTRACT_URL", "")
    rfq_server.init_db(test_db)
    return TestClient(rfq_server.app)


def test_offline_extraction_and_listing(client):
    msg = (
        "Buyer: Padmavathi Handlooms, Need 15 Pochampally Ikat Sarees at 3600 INR "
        "and 10 Uppada Silk Sarees at 5200, deliver to Visakhapatnam by 2026-12-28, "
        "GST 37AABCU9603R1ZM"
    )
    res = client.post("/rfq/extract", json={"raw_text": msg, "source_channel": "email"})
    assert res.status_code == 200
    body = res.json()
    assert body["rfq_id"].startswith("RFQ-")
    assert body["extraction"]["buyer_name"] == "Padmavathi Handlooms"
    assert body["extraction"]["delivery_city"] == "Visakhapatnam"
    assert body["extraction"]["grand_total"] == 106000.0

    listed = client.get("/rfq").json()
    assert listed["count"] == 1
    assert listed["rfqs"][0]["rfq_id"] == body["rfq_id"]


def test_invalid_extraction_returns_422(client):
    res = client.post(
        "/rfq/extract",
        json={"raw_text": "Hello, please send your latest catalog brochure when free."},
    )
    assert res.status_code == 422


def test_upstream_llm_retries_on_503_then_succeeds(client, monkeypatch):
    monkeypatch.setenv("LLM_EXTRACT_URL", "https://llm.example.test/v1/extract")
    attempts = {"count": 0}

    def fake_post(url, json, headers, timeout):
        attempts["count"] += 1
        req = httpx.Request("POST", url)
        if attempts["count"] == 1:
            return httpx.Response(503, json={"error": "temporary overload"}, request=req)
        return httpx.Response(
            200,
            json={
                "buyer_name": "Kanchipuram Weavers Guild",
                "gstin": "33AABCU9603R1ZM",
                "delivery_city": "Coimbatore",
                "delivery_date": "2026-12-30",
                "items": [
                    {"fabric_type": "Pure Zari Bridal Saree", "quantity": 12, "unit_price": 6500.0}
                ],
            },
            request=req,
        )

    monkeypatch.setattr(rfq_server.httpx, "post", fake_post)

    res = client.post(
        "/rfq/extract",
        json={"raw_text": "Need 12 Pure Zari Bridal Sarees for Coimbatore delivery"},
    )
    assert res.status_code == 200
    assert attempts["count"] == 2
    assert res.json()["extraction"]["grand_total"] == 78000.0


def test_csv_export_sanitizes_newlines(client):
    client.post(
        "/rfq/extract",
        json={
            "raw_text": "Need 5 Mysore Silk Sarees at 4000, deliver to Mysuru",
            "buyer_name_hint": "Chamundi\nSilks\r\nEmporium",
        },
    )

    csv_res = client.get("/rfq/export.csv")
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]

    rows = list(csv.DictReader(io.StringIO(csv_res.text)))
    assert len(rows) == 1
    assert rows[0]["buyer_name"] == "Chamundi Silks  Emporium"
    assert float(rows[0]["grand_total"]) == 20000.0