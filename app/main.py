import os, json, time, uuid, logging
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
import redis, psycopg2
from prometheus_client import Counter, Histogram, Gauge, generate_latest

# Structured JSON Logger
class JsonFormatter(logging.Formatter):
    def format(self, record):
        log_data = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        if hasattr(record, "extra_fields"):
            log_data.update(record.extra_fields)
        return json.dumps(log_data)

logger = logging.getLogger("edxso-api")
handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logger.addHandler(handler)
logger.setLevel(logging.INFO)

app = FastAPI(title="EDXSO AI Video Studio API")

r = redis.Redis(host=os.getenv("REDIS_HOST", "localhost"), port=int(os.getenv("REDIS_PORT", 6379)), decode_responses=True)

def get_db():
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        dbname=os.getenv("POSTGRES_DB", "edxso_studio"),
        user=os.getenv("POSTGRES_USER", "studio_app_user"),
        password=os.getenv("POSTGRES_PASSWORD", "EdxsoDemoPass123!")
    )

# Prometheus Metrics
REQ_COUNT = Counter("api_requests_total", "Total API requests", ["endpoint", "status"])
REQ_LATENCY = Histogram("api_request_duration_seconds", "API latency", ["endpoint"])
JOBS_CREATED = Counter("video_jobs_created_total", "Total video jobs queued")
AUTH_FAILURES = Counter("api_auth_failures_total", "Unauthorized / IDOR / Rate-limit attempts")
QUEUE_LENGTH = Gauge("redis_queue_length", "Current pending jobs in Redis")

JOBS_FAILED = Counter("video_jobs_failed_total", "Total failed video jobs")
WORKER_UP = Gauge("video_worker_up", "1 if worker heartbeat is active, 0 if down")
STUCK_CREDITS = Gauge("credits_stuck_reserved_total", "Jobs with credits stuck in RESERVED state > 10 mins")


# Simple Redis Rate Limiter (Anti-Scraping: max 10 requests per 10 seconds per user)
def check_rate_limit(user_id: str):
    key = f"ratelimit:{user_id}"
    count = r.incr(key)
    if count == 1:
        r.expire(key, 10)
    if count > 10:
        AUTH_FAILURES.inc()
        REQ_COUNT.labels(endpoint="rate_limit", status="429").inc()
        raise HTTPException(status_code=429, detail="Rate limit exceeded (anti-scraping control)")

@app.on_event("startup")
def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            credits INT NOT NULL DEFAULT 100
        );
        CREATE TABLE IF NOT EXISTS video_jobs (
            job_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            idempotency_key TEXT UNIQUE,
            prompt TEXT NOT NULL,
            status TEXT NOT NULL,
            credit_status TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT NOW()
        );
        INSERT INTO users (user_id, credits) VALUES ('user_alice', 100), ('user_bob', 100)
        ON CONFLICT (user_id) DO NOTHING;
    """)
    conn.commit()
    cur.close()
    conn.close()

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/metrics")
def metrics():
    QUEUE_LENGTH.set(r.llen("video_jobs_queue"))
    WORKER_UP.set(1 if r.exists("worker_heartbeat") else 0)
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM video_jobs WHERE credit_status = 'RESERVED' AND created_at < NOW() - INTERVAL '10 minutes'")
    STUCK_CREDITS.set(cur.fetchone()[0])
    cur.close()
    conn.close()
    return PlainTextResponse(generate_latest())


@app.post("/api/generate")
def generate_video(
    prompt: str = "Product Ad Demo",
    x_user_id: str = Header(default=None),
    x_idempotency_key: str = Header(default=None)
):
    start = time.time()
    req_id = str(uuid.uuid4())
    if not x_user_id:
        AUTH_FAILURES.inc()
        REQ_COUNT.labels(endpoint="/api/generate", status="401").inc()
        raise HTTPException(status_code=401, detail="Missing X-User-Id authentication header")

    check_rate_limit(x_user_id)
    conn = get_db()
    cur = conn.cursor()

    # Idempotency check (prevents double charge on retries)
    if x_idempotency_key:
        cur.execute("SELECT job_id, status, credit_status FROM video_jobs WHERE idempotency_key = %s", (x_idempotency_key,))
        existing = cur.fetchone()
        if existing:
            return {"job_id": existing[0], "status": existing[1], "credit_status": existing[2], "note": "Idempotent retry - no double charge"}

    # Reserve 10 credits (Hold, do NOT permanently deduct yet)
    cur.execute("UPDATE users SET credits = credits - 10 WHERE user_id = %s AND credits >= 10 RETURNING credits", (x_user_id,))
    row = cur.fetchone()
    if not row:
        REQ_COUNT.labels(endpoint="/api/generate", status="402").inc()
        raise HTTPException(status_code=402, detail="Insufficient credits")

    job_id = f"job_{uuid.uuid4().hex[:8]}"
    cur.execute(
        "INSERT INTO video_jobs (job_id, user_id, idempotency_key, prompt, status, credit_status) VALUES (%s, %s, %s, %s, 'QUEUED', 'RESERVED')",
        (job_id, x_user_id, x_idempotency_key, prompt)
    )
    conn.commit()
    cur.close()
    conn.close()

    r.rpush("video_jobs_queue", json.dumps({"job_id": job_id, "user_id": x_user_id, "request_id": req_id}))
    JOBS_CREATED.inc()
    REQ_COUNT.labels(endpoint="/api/generate", status="202").inc()
    REQ_LATENCY.labels(endpoint="/api/generate").observe(time.time() - start)
    logger.info("Video job queued and credits reserved", extra={"extra_fields": {"request_id": req_id, "job_id": job_id, "user_id": x_user_id}})
    return {"job_id": job_id, "status": "QUEUED", "credit_status": "RESERVED", "remaining_available_credits": row[0]}

@app.get("/api/jobs/{job_id}")
def get_job_status(job_id: str, x_user_id: str = Header(default=None)):
    if not x_user_id:
        AUTH_FAILURES.inc()
        raise HTTPException(status_code=401, detail="Unauthorized")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT job_id, user_id, status, credit_status FROM video_jobs WHERE job_id = %s", (job_id,))
    job = cur.fetchone()
    cur.close()
    conn.close()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    # Authorization / IDOR Prevention: User A cannot view User B's job
    if job[1] != x_user_id:
        AUTH_FAILURES.inc()
        REQ_COUNT.labels(endpoint="/api/jobs", status="403").inc()
        raise HTTPException(status_code=403, detail="Forbidden: You cannot access another user's job")
    REQ_COUNT.labels(endpoint="/api/jobs", status="200").inc()
    return {"job_id": job[0], "owner": job[1], "status": job[2], "credit_status": job[3]}
