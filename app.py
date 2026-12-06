import requests

BASE_URL = "https://jsonplaceholder.typicode.com"

def get_user(user_id: int) -> dict | None:
    url = f"{BASE_URL}/users/{user_id}"
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.HTTPError as err:
        print(f"[HTTP Error] Status {err.response.status_code} for {url}")
    except requests.exceptions.RequestException as err:
        print(f"[Network Error] {err}")
    return None

def create_post(user_id: int, title: str, body: str) -> dict | None:
    url = f"{BASE_URL}/posts"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload = {
        "userId": user_id,
        "title": title,
        "body": body,
    }
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=10)
        response.raise_for_status()
        print(f"POST Status Code: {response.status_code}")
        return response.json()
    except requests.exceptions.RequestException as err:
        print(f"[POST Error] {err}")
    return None

if __name__ == "__main__":
    # 1. Fetch an existing user (valid)
    user = get_user(1)
    if user:
        print(f"Fetched User: {user['name']} ({user['email']})")

    # 2. Test error handling with a non-existent user (triggers 404)
    missing_user = get_user(9999)

    # 3. Create a new resource via POST
    created = create_post(
        user_id=1,
        title="Integration Check",
        body="Testing REST POST payload from Python",
    )
    if created:
        print(f"Created Resource ID: {created['id']} | Title: {created['title']}")
