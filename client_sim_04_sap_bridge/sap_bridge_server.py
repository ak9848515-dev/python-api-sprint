import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Security, status
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field, field_validator

DB_PATH = os.getenv("SAP_BRIDGE_DB_PATH", os.path.join(os.path.dirname(__file__), "sap_jobs.db"))
SAP_BRIDGE_API_KEY = os.getenv("SAP_BRIDGE_API_KEY", "malnad-sap-bridge-2026")
SAP_ODATA_URL = os.getenv("SAP_ODATA_URL", "")

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

app = FastAPI(title="Malnad Textiles - ERP / SAP Batch & Webhook Bridge")


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str | None = None) -> None:
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sap_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_order_id TEXT UNIQUE NOT NULL,
                kunnr TEXT NOT NULL,
                matnr TEXT NOT NULL,
                werks TEXT NOT NULL,
                vkorg TEXT NOT NULL DEFAULT '1000',
                menge INTEGER NOT NULL,
                sap_payload_json TEXT NOT NULL,
                job_status TEXT NOT NULL DEFAULT 'SCHEDULED',
                sap_doc_number TEXT,
                error_detail TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def verify_api_key(api_key: str | None = Security(api_key_header)) -> str:
    expected = os.getenv("SAP_BRIDGE_API_KEY", SAP_BRIDGE_API_KEY)
    if not api_key or api_key != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header.",
        )
    return api_key


class IncomingWebOrder(BaseModel):
    external_order_id: str = Field(..., min_length=2)
    customer_code: str = Field(..., min_length=1, max_length=10)
    sku: str = Field(..., min_length=2, max_length=18)
    plant: str = Field(default="1000", min_length=4, max_length=4)
    sales_org: str = Field(default="1000", min_length=4, max_length=4)
    quantity: int = Field(..., gt=0)

    @field_validator("customer_code")
    @classmethod
    def pad_kunnr(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned.isdigit():
            return cleaned.zfill(10)
        return cleaned

    @field_validator("sku")
    @classmethod
    def normalize_matnr(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("plant", "sales_org")
    @classmethod
    def normalize_werks_and_vkorg(cls, value: str) -> str:
        return value.strip().upper()

    def to_sap_segment(self) -> dict[str, Any]:
        return {
            "IDOC_TYPE": "ORDERS05",
            "E1EDK01": {"BELNR": self.external_order_id},
            "E1EDK14": {"QUALF": "008", "ORGID": self.sales_org},
            "E1EDKA1": {"PARVW": "AG", "PARTN": self.customer_code},
            "E1EDP01": {
                "MATNR": self.sku,
                "WERKS": self.plant,
                "MENGE": self.quantity,
            },
        }


def dispatch_idoc_to_sap(job_id: int, sap_payload: dict[str, Any]) -> tuple[str, str | None, str | None]:
    """Post mapped ORDERS05 payload to SAP OData/RFC endpoint.

    Returns (job_status, sap_doc_number, error_detail).
    """
    odata_url = os.getenv("SAP_ODATA_URL", SAP_ODATA_URL).strip()
    if not odata_url:
        return "PROCESSED", f"SAP-SO-{job_id:06d}", None

    try:
        response = httpx.post(odata_url, json=sap_payload, timeout=5.0)
        response.raise_for_status()
        body = response.json() if response.content else {}
        doc_num = body.get("sap_doc_number") or f"SAP-SO-{job_id:06d}"
        return "PROCESSED", doc_num, None
    except httpx.HTTPError as exc:
        return "ERROR", None, str(exc)


def _execute_jobs_with_status(target_status: str) -> dict[str, int]:
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM sap_jobs WHERE job_status = ? ORDER BY id ASC",
            (target_status,),
        ).fetchall()

    processed_count = 0
    error_count = 0

    for row in rows:
        sap_payload = json.loads(row["sap_payload_json"])
        new_status, doc_num, error_detail = dispatch_idoc_to_sap(row["id"], sap_payload)

        if new_status == "PROCESSED":
            processed_count += 1
        else:
            error_count += 1

        with get_db_connection() as conn:
            conn.execute(
                """
                UPDATE sap_jobs
                SET job_status = ?, sap_doc_number = ?, error_detail = ?
                WHERE id = ?
                """,
                (new_status, doc_num, error_detail, row["id"]),
            )
            conn.commit()

    return {
        "selected": len(rows),
        "processed": processed_count,
        "errors": error_count,
    }


init_db()


@app.get("/")
def root():
    return {
        "service": "Malnad Textiles - ERP / SAP Batch & Webhook Bridge",
        "docs_url": "/docs",
        "endpoints": [
            "/sap/orders/ingest",
            "/sap/jobs",
            "/sap/jobs/run-batch",
            "/sap/jobs/retry-errors",
        ],
    }


@app.post("/sap/orders/ingest", dependencies=[Depends(verify_api_key)])
def ingest_web_order(order: IncomingWebOrder):
    sap_segment = order.to_sap_segment()
    created_at = datetime.now(timezone.utc).isoformat()

    try:
        with get_db_connection() as conn:
            conn.execute(
                """
                INSERT INTO sap_jobs (
                    external_order_id, kunnr, matnr, werks, vkorg, menge,
                    sap_payload_json, job_status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'SCHEDULED', ?)
                """,
                (
                    order.external_order_id,
                    order.customer_code,
                    order.sku,
                    order.plant,
                    order.sales_org,
                    order.quantity,
                    json.dumps(sap_segment),
                    created_at,
                ),
            )
            conn.commit()
    except sqlite3.IntegrityError:
        return {
            "status": "duplicate_ignored",
            "external_order_id": order.external_order_id,
        }

    return {
        "status": "scheduled",
        "external_order_id": order.external_order_id,
        "kunnr": order.customer_code,
        "matnr": order.sku,
        "werks": order.plant,
        "vkorg": order.sales_org,
        "menge": order.quantity,
        "sap_segment": sap_segment,
    }


@app.post("/sap/jobs/run-batch", dependencies=[Depends(verify_api_key)])
def run_scheduled_sap_batch():
    return _execute_jobs_with_status("SCHEDULED")


@app.post("/sap/jobs/retry-errors", dependencies=[Depends(verify_api_key)])
def retry_failed_sap_jobs():
    return _execute_jobs_with_status("ERROR")


@app.get("/sap/jobs", dependencies=[Depends(verify_api_key)])
def list_sap_jobs():
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM sap_jobs ORDER BY id DESC").fetchall()
    jobs = []
    for row in rows:
        item = dict(row)
        item["sap_payload"] = json.loads(item.pop("sap_payload_json"))
        jobs.append(item)
    return {"count": len(jobs), "jobs": jobs}