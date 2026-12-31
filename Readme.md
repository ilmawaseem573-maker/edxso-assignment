EDXSO AI Video Studio: DevSecOps Assignment

A small demo of a reliable and safer video-generation service. Video rendering is simulated (30–90 s sleep). Deployed with Terraform on a kind cluster inside GitHub Codespaces. This is a test environment, not production.

Architecture

Show Code
Download diagram SVG

How credits work

• POST /api/generate holds 10 credits and queues a job in one database transaction.
• Success: the job is marked DEDUCTED.
• Failure: up to 3 attempts, then the credits are returned (REFUNDED).
• A stopped worker's job is picked up again by a periodic check.
• The same X-Idempotency-Key from one user is not charged twice.

Setup and deployment

Requirements: Docker, kind, kubectl, Terraform.
bash
kind create cluster
docker build -t edxso-video-studio:latest ./app
kind load docker-image edxso-video-studio:latest
export TF_VAR_kube_context=kind-kind
export TF_VAR_db_password='<password>'
export TF_VAR_api_keys='<key1>:user_alice,<key2>:user_bob'
terraform init && terraform apply
kubectl port-forward svc/video-api-svc 8000:8000 -n edxso-studio
Use code with caution.
• Grafana: port-forward svc/grafana-svc 3000, add Prometheus (http://prometheus-svc:9090) as the default data source, then import monitoring/grafana-dashboard.json.
• Rollback: check out the last good commit, rebuild and load the image, then kubectl rollout restart deploy video-api video-worker -n edxso-studio.

Evidence


CI security scan (Trivy) & CI passing

• CI passing

Deployment

• Terraform apply
• Pods

Video job and credits

• Success

Login fix, before and after

• Before: anyone could act as another user by typing their name in X-User-Id. Before
• After: API keys (401), other users' jobs hidden (404), rate limit (429). After

Monitoring

• Dashboard
• Alert firing
• Alert resolved

Load test (50 concurrent users, 1 API pod, 1 worker)

• Load test

Requests	Accepted (202)	Throughput	Average	p95	Max
50
	50	24.7 req/s	1.198 s	1.811 s	1.865 s

Load test (50 concurrent users, 1 API pod, 1 worker)Export to Sheets
The single worker was the bottleneck: jobs waited in the queue. Testing also exposed a bug that re-queued waiting jobs, which was fixed. Scaling workers was attempted, but the node ran short of CPU, so no "after" performance results are reported.
The script tests/load_test.py needs LOAD_KEYS (key:user,...), with the same keys added to API_KEYS.

Known limitations

• No Cloudflare or WAF; rate limiting is inside the API and covers job creation only.
• The database app user is a superuser and Row Level Security is not set up.
• NetworkPolicy is defined but was not tested.
• PostgreSQL has no persistent volume; restarting it loses data, and the API must be restarted to recreate tables.
• One API pod and one worker because of limited CPU.
• No frontend and no synthetic browser test. The "no jobs in 3 minutes" alert can fire during quiet periods.
• Images use the latest tag, so kubectl rollout undo is not a reliable rollback.
• An old demo database password is still in Git history.

More documents

• Incident postmortem
• Security review
• Runbook

AI usage

The overall system architecture, security logic, and deployment workflow were designed by me. To speed up development within the assessment timeline, I used AI assistants (such as Gemini and Claude) to help write boilerplate Python application code, test scripts, and documentation drafts. All Terraform deployments, Kubernetes configurations, debugging, and live verification tests were independently executed and validated by me.