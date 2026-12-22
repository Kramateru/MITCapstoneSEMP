# TODO

Tracks the work in `improvements.md`. Check items off as they land.

## 1. Startup and dependency reliability (done)

- [x] `npm run dev` uses Turbopack (`next dev --turbopack`); build already did
- [x] Remove unused `ui/calendar.tsx` and `react-day-picker`; install works without `--legacy-peer-deps`
- [x] `vercel.json` and `render.yaml` use `npm ci`; launcher default `FRONTEND_INSTALL_DEPS_LEGACY_PEER_DEPS=0`
- [x] README: `RESTART_IF_RUNNING` warning, `FRONTEND_INSTALL_DEPS=0`, env load order, public vs server-only keys, `NEXT_PUBLIC_*` build-time note
- [x] README: Windows startup checklist; remove duplicated README block
- [ ] Run both `.cmd` launchers end to end once

## 2. UI and usability

- [x] Audit shared controls: progress bar uses theme tokens (was a light gradient in dark mode, and never passed `value` to Radix so screen readers heard "indeterminate"); stat labels sentence case; brand color auto-adjusted to WCAG AA per theme (`accessiblePrimary` in `utils/user-settings.ts`: #007bff -> #0071eb light, #1f8bff + dark text in dark)
- [x] Page scrolling: `<main>` had `overflow-y-auto overscroll-contain` without a bounded height, which blocked wheel/touch scroll. Now the document scrolls; desktop sidebar is `sticky` full-height; no horizontal overflow (checked at 1440 and 390 on admin users/audit trail, trainee dashboard)
- [x] Shell polish (unslop): sidebar 264px (72px collapsed), 40px nav rows in one icon column, sentence-case section labels, no glow/wash/tiles/hover lift, one active style; theme toggle and collapse button moved to the sidebar footer; header is breadcrumbs + title + profile only (role pills and repeated role blurbs removed)
- [x] Uppercase tracked labels neutralised app-wide in pages and dialogs (certificate preview keeps its caps); kicker pill is regular weight, no tracking
- [x] Toasts follow the app theme; chart tooltips, grid lines, axis text use theme tokens
- [x] Tablet width (820px): no horizontal scroll on admin analytics, audit trail, coaching
- [x] Search inputs: shared `Input` padding no longer overrides `pl-9`, so icons don't cover text
- [x] Settings race: slow settings load or older save no longer overwrites a newer theme/sidebar change
- [x] Layouts at 820px and 1440px on all 28 sidebar pages (3 roles): no horizontal overflow, no failed loads
- [x] Shell a11y: closed off-canvas sidebar no longer tabbable (`invisible`); removed stray focusable `aria-hidden` button
- [x] Accessibility per screen (axe wcag2a/aa sweep, every page, light/dark/tablet): about 260 unnamed fields, selects, switches and progress bars named; contrast fixed; tab panels get a focus ring; pie chart has a text equivalent; scrollable charts focusable; forced-password-change dims the rest with `inert` (was mouse-only `pointer-events-none`). Left: one intermittent `div.h-9` with `aria-label` on trainer pages after long navigation, not reproduced in isolation
- [x] Error states: with every API call failing, each data page now says so with "Try again" (`LoadErrorPanel`). Before, batches, microlearning (trainer and trainee), call simulation, admin users/coaching and the trainee dashboard showed a false "nothing here yet" empty state
- [x] Sidebar: header collapse/expand button (desktop), labelled, `aria-expanded`, saved via `saveUserSettings` with rollback on failure
- [x] Theme toggle in header (light/dark), saved to account
- [x] Dark theme: shell background and top-nav cards use tokens; `globals.css` dark fallbacks for `bg-slate-50/100`, `bg-white/72..96`, `*-50/*-100` tints, `*-200` borders, `*-700..900` tint text
- [x] Dark theme: Tailwind `dark:` classes now follow the app's `.dark` class (`@custom-variant dark`), not only the OS setting
- [x] Dark theme: body, shared surface classes (`workspace-shell`, `data-card`, `metric-card`, …), status pills, kicker labels, white-gradient `bg-[linear-gradient(...)]` panels, `text-slate-950`
- [x] Dark theme: every page checked by screenshot and axe; `*-600`/`*-950` tint text added to the dark fallbacks (sky-950 text was 1.17:1). Dialogs and certificate preview not opened by the sweep
- [x] Clutter: removed "Live Workspace" badge and "N Links" pill
- [~] Clutter: removed developer copy shown to users ("Supabase-backed", "websocket connected", bucket names, "saved to the active database"). Per-screen card restructuring not done

## 3. Activity logs

- [x] Log table shows the event description under the action
- [x] Detail dialog: summary line (actor, role, time, status, severity), Before/After table of changed fields, only filled-in details, raw JSON collapsed; session id truncated
- [x] Redaction now matches key fragments (`password`, `token`, `secret`, `api_key`, `authorization`, `credential`, `private_key`) at any depth; `backend/tests/test_audit_sanitize.py`
- [x] All `/api/audit/*` routes use `require_admin`; API is read-only (no update/delete)
- [x] Successful "View" events (every API GET) stay recorded but are hidden by default (`hide_views`, server-side so paging/totals/export match); "Show page views" checkbox; failed views always visible; `backend/tests/test_audit_filters.py`
- [ ] Verify the "Show page views" toggle against the live backend after restarting it
- [x] Audit log controls: every filter has a visible label (picked values were unlabeled); typing is debounced (300 ms) instead of 3 API calls per keystroke; summary and filter choices load once and on Refresh, not on every filter change; only the newest logs request updates the table (no out-of-order overwrite); rows stay visible while updating, result count is a polite live region; From/To dates limit each other; Clear button shows the active filter count and is disabled with none; paging shows the row range plus First/Last
- [ ] Check the audit page in a browser (not done: the demo frontend on :3100 from 2026-12-20 was hung and holds the Turbopack cache). Filters are now kept in the URL (replaceState); check reload restores them

## 4. Admin audit and operational logging

- [x] Audit coverage: `log_admin_action` now also writes AuditLog (Before/After split, warning on delete/deactivate/role); audit exports logged as `audit_export`
- [x] Record actor, target, timestamp, outcome, request/correlation ID (`X-Request-ID` per request, shared by every row from that request)
- [x] Separate audit events from diagnostic logs; log lines now carry `[request_id]` (README: Audit Trail and Logs)
- [x] Log denied and failed privileged actions, without credentials (middleware already logs 401/403; sanitizer redacts secret-like keys)
- [x] Admin-only access, tamper protection, retention/export procedure (documented; purge is manual, retention period still to agree with school)
- [ ] Optional: alerts for repeated denied actions or bursts of sensitive operations

## 5. Deletion and recovery (done)

- [x] Decided: soft delete, 30-day restore window, purge only by explicit admin action (README: Recently Deleted)
- [x] Confirmations say what happens and that it can be restored; permanent purge has its own "cannot be undone" confirm. Call scenario delete text corrected (it archives, it never erased)
- [x] Soft delete for users, microlearning modules (both delete routes were hard deletes), topic/assessment/MCQ categories, MCQ questions and assignments, LOBs, variations. Admin-only `/api/admin/recycle-bin` list/restore/purge-expired + Admin > Recently Deleted page
- [x] Delete, restore, purge written to the audit trail (`record_deleted/restored/purged`); the bin reads those rows, so no schema change. `backend/tests/test_recycle_bin.py`
- [x] Related data: module delete keeps assignments/progress hidden (restored with it); MCQ category restore brings back only the children it switched off; purge removes module assignments, accomplishments and storage files

## 6. Demo mode (done)

- [x] Decided: local SQLite (`backend/demo/demo.db`), changes allowed, `run-demo.cmd reset` wipes
- [x] `run-demo.cmd`: backend 8100 + frontend 3100, auto-create + seed, all cloud keys blanked so it never reaches Supabase/Azure/Gemini/OpenAI. Browser check: all 28 sidebar pages for the 3 roles load
- [x] "Demo" badge in sidebar; demo accounts listed on login
- [x] Speech without keys: Windows TTS, heuristic ASR with "No live ASR provider" warning
- [x] Fictional admin/trainer/trainee accounts (`*@spv-demo.edu.ph`) plus the existing sample dataset
- [x] Sample content gap: a new demo database now gives the demo trainee 3 microlearning modules (completed, started, new) and the first call simulation scenario (`seed_demo_mode_content`, `test_demo_mode.py`). Existing demo databases need `run-demo.cmd reset`
- Fixed on the way: `GeminiEvaluationEngine.is_available` read an undefined `GEMINI_AVAILABLE`, so every Gemini availability check raised `NameError`
- Fixed on the way (also real bugs on Postgres): `/api/trainer/all-trainees` NameError, `/api/assessments/sessions` order_by after limit, SSE/websocket sessions holding a transaction open, a zero-row `UPDATE` on every request that held SQLite's write lock

## 7. Database pagination

- [x] List screens that fetch all rows and slice in the browser: trainer assessment studio, trainer live analytics, trainee assessment workspace (via `/trainer/bootstrap`, `/trainee/dashboard`). Measured 2026-12-20: 4 users, 3 assessments, 15 questions, so left client-side. Revisit when attempts reach the thousands
- [x] Server-side page/size: audit log already paged; now sorts by `timestamp, id` so ties never skip or repeat a row. Users, scenarios, sessions already take skip/limit
- [x] Indexes for those filters and sorts (audit_logs already indexed on every filter column + timestamp)
- [x] Test first/last page, filter changes (`test_pages_with_equal_timestamps_cover_every_row_once`)

## 8. Caching

- [x] Baseline: trainer bootstrap 13 queries ~2.7-3.3 s, trainee dashboard 10 queries ~2.1 s from this PC. `select 1` = 220 ms: cost is distance to Supabase `us-east-1`, not query count or load
- [x] Short-TTL cache: replaced by revalidation below (a TTL would rarely hit at 45-60 s polls, and would serve stale data)
- [x] Per-request schema check: `_ensure_assignment_workspace_schema` ran `ALTER TABLE` + `UPDATE` + `COMMIT` on every bootstrap/dashboard call (3 round trips and a table lock per poll, 9 callers). Now once per process
- [x] Decided 2026-12-21: everything in Asia. Render services set to `singapore` in `render.yaml`. 2026-12-22: Supabase copied to a new Singapore project (`umulsbhvlivsmmrkoxsa`, `ap-southeast-1`): public schema + data, auth users/identities, storage bucket/object rows, realtime tables; 74 tables / 5,501 rows match. `select 1` from this PC 234 ms -> 32 ms; admin learning insights 0.8-1.5 s. `.env` and the example env files point at it (old `.env` kept as `.env.before-singapore`, ignored)
- [ ] Put the new project's anon/publishable and service_role keys in `.env` (still the old project's keys)
- [ ] Copy the 272 storage files (9 buckets) to the new project (needs the new service_role key)
- [ ] Render: set `DATABASE_URL`, Supabase URL and keys to the Singapore project
- [ ] Rotate the database passwords pasted in chat; delete the unused Sydney projects
- [x] Cache keys: ETag carries a hash of user id + role (browsers don't key their cache by `Authorization`); client cache keyed by URL + session tokens; `Cache-Control: private, no-cache`. These two endpoints take no filters/paging
- [x] Conditional revalidation: `supabase/assessment_module_v5_cache_version.sql` adds `cache_versions` and a statement trigger on the 10 tables the workspace reads (incl. view bases, `batch_user`, `user`), so writes from FastAPI, Next.js routes or the dashboard all bump it (security definer, so RLS writes count). Trainer bootstrap (FastAPI, `services/workspace_version.py`) and trainee dashboard (Next.js, `lib/assessment/workspace-version.ts`) answer 304 when `If-None-Match` matches; `lib/assessment/client.ts` sends it and reuses the body. No table = full responses as before (demo). `backend/tests/test_workspace_version.py`
- [ ] Apply `assessment_module_v5_cache_version.sql` in the Supabase SQL editor (not applied yet)
- [x] Images: uploads go to Supabase Storage (signed URLs); DB `file_bytes` copy is only a fallback, now served `private, max-age=31536000, immutable` (insert-only, id = version); proxy keeps it
- [ ] Re-measure after the SQL is applied: 304 path should be auth + 1 query; check a trainer edit shows on the next poll

## 9. Speech providers

- [x] Deepgram speech-to-text behind both transcription services (`services/deepgram_asr.py`): call simulation (`SpeechAssessmentService`) and microlearning/reading (`SpeechToTextService`). Used first when `DEEPGRAM_API_KEY` is set; on failure the next provider runs (`SpeechToTextService` auto mode now falls through instead of stopping at its first pick). No keyterm prompting (would inflate keyword scores). Demo mode blanks the key. `backend/tests/test_deepgram_asr.py`. Not yet tried against the live API (no key). TTS unchanged
- [ ] Compare providers on real recordings: languages, voices, streaming, latency, cost, quality
  - [x] `backend/scripts/compare_speech_providers.py <folder> [--out report.md]`: runs every configured provider over the recordings; latency, real-time factor, words, confidence, WER vs `<name>.txt` reference or between providers
  - [x] Deepgram live on the 10 MITSAMPLES calls (23 min audio): all transcribed, 2.3-5.4 s per file (RTF 0.01-0.10), transcripts read correctly, ring tone gives empty text. Confidence shows 1.00 (Deepgram's top-alternative score; not useful for ranking)
  - [x] TTS -> STT round trip (2026-12-22): Windows SAPI voice (no Gemini/Azure/OpenAI TTS key set) -> Deepgram, 4 call-centre phrases, 0% WER each; TTS 0.8-1.3 s, STT 1.9-4.3 s. Call simulation path (`SpeechAssessmentService`) also picks Deepgram on a sample call. Render (Linux) has no SAPI: server TTS there needs a Gemini, Azure or OpenAI key, else browser voice
  - [ ] Second provider for the comparison (Google credentials or `OPENAI_API_KEY`) and reference transcripts for WER
- [x] Keep Azure pronunciation assessment (decided; Deepgram has no pronunciation scoring)
- [x] Tests for configured, unavailable, failing providers and fallback; keys server-side (`backend/tests/test_speech_fallback.py`, also scans frontend for `NEXT_PUBLIC_*` secrets)

## 10. Code structure

- [x] Split `backend/routes/call_simulation_routes.py`: route groups moved to `call_simulation_{scenario,setup,session,reporting}_routes.py` (10,659 -> 5,417 lines), then the helpers to `services/call_simulation/` (`common`, `evaluation`, `uploads`, `supabase_sync`, `audio`; 5,417 -> 2,808 lines). Modules chosen by dependency closure, shared primitives in `common`; the routes module re-exports every moved name for the split route files. Same 380 routes
- [x] Undefined-name scan (pyflakes) over the backend found 4 latent `NameError`s, all fixed: Whisper in call simulation (`OpenAI` never bound, so it always failed over), Gemini microlearning grading and summary (`types`), trainee microlearning audio attempt helpers never imported. `test_static_names.py` now fails on any undefined name (pyflakes in `requirements-dev.txt`, `check.cmd` installs it)
- [x] Split `backend/routes/admin_routes.py` (3,073 -> 1,232 lines): sample-dataset seeding (`_ensure_*`, `_seed_sample_dataset`, no route used them) moved to `services/sample_dataset.py`; trainer/batch/microlearning reports and PDFs to `admin_reporting_routes.py` on the same router. Same 372 app routes; `test_admin_routes_split.py` (registration, no shadowing)
- [x] Slim `backend/main.py` (2,650 -> 630 lines, app setup only). Deleted dead code: local pyttsx3 engine (only a `__main__` example used it), `ensure_genai` (never called, so the log always said "SDK not installed"), `assess_pronunciation` + its Azure SDK setup (never called), a second `/health` shadowed by the first, `sync_runtime_users_to_supabase_auth` (duplicate of `sync_supabase_auth_users.py`). Schema backfills (`ensure_*`, ~1,450 lines, no caller) moved to `backend/schema_maintenance.py`, runnable by hand: `python -m backend.schema_maintenance` (writes to the configured DB). `/ws/speech` moved to `routes/speech_ws_routes.py`. Same routes minus the dead `/health`; `test_main_app.py`
- [ ] Move reusable workflows from route handlers into services
- [ ] Shared API contract types between Next.js routes and backend
- [~] Move/add focused tests with each extraction (router registration + route-shadowing tests; the shadowing test found and fixed `DELETE /scenarios/sync` being captured by `/scenarios/{scenario_id}`)

## 11. Validation

- [x] One repeatable check script: `check.cmd` (pytest, lint, tsc, build; `quick` skips build)
- [x] Pagination tests (`backend/tests/test_pagination.py`): every paged route bounds `skip`/`limit` (was unbounded on trainer/trainee routes: `skip=-1` gave a Postgres 500); tied rows paged once each; owner-only rows; non-admin 403. All 13 paged queries now end their sort on `id` (4 had no `order_by` at all, so Postgres could repeat or skip rows between pages)
- Caching tests: nothing to test, no cache was added (section 8)
- [x] Speech fallback and endpoint-compatibility tests for extractions (speech fallback tests; router registration + route-shadowing tests)
