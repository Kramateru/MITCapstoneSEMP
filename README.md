# Speech-Enabled BPO Platform

Speech-enabled BPO training platform with a Next.js frontend, a FastAPI backend, and Supabase as the production database, auth store, storage layer, and selected realtime backend.

## Architecture

- `frontend/`: Next.js application
- `backend/`: FastAPI API and service layer
- `supabase/`: SQL schema and migration helpers
- `run-backend.cmd`: production backend launcher
- `run-frontend.cmd`: production frontend launcher

## Required Environment

Store the production values in the repo root `.env` or `backend/.env`. The backend accepts both `SUPABASE_SERVICE_ROLE_KEY` and `SUPABASE_SERVICE_KEY`; set both to the same service-role secret so local scripts, Docker startup, Render, and server-only Next routes all resolve the same admin credential.

```env
USE_LOCAL_SQLITE=0
DATABASE_URL=postgresql://<supabase-postgres-connection>
SUPABASE_URL=https://<project>.supabase.co
SUPABASE_PUBLISHABLE_KEY=<publishable-or-anon-key>
SUPABASE_SERVICE_ROLE_KEY=<service-role-or-sb_secret-key>
SUPABASE_SERVICE_KEY=<service-role-or-sb_secret-key>
NEXT_PUBLIC_SUPABASE_URL=https://<project>.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<publishable-or-anon-key>
NEXT_PUBLIC_SUPABASE_ANON_KEY=<publishable-or-anon-key>
VITE_SUPABASE_URL=https://<project>.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=<publishable-or-anon-key>
CALL_SIMULATION_STORAGE_BUCKET_NAME=recordings
CALL_SIMULATION_ASSET_BUCKET_NAME=call-simulation-audio
MICROLEARNING_STORAGE_BUCKET_NAME=microlearning-audio
# Set to false in production. Critical uploads for profile images,
# microlearning audio/assets, and call simulation assets require Supabase storage.
ALLOW_LOCAL_MEDIA_FALLBACK=false
SECRET_KEY=<32+ character secret>
BACKEND_URL=http://127.0.0.1:8000
FRONTEND_URL=http://localhost:3000
```

Frontend-only env files such as `frontend/.env.local` must contain only the public values:

```env
NEXT_PUBLIC_SUPABASE_URL=https://<project>.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<publishable-or-anon-key>
NEXT_PUBLIC_SUPABASE_ANON_KEY=<publishable-or-anon-key>
VITE_SUPABASE_URL=https://<project>.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=<publishable-or-anon-key>
NEXT_PUBLIC_BACKEND_URL=https://<your-backend-host>
```

Never place the Supabase service-role key in a frontend env file.

## Render Environment

Backend service:

- `SUPABASE_URL`
- `SUPABASE_PUBLISHABLE_KEY`
- `SUPABASE_SERVICE_ROLE_KEY`
- `SUPABASE_SERVICE_KEY`
- `DATABASE_URL`
- `CALL_SIMULATION_STORAGE_BUCKET_NAME`
- `CALL_SIMULATION_ASSET_BUCKET_NAME`
- `MICROLEARNING_STORAGE_BUCKET_NAME`
- `ALLOW_LOCAL_MEDIA_FALLBACK`
- `BACKEND_URL`
- `FRONTEND_URL`
- `ENABLE_LOCAL_TTS=1`
- `DEEPGRAM_API_KEY` (optional): Deepgram speech-to-text. When set it is tried first; if it fails, the next configured provider (Google, then OpenAI Whisper) is used. `DEEPGRAM_MODEL` defaults to `nova-3`

Frontend service:

- `SUPABASE_URL`
- `NEXT_PUBLIC_SUPABASE_URL`
- `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`
- `NEXT_PUBLIC_SUPABASE_ANON_KEY`
- `VITE_SUPABASE_URL`
- `VITE_SUPABASE_PUBLISHABLE_KEY`
- `BACKEND_URL`
- `NEXT_PUBLIC_BACKEND_URL`

Expected Render startup behavior:

- The backend log should report `Supabase admin storage configuration detected.`
- The warning `Supabase service role key is not configured...` should not appear once either service-key variable is set.
- Trainer microlearning audio uploads should write to the `microlearning-audio` bucket.
- Profile image uploads should write to the `profile-pictures` bucket.

## Storage Buckets

Verify these buckets exist in Supabase Storage:

- `microlearning-audio`
- `profile-pictures`
- `recordings`
- `call-simulation-audio`
- `attachments`

Use `supabase/storage_bucket_alignment.sql` in the Supabase SQL editor to align the bucket and policy setup when provisioning a fresh project.

## Run the Program from Terminal

Use two terminal windows from the project root to start the current checked-in backend and frontend in production mode.

### Current / Production mode (recommended)

Open a PowerShell terminal at the project root:

```powershell
cd "<path-to-repo>"
```

Start the backend:

```powershell
.\run-backend.cmd
```

Open a second PowerShell terminal and start the frontend:

```powershell
.\run-frontend.cmd
```

These launcher scripts load the environment, rebuild the current code, and start the backend/frontend in the same way the live production workflow is expected to run.

### Manual startup commands

If you prefer to start them manually, use these commands:

Backend:

```powershell
$env:USE_LOCAL_SQLITE = "0"
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

Frontend:

```powershell
cd frontend
npm install
npm run dev
```

### Access URLs

- Frontend login: `http://localhost:3000/login`
- Backend docs: `http://127.0.0.1:8000/docs`

## What The Launchers Do

Env files load in this order; with the default `ENV_FILE_OVERRIDE=1`, later files win over earlier files and over shell variables. Set `ENV_FILE_OVERRIDE=0` to let existing shell variables win.

| Launcher | Load order |
| --- | --- |
| `run-backend.cmd` | `backend/.env`, `backend/.env.local`, `.env`, `.env.local` |
| `run-frontend.cmd` | the four above, then `frontend/.env`, `frontend/.env.local` |

Backend (`run-backend.cmd`):

- Locked to Supabase/Postgres: it exits if `USE_LOCAL_SQLITE` is not `0`.
- Requires `SUPABASE_URL` (or a `*_SUPABASE_URL` alias) and `SUPABASE_SERVICE_ROLE_KEY`. Both stay server-only.
- Uses `backend/venv` or `venv` if present, otherwise `python` / `py -3` on `PATH`.
- Installs `backend/requirements.txt` only when `BACKEND_REQUIREMENTS_INSTALL=1`.
- Compiles the backend first (`BACKEND_PRESTART_COMPILE=0` skips it), then validates Supabase and syncs local users into `auth.users`.

Frontend (`run-frontend.cmd`):

- Requires `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` (or their aliases). These are public keys; never put the service-role key in a `frontend/` env file.
- `NEXT_PUBLIC_*` values are inlined at build time. After changing one, rebuild (do not use `SKIP_FRONTEND_BUILD=1`).
- Runs `npm install` against `package-lock.json` on every start. Set `FRONTEND_INSTALL_DEPS=0` to skip it when dependencies have not changed. For a clean install, run `npm ci` in `frontend/`.
- Waits up to 60 s for `BACKEND_URL/health` (`WAIT_FOR_BACKEND=0` skips it), deletes `.next`, builds, then runs `next start`.

Both launchers:

- **`RESTART_IF_RUNNING=1` (default) force-kills whatever process listens on the target port** (`8000` backend, `3000` frontend), even if it is not this app. Set `RESTART_IF_RUNNING=0` to fail instead.
- Warn when the Supabase URL and keys belong to different projects. `STRICT_SUPABASE_PROJECT_CHECK=1` makes this an error.

### Windows startup checklist

1. Python 3 and Node.js are on `PATH`; `backend/requirements.txt` is installed (or run once with `BACKEND_REQUIREMENTS_INSTALL=1`).
2. Env files contain the Supabase URL, publishable key, and service-role key for the same project.
3. Start `run-backend.cmd`, then confirm `http://127.0.0.1:8000/health` responds.
4. Start `run-frontend.cmd`.
5. Before committing, run `check.cmd` from the repo root: backend tests (pytest, installed from `backend/requirements-dev.txt` on first run), frontend lint, type check and production build. `check.cmd quick` skips the build. The build rewrites `frontend/.next`, so stop a running production frontend first.
6. Paths with special characters (for example `!`) work with Turbopack, which both `npm run dev` and `npm run build` use. Do not switch back to `--webpack`.
7. If `npm run dev` starts returning 500 with `Parsing CSS source code failed` and a garbled class name, stop the dev server, delete `frontend/.next/dev`, and start it again. This is a Tailwind/Turbopack dev-only bug ([tailwindcss#20368](https://github.com/tailwindlabs/tailwindcss/issues/20368)); production builds are not affected.

## Audit Trail and Logs

Two separate streams:

- **Audit trail**: the `audit_logs` table, shown at Admin > Audit Trail. It records who did what, to which record, when, the outcome, and Before/After values. Every changing `/api` request is written (including denied 401/403 ones), plus detailed admin actions (`log_admin_action`) and audit exports (`audit_export`). Values whose key looks secret (`password`, `token`, `secret`, `api_key`, ...) are stored as `[REDACTED]`.
- **Diagnostic logs**: backend stdout, format `LEVEL:logger:[request_id] message`. Use them for errors and debugging, not for audit questions.

Every API response carries an `X-Request-ID` header. The same ID is on the audit rows and the log lines from that request, so you can go from one to the other.

Access and tamper protection:

- All `/api/audit/*` routes require an admin. The API has no update or delete route for audit rows.
- The backend's database role can still change `audit_logs` directly. Anyone with Supabase SQL access can too, so limit who has it.

Retention and export procedure (manual, no automatic purge):

1. At the end of each term, open Admin > Audit Trail, set the date range, and click Export. Store the CSV with the school records.
2. Only after the export is stored, remove old rows in the Supabase SQL editor, for example:
   ```sql
   delete from audit_logs where "timestamp" < now() - interval '1 year';
   ```
3. Pick the retention period with the school before purging. The one year above is only an example.

## Recently Deleted

Deletes are soft: the record is marked inactive and hidden, nothing is erased. This covers users, microlearning modules, topic categories, assessment categories, lines of business, MCQ categories, questions and assigned assessments, and call scenario variations.

- Admin > Recently Deleted lists everything deleted in the last 30 days, with who deleted it. Restore puts it back as it was. An MCQ category brings back only the questions and assessments that its delete switched off.
- Each delete and restore is an audit row (`record_deleted`, `record_restored`). The list is read from those rows, so keep at least 30 days of audit history when purging.
- After 30 days an item leaves the list and stays inactive. "Remove expired modules" permanently deletes expired microlearning modules with their assignments, accomplishments and storage files (`record_purged`). It runs only when an admin clicks it.
- Deleting a call scenario unpublishes and archives it. Archived scenarios are not in this list.

## Demo Mode

`run-demo.cmd` starts a self-contained demo for presentations. Backend: `http://127.0.0.1:8100`. Frontend: `http://127.0.0.1:3100`.

- Data lives in a local SQLite file, `backend/demo/demo.db` (gitignored), created and seeded with sample data on first start. It never connects to Supabase, Azure, Gemini, Google or OpenAI: those variables are blanked in demo mode.
- Changes are allowed and kept until you run `run-demo.cmd reset`, which deletes the file.
- Speech: text to speech uses the local Windows voice. Transcription falls back to an offline heuristic, and its results carry a "No live ASR provider" warning.
- The login page lists the demo accounts, and the sidebar shows a "Demo" badge.

| Role | Email | Password |
| --- | --- | --- |
| Admin | `admin@spv-demo.edu.ph` | `DemoAdmin2026` |
| Trainer | `trainer@spv-demo.edu.ph` | `DemoTrainer2026` |
| Trainee | `trainee@spv-demo.edu.ph` | `DemoTrainee2026` |

## Default Accounts

| Role | Email | Password |
| --- | --- | --- |
| Admin | `admin@stpetervelle.edu.ph` | `SPVAdmin2026` |
| Trainer | `trainer@stpetervelle.edu.ph` | `SPVTrainer2026` |
| Trainee | `mcureta@fatima.edu.ph` | `SPVTrainee2026` |
