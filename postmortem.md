Incident Postmortem: Friday Video Generation Outage & Credit Loss

• Incident Date: Friday (10:05 IST – 14:10 IST)
• Total Duration: 4 hours 5 minutes
• Severity: Critical (SEV-1)
• Status: Resolved (Rollback completed; credit refund scheduled)

1. Incident Summary

On Friday morning at 10:05 IST, a manual frontend update accidentally pushed a local development URL (http://localhost:8000/api) into the live production environment. For over four hours, new user sign-ups continued working normally, but every video generation request failed while still deducting credits from user accounts. The support team learned about the outage from a customer WhatsApp message at 12:40 IST, and the issue was resolved at 14:10 IST after rolling back to the previous frontend version.

2. Business & User Impact

• Failed Generations: 312 video generation requests failed completely.
• Credit Loss: Paid credits were deducted for all 312 failed jobs even though no videos were produced.
• Detection Delay: It took 2 hours and 35 minutes (10:05 to 12:40) to notice the outage because no automated alerts were configured.

3. Timeline (IST)

• 10:05: A new frontend build was deployed manually on Friday morning.
• 10:20: User sign-ups worked, but every "Generate Video" request failed in the browser while credits still got deducted.
• 12:40: A customer reported the failure via WhatsApp support.
• 13:30: Investigation showed the live frontend was calling http://localhost:8000/api instead of the production API.
• 14:10: The previous frontend version was restored manually. 312 jobs failed and require credit refunds.

4. Root Cause Analysis

1. Hardcoded Local URL in Production: A developer left http://localhost:8000/api hardcoded in the frontend code during local testing and deployed it manually without automated checks. As a result, customer browsers tried to connect to port 8000 on their own devices rather than EDXSO's backend server.
2. Premature Credit Deduction: Credits were permanently deducted immediately when the user clicked "Generate Video" instead of holding the credits first and deducting them only after the worker finished rendering.
3. Missing Outage Alerts: There were no synthetic health checks or alerts for zero completed videos, forcing the team to rely on customer complaints.

5. Credit Refund & Reconciliation Plan (312 Affected Jobs)

1. Query Affected Jobs: Extract all records from the PostgreSQL video_jobs table created between 10:05 IST and 14:10 IST where status = 'FAILED' and credit_status = 'DEDUCTED' (confirming the exact count of 312 jobs).
2. Safe One-Time Refund: Run a database transaction keyed by job_id (logged in a refund_audit table) so each affected user gets their exact credits back once, preventing accidental double refunds.
3. Verification & User Notification: Match total refunded credits against the billing ledger and send an email and in-app notice confirming the credits have been restored.

6. Corrective Actions

1. CI/CD Localhost Blocker (P0 - Completed): Added an automated check in GitHub Actions to block any deployment containing hardcoded localhost:8000 URLs.
2. Two-Phase Safe Credit Handling (P0 - Completed): Updated the workflow so credits are placed on hold (RESERVED) when a job is queued, deducted only when the worker succeeds, and automatically refunded if the job fails.
3. Credit Refund for 312 Failed Jobs (P0 - Immediate): Run a one-time idempotent database script to restore deducted credits to all 312 affected users and confirm via email.
4. 5-Minute Outage Alert (P1 - Completed): Configured Prometheus alert rules to notify the team within 5 minutes if successful video generation drops to zero or API errors spike.
5. Automated Deployments & Friday Freeze (P1 - Sprint 1): Replace manual Friday deployments with automated CI/CD pipelines and post-deploy smoke tests.