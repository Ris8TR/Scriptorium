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

if exist "env\Scripts\python.exe" (
    echo The environment already exists in "%APP_DIR%\env".
    echo To reinstall it, delete that folder and run this file again.
    exit /b 1
)

echo.
echo ===========================================================
echo  Scriptorium setup for NVIDIA GPUs ^(CUDA 12.8^)
echo ===========================================================
echo  It downloads about 4 GB now:
echo    - PyTorch 2.7.0 CUDA 12.8 ............ about 3.4 GB
echo    - flash-attention ^(Python 3.10 only^)  about 0.25 GB
echo    - other requirements and qwen-tts .... about 0.5 GB
echo  and takes about 8 GB of disk in app\env.
echo  The TTS models ^(about 3.5 GB each^) download later,
echo  the first time you generate audio.
echo  Needs an NVIDIA driver 550 or newer.
echo ===========================================================
echo.
choice /c YN /m "Start the download"
if errorlevel 2 (
    echo Setup cancelled.
    exit /b 2
)

rem uv is what Pinokio uses: faster, and it downloads Python 3.10 by itself
where uv >nul 2>&1
if errorlevel 1 goto :venv_python

echo.
echo [1/4] Creating the virtual environment ^(uv, Python 3.10^) ...
uv venv --python 3.10 env
if errorlevel 1 goto :failed
set "PIP=uv pip install --no-cache --python env\Scripts\python.exe"
goto :install

:venv_python
rem Without uv: Python 3.10 (needed by flash-attention), else 3.11 / 3.12
set "PY_CMD="
for %%V in (3.10 3.11 3.12) do (
    if not defined PY_CMD (
        py -%%V -c "import sys" >nul 2>&1 && set "PY_CMD=py -%%V"
    )
)
if not defined PY_CMD (
    echo [ERROR] Python 3.10 not found.
    echo Install Python 3.10 from https://www.python.org/downloads/ or uv from
    echo https://docs.astral.sh/uv/ and run this file again.
    exit /b 1
)
echo.
echo [1/4] Creating the virtual environment with "%PY_CMD%" ...
%PY_CMD% -m venv env
if errorlevel 1 goto :failed
"env\Scripts\python.exe" -m pip install --upgrade pip
set "PIP=env\Scripts\python.exe -m pip install --no-cache-dir"

:install
rem PyTorch first, so the requirements do not download a second, CPU-only one
echo.
echo [2/4] Installing PyTorch for CUDA 12.8 ^(the longest step^) ...
%PIP% torch==2.7.0 torchvision==0.22.0 torchaudio==2.7.0 --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 goto :failed

echo.
echo [3/4] Installing the requirements and qwen-tts ...
%PIP% -r ..\requirements.txt
if errorlevel 1 goto :failed

echo.
echo [4/4] Installing flash-attention ^(optional^) ...
"env\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 10) else 1)"
if errorlevel 1 (
    echo Skipped: the flash-attention wheel exists only for Python 3.10.
) else (
    %PIP% https://huggingface.co/cocktailpeanut/wheels/resolve/main/flash_attn-2.8.2%%2Bcu128torch2.7-cp310-cp310-win_amd64.whl || echo Not installed: Scriptorium works without it.
)

echo.
"env\Scripts\python.exe" -c "import torch; print('PyTorch', torch.__version__, '- GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'NOT FOUND, it will run on CPU')"
echo.
echo Environment ready.
exit /b 0

:failed
echo.
echo [ERROR] Setup failed: removing the incomplete environment.
cd /d "%APP_DIR%"
if exist "env" rmdir /s /q "env"
exit /b 1
