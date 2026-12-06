import csv
import os
from datetime import datetime, timezone
import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

load_dotenv()

BASE_URL = os.getenv("API_BASE_URL", "https://jsonplaceholder.typicode.com")
API_TOKEN = os.getenv("API_TOKEN")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()


def build_resilient_client() -> requests.Session:
    """Create a Session with automatic retries and backoff for 429/5xx errors."""
    session = requests.Session()
    session.headers.update({
        "Accept": "application/json",
        "User-Agent": "VedMoulya-Integration-Client/1.0",
    })
    if API_TOKEN:
        session.headers["Authorization"] = f"Bearer {API_TOKEN}"

    retry_strategy = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST", "PUT", "DELETE"],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def fetch_all_user_posts(session: requests.Session, user_id: int, page_size: int = 4) -> list[dict]:
    """Fetch every post for a user by paginating until a partial/empty page arrives."""
    url = f"{BASE_URL}/posts"
    all_records: list[dict] = []
    page = 1

    while True:
        params = {
            "userId": user_id,
            "_page": page,
            "_limit": page_size,
        }
        try:
            response = session.get(url, params=params, timeout=10)
            response.raise_for_status()
            batch = response.json()
        except requests.exceptions.RequestException as err:
            print(f"[Pagination Error on page {page}] {err}")
            break

        if not batch:
            break

        all_records.extend(batch)
        print(f"Page {page}: fetched {len(batch)} records (running total: {len(all_records)})")

        if len(batch) < page_size:
            break

        page += 1

    return all_records


def export_posts_to_csv(posts: list[dict], output_path: str) -> str:
    """Normalize raw JSON payloads, write to CSV, and return the UTC sync timestamp."""
    synced_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    fieldnames = ["post_id", "author_id", "title", "body_preview", "synced_at_utc"]

    with open(output_path, mode="w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()

        for item in posts:
            clean_body = " ".join(item.get("body", "").splitlines())
            writer.writerow({
                "post_id": item.get("id"),
                "author_id": item.get("userId"),
                "title": item.get("title", "").strip(),
                "body_preview": clean_body[:60] + ("..." if len(clean_body) > 60 else ""),
                "synced_at_utc": synced_at,
            })

    print(f"Exported {len(posts)} normalized rows to {output_path}")
    return synced_at


def send_webhook_summary(session: requests.Session, summary: dict) -> None:
    """POST structured sync metadata with isolated shared-secret and idempotency headers."""
    if not WEBHOOK_URL:
        print("[Webhook] Skipped (WEBHOOK_URL not set in .env)")
        return

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "VedMoulya-Integration-Client/1.0",
        "X-Idempotency-Key": f"{summary['source']}:{summary['user_id']}:{summary['synced_at_utc']}",
    }
    if WEBHOOK_SECRET:
        headers["X-Webhook-Secret"] = WEBHOOK_SECRET

    try:
        response = requests.post(WEBHOOK_URL, json=summary, headers=headers, timeout=10)
        response.raise_for_status()
        print(f"[Webhook] Delivered summary (HTTP {response.status_code}): {response.json()}")
    except requests.exceptions.RequestException as err:
        print(f"[Webhook Error] {err}")

def send_telegram_alert(session: requests.Session, message: str) -> None:
    """Send a plain-text status alert via the Telegram Bot API."""
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("[Telegram] Skipped (TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set in .env)")
        return

    tg_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
    }
    try:
        response = session.post(tg_url, json=payload, timeout=10)
        response.raise_for_status()
        print(f"[Telegram] Alert sent (HTTP {response.status_code})")
    except requests.exceptions.RequestException as err:
        print(f"[Telegram Error] {err}")


if __name__ == "__main__":
    client = build_resilient_client()
    posts = fetch_all_user_posts(client, user_id=1, page_size=4)

    if posts:
        csv_file = "user_1_posts.csv"
        synced_at = export_posts_to_csv(posts, csv_file)

        summary_payload = {
            "source": "jsonplaceholder",
            "user_id": 1,
            "records_synced": len(posts),
            "output_file": csv_file,
            "synced_at_utc": synced_at,
        }
        send_webhook_summary(client, summary_payload)

        alert_text = (
            f"ETL Sync Complete\n"
            f"User ID: 1 | Records: {len(posts)}\n"
            f"File: {csv_file}\n"
            f"UTC: {synced_at}"
        )
        send_telegram_alert(client, alert_text)
