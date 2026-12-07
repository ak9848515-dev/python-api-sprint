import csv
import io
import json
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError, computed_field, field_validator

DB_PATH = os.getenv("RFQ_DB_PATH", os.path.join(os.path.dirname(__file__), "rfqs.db"))
LLM_EXTRACT_URL = os.getenv("LLM_EXTRACT_URL", "")
LLM_API_KEY = os.getenv("LLM_API_KEY", "kaveri-dev-llm-key")

app = FastAPI(title="Kaveri Silk Exports - AI RFQ & Purchase Order Extractor")


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str | None = None) -> None:
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rfqs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rfq_id TEXT UNIQUE NOT NULL,
                buyer_name TEXT NOT NULL,
                gstin TEXT,
                delivery_city TEXT NOT NULL,
                delivery_date TEXT,
                items_json TEXT NOT NULL,
                grand_total REAL NOT NULL,
                source_channel TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


class RFQLineItem(BaseModel):
    fabric_type: str = Field(..., min_length=2)
    quantity: int = Field(..., gt=0)
    unit_price: float = Field(..., gt=0)

    @computed_field
    @property
    def line_total(self) -> float:
        return round(self.quantity * self.unit_price, 2)


class RFQExtractionResult(BaseModel):
    buyer_name: str = Field(..., min_length=2)
    gstin: str | None = None
    delivery_city: str = Field(..., min_length=2)
    delivery_date: str | None = None
    items: list[RFQLineItem] = Field(..., min_length=1)

    @field_validator("gstin")
    @classmethod
    def validate_gstin(cls, value: str | None) -> str | None:
        if not value:
            return None
        cleaned = value.strip().upper()
        if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]", cleaned):
            raise ValueError("Invalid 15-character Indian GSTIN format.")
        return cleaned

    @computed_field
    @property
    def grand_total(self) -> float:
        return round(sum(item.line_total for item in self.items), 2)


class RFQExtractRequest(BaseModel):
    raw_text: str = Field(..., min_length=10)
    buyer_name_hint: str | None = None
    source_channel: Literal["whatsapp", "email", "portal"] = "whatsapp"


def parse_rfq_offline(raw_text: str, buyer_name_hint: str | None = None) -> dict[str, Any]:
    """Deterministic fallback parser used when LLM_EXTRACT_URL is not configured."""
    buyer_match = re.search(r"Buyer:\s*([^\n,]+)", raw_text, re.IGNORECASE)
    buyer_name = (
        buyer_name_hint
        or (buyer_match.group(1).strip() if buyer_match else "Wholesale Buyer")
    )

    gstin_match = re.search(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d])\b", raw_text.upper())
    gstin = gstin_match.group(1) if gstin_match else None

    city_match = re.search(r"(?:deliver\s+to|city[:\s]+)\s*([A-Za-z\s]{2,25}?)(?:by|,|\.|\n|$)", raw_text, re.IGNORECASE)
    delivery_city = city_match.group(1).strip() if city_match else "Bengaluru"

    date_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", raw_text)
    delivery_date = date_match.group(1) if date_match else None

    item_matches = re.findall(
        r"(\d+)\s+([A-Za-z][A-Za-z\s\-]{2,40}?)\s+(?:at|@)\s*(?:INR|Rs\.?)?\s*(\d+(?:\.\d+)?)",
        raw_text,
        re.IGNORECASE,
    )
    items = [
        {
            "fabric_type": fabric.strip(),
            "quantity": int(qty),
            "unit_price": float(price),
        }
        for qty, fabric, price in item_matches
    ]

    return {
        "buyer_name": buyer_name,
        "gstin": gstin,
        "delivery_city": delivery_city,
        "delivery_date": delivery_date,
        "items": items,
    }


def call_extraction_api(
    raw_text: str,
    buyer_name_hint: str | None = None,
    max_retries: int = 2,
    backoff_base: float = 0.5,
) -> dict[str, Any]:
    extract_url = os.getenv("LLM_EXTRACT_URL", LLM_EXTRACT_URL).strip()
    if not extract_url:
        return parse_rfq_offline(raw_text, buyer_name_hint)

    api_key = os.getenv("LLM_API_KEY", LLM_API_KEY)
    transient_codes = {429, 502, 503, 504}

    for attempt in range(max_retries + 1):
        try:
            response = httpx.post(
                extract_url,
                json={"raw_text": raw_text, "buyer_name_hint": buyer_name_hint},
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10.0,
            )
            if response.status_code in transient_codes and attempt < max_retries:
                time.sleep(backoff_base * (2**attempt))
                continue
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            if attempt >= max_retries:
                raise HTTPException(
                    status_code=502,
                    detail=f"Upstream extraction service failed after retries: {exc}",
                ) from exc
            time.sleep(backoff_base * (2**attempt))

    raise HTTPException(status_code=502, detail="Upstream extraction service unreachable.")


init_db()


@app.get("/")
def root():
    return {
        "service": "Kaveri Silk Exports - AI RFQ & Purchase Order Extractor",
        "docs_url": "/docs",
        "endpoints": ["/rfq/extract", "/rfq", "/rfq/export.csv"],
    }


@app.post("/rfq/extract")
def extract_rfq(payload: RFQExtractRequest):
    raw_extracted = call_extraction_api(payload.raw_text, payload.buyer_name_hint)
    try:
        validated = RFQExtractionResult.model_validate(raw_extracted)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": "Extracted RFQ data failed schema validation.", "errors": exc.errors()},
        ) from exc

    rfq_id = f"RFQ-{uuid.uuid4().hex[:8].upper()}"
    created_at = datetime.now(timezone.utc).isoformat()
    dumped = validated.model_dump()

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO rfqs (
                rfq_id, buyer_name, gstin, delivery_city, delivery_date,
                items_json, grand_total, source_channel, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rfq_id,
                dumped["buyer_name"],
                dumped["gstin"],
                dumped["delivery_city"],
                dumped["delivery_date"],
                json.dumps(dumped["items"]),
                dumped["grand_total"],
                payload.source_channel,
                created_at,
            ),
        )
        conn.commit()

    return {
        "rfq_id": rfq_id,
        "source_channel": payload.source_channel,
        "created_at": created_at,
        "extraction": dumped,
    }


@app.get("/rfq")
def list_rfqs():
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM rfqs ORDER BY id DESC").fetchall()
    results = []
    for row in rows:
        record = dict(row)
        record["items"] = json.loads(record.pop("items_json"))
        results.append(record)
    return {"count": len(results), "rfqs": results}


@app.get("/rfq/export.csv")
def export_rfqs_csv():
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM rfqs ORDER BY id ASC").fetchall()

    buffer = io.StringIO()
    fieldnames = [
        "rfq_id",
        "buyer_name",
        "gstin",
        "delivery_city",
        "delivery_date",
        "item_count",
        "items_summary",
        "grand_total",
        "source_channel",
        "created_at",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()

    for row in rows:
        items = json.loads(row["items_json"])
        summary = "; ".join(
            f"{it['quantity']}x {it['fabric_type']} @ {it['unit_price']}" for it in items
        )
        clean_summary = summary.replace("\r", " ").replace("\n", " ")
        clean_buyer = row["buyer_name"].replace("\r", " ").replace("\n", " ")

        writer.writerow(
            {
                "rfq_id": row["rfq_id"],
                "buyer_name": clean_buyer,
                "gstin": row["gstin"] or "",
                "delivery_city": row["delivery_city"],
                "delivery_date": row["delivery_date"] or "",
                "item_count": len(items),
                "items_summary": clean_summary,
                "grand_total": row["grand_total"],
                "source_channel": row["source_channel"],
                "created_at": row["created_at"],
            }
        )

    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=rfqs_export.csv"},
    )