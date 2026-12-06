import os
import sqlite3
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("SYNC_DB_PATH", "sync_logs.db")
EXPECTED_SECRET = os.getenv("WEBHOOK_SECRET", "local_dev_secret_99")


def init_db() -> None:
    """Create the sync_events table with a unique idempotency_key constraint."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sync_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                idempotency_key TEXT UNIQUE,
                source TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                records_synced INTEGER NOT NULL,
                output_file TEXT NOT NULL,
                synced_at_utc TEXT NOT NULL
            )
            """
        )
        conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="VedMoulya Integration Receiver",
    version="1.2.0",
    lifespan=lifespan,
)


class SyncSummaryPayload(BaseModel):
    source: str = Field(..., min_length=1)
    user_id: int = Field(..., gt=0)
    records_synced: int = Field(..., ge=0)
    output_file: str
    synced_at_utc: str


@app.get("/health")
def health_check() -> dict:
    return {"status": "ok"}


@app.post("/webhook/sync-alert")
def receive_sync_alert(
    payload: SyncSummaryPayload,
    x_webhook_secret: str | None = Header(default=None),
    x_idempotency_key: str | None = Header(default=None),
) -> dict:
    if x_webhook_secret != EXPECTED_SECRET:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Webhook-Secret header")

    # Fallback key derived from source, user_id, and UTC timestamp if header is omitted
    dedup_key = x_idempotency_key or f"{payload.source}:{payload.user_id}:{payload.synced_at_utc}"

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO sync_events (
                idempotency_key, source, user_id, records_synced, output_file, synced_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                dedup_key,
                payload.source,
                payload.user_id,
                payload.records_synced,
                payload.output_file,
                payload.synced_at_utc,
            ),
        )
        conn.commit()

        if cursor.rowcount == 0:
            existing = conn.execute(
                "SELECT id FROM sync_events WHERE idempotency_key = ?",
                (dedup_key,),
            ).fetchone()
            return {
                "received": True,
                "duplicate": True,
                "event_id": existing[0],
                "message": "Duplicate webhook ignored; returning existing event",
            }

        event_id = cursor.lastrowid

    return {
        "received": True,
        "duplicate": False,
        "event_id": event_id,
        "message": f"Processed {payload.records_synced} records from {payload.source}",
    }


@app.get("/sync-logs")
def list_sync_logs(
    limit: int = Query(default=10, ge=1, le=100),
    x_webhook_secret: str | None = Header(default=None),
) -> dict:
    if x_webhook_secret != EXPECTED_SECRET:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Webhook-Secret header")

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT id, idempotency_key, source, user_id, records_synced, output_file, synced_at_utc
            FROM sync_events
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return {"count": len(rows), "events": [dict(row) for row in rows]}