import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor

API_URL = "http://localhost:8000/api/generate?prompt=LoadTestVideo"

def send_job(user_num):
    start = time.time()
    req = urllib.request.Request(
        API_URL,
        method="POST",
        headers={
            "X-User-Id": f"load_user_{user_num % 10}",
            "X-Idempotency-Key": f"load-key-{user_num}-{int(time.time())}"
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, round(time.time() - start, 3)
    except urllib.error.HTTPError as e:
        return e.code, round(time.time() - start, 3)
    except Exception:
        return 500, round(time.time() - start, 3)

if __name__ == "__main__":
    print("Starting 50 concurrent user video generation requests...")
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=50) as pool:
        results = list(pool.map(send_job, range(50)))
    total_time = round(time.time() - t0, 2)
    statuses = {}
    for code, _ in results:
        statuses[code] = statuses.get(code, 0) + 1
    avg_latency = round(sum(lat for _, lat in results) / len(results), 3)
    print(f"Total Time: {total_time}s | Avg Latency: {avg_latency}s | Status Breakdown: {statuses}")
