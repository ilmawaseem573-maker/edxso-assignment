import os, json, time, random, logging, threading
from contextlib import contextmanager
 
import redis, psycopg2
 
MAX_ATTEMPTS = 3
COST = 10
QUEUE = "video_jobs_queue"
 
 
class JsonFormatter(logging.Formatter):
    def format(self, record):
        data = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        data.update(getattr(record, "extra_fields", {}))
        return json.dumps(data)
 
 
logger = logging.getLogger("edxso-worker")
handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logger.addHandler(handler)
logger.setLevel(logging.INFO)
 
r = redis.Redis(host=os.getenv("REDIS_HOST", "localhost"),
                port=int(os.getenv("REDIS_PORT", "6379")), decode_responses=True)
 
 
def log(level, message, **fields):
    logger.log(level, message, extra={"extra_fields": fields})
 
 
@contextmanager
def db():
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
 
 
def heartbeat():
    """Runs separately, so a busy worker still looks alive."""
    while True:
        try:
            r.set("worker_heartbeat", "alive", ex=15)
        except redis.RedisError:
            pass
        time.sleep(5)
 
 
def handle_failure(job_id, attempt, reason):
    """Retry, or fail and release the credits. All in one transaction."""
    with db() as cur:
        if attempt < MAX_ATTEMPTS:
            cur.execute("""UPDATE video_jobs SET status = 'QUEUED', updated_at = NOW()
                WHERE job_id = %s AND status = 'RUNNING' AND attempts = %s""", (job_id, attempt))
            retry = cur.rowcount == 1
        else:
            retry = False
            cur.execute("""UPDATE video_jobs SET status = 'FAILED', credit_status = 'REFUNDED', updated_at = NOW()
                WHERE job_id = %s AND status = 'RUNNING' AND attempts = %s AND credit_status = 'RESERVED'
                RETURNING user_id""", (job_id, attempt))
            row = cur.fetchone()
            if row:  # refund happens only once
                cur.execute("UPDATE users SET credits = credits + %s WHERE user_id = %s", (COST, row[0]))
    if retry:
        r.rpush(QUEUE, job_id)
    log(logging.ERROR, "Job attempt failed", job_id=job_id, attempt=attempt, will_retry=retry, reason=reason)
 
 
def process(job_id):
    with db() as cur:  # claim the job; a duplicate queue entry finds nothing
        cur.execute("""UPDATE video_jobs SET status = 'RUNNING', attempts = attempts + 1, updated_at = NOW()
            WHERE job_id = %s AND status = 'QUEUED'
            RETURNING attempts, prompt, request_id, user_id""", (job_id,))
        row = cur.fetchone()
    if not row:
        return
    attempt, prompt, request_id, user_id = row
    log(logging.INFO, "Job started", job_id=job_id, request_id=request_id, user_id=user_id, attempt=attempt)
    try:
        time.sleep(random.randint(30, 90))  # simulated video generation
        if "fail" in prompt.lower():        # for failure testing
            raise RuntimeError("Simulated render failure")
        with db() as cur:
            cur.execute("""UPDATE video_jobs SET status = 'SUCCEEDED', credit_status = 'DEDUCTED', updated_at = NOW()
                WHERE job_id = %s AND status = 'RUNNING' AND attempts = %s""", (job_id, attempt))
            done = cur.rowcount == 1
        if done:
            log(logging.INFO, "Job succeeded, credits deducted", job_id=job_id, request_id=request_id)
    except Exception as e:
        handle_failure(job_id, attempt, str(e))
 
 
def reconcile():
    """Recover jobs from a crashed worker or a lost queue entry."""
    with db() as cur:
        cur.execute("""SELECT job_id, attempts FROM video_jobs
            WHERE status = 'RUNNING' AND updated_at < NOW() - INTERVAL '3 minutes'""")
        stale = cur.fetchall()
        cur.execute("""UPDATE video_jobs SET updated_at = NOW()
            WHERE status = 'QUEUED' AND updated_at < NOW() - INTERVAL '5 minutes'
            RETURNING job_id""")
        lost = cur.fetchall()
    for job_id, attempt in stale:
        handle_failure(job_id, attempt, "Worker stopped during job")
    for (job_id,) in (lost if r.llen(QUEUE) == 0 else []):
        r.rpush(QUEUE, job_id)
 
 
threading.Thread(target=heartbeat, daemon=True).start()
log(logging.INFO, "Video worker started")
last_check = 0
while True:
    try:
        if time.time() - last_check > 30:
            reconcile()
            last_check = time.time()
        item = r.blpop(QUEUE, timeout=5)
        if item:
            process(item[1])
    except Exception as e:  # database or Redis down: wait and keep running
        log(logging.ERROR, "Worker loop error", reason=str(e))
        time.sleep(5)
 
