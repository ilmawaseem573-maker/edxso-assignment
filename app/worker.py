import os, json, time, logging
import redis, psycopg2

logging.basicConfig(level=logging.INFO, format='{"timestamp":"%(asctime)s","level":"%(levelname)s","message":"%(message)s"}')
r = redis.Redis(host=os.getenv("REDIS_HOST", "localhost"), port=int(os.getenv("REDIS_PORT", 6379)), decode_responses=True)

def get_db():
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        dbname=os.getenv("POSTGRES_DB", "edxso_studio"),
        user=os.getenv("POSTGRES_USER", "studio_app_user"),
        password=os.getenv("POSTGRES_PASSWORD", "EdxsoDemoPass123!")
    )

logging.info("Video worker started and listening to Redis queue...")
while True:
    r.set("worker_heartbeat", "alive", ex=15)
    item = r.blpop("video_jobs_queue", timeout=5)
    if not item:
        continue
    payload = json.loads(item[1])
    job_id = payload["job_id"]
    user_id = payload["user_id"]
    logging.info(f"Processing job_id={job_id} for user_id={user_id}")

    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("UPDATE video_jobs SET status = 'RUNNING' WHERE job_id = %s", (job_id,))
        conn.commit()

        # Simulate 30-second AI video generation
        time.sleep(30)

        # Deduct reserved credits ONLY on success
        cur.execute("UPDATE video_jobs SET status = 'SUCCEEDED', credit_status = 'DEDUCTED' WHERE job_id = %s", (job_id,))
        conn.commit()
        logging.info(f"Job succeeded and credits deducted: job_id={job_id}")
    except Exception as e:
        # Automatic refund if video generation fails
        cur.execute("UPDATE users SET credits = credits + 10 WHERE user_id = %s", (user_id,))
        cur.execute("UPDATE video_jobs SET status = 'FAILED', credit_status = 'REFUNDED' WHERE job_id = %s", (job_id,))
        conn.commit()
        logging.error(f"Job failed, credits refunded: job_id={job_id}, error={str(e)}")
    finally:
        cur.close()
        conn.close()
