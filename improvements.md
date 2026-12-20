# Improvement Roadmap

## Startup and dependency reliability

- Use Turbopack for both production builds and development. The production build now uses Turbopack, but the development script still uses Webpack; Webpack rejects this workspace path because it contains `!`.
- Resolve the React peer dependency mismatch. `react-day-picker@8.10.1` declares peer support only through React 18, while the app uses React 19. Upgrade to a compatible release if the calendar API permits, then remove `--legacy-peer-deps`.
- Make dependency installation predictable. Use the lockfile for clean installs and document when to set `FRONTEND_INSTALL_DEPS=0` to skip installation during routine starts.
- Review launcher safety. Both launchers can terminate the process listening on their configured ports. Consider making this opt-in or clearly documenting `RESTART_IF_RUNNING`.
- Document environment setup: `.env` loading order, required Supabase values, public versus server-only keys, and the fact that `NEXT_PUBLIC_*` values are captured at build time.
- Keep a Windows startup checklist covering dependency installation, lint/build checks, backend health, and paths containing special characters.

## UI and usability

- Improve consistency in spacing, typography, colors, navigation, and reusable controls across screens.
- Check responsive layouts at common desktop, tablet, and mobile widths.
- Improve accessibility: keyboard navigation, visible focus states, semantic labels, and sufficient text/control contrast.
- Provide clear loading, empty, success, and error states so users understand what is happening and what to do next.
- Refine the existing collapsible sidebar: make its state and labels clear, preserve the preference where appropriate, and verify keyboard and mobile behavior.
- Audit the existing dark theme across every screen, chart, dialog, and notification; ensure the theme toggle is discoverable and colors remain accessible.
- Reduce visual clutter and generic/repetitive UI: strengthen information hierarchy, use concise task-specific copy, and keep decoration and cards purposeful.

## Activity logs

- Improve the activity-log reading experience with a clear timeline and human-readable actor, action, affected record, timestamp, and outcome.
- Make change details easy to inspect with a safe before/after view; continue redacting credentials and other sensitive values.
- The audit API already supports search, filters, date ranges, sorting, and pagination. Focus follow-up work on log clarity, useful event coverage, and making the existing controls easy to use rather than duplicating them.
- Verify that logs are permission-protected, useful for troubleshooting, and do not expose secrets or unnecessary personal data.

## Admin audit and operational logging

- Review audit coverage for sensitive admin actions such as role or permission changes, account resets, data exports, configuration changes, and delete/restore operations. Record the actor, target, timestamp, outcome, and request/correlation ID.
- Keep security/audit events distinct from diagnostic application logs. Use structured logs with consistent event names and severity so failures can be searched and correlated across frontend routes and backend services.
- Log denied or failed privileged actions as well as successful ones, without recording passwords, tokens, full credentials, or unnecessary personal data.
- Restrict audit-log access to authorized admins, protect records from accidental modification, and define retention/export procedures.
- Consider alerts for suspicious patterns such as repeated denied admin actions or unusual bursts of sensitive operations; tune alerts to avoid exposing private data or generating excessive noise.

## Deletion and recovery

- Require a clear confirmation step before deleting. Show what will be deleted and whether the action can be undone; use stronger confirmation for bulk or permanent deletion.
- Prefer soft deletion for recoverable records so an admin can restore them. Enforce restore permissions on the backend, record delete/restore actions in the audit log, and provide an admin recovery view.
- Define retention and permanent-purge behavior explicitly. Make clear when an item can no longer be restored, and ensure related data and files follow the same lifecycle.

## Demo mode

- Let users explore the main workflows without production credentials or real customer data. Clearly label the experience as a demo.
- Use or create a dedicated local demo database with synthetic data; initialize it automatically when missing and provide a predictable reset. Never point demo accounts at production records.
- SQLite could be used for a fully local demo, but the current backend database setup targets Supabase Postgres and the launcher rejects `USE_LOCAL_SQLITE`. Add and test an explicit SQLite-compatible database path, or use a separate local Supabase project; do not just flip the environment variable or silently fall back to production.
- Decide whether demo users can make temporary changes or whether the experience is read-only. Prevent destructive or privileged actions from affecting non-demo data.
- Mock or disable external integrations such as speech providers when demo credentials are unavailable, and show when a feature is using simulated behavior.
- Include representative sample accounts and content for the main trainee, trainer, and admin workflows without using real personal information or secrets.

## Database pagination

- Add server-side pagination to screens that display growing database lists; avoid fetching every row and slicing the results in the browser.
- Support stable sorting and filters alongside page size and page number (or cursor), and return only the requested page plus the metadata the UI needs.
- Add or review database indexes for the filters and sort orders used by those screens.
- Test boundary cases such as the first and last page, changing filters, and records being added or removed while paging.

## Reduce repeated database reads with caching

- Cache frequently requested read data for a short, explicit time-to-live, and revalidate or refresh it when that period expires.
- Invalidate or update the affected cache entries after create, update, and delete operations so users see changes promptly.
- Include the user/tenant, filters, sort order, and pagination parameters in cache keys. Never share private or permission-dependent responses across users.
- For data that changes infrequently, consider conditional revalidation using an update timestamp or version so unchanged data does not need to be transferred and reprocessed repeatedly.
- Cache image files on the user's device through browser HTTP caching where possible. Use versioned or content-hash URLs and appropriate `Cache-Control`/ETag headers so unchanged images are reused locally and changed images are fetched again.
- Keep image binaries in object/file storage rather than repeatedly reading them from database rows. If an app-managed browser cache is needed, key entries by asset ID and version, invalidate them when an image changes, and clear private/user-specific images on logout.
- Measure database request counts and cache hit rates before and after the change; verify that cached responses remain fresh after mutations and do not bypass authorization.

## Speech provider options

- Deepgram provides speech-to-text and text-to-speech APIs ([Deepgram docs](https://docs.deepgram.com/)). It could be evaluated for general transcription and generated audio, but it is not currently integrated into this project.
- The project currently has Google, Whisper, and Vosk transcription paths, plus Gemini, OpenAI, and Azure TTS paths. Add Deepgram as a provider behind the existing service boundaries rather than coupling provider calls directly to route handlers.
- Compare providers using representative recordings, supported languages and voices, streaming needs, latency, cost, and audio quality before choosing a default.
- Preserve the Azure pronunciation-assessment flow if it is required. Deepgram word-confidence values indicate transcription confidence, not necessarily learner pronunciation quality ([Deepgram confidence docs](https://developers.deepgram.com/docs/confidence)); validate assessment requirements separately before replacing Azure.
- Keep provider credentials server-side and add tests for configured, unavailable, and failing providers, including fallback behavior.

## Code structure

- Split oversized backend modules incrementally by business capability. `backend/routes/call_simulation_routes.py` is about 9,600 lines, `backend/routes/admin_routes.py` about 2,700 lines, and `backend/main.py` about 2,300 lines. Extract coherent endpoint groups into focused route modules and keep application setup in `main.py`.
- Keep route handlers focused on HTTP concerns such as request validation, authorization, and response mapping. Put reusable workflows in services and database access behind the existing persistence helpers where practical.
- Preserve the frontend's existing feature-oriented organization (`admin`, `trainer`, `trainee`, shared components, and `app/lib`). Keep new feature UI, API access, and types close to their feature while reusing shared primitives instead of duplicating them.
- Define and validate API contracts between the Next.js routes and backend so request/response types do not drift between frontend and backend.
- When extracting a module, add or move focused tests with it and preserve endpoint behavior; avoid a large one-shot restructure.

## Validation

- Keep a repeatable check for linting, production builds, and relevant tests.
- For pagination and caching, verify response correctness, mutation invalidation, authorization boundaries, and behavior when cached data expires.
- For speech-provider changes and backend module extractions, test provider fallback and endpoint compatibility.
