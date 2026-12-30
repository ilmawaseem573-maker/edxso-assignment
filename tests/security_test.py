import urllib.request
import urllib.error

BASE_URL = "http://localhost:8000"

def call_api(path, method="GET", headers=None):
    req = urllib.request.Request(f"{BASE_URL}{path}", method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

if __name__ == "__main__":
    print("--- TEST 1: Unauthenticated Access Check ---")
    code, body = call_api("/api/generate", method="POST")
    print(f"Expected 401 -> Got {code}: {body}\n")

    print("--- TEST 2: Cross-User Authorization (IDOR) Check ---")
    code, body = call_api("/api/generate?prompt=SecretAd", method="POST", headers={"X-User-Id": "user_alice"})
    print(f"Alice Create Job -> {code}: {body}")
    if code == 202:
        job_id = eval(body)["job_id"]
        bob_code, bob_body = call_api(f"/api/jobs/{job_id}", headers={"X-User-Id": "user_bob"})
        print(f"Bob Access Alice Job (Expected 403) -> Got {bob_code}: {bob_body}\n")

    print("--- TEST 3: High-Rate Scraping Simulation (15 rapid requests) ---")
    codes = [call_api("/api/generate?prompt=Scrape", method="POST", headers={"X-User-Id": "scraper_bot"})[0] for _ in range(15)]
    print(f"Scraping Burst Statuses (429 = Blocked): {codes}")
