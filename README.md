# Python API & Webhook Integration Pipeline

End-to-end Python ETL and webhook integration service demonstrating resilient REST API extraction, JSON normalization, CSV reporting, and authenticated FastAPI webhook ingestion.

## Architecture

1. **Resilient API Client (`app.py`)**
   - Uses `requests.Session()` with persistent headers, Bearer authentication, and explicit timeouts.
   - Mounts `urllib3.util.retry.Retry` via `HTTPAdapter` for automatic exponential backoff on `429` rate limits and `5xx` gateway errors.
   - Paginates through multi-page REST endpoints and terminates cleanly on partial batches.
   - Normalizes multiline payloads, stamps ISO-8601 UTC audit timestamps, and exports structured CSV reports.
   - Dispatches sync summaries to configurable webhook endpoints (`X-Webhook-Secret`) and Telegram Bot API alerts.

2. **Authenticated Webhook Receiver (`server.py`)**
   - Built with **FastAPI** and **Pydantic** (`BaseModel`).
   - Enforces shared-secret header verification (`401 Unauthorized` on invalid/missing `X-Webhook-Secret`).
   - Validates incoming JSON schemas (`422 Unprocessable Entity` on malformed payloads).

## Quickstart

1. Create and activate virtual environment: `python -m venv .venv` then `.\.venv\Scripts\Activate.ps1`
2. Install dependencies: `pip install -r requirements.txt`
3. Configure environment variables: `Copy-Item .env.example .env`
4. Start the FastAPI webhook receiver (Terminal 1): `uvicorn server:app --reload --port 8000`
5. Run the ETL & webhook client (Terminal 2): `python app.py`