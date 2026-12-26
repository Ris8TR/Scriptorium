@echo off
setlocal
title Scriptorium (Alexandria)
cd /d "%~dp0app"

if not exist "env\Scripts\python.exe" (
    call :create_env
    if errorlevel 2 (
        pause
        exit /b 0
    )
)
if not exist "env\Scripts\python.exe" (
    echo.
    echo [ERROR] Could not create the Python environment in "%~dp0app\env".
    echo Check the messages above, then run this file again.
    pause
    exit /b 1
)

if "%ALEXANDRIA_PORT%"=="" set ALEXANDRIA_PORT=4200

rem If the server is already running, only open the browser instead of starting a second one
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort %ALEXANDRIA_PORT% -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if not errorlevel 1 (
    echo Scriptorium is already running: opening the browser.
    start http://127.0.0.1:%ALEXANDRIA_PORT%
    timeout /t 3 >nul
    exit /b 0
)

rem Python 3.10 and 3.11 environments: offer the update (nothing happens after 20 s)
"env\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)"
if errorlevel 1 call :offer_update

rem Hide the harmless Hugging Face warning about symlinks
set HF_HUB_DISABLE_SYMLINKS_WARNING=1

echo Starting Scriptorium on http://127.0.0.1:%ALEXANDRIA_PORT% ...
echo Close this window or press CTRL+C to stop it.
echo.

rem Open the browser after a few seconds, while the server starts
start "" /b cmd /c "timeout /t 6 /nobreak >nul & start http://127.0.0.1:%ALEXANDRIA_PORT%"

"env\Scripts\python.exe" app.py

echo.
echo The server has stopped.
pause
exit /b 0


rem ---------------------------------------------------------------------------
rem First run: no app\env yet. Ask which GPU this PC uses and run the matching
rem installer; each one shows the download size and asks before starting.
rem ---------------------------------------------------------------------------
:create_env
echo Python environment not found in "%~dp0app\env": it must be created once.
:choose_gpu
echo.
echo Which GPU should Scriptorium use?
echo   1 = NVIDIA  ^(CUDA^)
echo   2 = AMD Radeon  ^(ROCm^)
echo   3 = Cancel
echo.
choice /c 123 /n /m "Choose 1, 2 or 3: "
if errorlevel 3 (
    echo Setup cancelled.
    exit /b 2
)
if errorlevel 2 (
    call "%~dp0install\windows_rocm.bat"
) else (
    call "%~dp0install\windows_cuda.bat"
)
set "SETUP_RC=%errorlevel%"
rem The installers change directory: come back to app
cd /d "%~dp0app"
exit /b %SETUP_RC%


rem ---------------------------------------------------------------------------
rem The environment works but its Python is old. The installer builds the new one
rem beside it and swaps them only if the new one passes the checks, so whatever
rem happens there is still an environment to start with.
rem ---------------------------------------------------------------------------
:offer_update
echo.
echo Your Python environment uses an old Python version that no longer gets
echo security fixes. The update downloads about 4 GB, keeps the old environment
echo as a backup and does not touch your books, scripts and voices.
choice /c YN /t 20 /d N /m "Update it now (No in 20 seconds)"
if errorlevel 2 exit /b 0
call :choose_gpu
if errorlevel 1 (
    echo.
    echo Not updated: starting with the environment you already have.
)
exit /b 0
