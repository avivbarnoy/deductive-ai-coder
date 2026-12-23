# Changelog

All notable changes to **Deductive AI Coder** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0-beta.1] - 2026-12-23

### Added
- **Stage 1 — Closed-Ended Co-Design, Two-Compartment Literature Firewall & Diff-Gated Freezing:**
  - Hardened `.txt`/`.md` parser (`backend/app/services/text_extract.py`) with UTF-16 BOM and BOM-less detection, binary junk rejection, and raw-byte SHA-256 hashing (`sha256_hash`) on every extracted literature document.
  - Added Stage 1 domain models (`LiteratureSourceRecord`, `CoDesignOption`, `CoDesignQuestionCard`, `ProposedProtocolPatch`, `Stage1TranscriptTurn`, `LiteratureSearchSuggestionRecord`, `ReadinessAdvisory`) and non-blocking `ResearchProject.readiness_advisories()` citing Riffe et al. (2024) and O'Connor & Joffe (2020).
  - Implemented versioned prompt builders (`backend/app/services/prompts.py`, `PROMPT_TEMPLATE_VERSION = "v2.0"`) and stateless `google-genai` SDK service (`backend/app/services/gemini_client.py`) with Google Search grounding, strict assignable-only JSON schema enum enforcement, conservative exact/case-insensitive ID validation (zero fuzzy matching), and transient 429/503 exponential-backoff retry.
  - Added Stage 1 endpoints (`backend/app/api/stage1.py`) enforcing cryptographic SHA-256 literature firewall verification, diff-gated proposal resolution (`accept_all`, `accept_selected`, `discard`), and immutable version freezing with `snapshot_hash` and `coding_prompt_template_hash()`.
  - Built mode-adaptive Stage 1 Workbench (`frontend/src/components/Stage1Panel.tsx`, `frontend/src/lib/codebookDiff.ts`) supporting Compartment A discovery, Compartment B approval checkboxes, closed-ended question cards, pending diff previews, structured codebook editing, CSV import/export, and version freezing.
- **Stage 2 — Calibration Triage, Co-Coder Workflows & Verified ICR Engine:**
  - Implemented statistical reliability engine (`backend/app/services/reliability.py`): finite-population sample size calculator (Riffe et al., 2024, Table 7.3) and 10–20% heuristic (Neuendorf, 2017; Lombard et al., 2002; O'Connor & Joffe, 2020), deterministic Phase 2A Pilot / unseen Phase 2B Formal subsampling, nominal Krippendorff's alpha (Hayes & Krippendorff, 2007) with vectorized 2,000-draw unit-level 95% bootstrap CIs, Cohen's kappa with analytical 95% CI (McHugh, 2012; Neuendorf, 2017), multi-coder Gwet's AC1 (Gwet, 2008), per-category specific agreement and P/R/F1, confusion matrices, multi-code binary decomposition with dual-empty Jaccard separation, human–human AI-error baseline parity, automated skew/rarity/coverage warnings (Lacy et al., 2015), and numeric decision bands (omitting arbitrary verbal kappa labels).
  - Implemented pre-formatted 2-tab Coder-2 `.xlsx` workbook generator (hidden Tab 1 dropdown ranges bypassing Excel's 255-char inline limit) and `.xlsx`/`.csv` human coding sheet parser (`backend/app/services/data_io.py`), plus optional expiring PII-free shareable Coder-2 web links across SQLite & Firestore (strictly blocked when `pii_local_strip` is active) and standalone `?coder2_token=...` co-coder UI (`frontend/src/components/PublicCoder2View.tsx`).
  - Added Stage 2 endpoints (`backend/app/api/stage2.py`) and Calibration Workbench (`frontend/src/components/Stage2Panel.tsx`) with calibration triage cards, split-screen coding, reliability dashboard, 3-run repeatability stability check, full non-truncated disagreement inspector with on-demand explanations & refinement diff proposals, and logged Stage 2 gate decisions.
- **Stage 3 — Resilient 1-Row Batch Coding & Local Browser Checkpointing:**
  - Added isolated 1-row `/api/stage3/code-unit` (blank-row skip with zero quota deduction, atomic server-side quota enforcement, explicit `AI_Error` capture) and privacy-safe `/api/stage3/finalize-run` (`backend/app/api/stage3.py`).
  - Built IndexedDB browser checkpointing (`frontend/src/lib/batchCheckpointDb.ts`) and Stage 3 Batch Panel (`frontend/src/components/Stage3Panel.tsx`) with concurrency-3 worker pool, client-side backoff, Pause/Resume, Retry Failed Rows Only, calibration-subset merge rule, live distribution preview, and one-click local checkpoint purge.
- **Stage 4 — Publication-Ready Word Methodological Appendix, Audit JSON & Privacy-Preserving Exports:**
  - Added machine-readable zero-PII audit builder (`backend/app/services/audit.py`), two-part Word `.docx` Study Summary & Methodological Appendix generator (`backend/app/services/report_docx.py`) citing strictly verified entries from `docs/METHODOLOGY_SOURCES.md`, and Stage 4 export endpoints (`backend/app/api/stage4.py`).
  - Built Stage 4 Export Panel (`frontend/src/components/Stage4Panel.tsx`, `frontend/src/lib/stage4Export.ts`) enforcing 100% browser-local CSV/XLSX merging and strictly stripped `CASE_ID`-only `.sav` exports whenever `pii_local_strip` is active.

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
