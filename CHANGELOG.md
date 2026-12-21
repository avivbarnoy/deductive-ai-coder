# Changelog

All notable changes to **Deductive AI Coder** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0-alpha.1] - 2026-12-21

### Added
- Clean v2 React + TypeScript + Vite + Tailwind CSS and FastAPI monorepo scaffold (`frontend/`, `backend/`, `docs/`).
- Environment-driven FastAPI configuration (`backend/app/core/config.py`) supporting local SQLite and isolated Google Cloud Firestore storage (`FIRESTORE_DATABASE`, `FIRESTORE_COLLECTION_PREFIX`).
- Storage repository abstraction with working `SQLiteStore` and configurable `FirestoreStore` adapter for tester invite codes, per-tester row quotas, and project metadata.
- Core API endpoints: `GET /api/health` and `POST /api/auth/verify-invite`.
- Accessible 5-stage academic UI shell (`Stage 0` through `Stage 4`) with invite-code verification and live backend health status badge.
- Multi-stage `Dockerfile` configured for single-container EU Cloud Run deployment and `.env.example` configuration template.
- Automated backend scaffold test suite (`backend/tests/test_scaffold.py`).

## [0.1.0] - 2026-09-16

### Archived
- Archived as tag `v0.1-mvp-archive` (commit `31f538f6ea13126aebfdbb0c8528714a849a314a`).
- Original single-process Streamlit MVP prototype demonstrating 3-stage deductive coding with Gemini calibration, human–AI comparison, and full-dataset batch export prior to the v2 React + FastAPI rebuild.
