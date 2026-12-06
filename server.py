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
    """Create the sync_events table if it does not already exist."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sync_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
    version="1.1.0",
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
) -> dict:
    if x_webhook_secret != EXPECTED_SECRET:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Webhook-Secret header")

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute(
            """
            INSERT INTO sync_events (source, user_id, records_synced, output_file, synced_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                payload.source,
                payload.user_id,
                payload.records_synced,
                payload.output_file,
                payload.synced_at_utc,
            ),
        )
        event_id = cursor.lastrowid
        conn.commit()

    return {
        "received": True,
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
            SELECT id, source, user_id, records_synced, output_file, synced_at_utc
            FROM sync_events
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return {"count": len(rows), "events": [dict(row) for row in rows]}