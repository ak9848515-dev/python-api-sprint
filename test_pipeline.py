import csv
from unittest.mock import MagicMock
from fastapi.testclient import TestClient
from app import export_posts_to_csv, fetch_all_user_posts
from server import EXPECTED_SECRET, app

client = TestClient(app)


# --- Server Endpoint Tests (FastAPI + Pydantic) ---

def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_webhook_rejects_invalid_secret():
    payload = {
        "source": "jsonplaceholder",
        "user_id": 1,
        "records_synced": 10,
        "output_file": "user_1_posts.csv",
        "synced_at_utc": "2026-12-06T00:00:00+00:00",
    }
    response = client.post(
        "/webhook/sync-alert",
        json=payload,
        headers={"X-Webhook-Secret": "wrong_secret"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or missing X-Webhook-Secret header"


def test_webhook_rejects_negative_user_id():
    payload = {
        "source": "jsonplaceholder",
        "user_id": -5,
        "records_synced": 10,
        "output_file": "user_1_posts.csv",
        "synced_at_utc": "2026-12-06T00:00:00+00:00",
    }
    response = client.post(
        "/webhook/sync-alert",
        json=payload,
        headers={"X-Webhook-Secret": EXPECTED_SECRET},
    )
    assert response.status_code == 422


def test_webhook_accepts_valid_payload():
    payload = {
        "source": "jsonplaceholder",
        "user_id": 1,
        "records_synced": 10,
        "output_file": "user_1_posts.csv",
        "synced_at_utc": "2026-12-06T00:00:00+00:00",
    }
    response = client.post(
        "/webhook/sync-alert",
        json=payload,
        headers={"X-Webhook-Secret": EXPECTED_SECRET},
    )
    assert response.status_code == 200
    assert response.json() == {
        "received": True,
        "message": "Processed 10 records from jsonplaceholder",
    }


# --- Client ETL Tests (Pagination & CSV Normalization) ---

def test_pagination_stops_on_partial_page():
    mock_session = MagicMock()

    page_1_resp = MagicMock()
    page_1_resp.json.return_value = [{"id": 1}, {"id": 2}]

    page_2_resp = MagicMock()
    page_2_resp.json.return_value = [{"id": 3}]  # partial batch (1 < page_size=2)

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