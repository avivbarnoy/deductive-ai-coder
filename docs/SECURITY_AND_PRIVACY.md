# Security & Privacy Architecture (v2 — Milestone 1 Placeholder)

> **Status:** Scaffold placeholder for Deductive AI Coder v2 (`0.2.0-alpha.1`). Detailed data-handling procedures, DPIA checklists, and Stage 0 PII triage controls will be expanded in upcoming milestones.

## Core Security Principles

1. **Server-Side-Only API Credentials**
   - `GEMINI_API_KEY` is read strictly from server environment variables (`backend/app/core/config.py`) as a masked secret and is never exposed to the browser, stored in frontend bundles, or returned by any API endpoint.
   - `GET /api/health` exposes only a boolean `gemini_configured` status flag.

2. **Tester Access & Row Quota Controls**
   - Pilot testers authenticate with server-issued invite codes via `POST /api/auth/verify-invite`.
   - Per-tester row quotas are enforced server-side in the configured storage backend to bound prototype API spend and prevent unauthorized batch usage.

3. **Storage Isolation (Local & Google Cloud Run)**
   - Local development and automated tests use an isolated SQLite database (`STORAGE_BACKEND=sqlite`).
   - Production EU Cloud Run deployments use Google Cloud Firestore (`STORAGE_BACKEND=firestore`) configured with a dedicated named database (`FIRESTORE_DATABASE`, default `deductive-ai-coder`) and collection prefix (`FIRESTORE_COLLECTION_PREFIX`, default `dac_v2_`) to prevent cross-application data collision in shared GCP projects.

4. **Responsible Data Triage (Planned — Stage 0)**
   - Future milestones will add pre-coding data minimization, direct-identifier screening, and researcher attestation before any qualitative text is transmitted to external model APIs.
