# ADR 0001: Host the web app on Google Cloud Run, with Postgres on Neon

- Status: accepted (Affan, 2026-12-07)
- Context date: prices checked 2026-12-07; check them again before relying on them.

## Context

The web app (review queue, each document's paper trail, Ask on the visitor's own API key)
needs a public URL that recruiters and outside users can open. The owner's budget for hosting
is **$0 a month, for good**. The app is one container of about 1.6 GB (0.5 GB compressed):
mostly the Claude Agent SDK's bundled CLI, which Ask runs, and OCR libraries. It needs
Postgres 16 with the warehouse loaded (a few MB) and the 200 synthetic PDFs (11 MB). Traffic
is low and bursty: a few visitors a day, each opening a handful of pages.

CLAUDE.md first said AWS (the owner studies for DEA-C01). AWS has no container host that
stays free: the EC2 t4g trial ends on 31 Dec 2026, and RDS and S3 are free for the first
year only.

## Options

| | Google Cloud Run + Neon | AWS Lambda (container) + Neon | Oracle Cloud Always Free VM |
|---|---|---|---|
| Compute free for good | Yes: 2M requests and about 180k-240k vCPU-seconds a month (us-central1 basis) | Yes: 1M requests and 400k GB-seconds a month | Yes: 4 ARM CPUs, 24 GB RAM |
| Postgres | Neon free plan: 1 GB, sleeps after 5 min idle | Neon free plan | On the VM |
| Runs our image as is | Yes: any container, listens on $PORT | Needs a Lambda adapter; 10 GB image limit fits | Yes, with Docker on the VM |
| Image storage | Artifact Registry: 0.5 GB free, then about $0.10 per GB-month | ECR: 500 MB free for 12 months only | On the VM |
| Cold start | A few seconds | 10-30 s for a 1.6 GB image | None (always on) |
| Catches | Billing account (card) required; set a budget alert | Cold starts hurt a demo; Lambda adapter code | Card at signup; idle free VMs may be reclaimed; we run the OS and Postgres |
| Exam value (DEA-C01) | None | High | None |

## Decision

**Cloud Run + Neon.** It runs the image unchanged, scales to zero, and has a free tier with
no end date. A demo with a few visitors a day stays far inside it. Lambda would keep us on
AWS, but its cold starts on a 1.6 GB image make the first page slow, and the Lambda adapter is
code we would add only for hosting. Oracle gives the most power, but idle free VMs can be
reclaimed, and we would run the OS and Postgres ourselves.

## Consequences

- **Expected cost: $0 a month.** The one likely charge is image storage above Artifact
  Registry's free 0.5 GB, a few cents a month. A Google Cloud budget alert at $1 goes in before
  the first deploy. `--max-instances 1` caps compute.
- **No model costs for us.** Ask runs on the visitor's own API key (see the web app's
  docstring).
- **Shared state.** Neon holds the shared demo warehouse. Visitors' approvals and fixes stay in
  their browsers, so the database stays as loaded.
- **The first page after an idle spell is slow:** Cloud Run starts a container, and Neon
  wakes its compute. That's a few seconds.
- **CLAUDE.md and PLAN.md are updated:** Google Cloud replaces AWS for deployment.
