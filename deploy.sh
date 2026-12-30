#!/usr/bin/env bash
# Usage: PROJECT_ID=my-project ./deploy.sh
# Creates a private Cloud Run service with its own least-privilege identity.
set -euo pipefail
: "${PROJECT_ID:?Set PROJECT_ID}"
REGION="${REGION:-asia-south1}"
SERVICE=terraform-plan-guardian
SA="plan-guardian@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com aiplatform.googleapis.com --project "$PROJECT_ID"

gcloud iam service-accounts describe "$SA" --project "$PROJECT_ID" >/dev/null 2>&1 ||
  gcloud iam service-accounts create plan-guardian --project "$PROJECT_ID"

# The only permission the running service has: call models.
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$SA" \
  --role roles/aiplatform.user --condition=None >/dev/null

gcloud run deploy "$SERVICE" --source . --project "$PROJECT_ID" --region "$REGION" \
  --service-account "$SA" --no-allow-unauthenticated \
  --memory 1Gi --concurrency 20 --min-instances 0 --max-instances 3 --timeout 60 \
  --set-env-vars "GOOGLE_GENAI_USE_ENTERPRISE=True,GOOGLE_CLOUD_PROJECT=$PROJECT_ID,GOOGLE_CLOUD_LOCATION=global,MODEL=${MODEL:-gemini-3.5-flash}"

URL=$(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format 'value(status.url)')
echo "Smoke test: the risky example should return verdict 'block' and explained_by 'agent'"
curl -sS --fail "$URL/review" -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  -H 'Content-Type: application/json' -d @examples/risky_plan.json
echo
