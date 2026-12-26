@echo off
rem ---------------------------------------------------------------------------
rem Scriptorium: installs Chatterbox Multilingual (Resemble AI, MIT license) in
rem app\env_chatterbox, a separate environment: Chatterbox needs other versions
rem of transformers and numpy than Qwen3-TTS, so it cannot share app\env.
rem Afterwards choose "Chatterbox Multilingual" as engine for cloned voices in
rem Setup. Exit codes: 0 = ready, 1 = failed, 2 = cancelled by the user.
rem ---------------------------------------------------------------------------
setlocal
title Scriptorium - setup Chatterbox
set "APP_DIR=%~dp0..\app"
for %%I in ("%APP_DIR%") do set "APP_DIR=%%~fI"
cd /d "%APP_DIR%"

set "ROCM_URL=https://repo.radeon.com/rocm/windows/rocm-rel-7.2.1"

if exist "env_chatterbox\Scripts\python.exe" (
    echo Chatterbox is already installed in "%APP_DIR%\env_chatterbox".
    echo To reinstall it, delete that folder and run this file again.
    exit /b 1
)

echo.
echo ===========================================================
echo  Chatterbox Multilingual for Scriptorium
echo  23 languages, Italian included, voice cloning from a few
echo  seconds of audio. Uses about 3.5 GB of VRAM.
echo ===========================================================
echo.
echo Which hardware should Chatterbox use?
echo   1 = NVIDIA  ^(CUDA 12.8^)
echo   2 = AMD Radeon  ^(ROCm 7.2.1 for Windows, experimental^)
echo   3 = CPU only  ^(very slow^)
echo   4 = Cancel
echo.
choice /c 1234 /n /m "Choose 1, 2, 3 or 4: "
if errorlevel 4 (
    echo Setup cancelled.
    exit /b 2
)
if errorlevel 3 (
    set "TARGET=cpu"
    set "PYVER=3.14"
    set "SIZE=about 1 GB"
) else if errorlevel 2 (
    set "TARGET=amd"
    set "PYVER=3.12"
    set "SIZE=about 3 GB"
) else (
    set "TARGET=nvidia"
    set "PYVER=3.14"
    set "SIZE=about 4 GB"
)

echo.
echo ===========================================================
echo  It downloads %SIZE% now ^(PyTorch and the Chatterbox
echo  libraries^) and about 3 GB more the first time a cloned
echo  line is generated ^(the Chatterbox model, from Hugging Face^).
echo  Disk: about 6-7 GB in app\env_chatterbox.
echo ===========================================================
echo.
choice /c YN /m "Start the download"
if errorlevel 2 (
    echo Setup cancelled.
    exit /b 2
)

rem Python 3.14, except for AMD: the ROCm 7.2.1 wheels exist only for 3.12
where uv >nul 2>&1
if errorlevel 1 goto :venv_python

echo.
echo [1/4] Creating the environment ^(uv, Python %PYVER%^) ...
uv venv --python %PYVER% --python-preference only-managed env_chatterbox
if errorlevel 1 goto :failed
set "PIP=uv pip install --no-cache --python env_chatterbox\Scripts\python.exe"
goto :install

:venv_python
py -3.12 -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.12 not found.
    echo Install Python 3.12 from https://www.python.org/downloads/ or uv from
    echo https://docs.astral.sh/uv/ and run this file again.
    exit /b 1
)
echo.
echo [1/4] Creating the environment with Python 3.12 ...
py -3.12 -m venv env_chatterbox
if errorlevel 1 goto :failed
"env_chatterbox\Scripts\python.exe" -m pip install --upgrade pip
set "PIP=env_chatterbox\Scripts\python.exe -m pip install --no-cache-dir"

:install
echo.
echo [2/4] Installing PyTorch ^(%TARGET%^) ...
if "%TARGET%"=="nvidia" (
    %PIP% torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128
) else if "%TARGET%"=="amd" (
    %PIP% %ROCM_URL%/rocm_sdk_core-7.2.1-py3-none-win_amd64.whl %ROCM_URL%/rocm_sdk_devel-7.2.1-py3-none-win_amd64.whl %ROCM_URL%/rocm_sdk_libraries_custom-7.2.1-py3-none-win_amd64.whl %ROCM_URL%/rocm-7.2.1.tar.gz && %PIP% %ROCM_URL%/torch-2.9.1%%2Brocm7.2.1-cp312-cp312-win_amd64.whl %ROCM_URL%/torchaudio-2.9.1%%2Brocm7.2.1-cp312-cp312-win_amd64.whl
) else (
    %PIP% torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cpu
)
if errorlevel 1 goto :failed

rem Installed without its dependencies, which are then listed here: on Python 3.12
rem chatterbox-tts pins torch 2.6, and it always asks for Gradio, used only by
rem its demos.
set "NUMPY=numpy>=2"
if "%PYVER%"=="3.12" set "NUMPY=numpy<2"
echo.
echo [3/4] Installing Chatterbox ...
%PIP% --no-deps chatterbox-tts==0.1.7
if errorlevel 1 goto :failed
%PIP% "%NUMPY%" librosa==0.11.0 s3tokenizer transformers==5.2.0 diffusers==0.29.0 "resemble-perth>=1.0.0" conformer==0.3.2 safetensors==0.5.3 spacy-pkuseg pykakasi==2.3.0 pyloudnorm omegaconf soundfile
if errorlevel 1 goto :failed

echo.
echo [4/4] Checking the installation ...
"env_chatterbox\Scripts\python.exe" -c "import torch, chatterbox.mtl_tts; print('Chatterbox OK - PyTorch', torch.__version__, '- GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none, it will run on CPU')"
if errorlevel 1 goto :failed

echo.
echo Chatterbox is ready. In Scriptorium open Setup and choose
echo "Chatterbox Multilingual" as engine for cloned voices.
echo.
pause
exit /b 0

:failed
echo.
echo [ERROR] Setup failed: removing the incomplete environment.
cd /d "%APP_DIR%"
if exist "env_chatterbox" rmdir /s /q "env_chatterbox"
pause
exit /b 1
