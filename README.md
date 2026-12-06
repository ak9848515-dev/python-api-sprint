# Python API & Webhook Integration Pipeline

[![Python API & ETL CI](https://github.com/ak9848515-dev/python-api-sprint/actions/workflows/ci.yml/badge.svg)](https://github.com/ak9848515-dev/python-api-sprint/actions/workflows/ci.yml)

End-to-end Python ETL and webhook integration service demonstrating resilient REST API extraction, JSON normalization, CSV reporting, authenticated FastAPI webhook ingestion, SQLite persistence, and idempotency protection.

## Architecture

1. **Resilient API Client (`app.py`)**
   - Uses `requests.Session()` with persistent headers, Bearer authentication, and explicit timeouts.
   - Mounts `urllib3.util.retry.Retry` via `HTTPAdapter` for automatic exponential backoff on `429` rate limits and `5xx` gateway errors.
   - Paginates through multi-page REST endpoints and terminates cleanly on partial batches.
   - Normalizes multiline payloads, stamps ISO-8601 UTC audit timestamps, and exports structured CSV reports.
   - Dispatches sync summaries to configurable webhook endpoints (`X-Webhook-Secret`) and Telegram Bot API alerts.

2. **Authenticated Webhook Receiver (`server.py`)**
   - Built with **FastAPI**, **Pydantic** (`BaseModel`), and Python's built-in **SQLite** (`sqlite3`).
   - Enforces shared-secret header verification (`401 Unauthorized` on invalid or missing `X-Webhook-Secret`).
   - Validates incoming JSON schemas (`422 Unprocessable Entity` on malformed payloads).
   - Deduplicates retried deliveries via `X-Idempotency-Key` (`UNIQUE` constraint with `INSERT OR IGNORE`).

3. **Automated Testing & CI (`test_pipeline.py` & `.github/workflows/ci.yml`)**
   - Tests FastAPI endpoints, authentication guardrails, SQLite persistence, idempotency keys, pagination termination, and CSV flattening with `pytest` and `TestClient`.
   - Runs automatically via GitHub Actions on every push and pull request to `main`.

## API Endpoints (`server.py`)

| Method | Endpoint | Auth Header | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | None | Service liveness check (`{"status": "ok"}`). |
| `POST` | `/webhook/sync-alert` | `X-Webhook-Secret` | Validates, deduplicates (`X-Idempotency-Key`), and persists sync summaries to SQLite. |
| `GET` | `/sync-logs` | `X-Webhook-Secret` | Returns recent persisted sync events (`?limit=10`). |

## Quickstart

1. Create and activate a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1