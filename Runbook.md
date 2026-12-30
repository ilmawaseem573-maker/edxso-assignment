Operational & Security Runbooks


1. Setup & Deployment Runbook

1. Create a local Kubernetes cluster:
kind create cluster --name edxso-cluster
2. Build and load the application container image:
docker build -t edxso-video-studio:latest ./app
kind load docker-image edxso-video-studio:latest --name edxso-cluster
3. Set the database secret via environment variable (never commit passwords):
export TF_VAR_db_password="StrongDemoPassword123!"
4. Initialize and apply Terraform infrastructure:
terraform init
terraform apply -auto-approve
5. Verify all pods are running:
kubectl get pods -n edxso-studio

2. Rollback Runbook (Fast Recovery)

1. Roll back the API or Worker deployment to the previous working version:
kubectl rollout undo deployment/video-api -n edxso-studio
kubectl rollout undo deployment/video-worker -n edxso-studio
2. Verify rollout status:
kubectl rollout status deployment/video-api -n edxso-studio
3. If infrastructure configuration caused the issue, revert the Git commit and re-run terraform apply.

3. Security Incident Response Runbook

1. Triage: Check the firing Prometheus alert (RepeatedFailedLoginsSecurityAlert) and filter JSON application logs by request_id or user_id to identify the source IP or account.
2. Contain: Tighten the Redis rate-limit threshold or revoke the compromised user session/API token immediately.
3. Preserve Evidence: Export pod logs (kubectl logs -n edxso-studio -l app=video-api) and database audit records before restarting any containers.
4. Remediate & Recover: Patch the authorization or WAF rule, verify all checks pass in GitHub Actions, and deploy the fix.
5. Communicate: Notify the security lead and inform affected users if any account metadata was accessed.