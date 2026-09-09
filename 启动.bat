@echo off
if "%~1"=="" (
    start "MyTool" cmd /k ""%~f0" _inner_run_"
    exit /b
)
if "%~1"=="_inner_run_" shift

setlocal
set "BASE=%~dp0"

REM ====== Smart Python lookup: prefer py launcher, then python ======
REM ====== CRITICAL: must verify the exe actually works, because Windows may
REM ====== return the Microsoft Store fake alias for "python" via "where".
set "PYEXE="
where py >nul 2>nul && set "PYEXE=py"
if not defined PYEXE where python >nul 2>nul && set "PYEXE=python"
if not defined PYEXE goto :NO_PYTHON

REM Verify the found interpreter actually runs (catches Store alias hijack)
"%PYEXE%" --version >nul 2>nul
if %errorlevel% neq 0 (
    echo [Warn] "%PYEXE%" found on PATH but does not run [Microsoft Store alias?]
    echo.
    set "PYEXE="
    goto :NO_PYTHON
)

:HAS_PYTHON
echo [Detect] Using Python interpreter: %PYEXE%
"%PYEXE%" --version
echo.

echo ============================================
echo   Start MyTool service
echo   After start, open http://127.0.0.1:9527/
echo ============================================
echo Current dir: %BASE%
echo.

if not exist "%BASE%app.py" (
    echo [ERROR] app.py not found.
    echo Please verify the distribution package is complete.
    goto :END
)

if not exist "%BASE%config.json" (
    if exist "%BASE%config.example.json" (
        copy "%BASE%config.example.json" "%BASE%config.json" >nul
        echo [First run] Copied config.example.json -^> config.json
        echo Please fill in your DeepSeek API Key in the web settings page.
        echo.
    )
)

REM ==== Check dependency: flask ====
"%PYEXE%" -c "import flask" >nul 2>&1
if %errorlevel% neq 0 (
    echo [Notice] Python dependencies not installed yet.
    echo Will auto-run installer now ...
    echo.
    REM Upgrade pip
    echo [1/2] Upgrade pip...
    "%PYEXE%" -m pip install --upgrade pip
    echo.
    echo [2/2] Install Python dependencies...
    "%PYEXE%" -m pip install -r "%BASE%requirements.txt"
    if %errorlevel% neq 0 (
        echo.
        echo [ERROR] Dependency install failed. Screenshot the output above.
        echo Try running "An Zhuang Yi Lai.bat" manually.
        goto :END
    )
    echo Dependencies installed.
    echo.
)

echo Starting Flask service...
echo ============================================
echo   URL  : http://127.0.0.1:9527/
echo   Stop : Close this window
echo ============================================
echo.
"%PYEXE%" "%BASE%app.py"
echo.
echo Python app.py exited. Return code: %errorlevel%

goto :END

REM ============================================================
REM  NO_PYTHON: auto-install Python, then relaunch
REM ============================================================
:NO_PYTHON
echo.
echo ============================================
echo   Python not found on this computer
echo   Will try to auto-install Python 3.12 ...
echo ============================================
echo.

REM --- Strategy 1: winget (Win10 2004+ / Win11 built-in) ---
where winget >nul 2>nul
if %errorlevel% neq 0 goto :TRY_DOWNLOAD

echo [Strategy 1/2] Using winget to install Python 3.12 ...
echo    This may take 1-3 minutes depending on network.
echo.
winget install Python.Python.3.12 --accept-package-agreements --accept-source-agreements --silent
if %errorlevel% equ 0 goto :PY_INSTALLED_OK
echo.
echo    winget install returned error code %errorlevel%
echo    Falling back to direct download ...
echo.

REM --- Strategy 2: direct download + silent install ---
:TRY_DOWNLOAD
echo [Strategy 2/2] Downloading Python 3.12.10 installer ...
echo    File size ~28 MB, please wait ...

if "%PROCESSOR_ARCHITECTURE%"=="AMD64" goto :DL_64BIT
if "%PROCESSOR_ARCHITEW6432%"=="AMD64" goto :DL_64BIT
set "PY_URL=https://www.python.org/ftp/python/3.12.10/python-3.12.10.exe"
set "PY_INST=%TEMP%\python-3.12.10-x86.exe"
goto :DL_START

:DL_64BIT
set "PY_URL=https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
set "PY_INST=%TEMP%\python-3.12.10-amd64.exe"

:DL_START
echo    URL: %PY_URL%
powershell -NoProfile -Command "try { [Net.ServicePoint.Manager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%PY_URL%' -OutFile '%PY_INST%' -UseBasicParsing } catch { Write-Host 'ERROR:' $_.Exception.Message; exit 1 }"
if not exist "%PY_INST%" goto :INSTALL_FAILED
echo    Download OK.
echo.

echo Running silent install [PrependPath=1] ...
"%PY_INST%" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_test=0
if %errorlevel% equ 0 goto :PY_INSTALLED_OK

echo    Quiet install returned %errorlevel%, trying passive mode ...
"%PY_INST%" /passive InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_test=0
if %errorlevel% equ 0 goto :PY_INSTALLED_OK

goto :INSTALL_FAILED

:PY_INSTALLED_OK
echo.
echo ============================================
echo   Python installed successfully!
echo   Relaunching to pick up new PATH ...
echo ============================================
timeout /t 3 /nobreak >nul
start "MyTool" cmd /k ""%~f0" _inner_run_"
exit /b

:INSTALL_FAILED
echo.
echo ============================================
echo   [ERROR] Auto-install failed
echo ============================================
echo.
echo   Please install Python 3.10+ manually:
echo.
echo   STEP 1 - Download from:
echo     https://www.python.org/downloads/
echo     [CRITICAL] CHECK "Add Python to PATH" during install.
echo.
echo   STEP 2 - Turn OFF Windows App execution aliases:
echo     Settings -^> Apps -^> Advanced app settings
echo     -^> App execution aliases
echo     Disable BOTH python.exe AND python3.exe.
echo.
echo   STEP 3 - Close ALL cmd windows, run this bat again.
echo ============================================
echo.
exit /b 0

:END
echo.
echo ===== Window kept. Scroll up to check output. =====
echo Press any key to close this window.
pause >nul
endlocal
