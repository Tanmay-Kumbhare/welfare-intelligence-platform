# PROJECT_STATE.md — Welfare Intelligence Platform (VidyaSetu)

**Status:** This document records implementation and dated checkpoints. For the
current shared baseline, use the checked-out branch and inspect the code. The
application includes manual source ingestion and review, deterministic
eligibility, citizen document upload/OCR, profile facts, RAG, and frontend
localization. This file is not a release or verification guarantee.
**Last updated:** 2026-12-11.

This is the **authoritative implementation-state document**. Every future coding
agent must read it (see `AGENTS.md`) before changing anything. It deliberately
separates what the code actually does today from what is only planned.

Legend: **IMPLEMENTED** = in the code and covered by tests · **PLANNED** =
designed in a spec, not built · **NOT IMPLEMENTED** = absent, no spec yet ·
**KNOWN LIMITATION** / **KNOWN BUG** = accepted current issues.

---

## 1. Mission and invariants

VidyaSetu captures a citizen profile, evaluates it against stored welfare-scheme
rules, and explains the outcome. The platform is deliberately deterministic:

- **The eligibility engine is deterministic and explainable.** Every assessment
  stores per-rule evidence (`evaluation_details`) so a human can audit why a
  citizen is or is not eligible.
- **LLM/NLP must not directly decide citizen eligibility.** If introduced in
  Phase 3, they may only assist *extraction* (e.g. scheme documents → candidate
  rules) with human review before publication.
- **Recommendation must remain separate from eligibility.** Recommendation is a
  presentation/ranking layer; it never changes an assessment's outcome.

---

## 2. IMPLEMENTED — V1 baseline

Full-stack app: FastAPI + async SQLAlchemy + PostgreSQL (Supabase-compatible),
React 19 + Vite + Tailwind v4 frontend.

- Citizen identity: `tbl_citizen_master` plus one-to-one demographic, financial,
  and location profile tables (`tbl_demographic_profile`,
  `tbl_financial_profile`, `tbl_location_profile`).
- Schemes: `tbl_scheme_master`, rule groups (`tbl_scheme_rule_group`),
  rules (`tbl_scheme_eligibility_rule`), documents
  (`tbl_scheme_document_master`), assessments (`tbl_eligibility_assessment`).
- 20 development seed scheme records across `schemes.json` (7) and
  `schemes_extended.json` (13). These are **seed data**, not automatically
  verified or government-ingested records.
- Deterministic eligibility engine (`app/services/eligibility_engine.py`) with
  explainable per-rule evaluation details.
- Recommendation service and results page (ranking over eligibility outcomes).
- Migrations `0001` and `0002` (V1 schema), all subsequent migrations additive.

## 3. IMPLEMENTED — Phase 1/V2 database foundation (migration `0003`)

Additive migration only; no V1 data modified.

- Dynamic form tables: `tbl_form_definition`, `tbl_form_section`,
  `tbl_form_question`, `tbl_form_question_option`, `tbl_form_condition`.
- Submission tables: `tbl_form_submission`, `tbl_form_answer` (typed answer
  columns: text / integer / decimal / boolean / date / JSON).
- Profile-fact tables: `tbl_profile_fact` (one open fact per
  citizen + fact_code, closed history via `effective_until`) and
  `tbl_profile_fact_provenance` (links a fact to its source answer and
  derivation).
- Scheme source/provenance tables: `tbl_scheme_source`,
  `tbl_scheme_source_document`, `tbl_scheme_source_content` (raw content
  preserved verbatim), `tbl_scheme_rule_provenance`,
  `tbl_scheme_ingestion_run`.
- Scheme master canonical metadata columns (all nullable): official scheme
  identifier, source type/name/URL, application window type, end date,
  `scheme_version`, `last_updated_at`, `last_verified_at_ts`.
- Assessment enrichment columns: `eligibility_status` (canonical status string),
  `missing_facts`, `missing_documents`, `confidence_score`,
  `assessment_version`, `created_at`, `updated_at`.

## 4. IMPLEMENTED — Versioned dynamic forms (Phases 2A/2B)

- `GENERAL_CITIZEN_PROFILE` has three seeded versions in
  `backend/seed_data/forms.json`, seeded idempotently by
  `backend/scripts/seed_forms.py`:
  - **v1** — original 7-section/19-question form. **Frozen**: kept intact so
    version-pinned submissions remain valid. It contains 3 legacy questions
    that today's stricter seed validation would reject (grandfathered).
  - **v2** — 12 sections / 64 questions / 95 options / 32 conditions.
    **Superseded but immutable**: it duplicated identity questions
    (full name, date of birth, gender) that are now collected only at
    profile creation.
  - **v3** — **active version**: 12 sections / 61 questions / 92 options /
    32 conditions. Identity questions removed; welfare attributes only.
- Seed-time validation (unique form code/version, unique question codes,
  valid types/data types/options/conditions/profile fields/fact codes, no
  circular conditions) runs for **newly created** forms; already-seeded
  frozen versions are never rewritten.
- Form API: `GET /api/v1/forms/GENERAL_CITIZEN_PROFILE` returns the full
  section → question → option → condition hierarchy of the active version.
- Deterministic condition system (Phase 2A): conditions share
  `condition_group` — conditions in one group are ANDed, groups are ORed;
  actions SHOW / HIDE / REQUIRE. Evaluated server-side by
  `app/services/form_logic.py`.
- Submission lifecycle: create draft → save/update answers → complete →
  normalize → eligibility. Drafts support resume; completion validates all
  applicable required questions and rejects incomplete submissions.
- Profile normalization (Phase 2B): answers → canonical profile registry
  (`app/services/profile_mapping.py`, 74 entries) → domain profile columns →
  profile facts → provenance. Deterministic value coercion (e.g.
  `₹2,40,000` / `2.4 lakh` / `240000` → numeric income). 8 derivation rules:
  AGE ← DATE_OF_BIRTH; SENIOR_CITIZEN ← AGE; MINORITY_STATUS ← RELIGION;
  WIDOW_STATUS ← MARITAL_STATUS + GENDER; IS_BPL_CARD_HOLDER ←
  POVERTY_CATEGORY; SELF_EMPLOYED ← EMPLOYMENT_STATUS; TENANT_FARMER and
  SHARECROPPER ← FARMER_TYPE. Repeated normalization is idempotent.

## 5. IMPLEMENTED — Canonical identity and AGE

- **One citizen identity**, created at profile registration
  (`POST /api/v1/citizens/`). The frontend stores the returned `citizen_id`
  in `localStorage["vidyasetu.citizen_id"]` and passes it to every form,
  submission, and eligibility call. Backend ownership is enforced by
  `citizen_id` comparison only (403 "Submission belongs to another citizen"
  on mismatch) — never by name/DOB/gender matching.
- The welfare form **never re-asks identity fields**; the frontend shows a
  read-only identity summary from the citizen record. Missing/stale pointer →
  explicit registration gate (no silent second citizen).
- **Canonical AGE chain**: `DATE_OF_BIRTH` → `calculate_age()`
  (`app/utils/date_calc.py`, completed-birthday math, Feb-29 → Mar-1
  non-leap) → `AGE` profile fact → engine consumes the open AGE fact
  (fallback: `calculate_age(identity DOB)` only for citizens with no fact
  layer). Age was previously computed independently in the engine; that
  duplicate source was removed and is covered by regression tests.

## 6. IMPLEMENTED — Dynamic frontend

- `frontend/src/pages/CheckEligibilityPage.jsx` renders whatever active form
  the API returns; the question catalogue exists **only in the database**.
- Components: `FormSection`, `FormQuestion`, per-type inputs (text, number,
  date, boolean, select, multi-select), `FormProgress`, `ReviewStep`, and
  `formLogic.js` (presentation-level condition evaluation mirroring backend
  semantics; backend remains authoritative).
- Multi-step experience follows API section order; saves persist before
  navigation; failed saves retain local answers; hidden questions are never
  submitted; backend validation errors map to the offending question.
- Lifecycle on submit: save → complete → normalize → existing eligibility
  evaluation → results/recommendation pages.

## 7. IMPLEMENTED — Tests

Backend (`backend/tests/`, pytest against the real dev database; several
suites use transactional rollback or clean up their own fixtures):

| Suite | Focus |
| --- | --- |
| `test_api.py`, `test_phase1_foundation.py` | API + Phase 1 schema/behaviour |
| `test_phase2a_forms.py` | forms, conditions, submissions |
| `test_phase2b_normalization.py` | normalization, facts, provenance |
| `test_phase2c_blueprint.py` | v3 form structure, seed idempotency |
| `test_age_consistency.py` | canonical AGE chain |
| `test_identity_workflow.py` | identity/ownership regressions |
| `test_eligibility_engine.py` | engine semantics |
| `test_eligibility_performance.py` | query-count assertions |
| `test_gap_analysis.py` | failed criteria, missing profile facts, and document gaps |
| `test_alternative_schemes.py` | deterministic alternative scheme suggestions |
| `test_recommendation_ranking.py` | deterministic ranking and rule-match score ordering |
| `test_simulation.py` | in-memory what-if eligibility comparisons |
| `test_profile_audit.py` | profile conflict, stale-fact, and missing-information audit |

Frontend (`vitest` + Testing Library, mocked API): form loading/error states,
dynamic rendering, conditional visibility, draft save/resume, review,
completion, normalization call, identity-flow regressions, gap analysis,
alternative schemes, simulation, profile audit, and results presentation.
After the 2026-10-14 merge, the six new/affected backend service test files
passed (48 tests), all 70 frontend tests passed, and `vite build` passed.
Database-backed identity/forms regression tests were not completed in that
verification run.

## 8. IMPLEMENTED — Eligibility performance optimization

Structural DB round-trip reduction (tested, not latency-measured):

- Citizen/profile load: 5 queries → 2 (joined one-to-one profiles; eager
  facts).
- Scheme evaluation load: 4 queries → 1 (evaluation-only rule-graph join;
  documents skipped).
- Assessment persistence: 7 sequential upserts → 1 batch upsert.
- Route structure: ~16 SQL executions → 4.

## 9. KNOWN LIMITATIONS (current notes; verify against code when changing behavior)

- **Authentication**: Email/Password, Google OAuth, and DigiLocker OAuth are
  implemented with unified UserAccount identity and SHA-256 session token hashing.
  Live OAuth requires provider client credentials configured in backend/.env.
- **No scheduled government-site crawler or external portal submission.**
  Admins can manually ingest source material for review; this does not make
  seed catalogue entries officially verified.
- **Citizen document upload and OCR are implemented.** Uploads are scoped to
  the authenticated citizen and use protected storage. OCR/extraction results
  are assistance for review, not proof of document authenticity or eligibility.
- Profile-audit freshness thresholds are operational heuristics, not official
  or statutory document-validity periods.
- **Frozen v1 form** contains legacy questions that modern seed validation
  would reject; it is never rewritten.
- **Frontend test/dev duplication:** React StrictMode is enabled; draft
  creation is guarded, but new mount-time effects must stay idempotent.
- **Remote DB sensitivity:** the dev database is hosted; long test runs can
  hit transient connection resets. Suites assume cleanup of their own
  fixtures; killed runs can leave orphans (clean manually or re-run).
- **Seed schemes' provenance is MANUAL_SEED** by construction; do not invent
  government provenance for them.

## 10. KNOWN BUGS

- None currently known open. (The historical age mismatch, the
  "belongs to a different user" identity bug, and the second-save
  `MissingGreenlet` 500 are all fixed and regression-tested.)

### Fixed 2026-09-23 — second-save 500 (form step 2+)

**Symptom:** the citizen profile form 500s on any save that *updates*
existing answers (i.e. every "Save & Continue" after the first section, which
is where the employment-status step appears).

**Root cause:** `FormAnswer.updated_at` is server-generated (`onupdate`). The
commit-13 batched save path no longer re-fetches the submission after the
flush, so the ORM expires the rows' server defaults; response serialization
(`_to_response`) then reads `updated_at` synchronously inside the async
session → `sqlalchemy.exc.MissingGreenlet` → 500.

**Fix:** `FormAnswer.__mapper_args__ = {"eager_defaults": True}
(backend/app/models/submission.py)` — the flush fetches server-generated
columns via Postgres `RETURNING`, so nothing expires. Verified by reverting:
`test_12_update_answer_overwrites_no_duplicates` fails with the same 500
without the flag and passes with it. Live API E2E across all employment
branches (student / self-employed / unemployed / employed+farmer /
retired+PwD / branch switch / required-enforcement / type-validation /
ownership): 214 checks passed, 0 failed.

## 11. Historical architecture notes

The original Phase 3A audit file is not present in this repository. Its durable
design principles are retained here: preserve source evidence, keep canonical
scheme metadata curated, trace rules to evidence, and keep the eligibility
engine deterministic.

## 12. Source ingestion and recommendation capabilities

The original Phase 3B–3F specification is not present in this repository and
is not an active roadmap. Current code includes:

- **3B — ingestion:** source registry, scheduled/manual fetch, raw snapshots,
  content extraction plumbing. No rule changes without review.
- **3B foundation now implemented:** migration `0011_source_resource_foundation`
  adds source-resource identities, per-resource ingestion-item tracking, and
  nullable fetch-evidence fields. Admin APIs and screens now support curated
  scheme/rule/document management, scheme-to-source-document links, and
  provenance review. This is curation and schema groundwork, not a complete
  live-ingestion pipeline; focused backend validation is still pending.
- **3B (chunk 1 hardening) now implemented:** admin audit foundation
  (`0012_admin_audit_log`), admin role safeguards with self-demotion and
  last-admin protection, source URL validation, duplicate source
  conflicts returning a clean 409, scheme verification lifecycle
  protection, and safe admin error messages. The frontend Users screen
  confirms grant/revoke with a dialog and disables self-revocation. No
  audit-log read UI yet — that and candidate-rule review belong to later
  chunks.
- **3B–3D (integrated pipeline) now implemented:** SSRF-hardened manual source
  ingestion (`0019_raw_url_and_pdf_storage`), structured HTML/PDF/OCR extraction
  (`0020_extraction_evidence`), multilingual language detection & translation
  provenance (`0021_language_metadata`), scheme metadata & document candidate
  extraction (`0022_metadata_candidates`), evidence-grounded AST rule extraction
  (`0023_rule_candidate_ast`), unified scheme candidate review bundles
  (`0024_scheme_candidate_linking`), and coordinated immutable scheme
  publication/rollback versions (`0025_scheme_publication_versions`).
- **Rule evaluation:** deterministic eligibility evaluation with explainable
  outcomes, including insufficient-information status where inputs are missing.
- **3F — recommendation intelligence:** ranking/explanation layer, separate
  from eligibility. Deterministic rule-match scoring, recommendation ranking,
  gap analysis, alternative-scheme suggestions, what-if simulation, and
  read-only profile auditing are now implemented. These features do not alter
  stored eligibility outcomes; simulation is in-memory, and ranking remains a
  presentation layer.

Automated/scheduled background crawling and live external government portal
submission are not implemented. Source ingestion is a manual, admin-reviewed
workflow. Tri-state eligibility outcomes and recommendation insights exist in
the implementation; do not describe them as absent.

## 13. Working from the current baseline

This section replaces the former Phase 3B-only instruction, which referred to
an absent specification and was stale. Select the next task from current user
requirements, inspect the relevant implementation, and update this status
record when a durable capability or limitation changes. Checkpoint sections
below are historical records, not a current task queue.

## 14. API surface (current)

- `/health`
- `/api/v1/citizens/` — create/get/update citizen + sub-profiles
- `/api/v1/forms/GENERAL_CITIZEN_PROFILE` — active form hierarchy
- `/api/v1/forms/submissions/` — create/update/complete submissions
- `/api/v1/forms/submissions/{id}/normalize` — profile normalization
- `/api/v1/eligibility/{citizen_id}/evaluate` — evaluate all active schemes,
  batch-persist assessments
- `/api/v1/eligibility/simulate/{citizen_id}` — in-memory what-if evaluation;
  does not persist profile or assessment changes
- `/api/v1/citizens/audit/{citizen_id}` — read-only profile audit
- `/api/v1/schemes/` — scheme catalogue and documents
- `/api/v1/recommendations/{citizen_id}` — ranked recommendations with
  explanations, gap analysis, and alternative scheme suggestions
- `/api/v1/admin/*` — protected admin dashboard, scheme/rule/document
  management, source-resource CRUD, provenance links, and review controls

## 15. Migrations

Chain: `0001` (V1 core) → `0002` (V1 indexes/refinements) → `0003` (Phase 1/V2
foundation) → `0004_auth_user_and_ownership` → `0005` (citizen profile types) →
`0006_domain_documents` → `0007_oauth_and_linking` → `0008_education_records`
→ `0009_location_address_fields` → `0010_citizen_timestamps` →
`0011_source_resource_foundation` → `0012_admin_audit_log` →
`0013_scheme_rule_candidate` → `0014_scheme_rule_version` →
`0015_citizen_document_storage` → `0016_document_ocr_fields` →
`0017_rag_document_chunks` → `0018_foreign_key_indexes` →
`0019_raw_url_and_pdf_storage` → `0020_extraction_evidence` →
`0021_language_metadata` → `0022_metadata_candidates` →
`0023_rule_candidate_ast` → `0024_scheme_candidate_linking` →
`0025_scheme_publication_versions` → `0026_doc_extraction_comparison` →
`0027_fact_provenance` → `0028_security_rls_policies`. Future schema changes
require new additive Alembic migrations with working `upgrade()` and
`downgrade()` functions.

---
## 16. CHECKPOINT — CHUNK 2: EXISTING ADMIN FEATURES HARDENING & LIST UX

> Historical checkpoint from 2026-10-20. Its implementation status, test
> results, and deferred-work lists describe that checkpoint, not the current
> checkout. See §§9–15 for current notes.

**Date:** 2026-10-20 · **Branch:** `feat/admin-ingestion` · **Status:** implemented and verified on the local checkout (nothing committed).

Chunk 2 made the *existing* Admin Panel reliable before new modules land: server-side
pagination, search, filtering and sorting on every admin list, corrected dashboard metrics,
consistent list UX, and safer destructive/error handling. Chunk 1 behavior (audit logging,
role safeguards, self-demotion / last-admin protection, source URL validation + duplicate 409,
verification lifecycle guards, safe admin errors) is unchanged — no Chunk 1 test was removed,
relaxed or bypassed.

## 16.1 Backend

- **`backend/app/utils/query_helpers.py` (new):** `ilike_pattern()` — trims the term, returns
  `""` for empty input (meaning "no filter"), and escapes `\`, `%`, `_` so a search is always a
  literal substring match, never a wildcard pattern. SQLAlchemy still binds every parameter.
- **`backend/app/api/v1/admin.py`:**
  - Shared paging: `DEFAULT_PAGE_SIZE = 25`, `MAX_PAGE_SIZE = 100`, `_resolve_paging()`
    (page ≥ 1; 1 ≤ page_size ≤ 100 — values outside that range get a clean 400),
    `_total_pages()`, and `_resolve_order()` which only accepts keys from an explicit
    per-endpoint column map, so a query parameter can never name a column directly.
  - Uniform envelope `Paged {items,total,page,page_size,total_pages}`.
  - `GET /admin/users` — paged; `search` (email, trimmed, ILIKE); `role` filter validated
    against `KNOWN_ROLES`; `sort_by` ∈ {`created_at`,`email`} + `sort_order` ∈ {asc,desc}.
    Roles and linked citizen are loaded in batched queries (no per-user N+1).
  - `GET /admin/schemes` — paged via `SchemeAdminService.list_paged`; `search` (name /
    department / category); `status`, `category`, `verified` (true/false) filters;
    `sort_by` ∈ {`name`,`status`,`updated`,`verified`}; rule and document counts come from two
    grouped queries restricted to the page's ids.
  - `GET /admin/submissions` — paged, read-only; `status` filter validated against the four
    submission statuses; `search` over citizen name; `sort_by` ∈
    {`updated_at`,`started_at`,`completed_at`,`status`}.
  - `GET /admin/sources` — previously unbounded, now paged; `search` over source name and
    base_url; `status` filter validated against ACTIVE/INACTIVE/RETIRED; `sort_by` ∈
    {`name`,`created_at`,`status`}; document counts and last-run state are one grouped query
    and one window query over the page's ids.
  - `GET /admin/stats` — now returns only metrics backed by stored columns: headline counts,
    `schemes {total, active, inactive, verified, unverified, active_without_rules}` (one
    grouped status query plus two counts), `recent_registrations`, and `recent_activity` from
    the Chunk 1 audit log. There is no state/category breakdown because the model has no such
    dimension. Failures log server-side and return a generic 500.
  - `GET /admin/ingestion-runs` returns the same `Paged` envelope.
- **`backend/app/services/scheme_admin_service.py`:** `list_paged()` composes the catalogue
  query with `and_(*clauses)`, a whitelisted `SORT_FIELDS` map, a stable tiebreaker
  (`scheme_name`), and per-page aggregate counts.

## 16.2 Frontend

- **`frontend/src/components/admin/AdminListTable.jsx` (new):** one shared table for every
  admin list — sortable whitelisted headers (`aria-sort`), distinct loading / empty / error
  states, and the shared pager (`AdminPagination`: first / previous / next / last, current
  page, `Showing X–Y of N`, rows-per-page 25/50/100).
- **`frontend/src/components/admin/useAdminList.js` (new):** shared list state machine —
  page, page size, 300 ms debounced trimmed search, filters, sort toggling, reload — that
  always resets to page 1 when search/filter/sort/paging changes and passes `ALL` as "no
  filter" instead of sending it to the API.
- **`pages/admin/AdminUsersPage.jsx`:** paged table, email search, role filter, sortable
  email/created columns, `(you)` marker plus disabled self-revocation, confirmation dialogs
  for grant/revoke, backend denial (409 last-admin / self-demotion) shown verbatim in an
  alert with the dialog kept open, error state with retry.
- **`pages/admin/AdminSchemesPage.jsx`:** paged table with department, category, status,
  verified (or `unverified`), rule count, document count and updated date; server-side search,
  status/category/verification filters, sortable scheme/status/verified/updated; archive and
  restore moved to action-specific confirmations at page level (row-level `SchemeRow` card
  list removed; create form untouched).
- **`pages/admin/AdminSubmissionsPage.jsx`:** paged read-only table with status filter, citizen
  name search, sortable status/updated columns, and the existing answers panel opened per row
  (still read-only).
- **`pages/admin/AdminSourcesPage.jsx`:** paged table with type, status, document count, last
  fetch outcome and registered date; search, status filter, sortable name/status/registered;
  the existing manage panel (fetch now, runs, edit) is preserved and Chunk 1 URL validation /
  duplicate-source 409 messages surface verbatim.
- **`pages/admin/AdminOverviewPage.jsx`:** the misleading "Schemes by state" heading is gone.
  The catalogue card section is labelled "Scheme catalogue" and shows active, inactive,
  verified, unverified and active-without-rules counts straight from `/admin/stats`, plus
  recent registrations and recent admin activity, with empty states for each and a retry-able
  error state.

## 16.3 Tests run — results

| Suite | Result |
|---|---|
| `tests/test_admin_lists.py` (new, 11 tests) | pass — paged envelope shape, DB-level slicing, trimmed/case-insensitive search, literal wildcard handling, invalid page/page_size (400) and non-integer page_size (422), sort whitelisting, role/category/status/verified filters, empty results, response never leaks internals |
| `tests/test_admin_audit.py` | pass (batch 1) |
| `tests/test_scheme_admin.py` | pass — 1 failure inside a 3-file batch was an "Event loop is closed" RuntimeError; re-ran solo → pass |
| `tests/test_resource_crud.py` | pass — same batch/paired-run loop error; passed solo twice |
| `tests/test_document_admin.py`, `tests/test_auth_system.py` | 22 passed (batch 2) |
| `tests/test_rule_admin.py` | pass (batch 3) |
| `tests/test_identity_workflow.py` | 17 passed |
| frontend `vitest run src/pages/admin` | 69 passed (6 files) |
| frontend full `vitest run` | 134 passed (17 files) |
| `npm run build` | success, no errors |

Failure classification (no assertion was weakened to get here):
- **Environmental, event loop:** mixing several DB-backed suites in one pytest process closes
  the asyncio loop between files ("RuntimeError: Event loop is closed" in
  `test_resource_crud::test_resource_crud_over_http` and
  `test_scheme_admin::test_admin_endpoints_reject_non_admin`). Both pass when run per-file or
  solo. Run suites one file at a time until fixtures get an explicit loop scope.
- **Environmental, shared database:** `test_identity_workflow.py::TestReportedBugRegression::
  test_no_second_citizen_created_by_form_flow` compared *global* `COUNT(*) FROM
  tbl_citizen_master` before and after the flow. On the shared Supabase project the count moved
  on its own while no local process was running (observed 280 → 281 → 283 over 90 s; one run
  saw 285 → 280, a net *decrease* that the flow under test cannot cause), so the +1 assertion
  could not hold. The test now counts only citizens tagged with the run's unique `TAG` prefix,
  keeping the same `after == before + 1` assertion while removing the race. All 17 identity
  tests pass afterwards.

## 16.4 API changes (admin-only)

`GET /admin/users`, `GET /admin/schemes`, `GET /admin/submissions`, `GET /admin/sources` and
`GET /admin/ingestion-runs` now return `{items,total,page,page_size,total_pages}` instead of a
bare array, and accept `page`, `page_size`, `search`, `sort_by`, `sort_order` plus the filters
listed in §16.1. All existing frontend callers were updated in the same change; no citizen-facing
endpoint was touched. `GET /admin/stats` gained `schemes.*` and `recent_activity` keys (its
`counts` object is unchanged) and no longer implies a state dimension.

## 16.5 Migrations

None. No schema change was needed: every filter/search/sort uses existing columns. No index was
added because no measured query required one; the per-page aggregate queries are already
restricted to the page's ids.

## 16.6 Known limitations / deferred

- Submissions search covers citizen name only (the model has no other consistently searchable
  safe field); ids are visible in the table but not searchable.
- Schemes have no state/country column, so no state filter exists and the dashboard no longer
  pretends there is one.
- Rules and required documents stay scoped to a single scheme (bounded per scheme), so they were
  given loading/empty/error/list UX only, not pagination.
- Users search covers email only; linked-citizen identifiers are displayed but not searchable.
- Ingestion scheduling/retry/cancel, candidate rules, publishing/immutable versions, form admin,
  citizen admin, application admin, analytics, health, resource admin UI, bulk operations,
  exports and notifications remain Chunk 3+ work.
## 17. CHECKPOINT — CHUNK 3: SOURCE, RESOURCE & INGESTION MANAGEMENT FOUNDATION

### 17.1 What changed

**Ingestion is now item-based and run-scoped.** `services/ingestion_service.py` creates one
`tbl_scheme_ingestion_item` per ACTIVE resource of the source (falling back to a single
resource-less item for the legacy one-URL workflow when a source has no ACTIVE resources).
Each item records status (`SUCCEEDED` / `FAILED` / `SKIPPED` / `PENDING` / `RUNNING`), HTTP
status, error detail, start/finish time and the snapshot it produced. A resource whose
`fetch_method` is not `HTTP_GET` is recorded as `SKIPPED` with an explanation instead of being
silently ignored or fetched incorrectly. Retired/inactive resources are never fetched.

**Run scoping is derived, not duplicated.** A snapshot belongs to a run through the item that
references it (`tbl_scheme_ingestion_item.source_document_id`). Run detail, run items, run
snapshots and run content all start from `ingestion_run_id == {run}` and join outward. This
fixes the pre-Chunk-3 behaviour where `GET /admin/ingestion-runs/{id}` listed every document of
the *source*, mixing snapshots from earlier and later runs. The mandatory regression test creates
Run A and Run B on one source and asserts neither sees the other's items or snapshots.

**Fetch evidence is persisted and surfaced.** Successfully fetched snapshots store
`http_status`, `final_url`, `content_type` and `content_length` (columns that already existed in
migration 0008); failed items keep the observed HTTP status where one was received. Run counters
are written at execution time and re-derived per page from items:
`records_discovered` (targets attempted), `records_created` (snapshots), `records_failed`, plus
item counts by status and `snapshot_count`. A run is `FAILED` only when it produced no snapshot
at all; partial failures complete with an `error_summary` naming the failures.

**Resources have an Admin UI and a real list contract.** The registry list is now server-paged
with search (name/URL), source filter, status filter and whitelisted sort; creation is available
globally and per source; detail exposes parent source, snapshot count, run count and last fetch;
retirement is a separate audited action (idempotent — retiring twice writes one `RESOURCE_RETIRED`
row). Physical deletion is still not exposed because items/snapshots reference resources.

**Sources gained a detail view.** `GET /admin/sources/{id}` returns counts plus last run/success/
failure; the list additionally returns `updated_at`, `resource_count`, `last_success_at` and
`last_failed_at`. The detail page edits metadata (Chunk 1 URL validation and duplicate-name 409
preserved), triggers manual fetch, and pages resources, runs and snapshots.

**Snapshots are browsable without UUID paste.** `GET /admin/sources/{id}/snapshots` and
`GET /admin/resources/{id}/snapshots` return paged rows with resource name, producing run
id/status, HTTP evidence, processing status and hash. `GET /admin/snapshots/{id}` returns metadata
and content-variant *metadata* (character counts via SQL `length()`), and
`GET /admin/snapshots/{id}/content` returns raw text only when explicitly requested. No request
headers, cookies, tokens or credentials are stored or returned.

### 17.2 API changes (admin-only)

New:
- `GET /admin/sources/{source_id}`
- `GET /admin/sources/{source_id}/snapshots`
- `POST /admin/resources` (body includes `source_id`)
- `POST /admin/resources/{resource_id}/retire`
- `GET /admin/resources/{resource_id}/snapshots`
- `GET /admin/ingestion-runs/{run_id}/items`
- `GET /admin/snapshots/{source_document_id}`
- `GET /admin/snapshots/{source_document_id}/content`

Modified:
- `GET /admin/sources`: adds `updated_at`, `resource_count`, `last_success_at`, `last_failed_at`.
- `GET /admin/resources`: bare array → `{items,total,page,page_size,total_pages}` with `search`,
  `source_id`, `status`, `sort_by`, `sort_order`; unknown `source_id` → 404.
- `GET /admin/resources/{id}`: adds `source_name`, `snapshot_count`, `run_count`,
  `last_snapshot_at`.
- `GET /admin/ingestion-runs`: adds `search` (source name), `sort_by`/`sort_order`, duration and
  item counters; unknown `source_id` → 404.
- `GET /admin/ingestion-runs/{id}`: now run-scoped for `documents`/`contents`; adds counters,
  duration, `records_updated`; content payload no longer embeds raw text.
- `POST /admin/sources/{id}/fetch`: attempts every ACTIVE resource, returns `records_discovered`
  and `records_failed`, and no longer requires a base_url when ACTIVE resources exist.
- `PATCH /admin/sources/{id}`: status transitions audit as `SOURCE_ACTIVATED` /
  `SOURCE_DEACTIVATED`; other edits remain `SOURCE_UPDATED`.

All routes remain under the router-level `require_admin` dependency (tested: 401 without a token,
403 for a signed-in non-admin).

### 17.3 Frontend

- `pages/admin/AdminSourcesPage.jsx`: list now shows resources/snapshots/last-success/last-failure
  and links to the new detail page; inline manage panel removed.
- `pages/admin/AdminSourceDetailPage.jsx` (new): metadata + edit, fetch-now, and paged
  Resources / Ingestion runs / Snapshots tabs. Add-resource form stays inline.
- `pages/admin/AdminResourcesPage.jsx` (new): paged registry, search, source/status filters,
  global create, confirmation-based retire.
- `pages/admin/AdminResourceDetailPage.jsx` (new): metadata, parent source, edit, retire,
  paged snapshot history.
- `pages/admin/AdminIngestionRunsPage.jsx` (new): paged run history with source/status filters,
  duration and success/failure/skip counters.
- `pages/admin/AdminIngestionRunDetailPage.jsx` (new): header, counters, paged items with
  resource search/status filter/sort, run-scoped snapshot table, honest empty state for runs that
  predate item tracking.
- `pages/admin/AdminSnapshotPage.jsx` (new): source → resource → run → snapshot provenance,
  safe fetch evidence, hash, content variants, on-demand raw text.
- `components/admin/ingestionVocabulary.jsx` (new): shared status vocabularies/styles and
  duration/date/id formatting.
- `App.jsx` / `AdminLayout.jsx`: routes `/admin/sources/:id`, `/admin/resources`,
  `/admin/resources/:id`, `/admin/ingestion-runs`, `/admin/ingestion-runs/:id`,
  `/admin/snapshots/:id`; nav adds Resources and Ingestion.
- All new lists use the Chunk 2 `AdminListTable` + `useAdminList` (server-side paging, loading/
  empty/error states, whitelisted sorting) and `ConfirmDialog` for retirement.
### 17.4 Migrations

**None.** The existing schema already had everything needed: `tbl_scheme_ingestion_item`
(run, resource, status, HTTP status, error, timings, snapshot FK), migration 0008's snapshot
evidence columns (`resource_id`, `http_status`, `final_url`, `content_type`, `content_length`,
`error_detail`) and the item index on `ingestion_run_id`. Run scoping is a join through existing
FKs rather than a new `ingestion_run_id` column on snapshots, so no duplicate storage or
historical-migration rewrite was introduced. No new index was added because the scoped queries
use `tbl_scheme_ingestion_item.ingestion_run_id` (already indexed) and
`tbl_scheme_source_document.resource_id` (already indexed).

### 17.5 Tests

- `tests/test_ingestion_admin.py` (new): run-scoped items and snapshots (both directions), item
  pagination/status filter/search/sort validation, missing-run 404s, source detail counts +
  snapshot paging, resource paged list/search/filter/sort/validation, global create + duplicate
  409 + retire + idempotency + audit actions, resource/snapshot browsing, snapshot metadata +
  on-demand content with a credential-key guard, manual fetch with a patched `fetch_url`
  (SUCCEEDED/FAILED/SKIPPED items, evidence, counters, `SOURCE_FETCHED` audit), inactive-source
  rejection, and 401/403 authorization for every new endpoint.
- `tests/test_resource_crud.py` updated for the intentional list-envelope change (same scoping
  and 404 assertions retained).
- Frontend test files added: `AdminSourceDetailPage`, `AdminResourcesPage`,
  `AdminResourceDetailPage`, `AdminIngestionRunsPage`, `AdminIngestionRunDetailPage`,
  `AdminSnapshotPage`. `AdminSourcesPage` tests now wrap the page in `MemoryRouter` because rows
  link to the detail page.
- Regression: all backend suites listed in §16.3 plus the new file, and the full frontend suite /
  production build (counts recorded in §17.6).

### 17.6 Verification recorded at this checkpoint

| Check | Result |
|---|---|
| `tests/test_ingestion_admin.py` | 11 passed |
| `tests/test_admin_lists.py` | 11 passed |
| `tests/test_admin_audit.py` | passed (per-file) |
| `tests/test_resource_crud.py` | passed (per-file) |
| `tests/test_scheme_admin.py`, `test_document_admin.py`, `test_auth_system.py`, `test_rule_admin.py`, `test_identity_workflow.py` | passed (per-file, see §16.3 for the known shared-DB / event-loop environmental notes) |
| frontend `vitest run src/pages/admin` | 96 passed |
| frontend full `vitest run` | 161 passed (23 files) |
| `npm run build` | success |

### 17.7 Known limitations

- Runs created before Chunk 3 have no items, so their snapshots cannot be attributed to a run;
  the run detail page states this explicitly instead of guessing.
- Snapshot content extraction (`PROCESSED`/`EXTRACTED_TEXT`) is still later-phase work; stored
  content remains the verbatim `RAW` variant with `processing_status=PENDING`.
- A run whose items are all `SKIPPED` is `FAILED` (no snapshot produced); the UI shows the skip
  reasons per item.
- The manual fetch runs synchronously in the request; large resource sets make the request
  proportionally longer. There is no background worker, scheduling, retry or cancel by design.

### 17.8 Still deferred

Scheduling/cron/background jobs, retry orchestration, cancel-running-run, candidate-rule
extraction and review queue, scheme versioning/publishing, provenance redesign (evidence
confidence, citation verification, page/section workflow), dynamic form administration, citizen
administration, analytics, notifications, system health, bulk operations and exports.

## 18. Chunk 4 — Security + Integrity Hotfix (Checkpoint)

Implemented and verified the three P0 integrity/security fixes identified in the architecture audit:

### 18.1 Fix 1: Anonymous citizen-data access blocked
- `app/api/v1/deps.py`: Updated `require_same_citizen()` to immediately reject unauthenticated requests (`user is None`) with `401 Unauthorized` (`detail="Not authenticated"`).
- `app/api/v1/citizens.py`: Reordered `get_citizen()` to execute `require_same_citizen()` prior to querying the database, ensuring unauthenticated callers cannot trigger citizen-resource lookups.
- Audited all callers across `citizens.py`, `documents.py`, `forms.py`, `eligibility.py`, and `recommendations.py`. Authenticated access to own profile succeeds (200), authenticated cross-citizen access remains 403 Forbidden (`"You can only access your own citizen profile"`), and admin role bypasses the guard.

### 18.2 Fix 2: Cross-source provenance fallback eliminated
- `app/services/rule_provenance_service.py`: Removed the unsafe `any_doc` cross-source query in `latest_document_for_scheme()`. Only snapshot documents explicitly linked to the scheme (`SchemeSourceDocument.scheme_id == scheme_id`) are returned. If no linked document exists, `None` is returned.
- `app/services/rule_provenance_service.py`: In `link_rule()`, added explicit verification that `source_document.scheme_id == rule.scheme_id`. Attempting to link a rule to an unrelated scheme's document raises `ProvenanceError("Source document is not linked to this scheme")` (HTTP 400).
- `app/api/v1/admin.py`: `admin_latest_document_sentences()` returns a clean 404 (`"No snapshot document linked to this scheme. Link a source document first."`) when a scheme has no linked evidence, safely handled by the admin frontend citation picker without crashes.

### 18.3 Fix 3: Frozen / historical form immutability enforced
- `app/api/v1/admin.py`: In `admin_update_form_question()`, joined `FormSection` and `FormDefinition` to evaluate the parent form's lifecycle state.
- Question mutations via `PATCH /admin/forms/questions/{question_id}` are rejected with HTTP 400 Bad Request if the parent form is in `RETIRED` status, `ACTIVE` status (published), or is a historical version (`version < max(version)` for the form code).
- Mutations remain permitted only on mutable forms (`status == "DRAFT"`), and successful modifications record a `FORM_QUESTION_UPDATED` admin audit log entry.
- Verified that no alternative question creation, question deletion, or option mutation endpoints exist to bypass this check.

### 18.4 Migrations
**None.** Implemented entirely using existing schema models and relationships (`tbl_user_account`, `tbl_citizen_master`, `tbl_scheme_source_document.scheme_id`, and `tbl_form_definition.status`/`version`).

### 18.5 Tests
- `tests/test_chunk4_security_hotfix.py` (new): 18 comprehensive regression tests covering all 3 P0 fixes (anonymous 401s across endpoints, own vs cross-citizen ownership, admin bypass, explicit provenance vs fallback, citation link rejection, and form immutability on draft, retired, active, and historical forms). All 18 passed.
- `tests/test_auth_system.py`: 10 passed.
- `tests/test_admin_audit.py`: 14 passed.
- Frontend test suite (`vitest run`): 164 passed across 24 test files.
- Frontend production build (`npm run build`): completed successfully.

### 18.6 Known limitations
- Form authoring workflow remains backend-only until the Form Admin UI chunk is scheduled; currently questions on `DRAFT` forms can be patched via API, while published/historical forms are securely locked.

## 19. Chunk 5 — Admin Audit Log Explorer (Checkpoint)

Implemented and verified the Admin Audit Log Explorer on top of the existing append-only audit trail infrastructure:

### 19.1 Backend Capabilities
- `GET /api/v1/admin/audit-logs`: Paged list endpoint returning uniform envelope (`items`, `total`, `page`, `page_size`, `total_pages`).
  - Server-side pagination with integer bounds and max page size cap (100).
  - Server-side filtering across action, entity type, entity ID, actor email, outcome (`SUCCESS`, `FAILED`, `DENIED`), and date ranges (`from_date`/`date_from`, `to_date`/`date_to`).
  - Server-side search across action, entity type, actor email, entity UUID, and context text.
  - Whitelisted server-side sorting (`created_at`, `action`, `entity_type`, `actor_email`, `outcome`) defaulting to newest first (`created_at desc`). Arbitrary column names rejected with clean 400s.
- `GET /api/v1/admin/audit-logs/{audit_id}`: Dedicated detail endpoint returning full audit event metadata, context, and before/after states. Unknown IDs return a clean 404.
- Security & Sanitization: Response-layer recursive masking of sensitive credential, token, and secret fields (e.g. `password`, `token`, `secret`, `api_key`, `credential`) as `"[REDACTED]"`.
- Strict RBAC: Router-level `require_admin` dependency enforces 401 for anonymous callers and 403 for authenticated non-admin users.
- Append-Only Invariant: The audit API is strictly read-only; no POST, PUT, PATCH, or DELETE mutation routes exist on audit logs (all return 405/404).

### 19.2 Frontend Audit Explorer
- Route `/admin/audit` wired in `App.jsx` and added to `AdminLayout.jsx` navigation bar (`Audit Logs` with `ClipboardList` icon).
- `pages/admin/AdminAuditPage.jsx` (new): Built using existing design tokens, `useAdminList`, and `AdminListTable`. Compact overview columns: Time, Actor, Action (with styled badge), Entity Type, Entity ID (shortened with copy and direct links to target admin pages), Outcome, and Details action.
- Filter UI: Search input, action dropdown, entity type dropdown, outcome dropdown, date range selectors, reset filters button, and refresh button.
- Detail Modal: Clean overlay dialog displaying full event metadata, context/denial metadata, and readable side-by-side Before/After state comparison (or honest empty state for non-mutation events).
- Dashboard Integration: Updated `AdminOverviewPage.jsx` Recent Admin Activity section to provide a direct navigation link to `/admin/audit`.

### 19.3 Migrations
**None.** The existing `tbl_admin_audit_log` schema already includes all necessary columns and indexes (`ix_audit_actor`, `ix_audit_action`, `ix_audit_entity`, `ix_audit_created`).

### 19.4 Tests & Verification
- `tests/test_admin_audit_explorer.py` (new): 20 focused tests covering 401/403/200 authentication, pagination, search, filters, whitelisted sorting, detail retrieval, 404 handling, sensitive data sanitization, and append-only isolation. All 20 passed.
- `tests/test_chunk4_security_hotfix.py`: All 18 regression tests passed.
- `tests/test_admin_audit.py`: All 14 tests passed.
- Frontend test suite (`vitest run`): All 173 tests passed across 25 test files (including new `AdminAuditPage.test.jsx`).
- Frontend production build (`npm run build`): Completed successfully.

### 19.5 Known Limitations
- Audit logs capture administrative events only; citizen assessment computations remain separate in `tbl_eligibility_assessment` with per-rule evaluation details as designed.
- Target entity links in the detail modal navigate to existing admin screens (schemes, sources, resources, ingestion runs, snapshots, users); entity types without standalone detail screens (e.g. rules, documents, questions) display their entity ID without dead links.

---
## 20. Checkpoint — Integrated Documents, Security/RLS, Offline i18n & End-to-End Verification

**Date:** 2026-12-11 · **Branch:** `main` · **Status:** Integrated and verified.

### 20.1 Integrated Features
- **Merged `origin/feat/integrated-documents` (`687e2b5`) & `origin/main` (`f51c8c6`):**
  - SSRF-hardened manual source ingestion, PDF snapshot storage, structured HTML/PDF/OCR extraction (`document_extraction_service.py` for scheme sources; `citizen_document_extraction_service.py` for citizen documents), multilingual NLP & translation provenance, metadata/AST rule candidate extraction, unified candidate review bundles, coordinated scheme publishing/rollback (`tbl_scheme_publication_version`), admin fact verification, DB/Redis/async offload performance hardening, and frontend route lazy-loading + `AuthContext`.
- **Security & Cryptography (`0028_security_rls_policies`):**
  - `app/auth/crypto.py`: AES-256-GCM binary document envelope encryption with citizen AAD binding, encrypted ORM field types (`EncryptedText`, `EncryptedSensitiveJSONB`), UIDAI Aadhaar masking (`XXXX XXXX <last4>`), and `redact_pii_for_llm` scrubbing before external LLM/RAG calls.
  - HttpOnly `vidyasetu_session` cookie authentication (`withCredentials: true`), auth rate limiting (`enforce_auth_rate_limit`), `DB_SSL_REQUIRE_REMOTE`, and non-secret `vidyasetu.session_active` session marker so page refreshes re-hydrate via `/auth/me` without storing bearer tokens in `localStorage`.
  - PostgreSQL Row-Level Security (`0028_security_rls_policies`) enabled across user, citizen, document, fact, submission, assessment, and audit tables.
- **Multilingual & OCR/RAG:**
  - `GeminiGroqTranslationProvider` (`llm_free`) alongside `IndicTrans2IndicToEnglishProvider`, plus lazy static locale bundles (`frontend/src/i18n/locales/*.json`) with `staticBundleReady` gating in `useTranslatedData.js`.
  - In-memory RAG `/chat/upload` OCR processing with PII redaction and Maharashtra marksheet/income table extraction improvements in `citizen_document_extraction_service.py`.

### 20.2 Verification Results
- **Database Migrations:** Linear Alembic chain `0001 -> ... -> 0028_security_rls_policies (head)` verified and applied to the configured Supabase database.
- **Frontend Tests & Build:** `npx vitest run` passed **40/40 test files (307/307 tests)**; `npm run build` (`vite build`) succeeded cleanly.
- **Backend Unit/Service Suites:** 19 non-conftest/unit suites passed **297/297 tests** (full `conftest.py` DB-isolated suite requires `TEST_DATABASE_URL` pointing to a dedicated local test PostgreSQL DB).

## 21. Single-Role Accounts & Admin Access Requests (Implementation Checkpoint)

**Date:** 2026-12-11 Â· **Status:** Code implemented; migration not yet applied to the configured database.

- Citizen email/password and OAuth registration continue to create `CITIZEN` accounts.
- `/auth/admin-access-requests` creates a role-less account (or verifies an existing password account) and records a pending request. Accounts with no role cannot sign in until an administrator approves access.
- Admins can review pending requests under Admin â†’ Users. Approval replaces any `CITIZEN` membership with `ADMIN`; rejection is audited and leaves an existing citizen account's role unchanged. Request decisions are written to the append-only admin audit log.
- `GET /auth/me` now returns the authoritative current roles. Role updates revoke the target's existing sessions so stale role state cannot persist in the browser.
- Administrator accounts are redirected into the admin console; citizen navigation/profile routes are hidden or blocked, and admin users are denied citizen-owned API resources. `/admin/users/{id}/roles` rejects multiple roles.
- Additive migration `0029_single_account_roles` removes `CITIZEN` role memberships from existing `ADMIN` accounts (including `kumbharetanmay80@gmail.com`) while preserving their citizen profile rows, creates the admin access request table, and enables RLS.
- Frontend production build succeeded; four focused frontend test files passed **27/27 tests**. Python source/migration compile check passed. Backend pytest could not collect because the local backend virtual environment is absent and the system Python lacks project dependencies (`pgvector`, `passlib`).
- Apply migration `0029_single_account_roles` when deploying these changes; until then, the request table and one-role migration cleanup are not active in the database.
