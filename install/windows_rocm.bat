@echo off
rem ---------------------------------------------------------------------------
rem Scriptorium: creates app\env for AMD Radeon GPUs (PyTorch ROCm 7.2.1 for
rem Windows, wheels from AMD: https://rocm.docs.amd.com/projects/radeon-ryzen/
rem en/latest/docs/install/installrad/windows/install-pytorch.html).
rem Needs Python 3.12 and the AMD Adrenalin driver 26.2.2 or newer.
rem start_windows.bat calls it when app\env is missing; it can also be run alone.
rem Exit codes: 0 = ready, 1 = failed, 2 = cancelled by the user.
rem ---------------------------------------------------------------------------
setlocal
title Scriptorium - setup AMD (ROCm)
set "APP_DIR=%~dp0..\app"
for %%I in ("%APP_DIR%") do set "APP_DIR=%%~fI"
cd /d "%APP_DIR%"

set "ROCM_URL=https://repo.radeon.com/rocm/windows/rocm-rel-7.2.1"

if exist "env\Scripts\python.exe" (
    echo The environment already exists in "%APP_DIR%\env".
    echo To reinstall it, delete that folder and run this file again.
    exit /b 1
)

echo.
echo ===========================================================
echo  Scriptorium setup for AMD Radeon GPUs ^(ROCm 7.2.1^)
echo ===========================================================
echo  It downloads about 3 GB now:
echo    - ROCm SDK for Windows ................ about 1.4 GB
echo    - PyTorch 2.9.1 ROCm 7.2.1 ............ about 0.8 GB
echo    - other requirements and qwen-tts ..... about 0.5 GB
echo  and takes about 7 GB of disk in app\env.
echo  The TTS models ^(about 3.5 GB each^) download later,
echo  the first time you generate audio.
echo  Needs the AMD Adrenalin driver 26.2.2 or newer and a GPU
echo  supported by ROCm on Windows ^(e.g. Radeon RX 9000 series^).
echo ===========================================================
echo.
choice /c YN /m "Start the download"
if errorlevel 2 (
    echo Setup cancelled.
    exit /b 2
)

rem The AMD wheels exist only for Python 3.12; uv downloads it by itself
where uv >nul 2>&1
if errorlevel 1 goto :venv_python

echo.
echo [1/4] Creating the virtual environment ^(uv, Python 3.12^) ...
uv venv --python 3.12 env
if errorlevel 1 goto :failed
set "PIP=uv pip install --no-cache --python env\Scripts\python.exe"
goto :install

:venv_python
py -3.12 -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.12 not found: the AMD PyTorch wheels need it.
    echo Install Python 3.12 from https://www.python.org/downloads/ or uv from
    echo https://docs.astral.sh/uv/ and run this file again.
    exit /b 1
)
echo.
echo [1/4] Creating the virtual environment with Python 3.12 ...
py -3.12 -m venv env
if errorlevel 1 goto :failed
"env\Scripts\python.exe" -m pip install --upgrade pip
set "PIP=env\Scripts\python.exe -m pip install --no-cache-dir"

:install
echo.
echo [2/4] Installing the ROCm SDK ...
%PIP% %ROCM_URL%/rocm_sdk_core-7.2.1-py3-none-win_amd64.whl %ROCM_URL%/rocm_sdk_devel-7.2.1-py3-none-win_amd64.whl %ROCM_URL%/rocm_sdk_libraries_custom-7.2.1-py3-none-win_amd64.whl %ROCM_URL%/rocm-7.2.1.tar.gz
if errorlevel 1 goto :failed

rem PyTorch before the requirements, so they do not download a CPU-only one
echo.
echo [3/4] Installing PyTorch for ROCm ^(takes several minutes^) ...
%PIP% %ROCM_URL%/torch-2.9.1%%2Brocm7.2.1-cp312-cp312-win_amd64.whl %ROCM_URL%/torchaudio-2.9.1%%2Brocm7.2.1-cp312-cp312-win_amd64.whl %ROCM_URL%/torchvision-0.24.1%%2Brocm7.2.1-cp312-cp312-win_amd64.whl
if errorlevel 1 goto :failed

echo.
echo [4/4] Installing the requirements and qwen-tts ...
%PIP% -r ..\requirements.txt
if errorlevel 1 goto :failed

echo.
"env\Scripts\python.exe" -c "import torch; print('PyTorch', torch.__version__, '- GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'NOT FOUND, it will run on CPU (check the AMD driver)')"
echo.
echo Environment ready.
exit /b 0

:failed
echo.
echo [ERROR] Setup failed: removing the incomplete environment.
cd /d "%APP_DIR%"
if exist "env" rmdir /s /q "env"
exit /b 1
