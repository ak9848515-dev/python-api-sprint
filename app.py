import os
import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

load_dotenv()

BASE_URL = os.getenv("API_BASE_URL", "https://jsonplaceholder.typicode.com")
API_TOKEN = os.getenv("API_TOKEN")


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
        backoff_factor=1,  # waits 1s, 2s, 4s between retries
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

        # If fewer records returned than requested, we reached the final page
        if len(batch) < page_size:
            break

        page += 1

    return all_records


if __name__ == "__main__":
    client = build_resilient_client()
    posts = fetch_all_user_posts(client, user_id=1, page_size=4)
    print(f"\nCompleted full sync: {len(posts)} total posts retrieved for user 1.")
