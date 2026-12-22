# Deductive AI Coder (v2)

**Deductive AI Coder** is a transparent, researcher-controlled web platform for **deductive qualitative text and content coding** using a structured, human-in-the-loop workflow.

> **Archive notice:** The earlier Streamlit MVP prototype (`v0.1.0`) remains preserved and inspectable under Git tag [`v0.1-mvp-archive`](https://github.com/avivbarnoy/deductive-ai-coder/releases/tag/v0.1-mvp-archive).

## Guided 5-Stage Workflow

1. **Stage 0: Triage & Responsible Data** — Assess dataset suitability, screen for personal identifiers/sensitive content, configure study metadata, and prepare clean analysis units.
2. **Stage 1: Codebook Co-Design** — Operationalize theory-driven deductive categories, inclusion/exclusion criteria, edge-case rules, and anchor examples before freezing a protocol version.
3. **Stage 2: Calibration & Intercoder Reliability** — Benchmark AI coding against human coders on a calibration subset, inspect disagreements, compute reliability metrics, and refine the codebook iteratively.
4. **Stage 3: Frozen-Protocol Full Dataset Coding** — Apply an immutable, frozen protocol version across the full dataset with quota controls and complete per-row provenance.
5. **Stage 4: Report & Methodological Appendix** — Export coded datasets alongside a reproducible methodological appendix and audit trail suitable for peer-reviewed publication.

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
