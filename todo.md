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

- [ ] Audit spacing, typography, colors, navigation, shared controls for consistency
- [x] Page scrolling: `<main>` had `overflow-y-auto overscroll-contain` without a bounded height, which blocked wheel/touch scroll. Now the document scrolls; desktop sidebar is `sticky` full-height; no horizontal overflow (checked at 1440 and 390 on admin users/audit trail, trainee dashboard)
- [x] Shell polish (unslop): sidebar 264px (72px collapsed), 40px nav rows in one icon column, sentence-case section labels, no glow/wash/tiles/hover lift, one active style; theme toggle and collapse button moved to the sidebar footer; header is breadcrumbs + title + profile only (role pills and repeated role blurbs removed)
- [x] Uppercase tracked labels neutralised app-wide in pages and dialogs (certificate preview keeps its caps); kicker pill is regular weight, no tracking
- [x] Toasts follow the app theme; chart tooltips, grid lines, axis text use theme tokens
- [x] Tablet width (820px): no horizontal scroll on admin analytics, audit trail, coaching
- [x] Search inputs: shared `Input` padding no longer overrides `pl-9`, so icons don't cover text
- [x] Settings race: slow settings load or older save no longer overwrites a newer theme/sidebar change
- [ ] Check layouts at tablet width and on trainer screens
- [x] Shell a11y: closed off-canvas sidebar no longer tabbable (`invisible`); removed stray focusable `aria-hidden` button
- [ ] Accessibility per screen: keyboard nav, visible focus, labels, contrast
- [ ] Loading, empty, success, error states on every data screen
- [x] Sidebar: header collapse/expand button (desktop), labelled, `aria-expanded`, saved via `saveUserSettings` with rollback on failure
- [x] Theme toggle in header (light/dark), saved to account
- [x] Dark theme: shell background and top-nav cards use tokens; `globals.css` dark fallbacks for `bg-slate-50/100`, `bg-white/72..96`, `*-50/*-100` tints, `*-200` borders, `*-700..900` tint text
- [x] Dark theme: Tailwind `dark:` classes now follow the app's `.dark` class (`@custom-variant dark`), not only the OS setting
- [x] Dark theme: body, shared surface classes (`workspace-shell`, `data-card`, `metric-card`, …), status pills, kicker labels, white-gradient `bg-[linear-gradient(...)]` panels, `text-slate-950`
- [ ] Dark theme: visually check charts, dialogs, toasts, certificate preview
- [x] Clutter: removed "Live Workspace" badge and "N Links" pill
- [ ] Cut clutter per screen: hierarchy, concise copy, purposeful cards

## 3. Activity logs

- [x] Log table shows the event description under the action
- [x] Detail dialog: summary line (actor, role, time, status, severity), Before/After table of changed fields, only filled-in details, raw JSON collapsed; session id truncated
- [x] Redaction now matches key fragments (`password`, `token`, `secret`, `api_key`, `authorization`, `credential`, `private_key`) at any depth; `backend/tests/test_audit_sanitize.py`
- [x] All `/api/audit/*` routes use `require_admin`; API is read-only (no update/delete)
- [x] Successful "View" events (every API GET) stay recorded but are hidden by default (`hide_views`, server-side so paging/totals/export match); "Show page views" checkbox; failed views always visible; `backend/tests/test_audit_filters.py`
- [ ] Verify the "Show page views" toggle against the live backend after restarting it
- [ ] Make existing search/filter/date/sort/pagination controls easier to use

## 4. Admin audit and operational logging

- [x] Audit coverage: `log_admin_action` now also writes AuditLog (Before/After split, warning on delete/deactivate/role); audit exports logged as `audit_export`
- [x] Record actor, target, timestamp, outcome, request/correlation ID (`X-Request-ID` per request, shared by every row from that request)
- [x] Separate audit events from diagnostic logs; log lines now carry `[request_id]` (README: Audit Trail and Logs)
- [x] Log denied and failed privileged actions, without credentials (middleware already logs 401/403; sanitizer redacts secret-like keys)
- [x] Admin-only access, tamper protection, retention/export procedure (documented; purge is manual, retention period still to agree with school)
- [ ] Optional: alerts for repeated denied actions or bursts of sensitive operations

## 5. Deletion and recovery

- [ ] Decide: which records get soft delete, retention period, purge rules
- [ ] Confirmation dialog showing what is deleted and whether it is undoable; stronger confirm for bulk/permanent
- [ ] Soft delete + backend-enforced restore permission + admin recovery view
- [ ] Audit-log delete and restore
- [ ] Related data and files follow the same lifecycle

## 6. Demo mode

- [ ] Decide: SQLite path vs separate local Supabase project
- [ ] Decide: read-only demo vs temporary changes
- [ ] Dedicated demo DB with synthetic data, auto-init, predictable reset; never touches production
- [ ] Clear "Demo" label in UI
- [ ] Mock or disable speech providers without credentials; show simulated state
- [ ] Sample trainee, trainer, admin accounts and content (no real personal data)

## 7. Database pagination

- [x] List screens that fetch all rows and slice in the browser: trainer assessment studio, trainer live analytics, trainee assessment workspace (via `/trainer/bootstrap`, `/trainee/dashboard`). Measured 2026-12-20: 4 users, 3 assessments, 15 questions, so left client-side. Revisit when attempts reach the thousands
- [x] Server-side page/size: audit log already paged; now sorts by `timestamp, id` so ties never skip or repeat a row. Users, scenarios, sessions already take skip/limit
- [x] Indexes for those filters and sorts (audit_logs already indexed on every filter column + timestamp)
- [x] Test first/last page, filter changes (`test_pages_with_equal_timestamps_cover_every_row_once`)

## 8. Caching

- [x] Baseline: trainer bootstrap 13 queries ~2.7-3.3 s, trainee dashboard 10 queries ~2.1 s from this PC. `select 1` = 220 ms: cost is distance to Supabase `us-east-1`, not query count or load
- [ ] Short-TTL cache: skipped for now. Polling is 45-60 s per tab, so a short TTL would rarely hit. Bigger win: run Render in `virginia` (same region as Supabase), needs a new Render service
- [ ] Cache keys include user/tenant, filters, sort, page; never share permission-dependent responses
- [ ] Conditional revalidation (updated_at / version) for rarely changing data
- [x] Images: uploads go to Supabase Storage (signed URLs); DB `file_bytes` copy is only a fallback, now served `private, max-age=31536000, immutable` (insert-only, id = version); proxy keeps it
- [ ] Re-measure hit rate; verify freshness after mutations and authorization

## 9. Speech providers

- [ ] Optional: add Deepgram behind existing transcription/TTS service boundaries
- [ ] Compare providers on real recordings: languages, voices, streaming, latency, cost, quality
- [ ] Keep Azure pronunciation assessment unless requirements are re-validated
- [ ] Tests for configured, unavailable, failing providers and fallback; keys server-side

## 10. Code structure

- [~] Split `backend/routes/call_simulation_routes.py`: route groups moved to `call_simulation_{scenario,setup,session,reporting}_routes.py` (10,659 -> 5,417 lines, all on the same router; routes/OpenAPI/order verified identical). Still open: the ~5,400 lines of shared helpers
- [ ] Split `backend/routes/admin_routes.py` (~2,700 lines)
- [ ] Slim `backend/main.py` (~2,300 lines) to app setup
- [ ] Move reusable workflows from route handlers into services
- [ ] Shared API contract types between Next.js routes and backend
- [~] Move/add focused tests with each extraction (router registration + route-shadowing tests; the shadowing test found and fixed `DELETE /scenarios/sync` being captured by `/scenarios/{scenario_id}`)

## 11. Validation

- [x] One repeatable check script: `check.cmd` (pytest 45 tests, lint, tsc, build; `quick` skips build)
- [ ] Pagination/caching tests: correctness, invalidation, auth boundaries, expiry
- [ ] Speech fallback and endpoint-compatibility tests for extractions
