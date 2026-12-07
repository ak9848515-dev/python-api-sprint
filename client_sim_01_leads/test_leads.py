import pytest
from fastapi.testclient import TestClient

from client_sim_01_leads import leads_server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_leads.db")
    monkeypatch.setattr(leads_server, "DB_PATH", test_db)
    monkeypatch.setattr(leads_server, "N8N_WEBHOOK_URL", "")
    monkeypatch.delenv("N8N_WEBHOOK_URL", raising=False)
    leads_server.init_db(test_db)
    return TestClient(leads_server.app)


def test_valid_lead_intake(client):
    res = client.post(
        "/leads/intake",
        json={
            "lead_id": "L-001",
            "business_name": "Vastraa Silks",
            "phone": "+91 98480-12345",
            "city": "Dharmavaram",
            "order_tier": "wholesale",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "accepted"
    assert body["phone"] == "9848012345"
    assert body["forward_status"] == "delivered"


def test_duplicate_phone_ignored(client):
    payload = {
        "lead_id": "L-002",
        "business_name": "Rayalaseema Textiles",
        "phone": "9876543210",
        "city": "Anantapur",
        "order_tier": "retail",
    }
    first = client.post("/leads/intake", json=payload)
    assert first.json()["status"] == "accepted"

    duplicate = client.post(
        "/leads/intake",
        json={**payload, "lead_id": "L-003", "phone": "+91 98765 43210"},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["status"] == "duplicate_ignored"


def test_invalid_order_tier_returns_422(client):
    res = client.post(
        "/leads/intake",
        json={
            "lead_id": "L-BAD",
            "business_name": "Test Shop",
            "phone": "9123456789",
            "city": "Kalyandurgam",
            "order_tier": "enterprise",
        },
    )
    assert res.status_code == 422


def test_failed_forward_and_retry(client, monkeypatch):
    monkeypatch.setenv("N8N_WEBHOOK_URL", "http://127.0.0.1:59999/down")
    res = client.post(
        "/leads/intake",
        json={
            "lead_id": "L-004",
            "business_name": "Kanchi Weaves",
            "phone": "9000011111",
            "city": "Kanchipuram",
            "order_tier": "wholesale",
        },
    )
    assert res.status_code == 200
    assert res.json()["forward_status"] == "failed"

    monkeypatch.delenv("N8N_WEBHOOK_URL", raising=False)
    retry_res = client.post("/leads/retry-failed")
    assert retry_res.status_code == 200
    assert retry_res.json() == {"retried": 1, "delivered": 1, "still_failed": 0}