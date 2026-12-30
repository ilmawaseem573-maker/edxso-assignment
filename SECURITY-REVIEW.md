Application Security Review & Findings Register


1. Attack Surface & Trust Boundaries

• Untrusted Public Edge: External browsers and automated bots hit the rate limiter first, which enforces authentication headers and per-user rate limits (maximum 10 requests per 10 seconds).
• Private Application Tier (edxso-studio namespace): Runs video-api and video-worker pods as a non-root user (appuser), checks job ownership on every request, and keeps proprietary AI prompts strictly on the server.
• Isolated Data Tier: PostgreSQL and Redis run inside the cluster with no public exposure and are locked down by a Kubernetes NetworkPolicy (isolate-data-layer) that only allows traffic from video-api and video-worker.

2. Findings Register (Before and After Fixes)

1. Finding SEC-01 (High) - Cross-User Job Access (IDOR) on GET /api/jobs/{id}
• Before: Any logged-in user could pass another user's job_id and read their private video prompt and job metadata.
• Impact: Exposure of proprietary customer ad ideas and campaign prompts.
• Fix & Retest: Added server-side ownership verification (job.user_id == x_user_id). Retest confirmed that User Bob requesting User Alice's job is blocked with 403 Forbidden.
2. Finding SEC-02 (High) - Automated Scraping & Queue Flooding on POST /api/generate
• Before: No rate limits existed, allowing automated bots to flood the Redis queue and scrape endpoints rapidly.
• Impact: Denial of service for paying users and unauthorized compute/credit abuse.
• Fix & Retest: Added a Redis sliding-window rate limiter allowing 10 requests per 10 seconds per user. Retest confirmed requests 11 to 15 in a burst are blocked with 429 Too Many Requests.
3. Finding SEC-03 (Critical) - Hardcoded Local URLs or Accidental Secrets in Code
• Before: Local configuration (localhost:8000) or credentials could be accidentally committed or deployed to production.
• Impact: Full service outage or credential compromise.
• Fix & Retest: Moved configuration to Kubernetes ConfigMaps and Secrets, and added GitHub Actions release gates for Gitleaks secret scanning and localhost URL blocking.
4. Finding SEC-04 (Medium) - Unrestricted Internal Cluster Access to Data Tier
• Before: Default Kubernetes pod networking allowed any pod in the cluster to reach PostgreSQL (5432) and Redis (6379).
• Impact: Lateral movement risk if another workload was compromised.
• Fix & Retest: Applied a Kubernetes NetworkPolicy restricting ingress on Redis and PostgreSQL solely to video-api and video-worker pods.

3. Security Assessment: AI Browser Agents & Unauthorized Users

Question: If an AI browser agent or an unauthorized user interacts with a web application, how would you determine what they can see, what they can access, what they can extract, and what controls would reduce that risk?
1. Determining What They Can See:
• Inspect client-side JavaScript bundles, source maps, DOM elements, and browser DevTools network responses to verify that API keys, internal admin endpoints, system prompts, and billing formulas are never sent to the browser.
2. Determining What They Can Access:
• Test API endpoints without authentication tokens and across two separate test accounts (User A and User B) to verify whether object IDs (such as job IDs or storage paths) enforce strict server-side ownership checks.
3. Determining What They Can Extract:
• Simulate automated burst and pagination requests to measure how many records or generated assets a script can enumerate before rate limits or anomaly alerts trigger.
4. Controls to Reduce Risk (and Edge Limitations):
• Keep Intellectual Property Server-Side: Execute all AI prompt templates, model parameters, and credit calculations exclusively on backend workers rather than in frontend code.
• Enforce Authorization & Short-Lived Links: Validate user ownership on every API call and serve generated video files using temporary signed URLs that expire quickly.
• Edge Bot & Rate Controls: Apply WAF rules, bot challenges, and per-user rate limits (429). Because edge rate limits cannot stop slow, human-paced extraction from valid accounts, pair them with strict per-account daily quotas and anomaly alerts.