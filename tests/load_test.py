import os, time, collections, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

keys = [p.split(":")[0] for p in os.environ["LOAD_KEYS"].split(",")]

def call(key):
    req = urllib.request.Request("http://127.0.0.1:8000/api/generate?prompt=load",
                                 method="POST", headers={"X-API-Key": key})
    start = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            status = res.status
    except urllib.error.HTTPError as e:
        status = e.code
    except Exception:
        status = "error"
    return status, time.time() - start

begin = time.time()
with ThreadPoolExecutor(max_workers=len(keys)) as pool:
    results = list(pool.map(call, keys))
total = time.time() - begin
times = sorted(t for _, t in results)
print("Users:", len(keys))
print("Status:", dict(collections.Counter(s for s, _ in results)))
print(f"Total: {total:.2f}s  Throughput: {len(keys)/total:.1f} req/s")
print(f"Avg: {sum(times)/len(times):.3f}s  p95: {times[int(len(times)*0.95)-1]:.3f}s  Max: {times[-1]:.3f}s")
