import httpx
import pytest
from fastapi.testclient import TestClient

from client_sim_02_bulk_sync import orders_server

VALID_HEADERS = {"X-API-Key": "deccan-looms-secret-2026"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_orders.db")
    monkeypatch.setattr(orders_server, "DB_PATH", test_db)
    monkeypatch.setenv("ORDERS_API_KEY", "deccan-looms-secret-2026")
    monkeypatch.setenv("DISPATCH_API_URL", "")
    monkeypatch.setenv("DISPATCH_MAX_RPS", "100.0")
    orders_server.init_db(test_db)
    return TestClient(orders_server.app)


def test_unauthorized_requests_blocked(client):
    assert client.get("/orders").status_code == 401
    assert client.post("/orders/batch", json={"items": []}, headers={"X-API-Key": "wrong-key"}).status_code == 401
    assert client.post("/orders/dispatch-sync").status_code == 401


def test_batch_partial_failure_returns_207(client):
    payload = {
        "items": [
            {
                "order_id": "ORD-201",
                "sku": "SLK-KAN-01",
                "quantity": 10,
                "unit_price": 2500.0,
                "destination_city": "Bengaluru",
            },
            {
                "order_id": "ORD-202",
                "sku": "COT-DHR-02",
                "quantity": -5,
                "unit_price": 900.0,
                "destination_city": "Hyderabad",
            },
            {
                "order_id": "ORD-201",
                "sku": "SLK-KAN-01",
                "quantity": 10,
                "unit_price": 2500.0,
                "destination_city": "Bengaluru",
            },
        ]
    }
    res = client.post("/orders/batch", json=payload, headers=VALID_HEADERS)
    assert res.status_code == 207
    body = res.json()
    assert body["accepted"] == 1
    assert body["duplicates_ignored"] == 1
    assert body["failed_count"] == 1
    assert body["errors"][0]["order_id"] == "ORD-202"

    stored = client.get("/orders", headers=VALID_HEADERS).json()
    assert stored["count"] == 1
    assert stored["orders"][0]["order_id"] == "ORD-201"


def test_batch_all_invalid_returns_422(client):
    payload = {
        "items": [
            {
                "order_id": "ORD-BAD-1",
                "sku": "X",
                "quantity": 0,
                "unit_price": -10.0,
                "destination_city": "A",
            }
        ]
    }
    res = client.post("/orders/batch", json=payload, headers=VALID_HEADERS)
    assert res.status_code == 422
    assert res.json()["accepted"] == 0
    assert res.json()["failed_count"] == 1


def test_dispatch_sync_handles_429_retry_after(client, monkeypatch):
    monkeypatch.setenv("DISPATCH_API_URL", "https://dispatch.example.test/api/orders")

    client.post(
        "/orders/batch",
        json={
            "items": [
                {
                    "order_id": "ORD-301",
                    "sku": "SLK-MYR-09",
                    "quantity": 25,
                    "unit_price": 3200.0,
                    "destination_city": "Mysuru",
                }
            ]
        },
        headers=VALID_HEADERS,
    )

    attempts = {"count": 0}

    def fake_post(url, json, timeout):
        attempts["count"] += 1
        req = httpx.Request("POST", url)
        if attempts["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.01"}, request=req)
        return httpx.Response(200, json={"ok": True}, request=req)

    monkeypatch.setattr(orders_server.httpx, "post", fake_post)

    sync_res = client.post("/orders/dispatch-sync", headers=VALID_HEADERS)
    assert sync_res.status_code == 200
    assert sync_res.json() == {
        "processed": 1,
        "synced": 1,
        "failed": 0,
        "rate_limit_retries": 1,
    }

    orders = client.get("/orders", headers=VALID_HEADERS).json()["orders"]
    assert orders[0]["sync_status"] == "synced"