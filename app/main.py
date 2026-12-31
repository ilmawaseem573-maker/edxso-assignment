Main
 · PY
import os, json, time, uuid, logging
from contextlib import contextmanager
 
import redis, psycopg2
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import Response
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
 
 
class JsonFormatter(logging.Formatter):
    def format(self, record):
        data = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        data.update(getattr(record, "extra_fields", {}))
        return json.dumps(data)
 
 
logger = logging.getLogger("edxso-api")
handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logger.addHandler(handler)
logger.setLevel(logging.INFO)
 
# Format: "key1:user_alice,key2:user_bob" (comes from a k8s Secret)
API_KEYS = dict(pair.strip().split(":", 1) for pair in os.environ["API_KEYS"].split(","))
COST = 10
 
app = FastAPI(title="EDXSO AI Video Studio API")
r = redis.Redis(host=os.getenv("REDIS_HOST", "localhost"),
                port=int(os.getenv("REDIS_PORT", "6379")), decode_responses=True)
 
 
@contextmanager
def db():
    """One transaction: commit on success, rollback on error, always close."""
    conn = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        dbname=os.getenv("POSTGRES_DB", "edxso_studio"),
        user=os.getenv("POSTGRES_USER", "studio_app_user"),
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=5,
    )
    try:
        with conn, conn.cursor() as cur:
            yield cur
    finally:
        conn.close()
 
 
REQ_COUNT = Counter("api_requests_total", "Total API requests", ["endpoint", "status"])
REQ_LATENCY = Histogram("api_request_duration_seconds", "API latency", ["endpoint"])
JOBS_CREATED = Counter("video_jobs_created_total", "Total video jobs queued")
AUTH_FAILURES = Counter("api_auth_failures_total", "Failed auth or forbidden access")
QUEUE_LENGTH = Gauge("redis_queue_length", "Pending jobs in Redis")
JOBS_FAILED = Gauge("video_jobs_failed_total", "Failed video jobs (read from DB)")
WORKER_UP = Gauge("video_worker_up", "1 if a worker heartbeat exists")
STUCK_CREDITS = Gauge("credits_stuck_reserved_total", "Credits reserved for over 10 minutes")
 
 
@app.on_event("startup")
def init_db():
    for attempt in range(30):
        try:
            with db() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(1)")  # 2 API pods start together
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS users (
                        user_id TEXT PRIMARY KEY,
                        credits INT NOT NULL DEFAULT 100 CHECK (credits >= 0));
                    CREATE TABLE IF NOT EXISTS video_jobs (
                        job_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL REFERENCES users(user_id),
                        idempotency_key TEXT,
                        request_id TEXT NOT NULL,
                        prompt TEXT NOT NULL,
                        status TEXT NOT NULL,
                        credit_status TEXT NOT NULL,
                        attempts INT NOT NULL DEFAULT 0,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        UNIQUE (user_id, idempotency_key));
                """)
                for user_id in set(API_KEYS.values()):
                    cur.execute("INSERT INTO users (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (user_id,))
            return
        except psycopg2.OperationalError:
            if attempt == 29:
                raise
            time.sleep(2)
 
 
@app.middleware("http")
async def track_requests(request: Request, call_next):
    start, status = time.time(), 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        endpoint = route.path if route else "unknown"
        if endpoint not in ("/metrics", "/health"):
            REQ_COUNT.labels(endpoint=endpoint, status=str(status)).inc()
            REQ_LATENCY.labels(endpoint=endpoint).observe(time.time() - start)
 
 
def authenticate(api_key):
    user_id = API_KEYS.get(api_key or "")
    if not user_id:
        AUTH_FAILURES.inc()
        logger.warning("Authentication failed")
        raise HTTPException(401, "Invalid or missing API key")
    return user_id
 
 
def check_rate_limit(user_id):
    key = f"ratelimit:{user_id}"
    count = r.incr(key)
    r.expire(key, 10, nx=True)
    if count > 10:
        raise HTTPException(429, "Rate limit exceeded")
 
 
def find_by_key(user_id, idem_key):
    with db() as cur:
        cur.execute("SELECT job_id, status, credit_status FROM video_jobs "
                    "WHERE user_id = %s AND idempotency_key = %s", (user_id, idem_key))
        row = cur.fetchone()
    if row:
        return {"job_id": row[0], "status": row[1], "credit_status": row[2], "note": "Already created"}
 
 
@app.get("/health")
def health():
    return {"status": "ok"}
 
 
@app.get("/metrics")
def metrics():
    QUEUE_LENGTH.set(r.llen("video_jobs_queue"))
    WORKER_UP.set(1 if r.exists("worker_heartbeat") else 0)
    with db() as cur:
        cur.execute("""SELECT
            COUNT(*) FILTER (WHERE status = 'FAILED'),
            COUNT(*) FILTER (WHERE credit_status = 'RESERVED'
                             AND created_at < NOW() - INTERVAL '10 minutes')
            FROM video_jobs""")
        failed, stuck = cur.fetchone()
    JOBS_FAILED.set(failed)
    STUCK_CREDITS.set(stuck)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
 
 
@app.post("/api/generate", status_code=202)
def generate_video(prompt: str = "Product Ad Demo",
                   x_api_key: str = Header(default=None),
                   x_idempotency_key: str = Header(default=None)):
    user_id = authenticate(x_api_key)
    check_rate_limit(user_id)
 
    if x_idempotency_key and (existing := find_by_key(user_id, x_idempotency_key)):
        return existing
 
    job_id, request_id = f"job_{uuid.uuid4().hex}", str(uuid.uuid4())
    remaining, duplicate = None, False
    with db() as cur:  # hold credits and create the job in one transaction
        cur.execute("UPDATE users SET credits = credits - %s WHERE user_id = %s AND credits >= %s "
                    "RETURNING credits", (COST, user_id, COST))
        row = cur.fetchone()
        if row:
            cur.execute("""INSERT INTO video_jobs
                (job_id, user_id, idempotency_key, request_id, prompt, status, credit_status)
                VALUES (%s, %s, %s, %s, %s, 'QUEUED', 'RESERVED')
                ON CONFLICT (user_id, idempotency_key) DO NOTHING""",
                        (job_id, user_id, x_idempotency_key, request_id, prompt))
            if cur.rowcount == 1:
                remaining = row[0]
            else:
                duplicate = True
                cur.connection.rollback()  # same key arrived twice: undo the hold
 
    if remaining is None:
        if x_idempotency_key and (existing := find_by_key(user_id, x_idempotency_key)):
            return existing
        raise HTTPException(409 if duplicate else 402, "Duplicate request" if duplicate else "Insufficient credits")
 
    try:
        r.rpush("video_jobs_queue", job_id)
    except redis.RedisError:
        logger.error("Queue push failed; worker will requeue",
                     extra={"extra_fields": {"job_id": job_id, "request_id": request_id}})
    JOBS_CREATED.inc()
    logger.info("Job queued, credits reserved",
                extra={"extra_fields": {"job_id": job_id, "request_id": request_id, "user_id": user_id}})
    return {"job_id": job_id, "status": "QUEUED", "credit_status": "RESERVED",
            "remaining_available_credits": remaining}
 
 
@app.get("/api/jobs/{job_id}")
def get_job_status(job_id: str, x_api_key: str = Header(default=None)):
    user_id = authenticate(x_api_key)
    with db() as cur:
        cur.execute("SELECT user_id, status, credit_status, attempts FROM video_jobs WHERE job_id = %s", (job_id,))
        job = cur.fetchone()
    if not job or job[0] != user_id:  # same answer for both, so job IDs don't leak
        if job:
            AUTH_FAILURES.inc()
        raise HTTPException(404, "Job not found")
    return {"job_id": job_id, "status": job[1], "credit_status": job[2], "attempts": job[3]}
 