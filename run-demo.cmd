@echo off
setlocal
rem Demo mode: local SQLite database with fictional sample data. Never touches Supabase or paid APIs.
rem Usage: run-demo.cmd          start (keeps changes from the last demo)
rem        run-demo.cmd reset    wipe the demo database and reseed it first
rem Backend: http://127.0.0.1:8100   Frontend: http://127.0.0.1:3100

set "ROOT=%~dp0"
set "PY=%ROOT%backend\venv\Scripts\python.exe"
if not defined DEMO_BACKEND_PORT set "DEMO_BACKEND_PORT=8100"
if not defined DEMO_FRONTEND_PORT set "DEMO_FRONTEND_PORT=3100"

if not exist "%PY%" (
  echo [demo] backend\venv not found. Run run-backend.cmd once first to create it.
  exit /b 1
)

if /i "%~1"=="reset" (
  if exist "%ROOT%backend\demo\demo.db" del /q "%ROOT%backend\demo\demo.db"
  echo [demo] Demo database wiped. It is reseeded on backend start.
)

rem The root .env is deliberately not loaded here; the backend also blanks every
rem Supabase/Azure/Gemini/Google/OpenAI variable when DEMO_MODE=1.
start "SEMP demo backend" cmd /k "cd /d "%ROOT%" && set DEMO_MODE=1&& "%PY%" -m uvicorn backend.main:app --host 127.0.0.1 --port %DEMO_BACKEND_PORT%"

start "SEMP demo frontend" cmd /k "cd /d "%ROOT%frontend" && set NEXT_PUBLIC_DEMO_MODE=1&& set BACKEND_URL=http://127.0.0.1:%DEMO_BACKEND_PORT%&& set NEXT_PUBLIC_BACKEND_URL=http://127.0.0.1:%DEMO_BACKEND_PORT%&& set NEXT_TELEMETRY_DISABLED=1&& npx next dev --turbopack -H 127.0.0.1 -p %DEMO_FRONTEND_PORT%"

echo [demo] Starting. Open http://127.0.0.1:%DEMO_FRONTEND_PORT% once both windows are ready.
echo [demo] Admin    admin@spv-demo.edu.ph   / DemoAdmin2026
echo [demo] Trainer  trainer@spv-demo.edu.ph / DemoTrainer2026
echo [demo] Trainee  trainee@spv-demo.edu.ph / DemoTrainee2026
exit /b 0
