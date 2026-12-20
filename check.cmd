@echo off
setlocal
rem One repeatable check: backend tests, frontend lint, type check, production build.
rem Usage: check.cmd          full check
rem        check.cmd quick    skip the production build (it rewrites frontend\.next)

set "ROOT=%~dp0"
set "PY=%ROOT%backend\venv\Scripts\python.exe"

if not exist "%PY%" (
  echo [check] backend\venv not found. Run run-backend.cmd once first.
  exit /b 1
)

"%PY%" -c "import pytest, pyflakes" 2>nul || (
  echo [check] Installing pytest and pyflakes into backend\venv...
  "%PY%" -m pip install -q -r "%ROOT%backend\requirements-dev.txt" || exit /b 1
)

echo [check] 1/4 Backend tests
"%PY%" -m pytest "%ROOT%backend\tests" -q -p no:cacheprovider -W ignore::DeprecationWarning || goto :failed

pushd "%ROOT%frontend"
echo [check] 2/4 Frontend lint
call npm run lint || (popd & goto :failed)

echo [check] 3/4 Frontend type check
call npx tsc --noEmit -p . || (popd & goto :failed)

if /i "%~1"=="quick" (
  echo [check] 4/4 Build skipped ^(quick^)
) else (
  echo [check] 4/4 Frontend production build
  call npm run build || (popd & goto :failed)
)
popd

echo [check] All checks passed.
exit /b 0

:failed
echo [check] FAILED. See the output above.
exit /b 1
