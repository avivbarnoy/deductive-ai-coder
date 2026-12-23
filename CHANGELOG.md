# Changelog

All notable changes to **Deductive AI Coder** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0-alpha.2] - 2026-12-23

### Added
- Core Pydantic v2 domain models and protocol validators (`backend/app/core/models.py`): `CodeDefinition` (strict `code_id` validation, `examples`, `is_assignable`), `ProtocolSnapshot` v2 (`allow_empty_multicode` constraints, full graph cycle detection across multi-node hierarchies, assignable-code freeze rules, canonical SHA-256 hashing, and non-blocking cognitive-load warning above 35 assignable codes citing O'Connor & Joffe, 2020), `Stage0Intake`, privacy-safe `Stage0DatasetSummary`, `DecisionLogEntry`, `ProtocolVersion`, and `ResearchProject.freeze_current_draft()`.
- Storage layer updates across `BaseStore`/`StorageBackend`, `SQLiteStore`, and `FirestoreStore` adding `update_project(...)`, `ProjectNotFoundError` (subclassing `StorageError` and `KeyError`), `ProjectAccessDeniedError`, strict owner invite-code isolation on project reads and updates, and serialized privacy-safe `project_data` persistence.
- Optional startup invite-code bootstrap settings (`BOOTSTRAP_INVITE_CODE`, `BOOTSTRAP_INVITE_QUOTA`) in `backend/app/core/config.py` and `.env.example` for idempotent local development and pilot seeding.
- Table-aware literature extraction and fair multi-file water-filling character budgeting (`backend/app/services/text_extract.py`) supporting `.txt`, `.md`, `.pdf`, and `.docx` (extracting paragraphs and Word tables in document order as markdown rows) with a 15 MB per-file limit.
- In-memory tabular dataset I/O (`backend/app/services/data_io.py`) supporting `.csv`, `.xlsx`, and `.sav` read/export roundtrips, safe SPSS variable-name mapping, identifier-column detection, and qualitative text-column recommendation.
- Authenticated project and file endpoints (`backend/app/api/projects.py`, `backend/app/api/files.py`) guarded by the `X-Invite-Code` `require_active_invite` dependency: `POST/GET /api/projects`, `GET/PUT /api/projects/{project_id}` (enforcing owner isolation and rejecting raw participant rows), `POST /api/files/extract-literature`, and `POST /api/files/inspect-tabular`.
- Strictly client-side in-browser PII stripper (`frontend/src/lib/piiStripper.ts`) using `papaparse` and `exceljs` for local `.csv`/`.xlsx` parsing, deterministic `CASE_0001` ID generation, unselected PII column stripping, inline PII pattern scanning (emails, phone numbers, `@handles`, 8+ digit IDs), local coded-result merging, and one-click memory clearing.
- Stage 0 Triage Wizard (`frontend/src/components/Stage0Triage.tsx`) with Qualtrics-style closed-ended setup cards, SPSS `.sav` local-stripping guidance, persistent Methodological Appendix Transparency Preview, and Stage 1 locked intake summary + hybrid literature extraction tester (`frontend/src/components/Stage1Panel.tsx`).
- Automated Milestone 2 test suites: `backend/tests/test_milestone2.py` (pytest) and `frontend/src/lib/piiStripper.test.ts` (Vitest).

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
