@echo off
rem ---------------------------------------------------------------------------
rem Scriptorium: creates app\env for NVIDIA GPUs (PyTorch CUDA 12.8).
rem Same steps as the Pinokio installer (install.js + torch.js, see README).
rem start_windows.bat calls it when app\env is missing; it can also be run alone.
rem Exit codes: 0 = ready, 1 = failed, 2 = cancelled by the user.
rem ---------------------------------------------------------------------------
setlocal
title Scriptorium - setup NVIDIA (CUDA)
set "APP_DIR=%~dp0..\app"
for %%I in ("%APP_DIR%") do set "APP_DIR=%%~fI"
cd /d "%APP_DIR%"

rem The new environment is built in env_new, beside the one in use, and takes
rem its place only at the end (activate_env.bat). An environment with a Python
rem that still gets security fixes is left alone.
set "UPGRADE="
if exist "env\Scripts\python.exe" (
    "env\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)"
    if not errorlevel 1 (
        echo The environment already exists in "%APP_DIR%\env".
        echo To reinstall it, delete that folder and run this file again.
        exit /b 1
    )
    set "UPGRADE=1"
)
if not defined UPGRADE goto :intro
rem Windows would let the folder be renamed under a running program: look for one
set "ENV_DIR=%CD%\env\"
powershell -NoProfile -Command "if (Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($env:ENV_DIR, 'OrdinalIgnoreCase') }) { exit 1 }"
if errorlevel 1 (
    echo [ERROR] app\env is in use: close Scriptorium and run this file again.
    exit /b 1
)

:intro
echo.
echo ===========================================================
echo  Scriptorium setup for NVIDIA GPUs ^(CUDA 12.8^)
echo ===========================================================
echo  It downloads about 4 GB now:
echo    - PyTorch 2.11.0 CUDA 12.8 ........... about 3.4 GB
echo    - other requirements and qwen-tts .... about 0.5 GB
echo  and takes about 8 GB of disk in app\env.
echo  The TTS models ^(about 3.5 GB each^) download later,
echo  the first time you generate audio.
echo  Needs an NVIDIA driver 550 or newer.
echo ===========================================================
if defined UPGRADE (
    echo  This updates the existing environment, which uses an old Python.
    echo  The old one stays in use until the new one passes the checks,
    echo  then it is kept in app\env_old. Your books, scripts and voices
    echo  are not touched.
    echo ===========================================================
)
echo.
choice /c YN /m "Start the download"
if errorlevel 2 (
    echo Setup cancelled.
    exit /b 2
)

rem uv is what Pinokio uses: faster, and it downloads Python 3.14 by itself
if exist "env_new" rmdir /s /q "env_new"
where uv >nul 2>&1
if errorlevel 1 goto :venv_python

echo.
echo [1/3] Creating the virtual environment ^(uv, Python 3.14^) ...
uv venv --python 3.14 --python-preference only-managed env_new
if errorlevel 1 goto :failed
set "PIP=uv pip install --no-cache --python env_new\Scripts\python.exe"
goto :install

:venv_python
rem Without uv: Python 3.14, else 3.13 / 3.12
set "PY_CMD="
for %%V in (3.14 3.13 3.12) do (
    if not defined PY_CMD (
        py -%%V -c "import sys" >nul 2>&1 && set "PY_CMD=py -%%V"
    )
)
if not defined PY_CMD (
    echo [ERROR] Python 3.14 not found.
    echo Install Python 3.14 from https://www.python.org/downloads/ or uv from
    echo https://docs.astral.sh/uv/ and run this file again.
    exit /b 1
)
echo.
echo [1/3] Creating the virtual environment with "%PY_CMD%" ...
%PY_CMD% -m venv env_new
if errorlevel 1 goto :failed
"env_new\Scripts\python.exe" -m pip install --upgrade pip
set "PIP=env_new\Scripts\python.exe -m pip install --no-cache-dir"

:install
rem PyTorch first, so the requirements do not download a second, CPU-only one
echo.
echo [2/3] Installing PyTorch for CUDA 12.8 ^(the longest step^) ...
%PIP% torch==2.11.0 torchvision==0.26.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 goto :failed

echo.
echo [3/3] Installing the requirements and qwen-tts ...
%PIP% -r ..\install\requirements.txt
if errorlevel 1 goto :failed
rem Without its dependencies: see install\requirements.txt
%PIP% --no-deps qwen-tts==0.1.1
if errorlevel 1 goto :failed

call "%~dp0activate_env.bat"
if errorlevel 1 goto :failed
echo.
echo Environment ready.
exit /b 0

:failed
echo.
echo [ERROR] Setup failed: removing the incomplete environment.
cd /d "%APP_DIR%"
if exist "env_new" rmdir /s /q "env_new"
if defined UPGRADE echo The environment you were using is unchanged.
exit /b 1
