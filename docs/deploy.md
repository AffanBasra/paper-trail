# Deploy the web app (Cloud Run + Neon)

Why this setup: [ADR 0001](adr/0001-hosting.md). Everything below stays in free tiers.

## Once

1. **Google Cloud:** a project with billing on, and a **budget alert at $1** (Billing → Budgets &
   alerts). Then install the `gcloud` CLI and run:
   ```bash
   gcloud auth login
   gcloud config set project <project-id>
   gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
   gcloud artifacts repositories create paper-trail --repository-format=docker --location=us-central1
   gcloud auth configure-docker us-central1-docker.pkg.dev
   ```
2. **Neon:** a free project called `paper-trail` in AWS us-east-2 (Ohio), which is near Cloud
   Run's us-central1. Copy its owner connection string.

## Load the warehouse into Neon

From your machine, with `DATABASE_URL` set to the Neon owner URL and `WAREHOUSE_FINANCE_URL` /
`WAREHOUSE_PROCUREMENT_URL` set to the same host with the `pt_finance` / `pt_procurement` users
and new passwords:

```bash
uv run paper-trail db reset      # tables, and the read-only roles with those passwords
uv run paper-trail generate      # the 200 synthetic PDFs (also copied into the image)
uv run paper-trail load-truth
```

## Build, push, deploy

```bash
IMAGE=us-central1-docker.pkg.dev/<project-id>/paper-trail/web
docker build -t $IMAGE . && docker push $IMAGE
printf '%s' "<pt_finance Neon URL, with ?sslmode=require>" | \
  gcloud secrets create warehouse-finance-url --data-file=-
gcloud run deploy paper-trail --image $IMAGE --region us-central1 \
  --allow-unauthenticated --memory 1Gi --max-instances 1 \
  --set-secrets WAREHOUSE_FINANCE_URL=warehouse-finance-url:latest
```

The URL is printed at the end. The first time, Cloud Run may ask you to grant its service
account access to the secret.
