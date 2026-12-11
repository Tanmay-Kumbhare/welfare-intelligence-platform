# VidyaSetu — Historical Admin Panel Audit

> **Historical snapshot, not current ground truth.** Audited on 2026-10-19
> against branch `feat/admin-ingestion` at `9dbd2cf`. Later work added source
> ingestion/review, candidate extraction and publishing workflows. Statements
> below such as “not implemented” and its roadmap describe only that audit date.
> For the current baseline, inspect `backend/app/api/v1/admin.py`, the admin
> frontend, and [PROJECT_STATE.md](PROJECT_STATE.md).

**Audited:** 2026-10-19 · **Branch:** `feat/admin-ingestion` · **HEAD:** `9dbd2cf` (docs: document source registry and ingestion foundation)
**Scope:** read-only inspection of the admin panel as it exists in code, plus one read-only SQL count against the dev database.
**Nothing was modified.** `git status` after the audit was identical to before it.

> This document is the evidence base for gap analysis. Every claim cites a file or a live query.
> Where something could not be established, it is marked **NOT VERIFIED** rather than guessed.

**How this maps to the 8 follow-up questions**

| Question | Answered in |
|---|---|
| 1. What the Admin Panel has currently | §2, §3, §14 |
| 2. What a proper VidyaSetu admin should have | §12, §13, §15 |
| 3. What is missing | §13 |
| 4. Backend capability exists but UI doesn't expose it | §6B, §12 |
| 5. UI exists but is incomplete | §3 (limitations), §13 "Partially implemented" |
| 6. Critical vs optional gaps | §11, §13 (severity noted per item) |
| 7. Final recommended Admin Panel structure | §15 |
| 8. Implementation roadmap | §15 (priority order) |

---

## 1. Executive Summary

**What the Admin Panel is today:** a six-route React console over one FastAPI router (`/api/v1/admin/*`, **53 endpoints**, all behind a router-level `require_admin` dependency), backed by the V1/Phase-1 tables plus migration `0011`. It is a **curation and monitoring console**, not an ingestion platform.

**Genuinely complete workflows (UI + API + DB + tests):**

| Workflow | Verdict |
|---|---|
| Scheme catalogue CRUD (create, edit metadata, archive/restore, guarded hard delete) | COMPLETE |
| Eligibility rule-group + rule CRUD with frozen vocabularies, AND/OR combining operator, provenance-protected deletes | COMPLETE |
| Required-document requirement CRUD per scheme | COMPLETE |
| Rule → source-sentence citation (link + verify; unlink is backend-only) | PARTIAL |
| Scheme verification (dated, future-date-refused, deliberately separate from metadata save) | COMPLETE |
| Scheme ↔ fetched-snapshot association (link/unlink by UUID) | COMPLETE (UUID-paste UX) |
| Source registry CRUD + manual one-URL fetch + run history/snapshot viewer | COMPLETE (single-URL, synchronous) |
| Submissions monitoring (list + answers) | READ-ONLY — complete as read-only |
| User accounts + ADMIN role grant/revoke | COMPLETE (no safeguards) |
| Overview dashboard | COMPLETE but thin (5 counts, 3 derived cards, 5 recent signups; no charts) |

**Not in the panel at all:** citizen/profile browsing, admin audit log, approval/rejection queue, candidate-rule extraction, publish/versioning, dynamic-form management, Phase 3B resource management, analytics, search/pagination/sorting on any list, export, notifications, system health, configuration.

**Backend exists but no UI (14 of 53 endpoints):** resources CRUD (4), citizen verification (1), form-question config (1), cache inspect/clear (2), provenance unlink (1), single-entity GETs (3), flat rule list (1), user `role` filter (1 — same endpoint).

**Headline risks:** no audit trail for any admin mutation; ADMIN can be granted/revoked in one unconfirmed click including self-revocation and removing the last admin; `PATCH /admin/forms/questions/{id}` can mutate **frozen** form versions; `PATCH /admin/sources/{id}` skips the URL validation `POST` enforces; the citation picker silently falls back to *any* ACTIVE source's newest snapshot; `require_same_citizen` lets an untokened caller reach citizen endpoints by UUID and lets ADMINs bypass ownership entirely (not surfaced in the UI, but real).

---

## 2. Admin Pages Inventory

Routes in `frontend/src/App.jsx` (L71–78), all under `AdminLayout` wrapped in `AdminGate`.

| # | Page | Route | File | Purpose |
|---|---|---|---|---|
| 0 | Admin shell | `/admin` (layout) | `frontend/src/pages/admin/AdminLayout.jsx` | Top bar, 5-item nav, account menu, footer |
| 1 | Overview | `/admin` (index) | `frontend/src/pages/admin/AdminOverviewPage.jsx` | Counts, scheme breakdown, recent registrations |
| 2 | Users | `/admin/users` | `frontend/src/pages/admin/AdminUsersPage.jsx` | Account list + ADMIN toggle |
| 3 | Schemes | `/admin/schemes` | `frontend/src/pages/admin/AdminSchemesPage.jsx` | Catalogue, create, archive/restore |
| 4 | Scheme detail | `/admin/schemes/:id` | `frontend/src/pages/admin/AdminSchemeDetailPage.jsx` | 5 tabs |
| 5 | Submissions | `/admin/submissions` | `frontend/src/pages/admin/AdminSubmissionsPage.jsx` | Read-only monitor |
| 6 | Sources | `/admin/sources` | `frontend/src/pages/admin/AdminSourcesPage.jsx` | Registry, fetch, runs |

**Detail page tabs:** Overview · Eligibility rules · Required documents · Sources / provenance · Verification.

**Reusable admin components** (`frontend/src/components/admin/`):
`ConfirmDialog.jsx`, `RuleManager.jsx`, `DocumentManager.jsx`, `SourceLinkPanel.jsx`, `VerificationPanel.jsx`, `ProvenanceCitation.jsx`, `useAdminDraft.js`, `rulesVocabulary.js`.

**Absent pages:** citizens/profiles, forms, resources, candidate schemes, review queue, audit logs, analytics, settings, dedicated admin accounts.

---

## 3. Feature-by-Feature Audit

### 3.1 Admin shell & access gate — COMPLETE
**Access:** `/admin/*` → `AdminLayout` → `AdminGate`. Nav entry appears in the citizen header only when `isAdmin` (`Header.jsx` L160) and after `?mode=admin` login (`LoginPage.jsx` L69).

**Sees:** brand "VidyaSetu · Admin Console"; 5 nav links with active highlighting; signed-in email; role label "Administrator"; "View public site"; footer text.

**Does:** navigate; open citizen site; sign out (`authService.logout()` → `clearAuth()` → `/login`).

**Data:** `localStorage["vidyasetu.auth_user"]`; roles via `GET /auth/me` when the cached user lacks ADMIN.

**Security:** `AdminGate` is UX only (its own docstring). It short-circuits to "admin" when the cached user has ADMIN, so a revoked admin keeps the shell until the next `/auth/me`, while every API call 403s.

**Gaps:** no breadcrumb past "← All schemes"; no session indicator; no 401 redirect inside the shell.

---

### 3.2 Overview dashboard — COMPLETE (thin)
**Access:** `/admin` → `GET /admin/stats` + `GET /admin/schemes`.

**Sees:**
- Five cards: User accounts, Citizen profiles, Schemes, Form submissions, Eligibility assessments (`stats.counts.*`).
- "Schemes by state" section (**heading is wrong**): Active schemes, Inactive/archived, Active schemes without rules "(need attention)".
- Recent registrations: 5 newest `tbl_user_account` rows (`email`, `created_at`).
- "Manage schemes →".

**Does:** read; retry on stats failure; navigate.

**Data:** `admin.py` L95 — five `COUNT(*)` queries (`tbl_user_account`, `tbl_citizen_master`, `tbl_scheme_master`, `tbl_form_submission`, `tbl_eligibility_assessment`) + `ORDER BY created_at DESC LIMIT 5`. Breakdown computed client-side from `/admin/schemes` (`status==="ACTIVE"`, `rule_count===0`).

**Gaps:** no charts, date range, drill-down, recent admin activity; heading says "by state" but there is no state dimension; JSON `document_count` unused; two independent fetches with no abort.

---

### 3.3 Users & ADMIN roles — COMPLETE (functional) / PARTIAL (governance)
**Access:** `/admin/users` → `GET /admin/users`, `PATCH /admin/users/{id}/roles`.

**Sees per row:** Email · Roles chips (ADMIN highlighted) · Linked citizen (first 8 chars or "—") · Created date · action button. Plus success/error banner.

**Does:** search by email (submit button, server `ILIKE`); grant/revoke ADMIN (**one click, no confirmation**).

**Data:** `admin.py` L153 — `tbl_user_account` ⟕ `tbl_user_role`, `ORDER BY created_at DESC LIMIT 200`, optional `email ILIKE`, optional `role` filter (unused by UI), then N+1 `tbl_citizen_master.owning_user_id` lookups. `PATCH` validates `KNOWN_ROLES = ("CITIZEN","ADMIN")`, diffs membership to match the submitted list exactly.

**Gaps:** no confirm on revoke; no self-protection; no last-admin protection; no actor/timestamp shown (though `tbl_user_role.created_at` exists); empty search result renders an empty `<tbody>`; no retry; no pagination; truncated citizen id is not a link.

---

### 3.4 Scheme catalogue list — COMPLETE
**Access:** `/admin/schemes` → `GET /admin/schemes`.

**Sees per card:** name (link), Status badge (ACTIVE green / else red), Category pill (if set), Persona pill (if set); `department || "No department recorded"` · rule count · "no eligibility rules yet" when ACTIVE and 0 rules; "Open detail", "Archive"/"Restore"; "N of M schemes shown"; success/error banners.

**Does:** search (client-side over name, department, category, benefit_description); status filter (ALL/ACTIVE/INACTIVE); open detail; archive/restore with confirmation; inline create.

**Data:** `SchemeAdminService.list()` — one scheme query + two grouped counts. Returns `scheme_id, scheme_name, department_name, scheme_category, description, benefit_description, status, official_source_url, application_url, target_persona, rule_count, document_count`.

**Gaps:** `description`, `benefit_description`, both URLs and `document_count` are returned but not displayed; search ignores `description`; no sorting, pagination, category/state filter, bulk actions or export; creating does not navigate to the new scheme.

---

### 3.5 Scheme creation — COMPLETE
**Access:** "+ Create scheme" → `POST /admin/schemes`.

**Fields (17):** name* · department · category (7) · target persona (4) · description · benefit · start date · end date · status (ACTIVE/INACTIVE) · application window (5, or none) · official source URL · application URL · source type (6, default `MANUAL_SEED`) · source name · source URL · official identifier · group combining operator (AND/OR).

**Does:** inline validation (name required ≤255, ISO dates, end ≥ start); create; cancel with dirty-confirm; drops empty strings.

**Data:** `SchemeAdminService.create()` validates name, date order, status (`ACTIVE|INACTIVE` only; EXPIRED refused), category, persona, source type, window, http(s) URLs ≤500; defaults `source_type="MANUAL_SEED"`, `scheme_version=1`; never sets `last_verified_at`; route invalidates scheme cache.

**Gaps:** duplicate scheme names allowed (no unique constraint); no rules/documents/source links/verification in the same flow.

---

### 3.6 Scheme detail — Overview & metadata editing — COMPLETE
**Access:** `/admin/schemes/:id` → `GET /admin/schemes/{id}`; edit → `PATCH /admin/schemes/{id}`.

**Sees:** header name, status badge, "Verified <date>" badge (only when set), `department · N rule(s) · N required document(s) · scheme_version N`; Description card; Benefit card; Record list of 16 rows: Name, Department, Category, Target persona, Status, Start date, End date, Application window, Official source URL, Application URL, Official identifier, Source type, Source name, Source URL, Scheme version, Last updated.

**Editor fields (17):** name*, department, category, persona, description, benefit, status, application window, start/end dates, official source URL, application URL, official identifier, source type, source name, source URL. Notice: "Saved. This was metadata only — the scheme was NOT verified."

**Deliberately excluded:** `group_combining_operator` (Rules tab), `last_verified_at` (Verification tab), `scheme_version`, `last_updated_at`.

**Data:** `AdminSchemeDetailOut` (detail fields + `rule_group_count`, `document_count`), read fresh (never cache-served). `PATCH` → `SchemeAdminService.update()` validates only supplied values, re-checks date order against the effective pair, sets `last_updated_at`, leaves `scheme_version`, invalidates cache.

**Gaps:** empty strings are omitted so a field can never be cleared from the UI; no field-level inline errors; `rule_group_count` never displayed; no created-at/by, no history, no citizen preview.

---

### 3.7 Scheme lifecycle (archive/restore/delete) — COMPLETE
**Access:** list rows + detail header → `POST .../archive`, `POST .../restore`, `DELETE /admin/schemes/{id}`; all behind `ConfirmDialog`.

**Sees:** explicit dialog text — archive "becomes INACTIVE and disappears from all citizen-facing listings"; restore "becomes ACTIVE and is visible to citizens again"; delete "permanent hard delete — there is no undo" + explanation of the 409 guards.

**Data:** `archive()`/`restore()` set status + `last_updated_at` idempotently + invalidate cache. `delete()` counts `tbl_eligibility_assessment`, linked `tbl_scheme_source_document`, and `tbl_scheme_rule_provenance` for the scheme's rules; any hit → 409; otherwise ORM cascade.

**Gaps:** after delete the page stays on a now-404 route; no soft delete/trash; no reason/notes; no scheduled archive.

---

### 3.8 Scheme verification — COMPLETE
**Access:** Verification tab → `POST /admin/schemes/{id}/verify` `{verified_on: "YYYY-MM-DD"}`.

**Sees:** `VERIFIED — last verified on <date>` or `NOT VERIFIED — no verification has ever been recorded`; explanation that metadata edits never verify; date input; future-date warning; confirm dialog with the date and **two mandatory checkboxes** (rules backed by citations/human decision; documents match official requirements).

**Data:** `verify()` refuses future dates, sets **both** `last_verified_at` and `last_verified_at_ts` plus `last_updated_at`, invalidates cache. `PATCH /schemes/{id}` accepts `last_verified_at` but never sets `_ts` (inconsistent path).

**Gaps:** no verifier identity, note, attachment, or history; date cannot be cleared; the claim is not bound to a snapshot or scheme version.

---

### 3.9 Eligibility rules (groups, rules, combining operator) — COMPLETE
**Access:** Rules tab → `GET/POST/PATCH/DELETE /admin/schemes/{id}/rule-groups[/{gid}]`, `POST/PATCH/DELETE .../rules[/{rid}]`, `PATCH .../group-combining-operator`, `GET .../rules-with-provenance`.

**Sees:** operator card ("Groups combine with AND|OR", semantics, "Switch to OR/AND"); group cards (name, intra-group operator badge, priority pill, rule count); rule rows (`parameter operator value — description`, `priority N`, failure stage, remedy template, citation block); empty state ("An active scheme with zero rules is treated as not eligible for every citizen").

**Does:** add/edit/delete group; add/edit/delete rule; switch scheme-level operator (confirmed).

**Rule editor:** group · parameter (19 frozen) · operator (`< <= > >= == != IN`; boolean params restricted to `==`/`!=`) · type-aware value editor (numeric/boolean/comma list/text) · description · priority ("diagnostic ordering — NOT a ranking weight") · failure stage (3 codes or none) · remedy template. Client checks mirror server; server stays authoritative.

**Data:** `tbl_scheme_rule_group`, `tbl_scheme_eligibility_rule`. `RuleAdminService` validates the **effective** triple so a partial PATCH cannot leave an invalid rule; `_provenance_exists()` → 409 on delete; every mutation invalidates the scheme cache.

**Gaps:** no reordering/drag-and-drop, no bulk add/import/clone, no disable flag (no column), no preview of how many citizens a rule affects; flat rule list + single-entity GETs unused by UI.

---

### 3.10 Rule provenance citations — PARTIAL
**Access:** per rule row → `GET .../latest-document-sentences`, `GET /admin/provenance/documents/{id}/sentences?query=`, `POST /admin/provenance/rules/{id}/link?source_document_id=&sentence_index=`, `POST .../links/{pid}/verify`. **No UI for DELETE .../links/{pid}.**

**Sees:** quoted `source_text`, `document_url`, status (PENDING/VERIFIED), verified timestamp; picker with "N of M sentences matching “query”" and indexed sentences; warning when no citation exists.

**Does:** link/re-link from the scheme's latest snapshot; search sentences; verify a PENDING citation. **Cannot unlink.**

**Data:** `tbl_scheme_rule_provenance` (`source_text`, `source_section="sentence:<i>"`, `source_reference="SENTENCE:<i>"`, `extraction_method="MANUAL"`, `verification_status`, `verified_at`). Sentences segmented deterministically from `tbl_scheme_source_content` (EXTRACTED_TEXT, extracted on demand). Relink replaces the row and resets to PENDING.

**Gaps:** no document picker — `latest_document_for_scheme()` falls back to the newest document of **any** ACTIVE source; no semantic validation that the sentence supports the rule; no page/section from the source; a mis-citation cannot be removed from the UI, and a cited rule cannot be deleted until provenance is gone.

---

### 3.11 Required documents — COMPLETE
**Access:** Documents tab → `GET/POST .../documents`, `PATCH/DELETE .../documents/{did}`.

**Sees:** `document_type`, MANDATORY/OPTIONAL badge, description; explanation that missing/invalid mandatory documents block a recommendation.

**Does:** add (type from 12 frozen values, mode, description); edit; remove (confirm explains no "deactivated" state → real delete, no undo).

**Data:** `tbl_scheme_document_master`. `DocumentAdminService` validates type, enforces one row per `(scheme, type)`, caps description at 2000 chars; route invalidates cache.

**Gaps:** requirement definitions only — no upload, no sample, no source clause link; no reorder or bulk add; no impact view.

---

### 3.12 Scheme ↔ source snapshot association — COMPLETE (association) / PARTIAL (UX)
**Access:** Sources/provenance tab → `GET .../source-documents`, `PUT/DELETE .../source-documents/{sid}`.

**Sees:** count badge; per linked snapshot: name, version pill, LINKED badge, full URL, snapshot UUID, `SHA-256 <12>…`, retrieved-at, Unlink.

**Does:** link by **pasting a UUID** (regex + duplicate guard; idempotent server-side); unlink (confirm explains snapshot is preserved and re-linkable).

**Data:** `SchemeSourceLinkService` over `tbl_scheme_source_document.scheme_id` (FK `ON DELETE SET NULL`). Unlink refuses unless linked to **this** scheme; content/hash/citations untouched; no cache invalidation.

**Gaps:** no browsable snapshot list; no bulk link/replace; no indicator of how many rules cite the snapshot; `document_type`/`processing_status`/`http_status` not shown.

---

### 3.13 Submissions monitoring — READ-ONLY
**Access:** `/admin/submissions` → `GET /admin/submissions`, `GET /admin/submissions/{id}`.

**Sees per row:** status chip, citizen name (or "Unnamed citizen"), citizen id (8 chars), form code, form version, completion %, updated-at.
Expanded: form code · vN · N answers · completed timestamp (or "Not completed"); ordered answers with question text/code, formatted value, `via <SOURCE>` when not `USER_INPUT`; "Read-only — citizen answers can only be changed by the citizen".

**Does:** status filter (All/COMPLETED/IN_PROGRESS/DRAFT/ABANDONED); expand answers. Nothing else.

**Data:** `tbl_form_submission` ⋈ `tbl_citizen_master` ⋈ `tbl_form_definition` (`ORDER BY updated_at DESC LIMIT 200`); detail joins `tbl_form_answer` ⋈ `tbl_form_question` by `display_order`, flattening typed columns.

**Gaps:** 200-row cap, no pagination/total/search by citizen/form/date; error `ErrorState` has no retry and is never cleared after success; no loading indicator on refetch; no link to citizen or assessments; no export.

---

### 3.14 Source registry — COMPLETE
**Access:** `/admin/sources` → `GET/POST /admin/sources`, `PATCH /admin/sources/{id}`.

**Sees:** name, source_type chip, status chip, session-local "last fetch" chip, base URL, authority (or "No authority recorded"), document count, last-run status + timestamp. Edit fields: name, type (5), base URL, authority, status (ACTIVE/INACTIVE/RETIRED).

**Does:** register; edit; fetch; open runs. **No delete** (retire via status).

**Data:** `tbl_scheme_source` (+ unique `source_name`, CHECK type). `GET` computes document count, last-run time/status. `POST` validates type, absolute http(s) URL, status. `PATCH` validates type and status only — **not `base_url`**.

**Gaps:** no pagination/search/filter/sort; invalid base URL savable via PATCH; duplicate name → unhandled integrity error (500); PATCH response omits counts (harmless only because the parent reloads); "last fetch" chip disappears on reload.

---

### 3.15 Manual ingestion & run monitoring — PARTIAL
**Access:** "Fetch now" → `POST /admin/sources/{id}/fetch`; "Runs" → `GET /admin/ingestion-runs?source_id=`; run → `GET /admin/ingestion-runs/{id}`.

**Sees:** run list (status chip, started-at, document count, inline error); run detail (Started, Finished, Documents, Records created; per document name/version/URL/SHA-256; error summary; collapsible raw snapshot with char count).

**Does:** trigger one fetch; browse history; inspect raw content. No cancel, retry, schedule, delete, download.

**Data:** `run_manual_fetch()` creates a RUNNING row, HTTP GETs **only `source.base_url`** (20 s timeout, 5 MB text cap, bot UA), writes a versioned `tbl_scheme_source_document` + `tbl_scheme_source_content` (`RAW`, SHA-256), marks COMPLETED/FAILED. Never writes scheme/group/rule tables (stated invariant).

**Gaps:** **run detail is source-scoped, not run-scoped** (documents/contents selected by `source_id`, and the UI shows `contents[0]` as "the raw snapshot"); `tbl_scheme_ingestion_item` exists with 0 rows and no API; resources ignored by the fetcher; synchronous request; counters `records_discovered/failed/updated` returned but not rendered.

---

### 3.16 Ingestion resources — BACKEND ONLY
`POST /admin/sources/{id}/resources`, `GET /admin/resources?source_id=`, `GET/PATCH /admin/resources/{id}`. Frozen `RESOURCE_TYPES` (CATALOGUE_PAGE, SCHEME_PAGE, PDF, APPLICATION_PORTAL, API_ENDPOINT, DOCUMENT_ARCHIVE, OTHER), statuses ACTIVE/INACTIVE/RETIRED, URL normalization + duplicate rejection, no delete (retire). Covered by `backend/tests/test_resource_crud.py`. **Not reachable from the UI.**

### 3.17 Citizen verification — BACKEND ONLY
`PATCH /admin/citizens/{citizen_id}/verification` `{verification_status: "PENDING"|"VERIFIED"}` writes `tbl_citizen_master.verification_status`. No UI, no audit, no way to find the UUID in the panel, no un-verify semantics.

### 3.18 Form question configuration — BACKEND ONLY, risky
`PATCH /admin/forms/questions/{question_id}` changes `question_text`, `placeholder`, `help_text`, `required`, commits, invalidates form cache. `adminService.updateFormQuestion` exists but is never called. No restriction to the active version → can mutate frozen v1/v2, conflicting with the version-pinned submission invariant.

### 3.19 Reference-data cache ops — BACKEND ONLY
`GET /admin/cache/stats`, `POST /admin/cache/clear`. No UI.

---

## 4. Complete "What Admin Can See" Inventory

Legend: **YES** rendered · **API ONLY** in a response, never rendered · **NO** not obtainable in admin.

### Schemes
| Data | Visible | Where | Source |
|---|---|---|---|
| scheme_name | YES | list, header, Record | `SchemeMaster.scheme_name` |
| status | YES | badges, Record | column |
| scheme_category | YES | list pill, Record | column |
| target_persona | YES | list pill, Record | column |
| department_name | YES | list meta, detail meta, Record | column |
| rule_count | YES | list meta, detail meta | count of rules |
| document_count | YES | detail meta | count of documents |
| description / benefit_description | YES | Overview cards, Record | columns |
| start/end date | YES | Record + editor | columns |
| application_window_type | YES | Record + editor | column |
| official_source_url / application_url | YES | Record + editor | columns |
| official_scheme_identifier | YES | Record + editor | column |
| source_type / source_name / source_url | YES | Record + editor | columns |
| scheme_version | YES | detail meta + Record | column |
| last_updated_at | YES | Record | column |
| last_verified_at | YES | badge + Verification tab | column |
| last_verified_at_ts | NO | — | column |
| group_combining_operator | YES | Rules tab | column |
| rule_group_count | API ONLY | detail payload | computed |
| created/updated by, change history, publish state | NO | — | absent |

### Eligibility
| Data | Visible | Where | Source |
|---|---|---|---|
| groups (name, operator, priority) | YES | Rules tab | `tbl_scheme_rule_group` |
| rules per group | YES | Rules tab | `tbl_scheme_eligibility_rule` |
| parameter/operator/value | YES | rule row | columns |
| rule_description, priority | YES | rule row | columns |
| failure_stage_code, remedy_template | YES | rule row | columns |
| scheme combining operator | YES | operator card | scheme column |
| citation text/status/verified_at | YES | citation block | `tbl_scheme_rule_provenance` |
| citation page/section/confidence | NO | — | columns exist |
| candidate/unpublished rules | NO | — | not implemented |
| rule impact / affected citizens | NO | — | not implemented |

### Documents
| Data | Visible | Where |
|---|---|---|
| document_type | YES | Documents tab |
| mandatory_flag | YES | MANDATORY/OPTIONAL badge |
| description | YES | under type |
| citizen uploads / validity / processing | NO | no admin view |

### Source documents
| Data | Visible | Where |
|---|---|---|
| linked snapshots | YES | Sources tab |
| document_name, version | YES | link card + run detail |
| document_url | YES | link card + run detail |
| content_hash | YES (12 chars; full in run detail) | |
| retrieved_at, snapshot UUID | YES | |
| document_type | NO | column |
| processing_status | API ONLY | |
| http_status, final_url, content_type, content_length, error_detail, resource_id | NO | columns only |

### Forms
| Data | Visible |
|---|---|
| definitions/versions/questions/conditions | NO — no admin page |
| answer text via submissions | YES |
| question editing | NO UI (endpoint) |
| version activation | NO |

### Submissions
| Data | Visible | Where |
|---|---|---|
| status, completion_percentage | YES | row |
| citizen_name, citizen_id (8 chars) | YES | row |
| form_code, form_version | YES | row + detail |
| started_at | API ONLY | |
| completed_at | YES | detail |
| updated_at | YES | row |
| answers + source | YES | detail |
| assessments per submission | NO | |

### Citizens/Users
| Data | Visible |
|---|---|
| user email | YES |
| roles | YES |
| user created_at | YES |
| linked citizen_id | PARTIAL (8 chars) |
| citizen name/DOB/gender/mobile/email/profiles/facts | NO |
| citizen verification_status | NO (endpoint exists) |
| provider, email_verified, last login | NO |

### Ingestion
| Data | Visible |
|---|---|
| sources + counts + last run | YES |
| runs + records_created + error | YES |
| raw snapshot | YES |
| records_discovered/failed/updated | API ONLY |
| per-resource items | NO (empty table) |
| resources | NO |
| fetch evidence | NO |
| schedules | NO |

### Verification / Analytics / Audit / Config / Admin accounts
- Scheme verification date + rule citation status: YES.
- Citizen verification: NO.
- Verifier identity/evidence: NO (not stored).
- Analytics: only Overview counts; no charts/trends/rates.
- Audit logs: **none** anywhere.
- System configuration: **none**; cache is backend-only.
- Admin accounts: only the generic Users table.

---

## 5. Admin Actions / Permissions

| Action | Available | Where | Guarded |
|---|---|---|---|
| View dashboard counts | YES | Overview | require_admin |
| Create scheme | YES | Schemes | server validation |
| Edit metadata (17 fields) | YES | Detail | server validation; cannot clear |
| Set status via editor | YES | Detail | enum ACTIVE/INACTIVE |
| Archive / restore | YES | List + detail | confirm |
| Hard delete scheme | YES | Detail | confirm + 3× 409 checks |
| Record verification | YES | Verification | confirm + 2 checkboxes; no future dates |
| Group create/edit/delete | YES | Rules | vocab + provenance 409 |
| Rule create/edit/delete | YES | Rules | effective-triple validation + 409 |
| Switch combining operator | YES | Rules | confirm + enum |
| Link citation | YES | Rule row | index range only |
| Verify citation | YES | Rule row | — |
| Unlink citation | **NO UI** | endpoint | — |
| Document add/edit/delete | YES | Documents | vocab + duplicate |
| Link/unlink snapshot | YES | Sources tab | UUID regex + ownership |
| Register/edit source | YES | Sources | POST validates URL; PATCH does not |
| Trigger fetch | YES | Sources | ACTIVE + base_url |
| View runs/raw snapshot | YES | Sources | — |
| View submissions/answers | YES | Submissions | — |
| Search users / grant / revoke ADMIN | YES | Users | KNOWN_ROLES; no confirm |
| Set citizen verification | **NO UI** | endpoint | — |
| Edit form questions | **NO UI** | endpoint | none (can hit frozen versions) |
| Manage resources | **NO UI** | endpoints | — |
| Cache inspect/clear | **NO UI** | endpoints | — |
| Export / approve / reject / publish / audit | NO | — | — |

---

## 6. Admin API Audit

All 53 routes in `backend/app/api/v1/admin.py`; `router = APIRouter(dependencies=[Depends(require_admin)])` → every one is admin-protected (401 no/invalid token, 403 non-admin).

### A. Used by the Admin UI (39)
| Method | Endpoint | Purpose | UI | Returns | Mutation |
|---|---|---|---|---|---|
| GET | `/admin/stats` | counts + signups | Overview | counts, recent | — |
| GET | `/admin/users` | accounts | Users | user+roles+citizen | — |
| PATCH | `/admin/users/{id}/roles` | set roles | Users | user_id, roles | roles |
| GET | `/admin/schemes` | catalogue | Overview, Schemes | SchemeOut[] | — |
| POST | `/admin/schemes` | create | Schemes | SchemeOut | insert |
| GET | `/admin/schemes/{id}` | detail | Detail | AdminSchemeDetailOut | — |
| PATCH | `/admin/schemes/{id}` | metadata | Detail | SchemeOut | update |
| POST | `/admin/schemes/{id}/archive` | deactivate | both | SchemeOut | status |
| POST | `/admin/schemes/{id}/restore` | reactivate | both | SchemeOut | status |
| DELETE | `/admin/schemes/{id}` | hard delete | Detail | `{deleted}` | delete |
| POST | `/admin/schemes/{id}/verify` | verification | Verification | SchemeOut | dates |
| GET | `/admin/schemes/{id}/rule-groups` | groups+rules | Rules | RuleGroupOut[] | — |
| POST | `/admin/schemes/{id}/rule-groups` | add group | Rules | RuleGroupOut | insert |
| PATCH | `/admin/schemes/{id}/rule-groups/{gid}` | edit group | Rules | RuleGroupOut | update |
| DELETE | `/admin/schemes/{id}/rule-groups/{gid}` | delete group | Rules | `{deleted}` | delete |
| PATCH | `/admin/schemes/{id}/group-combining-operator` | AND/OR | Rules | SchemeOut | update |
| POST | `/admin/schemes/{id}/rules` | add rule | Rules | RuleOut | insert |
| PATCH | `/admin/schemes/{id}/rules/{rid}` | edit rule | Rules | RuleOut | update |
| DELETE | `/admin/schemes/{id}/rules/{rid}` | delete rule | Rules | `{deleted}` | delete |
| GET | `/admin/schemes/{id}/documents` | requirements | Documents | DocumentOut[] | — |
| POST | `/admin/schemes/{id}/documents` | add | Documents | DocumentOut | insert |
| PATCH | `/admin/schemes/{id}/documents/{did}` | edit | Documents | DocumentOut | update |
| DELETE | `/admin/schemes/{id}/documents/{did}` | remove | Documents | `{deleted}` | delete |
| GET | `/admin/schemes/{id}/source-documents` | links | Sources tab | SourceDocumentOut[] | — |
| PUT | `/admin/schemes/{id}/source-documents/{sid}` | link | Sources tab | SourceDocumentOut | scheme_id |
| DELETE | `/admin/schemes/{id}/source-documents/{sid}` | unlink | Sources tab | SourceDocumentOut | scheme_id |
| GET | `/admin/submissions` | monitor | Submissions | SubmissionOut[] | — |
| GET | `/admin/submissions/{id}` | answers | Submissions | SubmissionDetailOut | — |
| GET | `/admin/sources` | registry | Sources | SourceOut[] | — |
| POST | `/admin/sources` | register | Sources | SourceOut | insert |
| PATCH | `/admin/sources/{id}` | edit | Sources | SourceOut | update |
| POST | `/admin/sources/{id}/fetch` | ingest | Sources | run summary | run+docs |
| GET | `/admin/ingestion-runs` | history | Sources | RunOut[] | — |
| GET | `/admin/ingestion-runs/{id}` | detail | Sources | RunDetailOut | — |
| GET | `/admin/schemes/{id}/rules-with-provenance` | citations | Rules | rules[] | — |
| GET | `/admin/provenance/schemes/{id}/latest-document-sentences` | picker | Rules | sentences | — |
| GET | `/admin/provenance/documents/{id}/sentences` | search | Rules | matches | — |
| POST | `/admin/provenance/rules/{id}/link` | cite | Rules | provenance | insert/update |
| POST | `/admin/provenance/rules/{id}/links/{pid}/verify` | verify | Rules | status | update |

### B. Backend-only (14)
| Method | Endpoint | Stranded capability |
|---|---|---|
| GET | `/admin/schemes/{id}/rule-groups/{gid}` | single group |
| GET | `/admin/schemes/{id}/rules` | flat rule list |
| GET | `/admin/schemes/{id}/rules/{rid}` | single rule |
| GET | `/admin/schemes/{id}/documents/{did}` | single requirement |
| PATCH | `/admin/citizens/{id}/verification` | citizen verification |
| POST | `/admin/sources/{id}/resources` | create resource |
| GET | `/admin/resources` | list/filter resources |
| GET | `/admin/resources/{id}` | single resource |
| PATCH | `/admin/resources/{id}` | edit/retire resource |
| POST | `/admin/provenance/documents/{id}/search` | POST search variant |
| DELETE | `/admin/provenance/rules/{id}/links/{pid}` | unlink citation |
| PATCH | `/admin/forms/questions/{id}` | question config |
| GET | `/admin/cache/stats` | cache counters |
| POST | `/admin/cache/clear` | drop cache |

### C. General APIs exposing admin/citizen data
| Endpoint | Exposure | Notes |
|---|---|---|
| `GET/PUT /citizens/{id}`, `/education*`, `GET /documents/requirements/{id}`, `POST /eligibility/simulate/{id}` | ownership bypass | `require_same_citizen` returns early when no token (legacy guest flow) **and** lets ADMIN bypass ownership → any untokened caller with a UUID can read/update a profile |
| `POST /eligibility/evaluate/{id}` | auth required | ADMIN can evaluate any citizen |
| `GET /schemes/`, `/schemes/{id}` | public by design | same rule/document/verification content as the admin detail |
| `GET /documents/...` | citizen upload | no admin upload endpoint |

---

## 7. Database / Data Model Mapping

| Entity | Table | PK | Key fields | Migration |
|---|---|---|---|---|
| Scheme | `tbl_scheme_master` | `scheme_id` | name, dept, category, desc, benefit, start/end, status, official_source_url, application_url, `last_verified_at`, `last_verified_at_ts`, `group_combining_operator`, `target_persona`, `official_scheme_identifier`, `source_type/name/url`, `application_window_type`, `scheme_version`, `last_updated_at` | 0001 + cols 0003 |
| Rule group | `tbl_scheme_rule_group` | `group_id` | name, intra op, priority | 0001 |
| Rule | `tbl_scheme_eligibility_rule` | `rule_id` | scheme/group FKs, parameter, operator, value, description, priority, failure stage, remedy | 0001 |
| Required doc | `tbl_scheme_document_master` | `document_id` | scheme FK, type, mandatory_flag, description | 0001 |
| Assessment | `tbl_eligibility_assessment` | `assessment_id` | citizen, scheme, result, reason, evaluation_details, eligibility_status, missing_*, confidence, version, timestamps | 0001 + 0003 |
| User | `tbl_user_account` | `user_id` | email unique, password_hash, oauth ids, full_name, provider, email_verified | 0004 |
| Role | `tbl_user_role` | `user_role_id` | user_id, role | 0004 |
| Session | `tbl_user_session` | `session_id` | user_id, token_hash, expiry | 0004 |
| Citizen | `tbl_citizen_master` | `citizen_id` | identity fields, owning_user_id, verification_status | 0001/0004/0005/0010 |
| Submission | `tbl_form_submission` | `submission_id` | citizen, form, form_version, status, completion, timestamps | 0003 |
| Answer | `tbl_form_answer` | `answer_id` | submission, question, typed columns, source | 0003 |
| Form / Question | `tbl_form_definition`, `tbl_form_question` | form_id, question_id | form_code, version; question code/text/type/placeholder/help/required | 0003 |
| Source | `tbl_scheme_source` | `source_id` | name unique, type CHECK, base_url, authority, status | 0003 |
| Snapshot | `tbl_scheme_source_document` | `source_document_id` | scheme_id nullable, source_id, name, url, type, version unique, retrieved_at, hash, processing_status, resource_id, fetch evidence | 0003 + 0011 |
| Content | `tbl_scheme_source_content` | `content_id` | document FK, content_type unique per doc, raw/normalized, status | 0003 |
| Provenance | `tbl_scheme_rule_provenance` | `rule_provenance_id` | rule, document, source_text, section/ref, method/confidence, status, verified_at | 0003 |
| Run | `tbl_scheme_ingestion_run` | `ingestion_run_id` | source, timestamps, status, counters, error_summary | 0003 |
| Resource | `tbl_scheme_source_resource` | `resource_id` | source, name/url/type, status, fetch_method, portal flag, notes | 0011 |
| Ingestion item | `tbl_scheme_ingestion_item` | `item_id` | run, resource, document, status, http_status, error | 0011 |

**No** `SchemeVersion`, publish/status history, admin-audit, or notification tables.

**Migration chain:** `0001` → `0002` → `0003` → `0004_auth_user_and_ownership` → `0005` → `0006_domain_documents` → `0007_oauth_and_linking` (file `0005_oauth_providers_and_account_linking.py`) → `0008_education_records` → `0009_location_address_fields` → `0010_citizen_timestamps` → `0011_source_resource_foundation`. Revision IDs are unique and linear; **file names do not match revision numbers** for the 0005/0007/0008 files — a maintenance trap, not a broken chain.

**Live DB state (read-only, 2026-10-19):**

| Table | Rows |
|---|---|
| `tbl_scheme_master` | 23 (all ACTIVE; 0 verified) |
| `tbl_scheme_rule_group` / `tbl_scheme_eligibility_rule` | 31 / 61 |
| `tbl_scheme_document_master` | 72 |
| `tbl_scheme_source` | 12 (all ACTIVE) |
| `tbl_scheme_source_document` | 5 |
| `tbl_scheme_source_content` | 4 RAW, 2 EXTRACTED_TEXT |
| `tbl_scheme_ingestion_run` | 5 |
| `tbl_scheme_rule_provenance` | 3 (2 PENDING, 1 VERIFIED) |
| `tbl_scheme_source_resource` | 5 |
| `tbl_scheme_ingestion_item` | 0 |
| `tbl_user_account` / ADMIN | 22 / 5 |
| citizens / submissions / assessments | 253 / 201 / 420 |

Seed inputs observed during this 2026-10-19 audit: `backend/seed_data/schemes.json` (7) + `schemes_extended.json` (13), merged idempotently by `backend/scripts/seed.py`. Source rows were partly entered through the API during that audit. The seed count is retained here as historical context; see `PROJECT_STATE.md` for the corrected current note. The separate source-seeding audit mentioned in the original note is not present in this repository.

---

## 8. Admin Workflows

**Scheme curation (supported):** list → create (17 fields) → banner → open detail → edit metadata → save → add group → add rule → optional citation → add required document → link snapshot → record verification → archive when retired.

**Source ingestion (supported):** register source (name/type/URL/authority) → fetch now (synchronous GET of base_url) → runs → inspect SHA-256 + raw snapshot → copy snapshot UUID → paste into a scheme's Sources tab.

**Submission review:** pick status pill → view answers (read-only).

**Role administration:** search email → make/revoke admin (no confirm).

**Not possible:** approve/reject anything (no queue); publish/unpublish; version history; delete a source; create a resource in-app; schedule/retry ingestion; reorder rules; import/export; unlink a citation via UI; browse citizens or set citizen verification; upload documents; bulk operations; reports; see who changed what; edit forms/questions; inspect caches.

---

## 9. CRUD Matrix

| Entity | Create | Read | Update | Delete | Publish | Approve | Verify |
|---|---|---|---|---|---|---|---|
| Scheme | YES | YES | YES (metadata) | YES (guarded) | NO | NO | YES |
| Rule group | YES | YES | YES | YES (guarded) | NO | NO | NO |
| Eligibility rule | YES | YES | YES | YES (guarded) | NO | NO | NO |
| Combining operator | — | YES | YES | — | — | — | — |
| Required document | YES | YES | YES | YES | NO | NO | NO |
| Source | YES | YES | YES | NO | NO | NO | NO |
| Source resource | BACKEND | BACKEND | BACKEND | NO (retire) | NO | NO | NO |
| Ingestion run | YES (trigger) | YES | NO | NO | NO | NO | NO |
| Ingestion item | NO | NO | NO | NO | NO | NO | NO |
| Scheme↔snapshot | YES | YES | YES (re-link) | YES (unlink) | NO | NO | NO |
| Rule provenance | YES | YES | YES (re-link) | BACKEND | NO | NO | YES |
| Submission | NO | YES | NO | NO | NO | NO | NO |
| Citizen | NO | BACKEND | NO | NO | NO | NO | BACKEND |
| User account | NO | YES | NO | NO | — | — | — |
| User role | YES | YES | YES | YES | — | — | — |
| Form question | NO | NO | BACKEND | NO | NO | NO | NO |
| Cache | — | BACKEND | — | BACKEND (clear) | — | — | — |

---

## 10. Dashboard Audit

| Element | Source | Real? |
|---|---|---|
| User accounts | `COUNT(tbl_user_account)` | Real |
| Citizen profiles | `COUNT(tbl_citizen_master)` | Real |
| Schemes | `COUNT(tbl_scheme_master)` | Real |
| Form submissions | `COUNT(tbl_form_submission)` | Real |
| Eligibility assessments | `COUNT(tbl_eligibility_assessment)` | Real |
| Active schemes | client filter over `/admin/schemes` | Real, derived |
| Inactive/archived | `status!=="ACTIVE"` | Real, derived |
| Active without rules | `rule_count===0` | Real, derived |
| Recent registrations | 5 newest user accounts | Real |
| Charts/alerts/trends | — | Not present |
| Hardcoded/mock values | none found | — |

---

## 11. Security / Authorization Audit

**AuthN:** bearer token from `/auth/*`, stored in `localStorage["vidyasetu.auth_token"]`; sessions in `tbl_user_session` (SHA-256 hashed, 24 h TTL).
**AuthZ (backend):** router-level `require_admin` → 401 missing/invalid, 403 non-admin; roles read per request from `tbl_user_role`, so revocation is immediate. Covered by tests.
**AuthZ (frontend):** `AdminGate` UX only; `?mode=admin` login rejects non-admins client-side.

**Findings (reported, not fixed):**
1. **No audit trail** for any admin mutation — no actor, timestamp, or before/after anywhere.
2. **Role changes unguarded** — one click; self-revocation and last-admin removal possible; any admin can promote any account.
3. **`PATCH /admin/forms/questions/{id}` can mutate frozen v1/v2** — conflicts with version-pinned submissions; commits inside the route.
4. **`PATCH /admin/sources/{id}` skips `base_url` validation** that `POST` enforces.
5. **Duplicate source name → 500** (unhandled unique violation) instead of 400.
6. **`PATCH /admin/schemes/{id}` accepts `last_verified_at` without `last_verified_at_ts`**, bypassing the verify path (and its future-date refusal).
7. **`GET /admin/stats` leaks exception text** in its 500 detail.
8. **`require_same_citizen` bypasses**: ADMIN bypass + anonymous early return → untokened UUID access to citizen data.
9. **Citation integrity unenforced** — any sentence index of any document can be linked to any rule; picker falls back to any ACTIVE source's newest document.
10. **PII dumps without pagination** — `/admin/users` and `/admin/submissions` cap at 200 but expose all emails/answers.
11. **Tokens in localStorage** → any XSS yields admin impersonation; no HttpOnly cookies.
12. **Destructive actions are real deletes** (scheme, rule, group, document, provenance) — guarded by reference checks and dialogs, but no undo/soft delete.
13. **No rate limiting/lockout** on auth or admin endpoints.
14. **Minor:** `AuthService.get_roles_for_user` is defined twice (`auth_service.py` L264 and L272); the second wins.
15. **Correct:** scheme-scoped subresources validate ownership (`get_rule(scheme_id, rule_id)` → 404 for another scheme; unlink refuses other schemes' docs) — covered by `test_rule_belongs_to_its_scheme_only`.

---

## 12. Backend Capabilities Not Exposed in UI

| Capability | Endpoint(s) | Consequence |
|---|---|---|
| Resource registry (5 live rows) | `/admin/sources/{id}/resources`, `/admin/resources[/{id}]` | Phase 3B multi-page model half-built and invisible |
| Citizen verification | `PATCH /admin/citizens/{id}/verification` | unusable from console |
| Question configuration | `PATCH /admin/forms/questions/{id}` | could fix labels; could corrupt frozen versions |
| Provenance unlink | `DELETE /admin/provenance/rules/{id}/links/{pid}` | must unlink before deleting a cited rule — impossible in UI |
| Cache diagnostics | `/admin/cache/stats`, `/admin/cache/clear` | no ops tooling |
| Single-entity reads | group/rule/document GETs | dead API surface |
| User role filter | `/admin/users?role=` | no admin list |
| Per-run items | table only | run detail cannot be run-scoped |
| Fetch evidence | snapshot columns | invisible |
| Run counters | returned by runs API | not rendered |
| `rule_group_count`, list `document_count` | payloads | not rendered |
| `scheme_version` bumping | none | intentionally deferred to a publish phase |

---

## 13. Missing / Incomplete Admin Features

**Missing completely:** audit log; candidate-scheme review queue (extraction/diff/approve/reject); publish/unpublish and immutable versions; dynamic-form administration; citizen/profile browsing and fact/provenance inspection; applications/assessments admin view; analytics; system health/config/notifications; search/pagination/sorting/date ranges; export; bulk actions; ingestion scheduling/cancel/retry; source deletion; verification history/attachments/verifier identity; rule impact preview.

**Backend exists, UI missing:** resources CRUD · citizen verification · question editing · cache stats/clear · provenance unlink · single-entity GETs · role filter · run counters/fetch evidence.

**UI exists, backend incomplete:** snapshot UUID paste (no snapshot browse endpoint); run detail is source-scoped (`contents[0]`); overview breakdown is client-derived.

**Partially implemented:** rule provenance (no unlink, no document choice, no semantic check); ingestion (one URL, synchronous, snapshots only); verification (date only, no evidence/actor/history); users (roles only); dashboard (counts only).

**Deferred at the time of this audit:** scheduled crawling, candidate extraction with human validation, publishing workflow, immutable versions pinned to evaluations, published-rule DSL, tri-state eligibility, and live-source-backed recommendations. These are historical audit findings and some were implemented later; consult the current code and `PROJECT_STATE.md` §§9–15.

---

## 14. Master Admin Capability Matrix

| Domain | Feature | View | Create | Edit | Delete | Approve | Verify | Status |
|---|---|---:|---:|---:|---:|---:|---:|---|
| Console | Shell / gate | ✓ | — | — | — | — | — | COMPLETE |
| Overview | Counts | ✓ | — | — | — | — | — | COMPLETE |
| Overview | Scheme breakdown | ✓ | — | — | — | — | — | COMPLETE (derived) |
| Overview | Recent registrations | ✓ | — | — | — | — | — | COMPLETE |
| Overview | Charts/trends | ✗ | — | — | — | — | — | NOT IMPLEMENTED |
| Users | List + search | ✓ | — | — | — | — | — | COMPLETE (200 cap) |
| Users | Grant/revoke ADMIN | — | ✓ | ✓ | ✓ | — | — | COMPLETE (unguarded) |
| Users | Admin accounts/invites | ✗ | ✗ | ✗ | ✗ | — | — | NOT IMPLEMENTED |
| Schemes | List + search/filter | ✓ | — | — | — | — | — | COMPLETE (no paging) |
| Schemes | Create | — | ✓ | — | — | — | — | COMPLETE |
| Schemes | Detail/metadata | ✓ | — | ✓ | — | — | — | COMPLETE |
| Schemes | Archive/restore | ✓ | — | ✓ | — | — | — | COMPLETE |
| Schemes | Hard delete | — | — | — | ✓ | — | — | COMPLETE (guarded) |
| Schemes | Verification | ✓ | ✓ | ✗ | ✗ | — | ✓ | COMPLETE (date only) |
| Schemes | Publish/versions | ✗ | ✗ | ✗ | ✗ | ✗ | — | NOT IMPLEMENTED |
| Rules | Groups CRUD | ✓ | ✓ | ✓ | ✓ | — | — | COMPLETE |
| Rules | Rules CRUD | ✓ | ✓ | ✓ | ✓ | — | — | COMPLETE |
| Rules | Combining operator | ✓ | — | ✓ | — | — | — | COMPLETE |
| Rules | Candidate/review | ✗ | ✗ | ✗ | ✗ | ✗ | — | NOT IMPLEMENTED |
| Provenance | Citation link | ✓ | ✓ | ✓ | ✗ (API) | — | — | PARTIAL |
| Provenance | Citation verify | ✓ | — | — | — | — | ✓ | COMPLETE |
| Provenance | Sentence browse | ✓ | — | — | — | — | — | COMPLETE (latest doc) |
| Documents | Requirement CRUD | ✓ | ✓ | ✓ | ✓ | — | — | COMPLETE |
| Documents | Upload/evidence | ✗ | ✗ | ✗ | ✗ | — | — | NOT IMPLEMENTED |
| Sources | Registry CRUD | ✓ | ✓ | ✓ | ✗ | — | — | COMPLETE |
| Sources | Manual fetch | ✓ | ✓ | — | — | — | — | COMPLETE (single URL) |
| Sources | Runs/raw snapshot | ✓ | — | — | — | — | — | COMPLETE |
| Sources | Run-scoped items | ✗ | ✗ | ✗ | ✗ | — | — | TABLE ONLY |
| Sources | Resources | ✗ | ✗ | ✗ | ✗ | — | — | BACKEND ONLY |
| Sources | Scheduling/cancel/retry | ✗ | ✗ | ✗ | ✗ | — | — | NOT IMPLEMENTED |
| Sources | Snapshot↔scheme link | ✓ | ✓ | ✓ | ✓ | — | — | COMPLETE |
| Submissions | List + filter | ✓ | ✗ | ✗ | ✗ | ✗ | — | READ-ONLY |
| Submissions | Answer detail | ✓ | ✗ | ✗ | ✗ | ✗ | — | READ-ONLY |
| Submissions | Approve/export | ✗ | ✗ | ✗ | ✗ | ✗ | — | NOT IMPLEMENTED |
| Citizens | Profile/facts | ✗ | ✗ | ✗ | ✗ | — | — | NOT IMPLEMENTED |
| Citizens | Verification | ✗ | — | ✗ | — | — | ✗ | BACKEND ONLY |
| Forms | Form/question mgmt | ✗ | ✗ | ✗ | ✗ | — | — | BACKEND ONLY |
| Analytics | Stats | ✓ | — | — | — | — | — | COMPLETE (counts) |
| Analytics | Charts/reports | ✗ | ✗ | ✗ | ✗ | — | — | NOT IMPLEMENTED |
| Audit | Action log | ✗ | ✗ | ✗ | ✗ | — | — | NOT IMPLEMENTED |
| System | Cache ops | ✗ | ✗ | ✗ | ✗ | — | — | BACKEND ONLY |
| System | Health/config | ✗ | ✗ | ✗ | ✗ | — | — | NOT IMPLEMENTED |

---

## 15. Recommended Next-Step Priorities

1. **Admin audit trail first.** Append-only table (`actor_user_id`, action, entity_type, entity_id, before/after JSONB, created_at) written by every mutating admin route. It protects every feature above and is the cheapest high-value addition.
2. **Close authorization holes.** Guard role changes (no self-revocation, never the last ADMIN, confirm dialog); validate `base_url` on PATCH; pre-check duplicate source names; force `last_verified_at` through the verify path; stop leaking exceptions from `/admin/stats`.
3. **Provenance: unlink + document chooser.** Add a snapshot-browse endpoint and an explicit document selection; retire the "newest document of any ACTIVE source" fallback.
4. **Run scoping.** Populate `tbl_scheme_ingestion_item` from `run_manual_fetch`, make run detail run-scoped, surface `records_discovered/failed` and fetch evidence.
5. **Resource admin UI.** Five rows and four CRUD endpoints already exist; a Sources sub-tab completes the Phase 3B foundation.
6. **List ergonomics.** Server-side pagination/sorting/search for schemes/users/submissions; empty states; retry on the three `ErrorState` pages lacking it; fix the "Schemes by state" heading.
7. **Decide the form-admin boundary.** Lock `PATCH /admin/forms/questions/{id}` to non-frozen versions and add a version-aware UI, or withdraw it until Phase 3D.
8. **Then start the candidate-rule review queue** — it depends on trustworthy audit, provenance, and run scoping.

---

### Audit limits
No pytest/vitest executed (audit-only; admin suites target the remote DB); no live browser walkthrough; no OAuth/DigiLocker admin sign-in; Redis counters not inspected. Everything else is read from the files cited, with DB counts from one read-only query.
