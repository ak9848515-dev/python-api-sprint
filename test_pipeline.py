import csv
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient
import server
from app import export_posts_to_csv, fetch_all_user_posts


@pytest.fixture
def api_client(tmp_path, monkeypatch):
    """Provide a FastAPI TestClient backed by an isolated temporary SQLite database."""
    test_db = str(tmp_path / "test_sync_logs.db")
    monkeypatch.setattr(server, "DB_PATH", test_db)
    with TestClient(server.app) as client:
        yield client


# --- Server Endpoint Tests (FastAPI + Pydantic + SQLite) ---

def test_health_check(api_client):
    response = api_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_webhook_rejects_invalid_secret(api_client):
    payload = {
        "source": "jsonplaceholder",
        "user_id": 1,
        "records_synced": 10,
        "output_file": "user_1_posts.csv",
        "synced_at_utc": "2026-12-06T00:00:00+00:00",
    }
    response = api_client.post(
        "/webhook/sync-alert",
        json=payload,
        headers={"X-Webhook-Secret": "wrong_secret"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or missing X-Webhook-Secret header"


def test_webhook_rejects_negative_user_id(api_client):
    payload = {
        "source": "jsonplaceholder",
        "user_id": -5,
        "records_synced": 10,
        "output_file": "user_1_posts.csv",
        "synced_at_utc": "2026-12-06T00:00:00+00:00",
    }
    response = api_client.post(
        "/webhook/sync-alert",
        json=payload,
        headers={"X-Webhook-Secret": server.EXPECTED_SECRET},
    )
    assert response.status_code == 422


def test_webhook_persists_and_lists_sync_logs(api_client):
    payload = {
        "source": "jsonplaceholder",
        "user_id": 1,
        "records_synced": 10,
        "output_file": "user_1_posts.csv",
        "synced_at_utc": "2026-12-06T00:00:00+00:00",
    }
    post_resp = api_client.post(
        "/webhook/sync-alert",
        json=payload,
        headers={"X-Webhook-Secret": server.EXPECTED_SECRET},
    )
    assert post_resp.status_code == 200
    body = post_resp.json()
    assert body["received"] is True
    assert body["event_id"] == 1

    logs_resp = api_client.get(
        "/sync-logs",
        headers={"X-Webhook-Secret": server.EXPECTED_SECRET},
    )
    assert logs_resp.status_code == 200
    logs_data = logs_resp.json()
    assert logs_data["count"] == 1
    assert logs_data["events"][0]["source"] == "jsonplaceholder"
    assert logs_data["events"][0]["records_synced"] == 10
    
def test_webhook_ignores_duplicate_idempotency_key(api_client):
    payload = {
        "source": "jsonplaceholder",
        "user_id": 1,
        "records_synced": 10,
        "output_file": "user_1_posts.csv",
        "synced_at_utc": "2026-12-06T00:00:00+00:00",
    }
    headers = {
        "X-Webhook-Secret": server.EXPECTED_SECRET,
        "X-Idempotency-Key": "sync-run-001",
    }

    first = api_client.post("/webhook/sync-alert", json=payload, headers=headers)
    second = api_client.post("/webhook/sync-alert", json=payload, headers=headers)

    assert first.status_code == 200
    assert first.json()["duplicate"] is False
    assert first.json()["event_id"] == 1

    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["event_id"] == 1

    logs = api_client.get("/sync-logs", headers={"X-Webhook-Secret": server.EXPECTED_SECRET}).json()
    assert logs["count"] == 1


# --- Client ETL Tests (Pagination & CSV Normalization) ---

def test_pagination_stops_on_partial_page():
    mock_session = MagicMock()

    page_1_resp = MagicMock()
    page_1_resp.json.return_value = [{"id": 1}, {"id": 2}]

    page_2_resp = MagicMock()
    page_2_resp.json.return_value = [{"id": 3}]

    mock_session.get.side_effect = [page_1_resp, page_2_resp]

    records = fetch_all_user_posts(mock_session, user_id=1, page_size=2)
    assert len(records) == 3
    assert mock_session.get.call_count == 2


def test_export_posts_to_csv_flattens_newlines(tmp_path):
    sample_posts = [
        {
            "id": 101,
            "userId": 1,
            "title": "  Sample Title  ",
            "body": "Line one\nLine two\nLine three",
        }
    ]
    output_csv = tmp_path / "test_output.csv"

    export_posts_to_csv(sample_posts, str(output_csv))

    with open(output_csv, mode="r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) == 1
    assert rows[0]["post_id"] == "101"
    assert rows[0]["title"] == "Sample Title"
    assert rows[0]["body_preview"] == "Line one Line two Line three"
    
def test_send_webhook_summary_attaches_idempotency_key(monkeypatch):
    import app as client_app

    monkeypatch.setattr(client_app, "WEBHOOK_URL", "http://example.test/webhook")
    monkeypatch.setattr(client_app, "WEBHOOK_SECRET", "test-secret")

    mock_post = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"received": True}
    mock_post.return_value = mock_response
    monkeypatch.setattr(client_app.requests, "post", mock_post)

    summary = {
        "source": "jsonplaceholder",
        "user_id": 1,
        "records_synced": 10,
        "output_file": "user_1_posts.csv",
        "synced_at_utc": "2026-12-06T00:00:00+00:00",
    }
    client_app.send_webhook_summary(MagicMock(), summary)

    _, kwargs = mock_post.call_args
    assert kwargs["headers"]["X-Webhook-Secret"] == "test-secret"
    assert kwargs["headers"]["X-Idempotency-Key"] == "jsonplaceholder:1:2026-12-06T00:00:00+00:00"
    assert "Authorization" not in kwargs["headers"]