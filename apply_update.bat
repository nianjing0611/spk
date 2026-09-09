@echo off
setlocal EnableDelayedExpansion
REM ======================================================
REM  MyTool auto-update launcher (runs after Flask exits)
REM  Flow: verify Python -> wait 5s -> kill Flask on :9527 ->
REM        run apply_update.py -> find+restart launcher bat
REM ======================================================
cd /d "%~dp0"

REM ====== Smart Python lookup ======
set "PYEXE="
where py >nul 2>nul && set "PYEXE=py"
if not defined PYEXE where python >nul 2>nul && set "PYEXE=python"
if not defined PYEXE goto :PY_MISSING_UPDATE

"%PYEXE%" --version >nul 2>nul
if !errorlevel! neq 0 (
    echo [Warn] "%PYEXE%" found but not runnable [Store alias?]
    set "PYEXE="
    goto :PY_MISSING_UPDATE
)

echo.
echo ======================================================
echo   MyTool auto-update in progress. DO NOT close window.
echo   Python interpreter: !PYEXE!
echo ======================================================
echo.

REM 1) Wait for Flask HTTP response
echo [1/4] Wait for frontend response [5s] ...
timeout /t 5 /nobreak >nul

REM 2) Kill Flask on port 9527
echo [2/4] Stop old Flask service ...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr :9527 ^| findstr LISTENING') do (
    echo    Found PID=%%a, terminating ...
    taskkill /F /PID %%a >nul 2>nul
)
timeout /t 2 /nobreak >nul

REM 3) Run apply_update.py (it will restart the app automatically)
echo [3/3] Apply update package ...
"!PYEXE!" "%~dp0apply_update.py"
set RC=!errorlevel!

if !RC! NEQ 0 (
    call :UPDATE_FAILED_MSG RC_VALUE:!RC!
    pause
    exit /b !RC!
)

REM Python script already restarted the app, just close this window
echo    Update complete. Closing in 3s ...
timeout /t 3 /nobreak >nul
exit /b 0


REM ======================================================
:PY_MISSING_UPDATE
echo.
echo ======================================================
echo   [ERROR] No usable Python interpreter found
echo ======================================================
echo   1. Install Python 3.10+ from:
echo      https://www.python.org/downloads/
echo      [IMPORTANT] Tick "Add Python to PATH" in installer.
echo.
echo   2. If already installed:
echo      Go to Settings -^> Apps -^> Advanced app settings
echo      -^> App execution aliases. Disable BOTH python.exe
echo      AND python3.exe aliases [Microsoft Store stubs].
echo.
echo   3. Close ALL cmd windows, re-run this bat.
echo ======================================================
pause
exit /b 10

:UPDATE_FAILED_MSG
echo.
echo ======================================================
echo   [ERROR] Apply update failed. Exit code: %~2
echo ======================================================
echo   Details: check _updates\apply_*.log in the install dir.
echo   The software tried to auto-rollback. Please manually
echo   run the main bat to retry.
echo ======================================================
exit /b 0
