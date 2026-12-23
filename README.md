# Deductive AI Coder (v2)

**Deductive AI Coder** is a transparent, researcher-controlled web platform for **deductive qualitative text and content coding** using a structured, human-in-the-loop workflow.

> **Archive notice:** The earlier Streamlit MVP prototype (`v0.1.0`) remains preserved and inspectable under Git tag [`v0.1-mvp-archive`](https://github.com/avivbarnoy/deductive-ai-coder/releases/tag/v0.1-mvp-archive).

## Guided 5-Stage Workflow (v0.2.0-beta.1 — Stages 0–4 Active)

1. **Stage 0: Triage & Responsible Data** *(Active)* — Assess dataset suitability, screen for personal identifiers/sensitive content with 100% in-browser PII stripping, configure study metadata, and prepare clean analysis units.
2. **Stage 1: Codebook Co-Design** *(Active)* — Operationalize theory-driven deductive categories via mode-adaptive manual editing or closed-ended AI co-design gated by a two-compartment literature firewall and diff preview before freezing an immutable SHA-256 protocol version.
3. **Stage 2: Calibration & Intercoder Reliability** *(Active)* — Draw pilot or unseen formal calibration samples, collaborate with co-coders via locked 2-tab Excel workbooks or optional PII-free shareable links, compute verified ICR diagnostics (Krippendorff's alpha + 95% bootstrap CIs, Cohen's kappa, Gwet's AC1, confusion matrices, multi-code binary decomposition), inspect all disagreements, and log the Stage 2 calibration gate decision.
4. **Stage 3: Frozen-Protocol Full Dataset Coding** *(Active)* — Apply an immutable, frozen protocol version across the full dataset via isolated 1-row calls under atomic server-enforced quotas with local browser IndexedDB checkpointing, pause/resume, and failed-row retry.
5. **Stage 4: Report & Methodological Appendix** *(Active)* — Export a two-part publication-ready Word `.docx` Study Summary & Methodological Appendix, machine-readable zero-PII `audit.json`, and coded datasets (`.csv`, `.xlsx`, SPSS `.sav`) with strict client-side PII merge boundaries.

## Repository Structure

```text
.
├── backend/                # FastAPI (Python 3.11+) API, config, SQLite/Firestore storage, pytest suite
├── frontend/               # React + TypeScript + Vite + Tailwind CSS academic UI shell
├── docs/                   # Security, privacy, and methodology documentation
├── Dockerfile              # Multi-stage Cloud Run container (frontend build + FastAPI server)
├── .env.example            # Environment variable reference
├── CHANGELOG.md
└── LICENSE
```

## Local Development

### Backend (FastAPI)

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

Run backend tests:

```bash
cd backend
pytest
```

### Frontend (React + Vite)

```bash
cd frontend
npm install
npm run dev
```

Build production frontend assets (including TypeScript type-checking):

```bash
cd frontend
npm run build
```

When `frontend/dist/` is present, FastAPI automatically serves the compiled frontend alongside `/api/*` endpoints so a single container hosts both UI and API on Google Cloud Run.

## Cloud Run Production Environment Variables

For single-origin EU Cloud Run deployments (where FastAPI serves both the built frontend and `/api/*`), configure the service with:

| Variable | Recommended Production Value | Purpose |
| --- | --- | --- |
| `STORAGE_BACKEND` | `firestore` | Enables Google Cloud Firestore persistence instead of local SQLite |
| `GCP_PROJECT_ID` | `<your-gcp-project-id>` | Target Google Cloud project hosting Firestore |
| `FIRESTORE_DATABASE` | `deductive-ai-coder` | Dedicated named Firestore database for isolation in shared GCP projects |
| `FIRESTORE_COLLECTION_PREFIX` | `dac_v2_` | Collection namespace prefix (`dac_v2_invites`, `dac_v2_projects`) |
| `CORS_ORIGINS` | `[]` | Disables cross-origin CORS headers for single-origin production serving |
| `GEMINI_API_KEY` | *(Secret Manager secret)* | Server-side-only Gemini API credential (never exposed to clients) |

## Documentation

- [Security & Privacy](docs/SECURITY_AND_PRIVACY.md)
- [Methodology Sources](docs/METHODOLOGY_SOURCES.md)
- [Changelog](CHANGELOG.md)

## License

MIT License — see [LICENSE](LICENSE).
