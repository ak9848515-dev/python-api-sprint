# Python API & Integration Sprint (`python-api-sprint`)

Production-oriented FastAPI services, resilient HTTP ETL pipelines, and webhook integrations built with Python 3.12, Pydantic v2, SQLite, `httpx`, and `pytest`.

## Repository Architecture

| Module | Service / Project | Key Technical Features |
| :--- | :--- | :--- |
| `app.py` & `server.py` | **Core ETL & Webhook Pipeline** | Paginated REST extraction, exponential retry backoff, secret-authenticated FastAPI webhook ingestion, idempotency key deduplication, SQLite sync logging, and newline-safe CSV export |
| `client_sim_01_leads/` | **Vastraa Handlooms — Lead Intake Service** | Webhook intake (`POST /leads/intake`), Indian `+91` phone normalization, SQLite `lead_id` & `phone` deduplication, n8n forwarding, and failed-delivery replay queue (`POST /leads/retry-failed`) |
| `client_sim_02_bulk_sync/` | **Deccan Looms Logistics — Bulk Order Sync API** | `X-API-Key` security dependency, `207 Multi-Status` partial-failure batch ingestion (`POST /orders/batch`), rate-paced upstream dispatch (`MAX_RPS`), and HTTP `429 Retry-After` backoff (`POST /orders/dispatch-sync`) |
| `client_sim_03_rfq_extractor/` | **Kaveri Silk Exports — AI RFQ Extractor** | Unstructured inquiry-to-JSON extraction (`POST /rfq/extract`), Pydantic `@computed_field` line/grand totals, 15-char GSTIN validation, `503` retry backoff, and CSV audit export (`GET /rfq/export.csv`) |
| `client_sim_04_sap_bridge/` | **Malnad Textiles — ERP / SAP Batch & Webhook Bridge** | Storefront/n8n JSON-to-`ORDERS05` IDoc mapping (`KUNNR` 10-digit padding, `MATNR`, `WERKS`, `MENGE`), idempotent job scheduling (`POST /sap/orders/ingest`), batch execution (`POST /sap/jobs/run-batch`), and failed-job replay (`POST /sap/jobs/retry-errors`) |

## Local Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install fastapi uvicorn httpx pydantic pytest