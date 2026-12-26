@echo off
rem ---------------------------------------------------------------------------
rem Last step of windows_cuda.bat and windows_rocm.bat (current folder: app).
rem Checks app\env_new and, only if it works, puts it in the place of app\env.
rem The previous environment, if any, is kept as app\env_old.
rem Exit codes: 0 = app\env is the new environment, 1 = app\env was not touched.
rem ---------------------------------------------------------------------------
setlocal
set "LIKE="
if exist "env\Scripts\python.exe" set "LIKE=--like env\Scripts\python.exe"

echo.
echo Checking the new environment ...
"env_new\Scripts\python.exe" "%~dp0check_env.py" %LIKE%
if errorlevel 1 (
    echo [ERROR] The new environment did not pass the check.
    exit /b 1
)

if not exist "env" goto :activate
set "ENV_DIR=%CD%\env\"
powershell -NoProfile -Command "if (Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($env:ENV_DIR, 'OrdinalIgnoreCase') }) { exit 1 }"
if errorlevel 1 (
    echo [ERROR] app\env is in use: close Scriptorium and run this file again.
    exit /b 1
)
if exist "env_old" rmdir /s /q "env_old"
call :rename env env_old
if errorlevel 1 (
    echo [ERROR] app\env is in use: close Scriptorium and run this file again.
    exit /b 1
)

:activate
call :rename env_new env
if errorlevel 1 (
    if exist "env_old" if not exist "env" ren "env_old" "env"
    echo [ERROR] Could not rename app\env_new.
    exit /b 1
)
if exist "env_old" (
    echo.
    echo The previous environment is kept in app\env_old. When you are happy with
    echo the new one you can delete that folder ^(about 8 GB^). To go back: delete
    echo app\env and rename app\env_old to env.
)
exit /b 0

rem An antivirus may hold files just written for a few seconds: try a few times
:rename
for /l %%I in (1,1,5) do (
    if exist "%~1" ren "%~1" "%~2" 2>nul
    if not exist "%~1" exit /b 0
    ping -n 3 127.0.0.1 >nul
)
exit /b 1
