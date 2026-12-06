import os
import requests
from dotenv import load_dotenv

# Load variables from .env into os.environ
load_dotenv()

BASE_URL = os.getenv("API_BASE_URL", "https://jsonplaceholder.typicode.com")
API_TOKEN = os.getenv("API_TOKEN")


def build_client() -> requests.Session:
    """Create a reusable HTTP session with default auth and JSON headers."""
    session = requests.Session()
    session.headers.update({
        "Accept": "application/json",
        "User-Agent": "VedMoulya-Integration-Client/1.0",
    })
    if API_TOKEN:
        session.headers["Authorization"] = f"Bearer {API_TOKEN}"
    return session


def fetch_user_posts(session: requests.Session, user_id: int, limit: int = 3) -> list[dict]:
    """Fetch filtered posts using URL query parameters."""
    url = f"{BASE_URL}/posts"
    query_params = {
        "userId": user_id,
        "_limit": limit,
    }
    try:
        response = session.get(url, params=query_params, timeout=10)
        response.raise_for_status()
        print(f"Final Request URL: {response.url}")
        return response.json()
    except requests.exceptions.RequestException as err:
        print(f"[Fetch Posts Error] {err}")
        return []


if __name__ == "__main__":
    client = build_client()
    print(f"Auth Header Attached: {client.headers.get('Authorization')}")

    posts = fetch_user_posts(client, user_id=1, limit=3)
    print(f"Retrieved {len(posts)} posts:")
    for post in posts:
        print(f"  - [#{post['id']}] {post['title']}")
