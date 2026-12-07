import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Literal

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, Field, field_validator

DB_PATH = os.getenv("LEADS_DB_PATH", os.path.join(os.path.dirname(__file__), "leads.db"))
N8N_WEBHOOK_URL = os.getenv("N8N_WEBHOOK_URL", "")
N8N_API_KEY = os.getenv("N8N_API_KEY", "vastraa-dev-secret-key")

app = FastAPI(title="Vastraa Handlooms - Lead Intake Service")


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str | None = None) -> None:
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id TEXT UNIQUE NOT NULL,
                business_name TEXT NOT NULL,
                phone TEXT UNIQUE NOT NULL,
                city TEXT NOT NULL,
                order_tier TEXT NOT NULL,
                forward_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


class LeadIntakeRequest(BaseModel):
    lead_id: str = Field(..., min_length=1)
    business_name: str = Field(..., min_length=2)
    phone: str = Field(..., min_length=10)
    city: str = Field(..., min_length=2)
    order_tier: Literal["retail", "wholesale"]

    @field_validator("phone")
    @classmethod
    def normalize_and_validate_phone(cls, raw_phone: str) -> str:
        digits = re.sub(r"\D", "", raw_phone)
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        if len(digits) != 10:
            raise ValueError("Phone number must contain 10 valid digits (with optional +91 prefix).")
        return digits


def forward_to_webhook(lead_data: dict) -> str:
    webhook_url = os.getenv("N8N_WEBHOOK_URL", N8N_WEBHOOK_URL).strip()
    api_key = os.getenv("N8N_API_KEY", N8N_API_KEY)
    if not webhook_url:
        return "delivered"

    try:
        response = httpx.post(
            webhook_url,
            json=lead_data,
            headers={"X-API-Key": api_key},
            timeout=5.0,
        )
        response.raise_for_status()
        return "delivered"
    except httpx.HTTPError:
        return "failed"


init_db()


@app.get("/")
def root():
    return {
        "service": "Vastraa Handlooms - Lead Intake Service",
        "docs_url": "/docs",
        "endpoints": ["/leads/intake", "/leads", "/leads/retry-failed"],
    }


@app.post("/leads/intake")
def intake_lead(payload: LeadIntakeRequest):
    created_at = datetime.now(timezone.utc).isoformat()
    try:
        with get_db_connection() as conn:
            conn.execute(
                """
                INSERT INTO leads (
                    lead_id, business_name, phone, city, order_tier, forward_status, created_at
                )
                VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    payload.lead_id,
                    payload.business_name,
                    payload.phone,
                    payload.city,
                    payload.order_tier,
                    created_at,
                ),
            )
            conn.commit()
    except sqlite3.IntegrityError:
        return {
            "status": "duplicate_ignored",
            "lead_id": payload.lead_id,
            "phone": payload.phone,
        }

    lead_record = {
        "lead_id": payload.lead_id,
        "business_name": payload.business_name,
        "phone": payload.phone,
        "city": payload.city,
        "order_tier": payload.order_tier,
        "created_at": created_at,
    }
    forward_status = forward_to_webhook(lead_record)

    with get_db_connection() as conn:
        conn.execute(
            "UPDATE leads SET forward_status = ? WHERE lead_id = ?",
            (forward_status, payload.lead_id),
        )
        conn.commit()

    return {
        "status": "accepted",
        "lead_id": payload.lead_id,
        "phone": payload.phone,
        "forward_status": forward_status,
    }


@app.post("/leads/retry-failed")
def retry_failed_leads():
    with get_db_connection() as conn:
        failed_rows = conn.execute(
            "SELECT * FROM leads WHERE forward_status = 'failed' ORDER BY id ASC"
        ).fetchall()

    delivered_count = 0
    still_failed_count = 0

    for row in failed_rows:
        lead_record = {
            "lead_id": row["lead_id"],
            "business_name": row["business_name"],
            "phone": row["phone"],
            "city": row["city"],
            "order_tier": row["order_tier"],
            "created_at": row["created_at"],
        }
        new_status = forward_to_webhook(lead_record)
        if new_status == "delivered":
            delivered_count += 1
            with get_db_connection() as conn:
                conn.execute(
                    "UPDATE leads SET forward_status = 'delivered' WHERE lead_id = ?",
                    (row["lead_id"],),
                )
                conn.commit()
        else:
            still_failed_count += 1

    return {
        "retried": len(failed_rows),
        "delivered": delivered_count,
        "still_failed": still_failed_count,
    }


@app.get("/leads")
def list_leads():
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM leads ORDER BY id DESC").fetchall()
    return {"count": len(rows), "leads": [dict(row) for row in rows]}