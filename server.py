import os
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()

app = FastAPI(title="VedMoulya Integration Receiver", version="1.0.0")
EXPECTED_SECRET = os.getenv("WEBHOOK_SECRET", "local_dev_secret_99")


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

    print(
        f"[RECEIVED WEBHOOK] Source={payload.source} | "
        f"User={payload.user_id} | Records={payload.records_synced} | "
        f"File={payload.output_file}"
    )
    return {
        "received": True,
        "message": f"Processed {payload.records_synced} records from {payload.source}",
    }
