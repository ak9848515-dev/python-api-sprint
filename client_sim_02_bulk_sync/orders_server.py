import os
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Security, status
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field, ValidationError

DB_PATH = os.getenv("ORDERS_DB_PATH", os.path.join(os.path.dirname(__file__), "orders.db"))
ORDERS_API_KEY = os.getenv("ORDERS_API_KEY", "deccan-looms-secret-2026")
DISPATCH_API_URL = os.getenv("DISPATCH_API_URL", "")
MAX_RPS = float(os.getenv("DISPATCH_MAX_RPS", "5.0"))

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

app = FastAPI(title="Deccan Looms Logistics - Bulk Order & Catalog Sync API")


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str | None = None) -> None:
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT UNIQUE NOT NULL,
                sku TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                destination_city TEXT NOT NULL,
                sync_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def verify_api_key(api_key: str | None = Security(api_key_header)) -> str:
    expected_key = os.getenv("ORDERS_API_KEY", ORDERS_API_KEY)
    if not api_key or api_key != expected_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header.",
        )
    return api_key


class OrderItem(BaseModel):
    order_id: str = Field(..., min_length=1)
    sku: str = Field(..., min_length=2)
    quantity: int = Field(..., gt=0)
    unit_price: float = Field(..., gt=0)
    destination_city: str = Field(..., min_length=2)


class BulkOrderBatchRequest(BaseModel):
    items: list[dict[str, Any]] = Field(..., min_length=1)


def push_order_to_dispatch(order_payload: dict[str, Any], max_retries: int = 2) -> tuple[str, int]:
    """Push a single order upstream, honoring HTTP 429 Retry-After headers.

    Returns (sync_status, rate_limit_retries_used).
    """
    dispatch_url = os.getenv("DISPATCH_API_URL", DISPATCH_API_URL).strip()
    if not dispatch_url:
        return "synced", 0

    retries_used = 0
    for attempt in range(max_retries + 1):
        try:
            response = httpx.post(dispatch_url, json=order_payload, timeout=5.0)
            if response.status_code == 429:
                if attempt < max_retries:
                    retry_after = float(response.headers.get("Retry-After", "1.0"))
                    time.sleep(retry_after)
                    retries_used += 1
                    continue
                return "failed", retries_used
            response.raise_for_status()
            return "synced", retries_used
        except httpx.HTTPError:
            return "failed", retries_used

    return "failed", retries_used


init_db()


@app.get("/")
def root():
    return {
        "service": "Deccan Looms Logistics - Bulk Order & Catalog Sync API",
        "docs_url": "/docs",
        "endpoints": ["/orders/batch", "/orders", "/orders/dispatch-sync"],
    }


@app.post("/orders/batch", dependencies=[Depends(verify_api_key)])
def ingest_order_batch(payload: BulkOrderBatchRequest):
    accepted = 0
    duplicates_ignored = 0
    errors: list[dict[str, Any]] = []
    created_at = datetime.now(timezone.utc).isoformat()

    with get_db_connection() as conn:
        for idx, raw_item in enumerate(payload.items):
            try:
                item = OrderItem.model_validate(raw_item)
            except ValidationError as exc:
                errors.append(
                    {
                        "index": idx,
                        "order_id": raw_item.get("order_id"),
                        "reason": exc.errors()[0]["msg"],
                    }
                )
                continue

            try:
                conn.execute(
                    """
                    INSERT INTO orders (
                        order_id, sku, quantity, unit_price, destination_city, sync_status, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        item.order_id,
                        item.sku,
                        item.quantity,
                        item.unit_price,
                        item.destination_city,
                        created_at,
                    ),
                )
                accepted += 1
            except sqlite3.IntegrityError:
                duplicates_ignored += 1

        conn.commit()

    failed_count = len(errors)
    if failed_count > 0 and (accepted > 0 or duplicates_ignored > 0):
        response_status = status.HTTP_207_MULTI_STATUS
    elif failed_count > 0:
        response_status = status.HTTP_422_UNPROCESSABLE_ENTITY
    else:
        response_status = status.HTTP_200_OK

    return JSONResponse(
        status_code=response_status,
        content={
            "accepted": accepted,
            "duplicates_ignored": duplicates_ignored,
            "failed_count": failed_count,
            "errors": errors,
        },
    )


@app.post("/orders/dispatch-sync", dependencies=[Depends(verify_api_key)])
def sync_pending_orders():
    with get_db_connection() as conn:
        pending_rows = conn.execute(
            "SELECT * FROM orders WHERE sync_status IN ('pending', 'failed') ORDER BY id ASC"
        ).fetchall()

    max_rps = float(os.getenv("DISPATCH_MAX_RPS", str(MAX_RPS)))
    min_interval = (1.0 / max_rps) if max_rps > 0 else 0.0

    synced_count = 0
    failed_count = 0
    rate_limit_retries = 0
    last_request_time = 0.0

    for row in pending_rows:
        if last_request_time > 0 and min_interval > 0:
            elapsed = time.monotonic() - last_request_time
            if elapsed < min_interval:
                time.sleep(min_interval - elapsed)

        order_payload = {
            "order_id": row["order_id"],
            "sku": row["sku"],
            "quantity": row["quantity"],
            "unit_price": row["unit_price"],
            "destination_city": row["destination_city"],
        }
        last_request_time = time.monotonic()
        new_status, retries_used = push_order_to_dispatch(order_payload)
        rate_limit_retries += retries_used

        if new_status == "synced":
            synced_count += 1
        else:
            failed_count += 1

        with get_db_connection() as conn:
            conn.execute(
                "UPDATE orders SET sync_status = ? WHERE order_id = ?",
                (new_status, row["order_id"]),
            )
            conn.commit()

    return {
        "processed": len(pending_rows),
        "synced": synced_count,
        "failed": failed_count,
        "rate_limit_retries": rate_limit_retries,
    }


@app.get("/orders", dependencies=[Depends(verify_api_key)])
def list_orders():
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
    return {"count": len(rows), "orders": [dict(row) for row in rows]}