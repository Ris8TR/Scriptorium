<div align="center">

<img width="260" alt="Scriptorium logo" src="https://github.com/user-attachments/assets/fa2c36d3-a5f3-49ab-9dfe-30933359dfbd" />

# 🏛️ Scriptorium (Alexandria)

**Turn any book into a fully voiced audiobook**: an LLM writes the script, AI voices read every character.

[![License: MIT](https://img.shields.io/badge/license-MIT-c9a227)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.14%20%7C%203.12-3776AB?logo=python&logoColor=white)](#installation)
[![Qwen3-TTS](https://img.shields.io/badge/voices-Qwen3--TTS%20%C2%B7%20Chatterbox-8b6f47)](#features)
[![NVIDIA CUDA](https://img.shields.io/badge/NVIDIA-CUDA%2012.8-76B900?logo=nvidia&logoColor=white)](#gpu-compatibility)
[![AMD ROCm](https://img.shields.io/badge/AMD-ROCm-ED1C24?logo=amd&logoColor=white)](#gpu-compatibility)
[![Interface](https://img.shields.io/badge/interface-EN%20%C2%B7%20IT%20%C2%B7%20FR%20%C2%B7%20ES%20%C2%B7%20DE-c9a227)](#languages)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-support-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/ris8tr)

</div>

> [!NOTE]
> Fork of [Finrandojin/alexandria-audiobook](https://github.com/Finrandojin/alexandria-audiobook) with a multilingual interface, book series, EPUB chapters, voice actors, Chatterbox and a Windows installer for NVIDIA and AMD.

**Getting started:** on Windows double-click `start_windows.bat` — the first time it asks for your GPU and installs everything ([details](#installation)). You also need a local LLM server such as LM Studio or Ollama ([requirements](#requirements)).

Click a section to open it.

<a id="whats-new"></a>
<details>
<summary><b>✨ What this fork adds</b> — new features compared with the original project</summary>

#### 🌍 Languages

- **Interface in five languages** — English, Italian, French, Spanish and German, chosen from the menu in the navigation bar (the browser language is used the first time). See [Languages](#languages).
- **Prompts for the book's language** — the script, review and persona prompts follow the book language set in Setup. English, Italian, French, Spanish and German have their own script prompts, written for the dialogue conventions of each language (« », — dashes, „…“); other languages use the English prompts with the language name filled in.

#### ✍️ Writing the script

- **Choose the chapters (EPUB and PDF)** — an uploaded book is split into chapters. EPUB titles come from the EPUB 3 navigation document, the EPUB 2 NCX, the first heading or the document title; PDF ones from the bookmarks or from the headings in the text. The Script tab lists them with their length and estimated narration time; only the ticked chapters go into the script, and so into the audio.
- **Chapters in the audio too** — every line of the script is matched with its chapter, so the Editor shows the chapter titles between the lines, moves to the previous or next chapter and can play and generate one chapter at a time, and the MP3 and the M4B are divided into the chapters of the book, with their titles (editable). It also works on audio generated before this feature, with nothing to regenerate
- **Resumable script generation** — every chunk is saved to `script_progress.json` as soon as the LLM answers. The *Script progress* panel shows each chunk, the passages of the book that seem to be missing from the script, and lets you resume after a crash, regenerate only the chunks with problems, or use the partial script.
- **Stop and resume** — script generation can be stopped from the UI; finished chunks stay saved. After several chunks in a row fail because the LLM server cannot be reached, the run stops by itself instead of going through the whole book.
- **Claude as script writer** (optional) — the Anthropic API can generate the script instead of a local LLM, with structured outputs, prompt caching and a cost estimate per chunk (`app/claude_backend.py`). Review and voices keep using the local LLM.
- **No invented speakers** — after every chunk, lines given to a generic or first-person label ("ME", "PROTAGONIST"…) or to a name that appears nowhere in the book go to NARRATOR, instead of getting a wrong voice.
- **Control over "thinking" models** — a Setup option turns the hidden reasoning of models like Qwen3 or Gemma on or off for script generation, review and personas (off by default: it makes every chunk much slower and can use up all the tokens).

#### 🎭 The cast

- **MiniMax cloud voices** (optional) — clone a voice from a recording or design one from a description with the MiniMax API (global or mainland China endpoints, models speech-2.8-hd to speech-01-hd), through two HTTP endpoints. See [MiniMax](#minimax-this-fork).
- **Book series** — a *Book series* tab groups the saved scripts of several books and gives them one shared cast, so a character keeps the same voice from one book to the next. See [Book Series Tab](#book-series-tab).
- **Voice actors and automatic casting** — put the reference recordings of a voice actor in `data/voice_actors/<actor>/<voice>/ref.wav` (folders named `Narrator`, `Woman1`, `Man2`, `Girl1`, `Boy1`…); the LLM works out the sex and age of every character and the voices are handed out by number of lines, with minor characters sharing the voice of someone who never appears in the same scenes.

#### 🔊 Sound

- **Chatterbox Multilingual as second engine** — clone voices (voice actors, personas, clone files) can be rendered by [Chatterbox Multilingual](https://github.com/resemble-ai/chatterbox) (Resemble AI, MIT) instead of Qwen3-TTS: 23 languages, Italian included, with an expressiveness control. It runs in its own environment, installed by `install/chatterbox.bat`. See [Chatterbox](#optional-chatterbox-multilingual).
- **Cut-off endings fix** — lines where Qwen3-TTS stops in the middle of the last word are detected and regenerated automatically.
- **Faster code predictor** — a leaner decoding loop for the Qwen3-TTS code predictor, with CUDA graphs and an end-of-speech hold that keeps the model from stopping too early (`app/fast_codepredictor.py`, see [Environment variables](#environment-variables)).
- **Batch size from text length** — the VRAM estimate for batch rendering takes the length of each sub-batch into account, so short lines are batched together and long ones are not pushed past the VRAM (on Windows that makes the driver spill into system RAM, ~8x slower).
- **Better audio files** — voicelines are encoded at 160 kbps MP3 (ffmpeg's default at 24 kHz was 32 kbps, which muffled the voice); merging and M4B export show their progress and no longer stop after 10 minutes on long books.

#### 🪟 Windows

- **Windows launcher** — `start_windows.bat` starts the app and, on the first run, asks for NVIDIA or AMD and installs the environment (see [Option A](#option-a-windows-launcher-nvidia-or-amd)). AMD Radeon GPUs can use ROCm on Windows.
- **Current Python and libraries** — Python 3.14 (3.12 for AMD and Docker) instead of the retired 3.10, PyTorch 2.11 and an up-to-date web stack; older installations are updated side by side, with the old environment kept as a backup.
- **Windows robustness** — native crashes (CUDA aborts, access violations) are written to `data/logs/crash.log` instead of closing the window silently; JSON saves retry when Windows reports the file as in use (antivirus, the app reading it).

</details>

<a id="sample"></a>
<details>
<summary><b>🎧 Sample and screenshots</b></summary>

<div align="center">

**▶️ [Listen to a sample](https://github.com/user-attachments/files/25276110/sample.mp3)**

<table>
<tr>
<td width="50%" align="center"><a href="docs/images/script.png"><img src="docs/images/script.png" alt="1. Script: choose the book and its chapters"></a><br><sub>1. Script: choose the book and its chapters</sub></td>
<td width="50%" align="center"><a href="docs/images/voices.png"><img src="docs/images/voices.png" alt="2. Voices: one for each character"></a><br><sub>2. Voices: one for each character</sub></td>
</tr>
<tr>
<td width="50%" align="center"><a href="docs/images/editor.png"><img src="docs/images/editor.png" alt="3. Editor: every line with its direction and audio"></a><br><sub>3. Editor: every line with its direction and audio</sub></td>
<td width="50%" align="center"><a href="docs/images/result.png"><img src="docs/images/result.png" alt="4. Result: MP3, M4B with chapters, Audacity"></a><br><sub>4. Result: MP3, M4B with chapters, Audacity</sub></td>
</tr>
<tr>
<td width="50%" align="center"><a href="docs/images/series.png"><img src="docs/images/series.png" alt="Book series: the same voices in every book"></a><br><sub>Book series: the same voices in every book</sub></td>
<td width="50%" align="center"><a href="docs/images/editor-dark.png"><img src="docs/images/editor-dark.png" alt="Dark theme"></a><br><sub>Dark theme</sub></td>
</tr>
</table>

<sub>The book in the pictures is invented.</sub>

</div>

</details>

<a id="features"></a>
<details>
<summary><b>📚 Features</b></summary>

### AI-Powered Pipeline
- **Local & Cloud LLM Support** - Use any OpenAI-compatible API (LM Studio, Ollama, OpenAI, etc.)
- **Automatic Script Annotation** - LLM parses text into JSON with speakers, dialogue, and TTS instruct directions
- **LLM Script Review** - Optional second LLM pass that fixes common annotation errors: strips attribution tags from dialogue, splits misattributed narration/dialogue, merges over-split narrator entries, and validates instruct fields
- **Persona Generation** - LLM analyzes the script to create voice descriptions for each character, then generates reference audio via VoiceDesign and assigns clone voices automatically — one click to go from script to fully-voiced cast
- **Speaker Aliases** - Map multiple speaker names to the same voice (e.g. "YOUNG ELENA" → "ELENA") so variants share a single voice configuration
- **Smart Chunking** - Groups consecutive lines by speaker (up to 500 chars) for natural flow
- **Context Preservation** - Passes character roster and last 3 script entries between chunks for name and style continuity

### Voice Generation
- **Built-in TTS Engine** - Qwen3-TTS runs locally with no external server required
- **External Server Mode** - Optionally connect to a remote Qwen3-TTS Gradio server
- **Multi-Language Support** - English, Chinese, French, German, Italian, Japanese, Korean, Portuguese, Russian, Spanish, or Auto-detect
- **Custom Voices** - 9 pre-trained voices with instruct-based emotion/tone control
- **Voice Cloning** - Clone any voice from a 5-15 second reference audio sample
- **Voice Designer** - Create new voices from text descriptions (e.g. "A warm, deep male voice with a calm and steady tone")
- **LoRA Voice Training** - Fine-tune the Base model on custom voice datasets to create persistent voice identities with instruct-following
- **Built-in LoRA Presets** - Pre-trained voice adapters included out of the box, ready to assign to characters
- **Dataset Builder** - Interactive tool for creating LoRA training datasets with per-sample text, emotion, and audio preview
- **Batch Processing** - Generate dozens of chunks simultaneously with 3-6x real-time throughput
- **Codec Compilation** - Optional `torch.compile` optimization for 3-4x faster batch decoding
- **Non-verbal Sounds** - LLM writes natural vocalizations ("Ahh!", "Mmm...", "Haha!") with context-aware instruct directions
- **Natural Pauses** - Configurable silence between speakers (default 500ms) and same-speaker segments (default 250ms)

### Web UI Editor
- **Streamlined Interface** - 4-step core pipeline after the Setup (Script, Voices, Editor, Result) plus advanced tools (Designer, Dataset, Training)
- **Chunk Editor** - Edit speaker, text, and instruct for any line
- **Selective Regeneration** - Re-render individual chunks without regenerating everything
- **Batch Processing** - Optimized batch rendering with sub-batching for efficient GPU utilization
- **Live Progress** - Real-time logs and status tracking for all operations
- **Audio Preview** - Play individual chunks or sequence through the entire audiobook
- **Script Library** - Save and load annotated scripts with voice configurations

### Export Options
- **Combined Audiobook** - Single MP3 with all voices and natural pauses
- **Individual Voicelines** - Separate MP3 per line for DAW editing (Audacity, etc.)
- **Audacity Export** - One-click zip with per-speaker WAV tracks, LOF project file, and labels for automatic multi-track import into Audacity
- **M4B Audiobook** - M4B (AAC) divided into the chapters of the EPUB or PDF, for audiobook players (Audiobookshelf, Apple Books, VLC, etc.); for other books the chapters are found from the headings

</details>

<a id="requirements"></a>
<details>
<summary><b>🧰 Requirements</b> — hardware, LLM server, GPU compatibility</summary>

- [Pinokio](https://pinokio.computer/), or on Windows the included `start_windows.bat` (see [Option A](#option-a-windows-launcher-nvidia-or-amd))
- LLM server (one of the following):
  - [LM Studio](https://lmstudio.ai/) (local) - recommended: Qwen3 or similar
  - [Ollama](https://ollama.ai/) (local)
  - [OpenAI API](https://platform.openai.com/) (cloud)
  - Any OpenAI-compatible API
- **GPU:** 8 GB VRAM minimum, 16 GB+ recommended — see compatibility table below
  - Each TTS model uses ~3.4 GB; remaining VRAM determines batch size
  - CPU mode available on all platforms but significantly slower
- **RAM:** 16 GB recommended (8 GB minimum)
- **Disk:** ~20 GB (8 GB venv/PyTorch, ~7 GB for model weights, working space for audio)

### GPU Compatibility

| GPU | OS | Status | Driver Requirement | Notes |
|-----|-----|--------|-------------------|-------|
| **NVIDIA** | Windows | Full support | Driver 550+ (CUDA 12.8) | Python 3.14, PyTorch 2.11 |
| **NVIDIA** | Linux | Full support | Driver 550+ (CUDA 12.8) | Python 3.14, PyTorch 2.11 |
| **AMD** | Linux | Full support | ROCm 6.3+ | ROCm optimizations applied automatically |
| **AMD** | Windows | Experimental (this fork) | Adrenalin 26.2.2+ | ROCm 7.2.1 for Windows, installed by `install/windows_rocm.bat` (Radeon RX 9000 and other GPUs supported by AMD's Windows PyTorch). Not tested as much as Linux |
| **Apple Silicon** | macOS | CPU only | N/A | MPS acceleration is not currently supported. Functional but slow |
| **Intel** | macOS | CPU only | N/A | |

> **Note:** No external TTS server is required. Scriptorium includes a built-in Qwen3-TTS engine that loads models directly. Model weights are downloaded automatically on first use (~3.5 GB per model variant).

> **Documentation:** For in-depth guidance on voice types, LoRA training, batch generation, and more, see the [Wiki](https://github.com/Finrandojin/alexandria-audiobook/wiki).

</details>

<a id="installation"></a>
<details>
<summary><b>📦 Installation</b> — Windows, Pinokio, Docker, pip, Chatterbox</summary>

### Option A: Windows launcher (NVIDIA or AMD)

Double-click `start_windows.bat` in the project folder. The first time, when `app\env` does not exist yet, it asks which GPU to use and runs the matching installer:

| Choice | Installer | Installs | Download | Disk |
|--------|-----------|----------|----------|------|
| 1 — NVIDIA | `install/windows_cuda.bat` | Python 3.14, PyTorch 2.11.0 CUDA 12.8 | about 4 GB | about 8 GB |
| 2 — AMD Radeon | `install/windows_rocm.bat` | Python 3.12, ROCm SDK 7.2.1 and PyTorch 2.9.1 for Windows (AMD wheels) | about 3 GB | about 7 GB |

Each installer shows what it will download and asks for confirmation before starting. It then installs `install/requirements.txt` and `qwen-tts`, prints whether PyTorch sees the GPU, and removes the half-built environment if a step fails, so the next start begins again from scratch. The TTS models (about 3.5 GB each) are downloaded later, the first time you generate audio.

- With [uv](https://docs.astral.sh/uv/) installed the right Python version is downloaded automatically; without it, install Python 3.14 (NVIDIA) or 3.12 (AMD) from [python.org](https://www.python.org/downloads/).
- **Updating an older installation**: Python 3.10 no longer gets security fixes, so `start_windows.bat` offers to update environments that still use it. The new environment is built beside the old one and replaces it only after it passes a check (every library loads, the GPU computes); the old one is kept in `app\env_old`, about 8 GB you can delete later. If anything fails, or you say no, the environment you have keeps working.
- NVIDIA needs driver 550 or newer; AMD needs Adrenalin 26.2.2 or newer and a GPU supported by [PyTorch for ROCm on Windows](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/docs/install/installrad/windows/install-pytorch.html).
- The installers can also be run on their own. To reinstall, delete `app\env` and start again.

Later starts only launch the server on `http://127.0.0.1:4200` (set `ALEXANDRIA_PORT` to change the port) and open the browser; if Scriptorium is already running, the script just opens the browser.

### Option B: Pinokio

1. Install [Pinokio](https://pinokio.computer/) if you haven't already
2. In Pinokio, click **Download** and paste `https://github.com/Ris8TR/alexandria-audiobook`
3. Click **Install** to set up dependencies
4. Click **Start** to launch the web interface

### Option C: Docker (NVIDIA GPU)

For integration into automated pipelines or server deployments:

```bash
git clone https://github.com/Ris8TR/alexandria-audiobook.git
cd alexandria-audiobook
docker compose -f install/docker/docker-compose.yml up --build
```

Requires [Docker](https://docs.docker.com/get-docker/) with the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html) (NVIDIA GPUs only). The web UI opens at `http://localhost:4200`. TTS models download on first use and are cached in a Docker volume.

- **LLM server on the same computer**: in Setup use `http://host.docker.internal:<port>/v1` as Base URL (for example `:1234` for LM Studio, `:11434` for Ollama). `localhost` inside the container is the container itself.
- **Your files** live in `data/` in the project folder and survive rebuilds: uploaded books, the open script, saved scripts, book series, voice actors (`data/voice_actors/<actor>/<voice>/ref.wav`), designed and clone voices, LoRA models and datasets, settings, voicelines and `crash.log`.
- **Finished audiobooks** are in `output/`.
- Files of an older container setup (voicelines in `data/output`, settings in `data/config`) are moved to the new places at the first start. The model cache volume has a new name, so the models may be downloaded again once.
- Chatterbox is not included in the image.

> [!WARNING]
> The compose file publishes the port on `127.0.0.1` only, because Scriptorium has no login. Change it to `"4200:4200"` only to reach it from a trusted LAN, never from the internet without your own authenticated proxy. See [Keep the library local](#keep-the-library-local).

### Option D: Manual install with pip

For Linux, macOS, or anyone who prefers to set things up by hand, with Python 3.14 (3.12 and 3.13 work too). For AMD GPUs on Windows use [Option A](#option-a-windows-launcher-nvidia-or-amd): it installs AMD's ROCm wheels, which pip cannot find on its own.

```bash
git clone https://github.com/Ris8TR/alexandria-audiobook.git
cd alexandria-audiobook
python -m venv app/env
source app/env/bin/activate          # Windows: app\env\Scripts\activate

# 1. PyTorch for your hardware, first (otherwise pip picks the CPU-only build)
pip install torch==2.11.0 torchvision==0.26.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128   # NVIDIA
# pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/rocm6.3                   # AMD on Linux
# pip install torch==2.11.0 torchvision==0.26.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cpu  # CPU only

# 2. Everything else, then the TTS engine without its demo page
pip install -r install/requirements.txt
pip install --no-deps qwen-tts==0.1.1

# 3. Check that every library loads and the GPU works
python install/check_env.py

# 4. Start the web UI on http://127.0.0.1:4200
cd app && python app.py
```

`install/requirements.txt` includes `app/requirements.txt`, the pinned app dependencies. `qwen-tts` is installed separately with `--no-deps`: it would also bring in Gradio, which only its demo page uses. On Windows, `start_windows.bat` finds the same `app/env` and starts the server.

### Optional: Chatterbox Multilingual

[Chatterbox Multilingual](https://github.com/resemble-ai/chatterbox) by Resemble AI (MIT license) is a second engine for **cloned voices**: it clones a voice from a few seconds of audio and speaks 23 languages (Arabic, Chinese, Danish, Dutch, English, Finnish, French, German, Greek, Hebrew, Hindi, Italian, Japanese, Korean, Malay, Norwegian, Polish, Portuguese, Russian, Spanish, Swahili, Swedish, Turkish). Try it when Qwen3-TTS clones sound flat or have the wrong accent in your book's language.

It needs other versions of `transformers` and `numpy` than Qwen3-TTS, so it gets **its own environment**, `app/env_chatterbox`, and runs in a separate process that Scriptorium starts and stops by itself.

| | |
|---|---|
| **Windows** | Run `install/chatterbox.bat` and pick NVIDIA (CUDA 12.8), AMD (ROCm 7.2.1, experimental) or CPU. It downloads about 4 GB (NVIDIA), asks before starting, and checks the result. |
| **Linux / manual** | `python3.14 -m venv app/env_chatterbox`, then in it: PyTorch for your GPU (e.g. `pip install torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128`), `pip install --no-deps chatterbox-tts==0.1.7`, and `pip install "numpy>=2" librosa==0.11.0 s3tokenizer transformers==5.2.0 diffusers==0.29.0 "resemble-perth>=1.0.0" conformer==0.3.2 safetensors==0.5.3 spacy-pkuseg pykakasi==2.3.0 pyloudnorm omegaconf soundfile`. (`chatterbox-tts` is installed without its dependencies because it always asks for Gradio, used only by its demos.) |
| **Use it** | Setup → *Engine for cloned voices* → **Chatterbox Multilingual**. *Expressiveness* (0.25–2, default 0.5) makes delivery more emotional; *Voice guidance* (0–1, default 0.5) lower gives slower, calmer pacing. |

Good to know:

- The model (about 3 GB) downloads from Hugging Face with the first cloned line, and the worker takes about 10 s to load. It uses about **3.5 GB of VRAM**.
- Speed measured on an RTX 5060 Ti: about **0.8× real time**, one line at a time (Qwen3-TTS renders whole batches at once and is faster). Lines longer than about 280 characters are split at sentence ends and joined with a short pause.
- The book language in Setup picks Chatterbox's language. Instruct directions are ignored, as with Qwen3-TTS clones; the reference transcript (`ref.txt`) is not needed.
- Chatterbox adds Resemble AI's inaudible [PerTh watermark](https://github.com/resemble-ai/Perth) to its audio, so it can be identified as AI-generated.
- Docker images and Pinokio installs do not include it; the CI does not test it.
- `tts.chatterbox_python` in `app/config.json` points Scriptorium to a Chatterbox environment somewhere else.

</details>

<a id="responsible-use"></a>
<details>
<summary><b>🛡️ Responsible use</b> — voice cloning consent, keep the server local</summary>

### Voice cloning and consent

Clone **only your own voice, or the voice of someone who gave you explicit permission** for this use. This applies to clone voices, the reference recordings in `data/voice_actors/` and LoRA training datasets alike.

- Cloning a real person without consent can violate their rights to their voice and image, privacy and data-protection laws (a voice is biometric data in many countries) and the terms of the platforms where you publish the result.
- Keep the written permission of every voice actor you use, and tell your listeners that the audiobook uses synthetic voices.
- `data/voice_actors/` and `Voci/` are excluded from git on purpose: never publish someone else's recordings.

<a id="keep-the-library-local"></a>

### Keep the library local

Scriptorium is a **local-first** tool and has **no built-in authentication**: whoever can reach the web UI can upload files, read your books and scripts, run jobs on your GPU and see the API keys stored in the Setup tab.

- By default the server listens only on `127.0.0.1:4200`. Keep it that way, or open it only to a trusted LAN (`ALEXANDRIA_HOST`).
- Never expose port 4200 to the internet. If you need remote access, put Scriptorium behind your own reverse proxy with authentication and HTTPS, or use a VPN.
- Requests sent by other web sites you visit are refused, and so are unknown host names (DNS rebinding). `localhost`, IP addresses and names without a dot always work. To open the app by a name with a dot (`mypc.local`, a Tailscale name, your reverse proxy) list it in `ALEXANDRIA_ALLOWED_HOSTS`, otherwise the server answers "Host ... is not allowed". This is not a login: whoever reaches the port can still use the app.
- The same applies to Docker: see the note in [Option C](#option-c-docker-nvidia-gpu).

How to report a vulnerability: see [SECURITY.md](docs/SECURITY.md).

</details>

<a id="first-launch"></a>
<details>
<summary><b>🚀 First launch</b> — what to expect the first time</summary>

If this is your first time running Scriptorium, read this before anything else.

### 1. You Need an LLM Server Running First

Scriptorium does **not** include an LLM — it connects to one over an API. Before generating a script, you must have one of these running:

| Server | Default URL | Install |
|--------|-------------|---------|
| [LM Studio](https://lmstudio.ai/) | `http://localhost:1234/v1` | Download, load a model, start server |
| [Ollama](https://ollama.ai/) | `http://localhost:11434/v1` | `ollama run qwen3` |
| [OpenAI API](https://platform.openai.com/) | `https://api.openai.com/v1` | Get an API key |

If the LLM server isn't running when you click "Generate Script", the generation will fail. Check the Pinokio terminal for error details.

### 2. First TTS Generation Downloads ~3.5 GB

The TTS models are **not** included in the install. They download automatically from Hugging Face the first time you generate audio. This is normal:

- **Each model variant is ~3.5 GB** (CustomVoice, Base/Clone, VoiceDesign)
- Only the variant you use gets downloaded (most users start with CustomVoice)
- Downloads happen in the background — **check the Pinokio terminal** for progress
- The web UI may appear frozen during this time. It is not — it's waiting for the download to finish
- After the first download, models are cached locally and load in seconds

> **Tip:** If the download seems stuck, check your internet connection. If it fails, restart the app and try again — it will resume from where it left off.

### 3. First Batch Has Extra Warmup Time

The very first batch generation in a session takes longer than subsequent ones:

- **MIOpen autotuning** (AMD GPUs): The GPU kernel optimizer runs once per session, adding 30-60 seconds
- **Codec compilation** (if enabled): One-time ~30-60 second warmup, then 3-4x faster for all remaining batches
- **This is expected.** After the first batch, generation speed stabilizes

### 4. VRAM Determines What You Can Do

| Available VRAM | What Works |
|---------------|------------|
| 8 GB | One model at a time, small batches (2-5 chunks), CPU offload may be needed |
| 16 GB | Comfortable for most use cases, batches of 10-20 chunks |
| 24 GB+ | Full speed, batches of 40-60 chunks with codec compilation |

- If you run out of VRAM, reduce **Parallel Workers** or **Max Chars/Batch** in the Setup tab
- Close other GPU applications (games, other AI tools) before generating
- Switching between voice types (Custom → Clone → LoRA) unloads and reloads models, which temporarily frees VRAM

### 5. Where to Look When Something Goes Wrong

The web UI shows high-level status, but **detailed logs are in the Pinokio terminal**:

- Click **Terminal** in the Pinokio sidebar to see real-time output
- Model loading, download progress, VRAM estimates, and errors all appear here
- If generation fails silently in the UI, the terminal will show why

For common issues and solutions, see [Troubleshooting](https://github.com/Finrandojin/alexandria-audiobook/wiki/Troubleshooting).

</details>

<a id="quick-start"></a>
<details>
<summary><b>🧭 Quick start</b> — from a book to an audiobook in 4 steps</summary>

The interface is split into a **4-step core pipeline** (green tabs, numbered; Setup is step 0, needed only the first time, and the app opens on Script) and **advanced tools** (blue tabs, unnumbered). You only need the core pipeline to produce an audiobook.

New here? The first time, a **step-by-step tour** walks you through the real controls, from the settings to the finished audiobook. The question mark in the top bar opens it again.

### Core Pipeline

**Step 0 — Setup**
Configure your LLM connection and TTS engine. At minimum you need:
- **LLM Base URL**: `http://localhost:1234/v1` (LM Studio) or `http://localhost:11434/v1` (Ollama)
- **LLM API Key**: Your API key (use `local` for local servers)
- **LLM Model Name**: The model to use (e.g., `qwen2.5-14b`)
- **TTS Mode**: `local` (built-in, recommended) — loads models directly, no external server needed
- Click **Save Configuration** when done

**Step 1 — Script**
- Select your book file (.txt, .md, .epub, or .pdf) using the file picker — it uploads automatically
- Click **Generate Annotated Script** — this sends the book to your LLM to split it into annotated chunks with speaker labels and voice directions
- *(Optional)* Click **Review Script** if the generated script has issues — this runs a second LLM pass to fix speaker misattributions or formatting problems
- You can save the script for later use with the Save feature below

**Step 2 — Voices**
Each character detected in the script gets a voice card. For each speaker:
- Choose a voice type: Custom Voice (easiest), Clone Voice, LoRA Voice, or Voice Design
- For Custom Voice, pick from 9 presets (Ryan, Serena, Aiden, etc.) and optionally set a character style (e.g., "Heavy Scottish accent")
- **Generate Personas** — Click to have the LLM analyze the script, create voice descriptions for each character, generate reference audio, and assign clone voices automatically. Toggle "Advanced" for batch size control. This is the fastest way to assign unique voices to all characters
- **Speaker Aliases** — Use the "Alias of" dropdown on any voice card to map a speaker to another character's voice (e.g., set "YOUNG ELENA" as alias of "ELENA"). Aliased speakers use the target's voice config during generation
- Changes save automatically — see [Voice Types](https://github.com/Finrandojin/alexandria-audiobook/wiki/Voice-Types) for guidance on each type

**Step 3 — Editor**
- Click **Render Pending** to generate audio for all chunks in batch
- Listen to individual chunks or click **Play Sequence** to preview in order
- Edit any chunk's text, speaker, or instruct inline and regenerate it individually
- When satisfied, click **Merge All** to combine everything into the final audiobook

**Step 4 — Result**
- Listen to the finished audiobook in the browser
- Download as MP3, or click **Export to Audacity** for per-speaker WAV tracks

### Advanced Tools (Optional)

These tabs are for power users who want more control over voice creation:

- **Book series** — Give several books of the same series one shared cast of voices, so every character keeps its voice from book to book
- **Designer** — Create new voices from text descriptions (e.g., "A warm elderly woman with a gentle raspy voice"). Save them to use as clone references in the Voices tab
- **Dataset** — Build LoRA training datasets interactively, one sample at a time with audio preview
- **Training** — Train LoRA adapters on voice datasets to create persistent voice identities that follow instruct directions

</details>

<a id="web-interface"></a>
<details>
<summary><b>🖥️ Web interface</b> — every tab and setting</summary>

### Setup Tab
Configure connections to your LLM and TTS engine.

**LLM Settings:**
- **Who generates the script** - `Local LLM` (any OpenAI-compatible server) or `Claude` (Anthropic API, paid). With Claude you choose the model and the effort; the API key can also come from the `ANTHROPIC_API_KEY` environment variable, and the estimated cost of each chunk appears in the generation log. Review and voices always use the local LLM.
- **Let the LLM think before answering** - Turns the hidden reasoning of "thinking" models (Qwen3, Gemma 4…) on or off. Leave it off unless the model needs it: reasoning makes every chunk much slower and on some passages never ends.

**TTS Settings:**
- **Mode** - `local` (built-in engine) or `external` (connect to Gradio server)
- **Device** - `auto` (recommended), `cuda`, `cpu`, or `mps`
- **Engine for cloned voices** - `Qwen3-TTS` (default) or `Chatterbox Multilingual` for every clone voice (voice actors, personas, clone files), with its expressiveness, voice guidance and temperature. Shows whether Chatterbox is installed. See [Chatterbox](#optional-chatterbox-multilingual)
- **Book language** - The language of the book: it picks the TTS synthesis language and the default LLM prompts (`app/prompts/<language>/`). English, Chinese, French, German, Italian, Japanese, Korean, Portuguese, Russian, Spanish, or Auto (let the model detect)
- **Parallel Workers** - Batch size for fast batch rendering (higher = more VRAM usage)
- **Batch Seed** - Fixed seed for reproducible batch output (leave empty for random)
- **Compile Codec** - Enable `torch.compile` for 3-4x faster batch decoding (adds ~30-60s warmup on first generation)
- **Sub-batching** - Split batches by text length to reduce wasted GPU compute on padding (enabled by default)
- **Min Sub-batch Size** - Minimum chunks per sub-batch before allowing a split (default: 4)
- **Length Ratio** - Maximum longest/shortest text length ratio before forcing a sub-batch split (default: 5)
- **Speaker Change Pause** - Silence in milliseconds between different speakers during merge (default: 500)
- **Same Speaker Pause** - Silence in milliseconds when the same speaker continues during merge (default: 250)

**Prompt Settings (Advanced):**
- **Generation Settings** - Chunk size and max tokens for LLM responses
- **LLM Sampling Parameters** - Temperature, Top P, Top K, Min P, and Presence Penalty
- **Banned Tokens** - Comma-separated list of tokens to ban from LLM output (useful for disabling thinking mode on models like GLM4, DeepSeek-R1, etc.)
- **Prompt Customization** - System and user prompts used for script generation. Defaults are loaded from `app/prompts/<language>/default_prompts.txt` for the book language selected above, and can be customized in the UI. Prompts you have not edited switch automatically when you change the book language. Click "Reset to Defaults" to reload the file-based defaults (picks up edits without restarting the app)

### Script Tab
Upload a text file (.txt, .md, .epub, or .pdf) and generate the annotated script. EPUB and PDF files are automatically converted to plain text on upload.

**Chapters of the book** - When the book is an EPUB or a PDF with recognisable chapters, a chapter list appears under the file picker: each chapter's title (from the EPUB 3 navigation document, the EPUB 2 NCX, the first heading or the document title, in that order; for a PDF see below), its length in characters and the estimated narration time (about 900 characters per minute). Tick the chapters you want, with **Select all** / **Select none**; the summary shows how many are selected, their length and the total time. Only the selected chapters are put together as the input of script generation, so the script, the Editor chunks and the final audio contain nothing else. Plain-text files work as before.

**PDF files** - A PDF only stores lines placed on pages, so paragraphs are rebuilt from their position, words divided at the end of a line are joined, and page numbers and running heads are left out. Chapters come from the bookmarks of the PDF; without them, from headings such as "Chapter 2" or "Epilogue" and from short lines in larger type. Check the chapter list after the upload: when no chapter is recognised the book is loaded as a single text. Scanned PDFs (images without text) need an OCR program first, and password-protected ones are refused. If you have the EPUB of the same book, prefer it.

The LLM converts your book into a structured JSON format with:
- Speaker identification (NARRATOR vs character names)
- Dialogue text with natural vocalizations (written as pronounceable text, not tags)
- Style directions for TTS delivery

**Review Script** - After generation, click "Review Script" to run a second LLM pass that detects and fixes common annotation errors:
1. Attribution tags left in dialogue ("said he", "she replied") are stripped
2. Narration mixed into character entries is split out as NARRATOR
3. Dialogue embedded in narrator entries is extracted as the correct speaker
4. Short consecutive narrator entries covering the same scene are merged
5. Invalid instruct fields (physical actions instead of voice directions) are corrected

Review prompts are customizable in `app/prompts/<language>/review_prompts.txt` (same format as `default_prompts.txt`).

**Script Progress** - Every chunk is saved to `script_progress.json` as soon as the LLM answers. The panel lists the chunks with their status and the passages of the book that seem to be missing from the generated script. From there you can:
- **Stop** the generation (finished chunks stay saved) and **Resume** it later, also after a crash or a lost connection
- **Regenerate** only the chunks with problems, or a list of chunks you choose
- **Use the partial script** to start working on the chunks generated so far

If the book or the chunk size changes, the saved progress is not reused.

### Voices Tab
After script generation, voices are automatically loaded from the annotated script. For each speaker:

**Persona Generation:**
Click **Generate Personas** to automatically assign voices to all characters. The LLM analyzes dialogue in the script and produces a voice description and sample text for each speaker. These are fed to the VoiceDesign model to generate reference audio, which is saved and assigned as a clone voice. The result is a fully-voiced cast with no manual configuration.

- **Standard mode** — Processes all speakers at once
- **Advanced mode** — Toggle "Advanced" to control batch size (default 40) for large casts. In advanced mode, speakers are processed in discovery batches, with the LLM receiving dialogue samples to infer voice characteristics

**Speaker Aliases:**
Each voice card has an "Alias of" dropdown. Setting a speaker as an alias of another speaker means it will use the target's voice configuration during audio generation. Useful for:
- Character name variants (e.g., "DR. SMITH" → "SMITH")
- Age variants (e.g., "YOUNG ELENA" → "ELENA")
- Reducing the number of voices to configure

Aliases resolve transitively (A → B → C uses C's config) with cycle detection.

**Custom Voice Mode:**
- Select from 9 pre-trained voices: Aiden, Dylan, Eric, Ono_anna, Ryan, Serena, Sohee, Uncle_fu, Vivian
- Set a character style that appends persistent traits to every TTS instruct (e.g., "Heavy Scottish accent", "Refined aristocratic tone")
- Optionally set a seed for reproducible output

**Clone Voice Mode:**
- Select a designed voice or enter a custom reference audio path
- Provide the exact transcript of the reference
- Note: Instruct directions are ignored for cloned voices
- Clone voices are generated with temperature 0.7 for both the talker and the sub-talker and with the book language, the settings that won a blind listening test in this fork. They can be changed with `clone_temperature`, `clone_subtalker_temperature` and `clone_language` in the `tts` section of `app/config.json`

**Voice Actor Mode (this fork):**

> Use only recordings of voice actors who agreed to be cloned: see [Voice cloning and consent](#voice-cloning-and-consent).

Put the recordings of a voice actor in `data/voice_actors/<actor>/<voice>/ref.wav`, with one folder per voice named by category and number: `Narrator`, `Woman1`, `Man2`, `Girl1`, `Boy1`… (the same words in the other supported languages work too). Add `ref.txt` with the exact transcript of `ref.wav`, or write it in the Voices tab: without it only the timbre is cloned, which is less faithful.

- Pick an actor and a voice for each character by hand, or
- **Automatic casting** - the LLM reads the script to work out sex and age of every character, then the voices are handed out by number of lines; minor characters share the voice of someone who never appears in the same scenes. The proposal is shown for review before being written to `voice_config.json`. The LLM analysis is cached in `voice_assign_cache.json`.
- Characters already voiced by an actor keep their voice when you run Generate Personas.

The folder is ignored by git: never publish recordings of real people without their consent.

**LoRA Voice Mode:**
- Select a trained LoRA adapter from the Training tab
- Set a character style (same as Custom — appended to every instruct)
- Combines voice identity from training with instruct-following from the Base model

**Voice Design Mode:**
- Set a base voice description (e.g., "Young strong soldier")
- Each line's instruct is appended as delivery/emotion direction
- Generates voice on-the-fly using the VoiceDesign model — ideal for minor characters

### Book Series Tab
Groups the saved scripts of several books (one script per book, in reading order) and gives them **one cast of voices**, so a character sounds the same in every book of the series.

The tab has three numbered steps, and the one to do now is highlighted:

1. **Add the books** — each book is a script saved in the Script tab, in reading order; the script open now can be saved and added from here. The voices a book already has are taken for the characters the series does not have yet (the earlier books win).
2. **Choose the voices** — the Voices tab opens with the characters of all the books together, so Generate Personas, voice actors and automatic casting work on the whole series. The script that was open, its voices and the Editor chunks are set aside meanwhile, and a banner on every tab reminds you that the series is open. **Save and close** stores the voices in `series/<name>.json`, copies them into every book (`scripts/<book>.voice_config.json`) and brings back the script that was open before; script generation, review, audio rendering and loading other scripts wait until then. *Characters and voices* lists every character with its lines in each book and its voice.
3. **Create the audiobooks, one at a time** — open a book, generate its audio in the Editor and merge it, then go on to the next. The book open now is marked. Opening another one replaces the Editor chunks: if the open book has audio the page says how many lines would have to be generated again, so merge its audiobook first.

Characters are matched by name: when a book calls one differently, set it as an alias in the Voices tab.

Loading a book of a series — from the series tab or from Saved scripts — always gives it the voices of the series. Add the next book of the series later and only its new characters need a voice.

### Voice Designer Tab
Create new voices from text descriptions without needing reference audio.

- **Describe a voice** in natural language (e.g., "A warm elderly woman with a gentle, raspy voice and a slight Southern drawl")
- **Preview** the voice with sample text before saving
- **Save to library** for use as clone voice references in the Voices tab
- Uses the Qwen3-TTS VoiceDesign model to synthesize voice characteristics from descriptions

### Training Tab
Train LoRA adapters on the Base model to create custom voice identities. Several built-in LoRA presets are included out of the box and appear alongside your trained adapters.

**Dataset:**
- **Upload ZIP** — WAV files (24kHz mono) + `metadata.jsonl` with `audio_filepath` and `text` fields
- **Generate Dataset** — Auto-generate training samples from a Voice Designer description with custom sample texts
- **Dataset Builder** — Interactive tool in its own tab (see below) for building datasets sample-by-sample with preview

**Training Configuration:**
- **Adapter Name** — Identifier for the trained model
- **Epochs** — Full passes over the dataset (15-30 recommended for 20+ samples)
- **Learning Rate** — Default 5e-6 (conservative). Higher trains faster but risks instability
- **LoRA Rank** — Adapter capacity. High (64+) locks voice identity strongly but can flatten delivery. Low (8-16) preserves expressiveness
- **LoRA Alpha** — Scaling factor. Effective strength = alpha / rank. Common starting point: alpha = 2x rank
- **Language** — Language for the codec prefix token. Match this to your training data's language (English, Chinese, Korean, Japanese, etc.). Mismatched language can cause the adapter to lose speaker identity
- **Batch Size / Grad Accum** — Batch 1 with gradient accumulation 8 is typical for 24GB cards

**Training tips:**
- Include samples with varied emotions (happy, sad, angry, calm) for expressive voices
- Neutral-only training data produces flat voices that resist instruct prompting
- The settings info panel in the UI explains each parameter's effect on voice quality

### Dataset Builder Tab
Build LoRA training datasets interactively, one sample at a time.

- **Create a project** with a voice description and optional global seed
- **Define samples** — Set text and emotion/style per row
- **Preview audio** — Generate and listen to individual samples or batch-generate all at once
- **Cancel batch** — Stop a running batch generation without losing completed samples
- **Save as dataset** — Export the project as a training-ready dataset that appears in the Training tab
- Designed voices and Voice Designer descriptions drive the audio generation via Qwen3-TTS VoiceDesign model

### Editor Tab
Fine-tune your audiobook before export:
- **View all chunks** in a table with status indicators
- **Edit inline** - Click to modify speaker, text, or instruct
- **Generate single** - Regenerate just one chunk after editing
- **Batch render** - Process all pending chunks (see Render Modes below)
- **Play sequence** - Preview audio playback in order
- **Merge all** - Combine chunks into final audiobook

**Character names** - Always in capitals: when the LLM writes the same character as "LENA" and "Lena", it is one character with one voice (the one given to the name in capitals). Scripts saved before are corrected when they are opened.

**One book at a time** - The Editor keeps the audio of the open book only. Loading another script, generating a new one or reviewing it starts the Editor again: when the open book has audio, the page says how many lines would be lost and asks for a confirmation first. Merge the audiobook before going on.

**Chapters** - When the book is an EPUB or a PDF with chapters, each chapter title appears between the lines, and a bar that stays at the top has a chapter menu with *Previous chapter* and *Next chapter*. Choose a chapter to see only its lines: *Play in sequence*, *Generate* and *Regenerate* then work on that chapter only. *Titles and progress* lists every chapter with the state of its audio and lets you change the titles used in the audiobook. The chapters are stored in `script_chapters.json` and saved together with a script in the library (`scripts/<name>.chapters.json`).

### Render Modes

Scriptorium offers two methods for batch rendering audio:

#### Render Pending (Standard)
The default rendering mode. Sends individual TTS calls in parallel using the configured worker count.

- **Per-speaker seeds** - Each voice uses its configured seed for reproducible output
- **Voice cloning support** - Works with both custom voices and cloned voices

#### Batch (Fast)
High-speed rendering that sends multiple lines to the TTS engine in a single batched call. Chunks are sorted by text length and processed in optimized sub-batches to minimize padding waste.

- **3-6x real-time throughput** - With codec compilation enabled, batches of 20-60 chunks process at 3-6x real-time speed
- **Sub-batching** - Automatically groups similarly-sized chunks together for efficient GPU utilization
- **Single seed** - All voices share the `Batch Seed` from config (set empty for random)
- **All voice types supported** - Custom, Clone, and LoRA voices are batched; Voice Design is sequential
- **Parallel Workers** setting controls batch size (higher values use more VRAM)

### Result Tab
Download your completed audiobook as MP3, export as **M4B** with chapter markers for audiobook players, or click **Export to Audacity** for per-speaker WAV tracks.

- **Download MP3** - Standard merged audiobook
- **Export M4B** - AAC audiobook with chapter markers. For an EPUB or a PDF they are the chapters of the book, with the titles shown in the Editor tab (chapters the table of contents only numbers get the title below the number: "1. Home"). For plain text the chapters are detected from headings in the script (e.g. "Chapter 1", "Prologue"). Toggle **One chapter per chunk** for fine-grained navigation where every line becomes its own chapter
- **Export to Audacity** - Zip with per-speaker WAV tracks. Unzip and open `project.lof` in Audacity to load all tracks, then import `labels.txt` via File > Import > Labels for chunk annotations. Every track is as long as the whole book: once unzipped, each speaker takes about 170 MB per hour of audiobook.

> **Note:** Some Linux audiobook players (e.g. Cozy) have limited M4B support and may not detect the file. The M4B output has been tested with VLC, Haruna, and Audiobookshelf.

</details>

<a id="performance"></a>
<details>
<summary><b>⚡ Performance</b> — batch settings, benchmarks, AMD/ROCm</summary>

### Recommended Settings for Batch Generation

| Setting | Recommended | Notes |
|---------|-------------|-------|
| TTS Mode | `local` | Built-in engine, no external server |
| Compile Codec | `true` | 3-4x faster decoding after one-time warmup |
| Parallel Workers | 20-60 | Higher = more throughput, more VRAM |
| Render Mode | Batch (Fast) | Uses batched TTS calls |

### Benchmarks

Tested on AMD RX 7900 XTX (24 GB VRAM, ROCm 6.3/7.2):

| Configuration | Throughput |
|--------------|------------|
| Standard mode (sequential) | ~1x real-time |
| Batch mode, no codec compile | ~2x real-time |
| Batch mode + compile_codec | **3-6x real-time** |

A 273-chunk audiobook (~54 minutes of audio) generates in approximately 16 minutes with batch mode and codec compilation enabled.

### ROCm (AMD GPU) Notes

> **Linux only.** AMD GPU acceleration requires ROCm 6.3+ on Linux. AMD GPUs on Windows run in CPU mode — see [GPU Compatibility](#gpu-compatibility).

Scriptorium automatically applies ROCm-specific optimizations when running on AMD GPUs:
- **MIOpen fast-find mode** - Prevents workspace allocation failures that cause slow GEMM fallback
- **Triton AMD flash attention** - Enables native flash attention for the whisper encoder
- **triton_key compatibility shim** - Fixes `torch.compile` on pytorch-triton-rocm

These are applied transparently and require no configuration.

> **ROCm 7.x GPU downclocking fix:** ROCm 7.x has a regression where the GPU's DPM controller aggressively downclocks the shader engine between autoregressive generation steps, causing batch generation to slow to a crawl or appear to hang. The fix is to set the GPU power profile to COMPUTE, which enforces a minimum clock frequency floor:
>
> ```bash
> echo 5 | sudo tee /sys/class/drm/card1/device/pp_power_profile_mode
> ```
>
> This needs to be run once per boot (it does not persist across reboots). You can add it to your system startup or run it manually before launching Scriptorium. To verify it's active, check for `COMPUTE*` in the output of:
>
> ```bash
> cat /sys/class/drm/card1/device/pp_power_profile_mode
> ```
>
> ROCm 6.x users and NVIDIA users are not affected.

</details>

<a id="script-format"></a>
<details>
<summary><b>📜 Script format</b></summary>

The generated script is a JSON array with `speaker`, `text`, and `instruct` fields:

```json
[
  {"speaker": "NARRATOR", "text": "The door creaked open slowly.", "instruct": "Calm, even narration."},
  {"speaker": "ELENA", "text": "Ah! Who's there?", "instruct": "Startled and fearful, sharp whispered question, voice cracking with panic."},
  {"speaker": "MARCUS", "text": "Haha... did you miss me?", "instruct": "Menacing confidence, low smug drawl with a dark chuckle, savoring the moment."}
]
```

- **`instruct`** — 2-3 sentence TTS voice direction sent directly to the engine. Set tone, describe delivery, then give specific references. Example: "Devastated by grief, Sniffing between words and pausing to collect herself, end with a wracking sob."

### Non-verbal Sounds
Vocalizations are written as real pronounceable text that the TTS speaks directly — no bracket tags or special tokens. The LLM generates natural onomatopoeia with short instruct directions:
- Gasps: "Ah!", "Oh!" with instruct like "Fearful, sharp gasp."
- Sighs: "Haah...", "Hff..."
- Laughter: "Haha!", "Ahaha..."
- Crying: "Hic... sniff..."
- Exclamations: "Mmm...", "Hmm...", "Ugh..."

</details>

<a id="output-files"></a>
<details>
<summary><b>📂 Output files</b></summary>

Everything you export goes to the `output/` folder, named after the script and the day it was made: `<script>_<date>`. Exporting the same script again on the same day replaces the file; on another day it makes a new one.

**Final Audiobook:**
- `output/la_luna_2026-12-27.mp3` - Combined audiobook with natural pauses

**Individual Voicelines (for DAW editing):**
```
data/voicelines/
├── voiceline_0001_narrator_5f0c2a91.mp3
├── voiceline_0002_elena_b7d41e08.mp3
├── voiceline_0003_marcus_c93a6f52.mp3
└── ...
```

Files are numbered in timeline order with speaker names for easy:
- Import into Audacity or other DAWs
- Placement on separate character tracks
- Fine-tuning of timing and effects

**Audacity Export (per-speaker tracks):**
```
output/la_luna_2026-12-27.zip
├── project.lof       # Open this in Audacity to import all tracks
├── labels.txt        # Import via File > Import > Labels for chunk annotations
├── narrator.wav      # Full-length track with only NARRATOR audio
├── elena.wav         # Full-length track with only ELENA audio
├── marcus.wav        # Full-length track with only MARCUS audio
└── ...
```

Each WAV track is padded to the same total duration with silence where other speakers are talking. Playing all tracks simultaneously sounds identical to the merged MP3.

**M4B Audiobook (chaptered):**
- `output/la_luna_2026-12-27.m4b` - AAC audiobook with embedded chapter markers
- Chapters of the EPUB or PDF, or detected from the script headings for other books; per-chunk when toggled
- Compatible with Audiobookshelf, Apple Books, VLC, Haruna, and most audiobook players

</details>

<a id="api-reference"></a>
<details>
<summary><b>🔌 API reference</b> — every endpoint with curl examples</summary>

Scriptorium exposes a REST API for programmatic access:

### Configuration
```bash
# Get current config (empty prompts fall through to file defaults)
curl http://127.0.0.1:4200/api/config

# Get file-based default prompts for a book language (hot-reloads from prompts/<language>/)
curl "http://127.0.0.1:4200/api/default_prompts?language=French"

# Save config
curl -X POST http://127.0.0.1:4200/api/config \
  -H "Content-Type: application/json" \
  -d '{
    "llm": {"base_url": "...", "api_key": "...", "model_name": "..."},
    "tts": {
      "mode": "local",
      "device": "auto",
      "language": "English",
      "parallel_workers": 25,
      "batch_seed": 12345,
      "compile_codec": true,
      "sub_batch_enabled": true,
      "sub_batch_min_size": 4,
      "sub_batch_ratio": 5,
      "pause_between_speakers_ms": 500,
      "pause_same_speaker_ms": 250
    }
  }'
```

### Script Generation
```bash
# Upload text file (supports .txt, .md, .epub, .pdf)
curl -X POST http://127.0.0.1:4200/api/upload \
  -F "file=@mybook.epub"

# Chapters of the uploaded EPUB or PDF (empty list for plain text) and the last selection
curl http://127.0.0.1:4200/api/chapters

# Chapters of the working script with the progress of their audio
curl http://127.0.0.1:4200/api/audio_chapters

# Change the title of a chapter in the M4B
curl -X POST http://127.0.0.1:4200/api/audio_chapters/7 \
  -H "Content-Type: application/json" -d '{"title": "1. Home"}'

# Generate script (returns task ID)
curl -X POST http://127.0.0.1:4200/api/generate_script

# Generate the script from some chapters only (0-based indices from /api/chapters)
curl -X POST http://127.0.0.1:4200/api/generate_script \
  -H "Content-Type: application/json" -d '{"chapters": [0, 1, 4]}'

# Check status
curl http://127.0.0.1:4200/api/status/script_generation

# Review script (fix attribution tags, misattributed lines, etc.)
curl -X POST http://127.0.0.1:4200/api/review_script

# Check review status
curl http://127.0.0.1:4200/api/status/review
```

### Script Progress (this fork)

```bash
# Stop script generation (finished chunks stay saved)
curl -X POST http://127.0.0.1:4200/api/cancel_script

# Chunk-by-chunk state of the current or last generation
curl http://127.0.0.1:4200/api/script_progress

# Detail of one chunk: source text, generated entries, missing passages
curl http://127.0.0.1:4200/api/script_progress/chunk/3

# Partial script: entries of every chunk generated so far
curl http://127.0.0.1:4200/api/script_progress/entries

# Use the partial script as the working script
curl -X POST http://127.0.0.1:4200/api/script_progress/apply
```

### Book Series (this fork)

```bash
# List the series (and the one whose voices are open, if any)
curl http://127.0.0.1:4200/api/series

# Create a series and set its books (saved scripts, in reading order)
curl -X POST http://127.0.0.1:4200/api/series -H "Content-Type: application/json" -d '{"name": "The Moon Saga"}'
curl -X POST http://127.0.0.1:4200/api/series/the_moon_saga/books \
  -H "Content-Type: application/json" -d '{"books": ["moon_1", "moon_2"]}'

# Save the current script as a book of the series
curl -X POST http://127.0.0.1:4200/api/series/the_moon_saga/add_current \
  -H "Content-Type: application/json" -d '{"name": "moon_3"}'

# Characters of the whole series with lines per book and voice
curl http://127.0.0.1:4200/api/series/the_moon_saga/cast

# Edit the voices of the whole series in the Voices tab, then save and close
curl -X POST http://127.0.0.1:4200/api/series/the_moon_saga/open_cast
curl -X POST http://127.0.0.1:4200/api/series/save_cast
curl -X POST http://127.0.0.1:4200/api/series/close_cast

# Load a book with the voices of its series
curl -X POST http://127.0.0.1:4200/api/series/the_moon_saga/load_book \
  -H "Content-Type: application/json" -d '{"book": "moon_2"}'

# Delete a series (the saved scripts are kept)
curl -X DELETE http://127.0.0.1:4200/api/series/the_moon_saga
```

### Chatterbox (this fork)

```bash
# Is the Chatterbox environment installed, selected and loaded?
curl http://127.0.0.1:4200/api/chatterbox/status
```

<a id="minimax-this-fork"></a>

### MiniMax (this fork)

Enable it in Setup → *Cloud voices*: provider `MiniMax`, API key (or `MINIMAX_API_KEY`), region (`global` = api.minimax.io, `china` = api.minimaxi.com) and clone model (`speech-2.8-hd`, `speech-2.6-hd`, `speech-02-hd`, `speech-01-hd`). Clone only voices you have permission to use. A cloned voice that is not used for 7 days is deleted by MiniMax.

```bash
# Regions, clone models, upload purposes and audio formats
curl http://127.0.0.1:4200/api/minimax/options

# Clone a voice: the recording (mp3/m4a/wav, 10 s - 5 min, max 20 MB) is uploaded to MiniMax, then cloned.
# voice_id: 8-256 characters, starts with a letter, letters/digits/-/_.
# Optional: prompt_file (< 8 s) + prompt_text for better similarity, preview_text for a demo (billed).
curl -X POST http://127.0.0.1:4200/api/minimax/voice_clone \
  -F "file=@narrator.wav" -F "voice_id=Narrator_01" -F "preview_text=Good evening, reader."

# Design a voice from a description; the preview is saved under data/designed_voices/minimax/
curl -X POST http://127.0.0.1:4200/api/minimax/voice_design \
  -H "Content-Type: application/json" \
  -d '{"prompt": "A calm, warm old librarian", "preview_text": "Welcome to the library."}'
```

The returned `voice_id` can be stored on a voice in `voice_config.json` (`"voice_id"` field).

### Voice Actors (this fork)

```bash
# List voice actors and their voices
curl http://127.0.0.1:4200/api/voice_actors

# Save the transcript of a voice's ref.wav (ref.txt)
curl -X POST http://127.0.0.1:4200/api/voice_actors/ref_text \
  -H "Content-Type: application/json" \
  -d '{"actor": "MyActor", "voice": "Woman1", "text": "Exact words spoken in ref.wav"}'

# Start automatic casting ("reanalyze": true ignores the cached LLM analysis)
curl -X POST http://127.0.0.1:4200/api/voice_actors/auto_assign \
  -H "Content-Type: application/json" -d '{"actor": "MyActor", "reanalyze": false}'

# Poll the proposal (in "result" when "running" is false), or cancel
curl http://127.0.0.1:4200/api/status/voice_assign
curl -X POST http://127.0.0.1:4200/api/voice_actors/cancel_assign

# Write the chosen voices into voice_config.json
curl -X POST http://127.0.0.1:4200/api/voice_actors/apply_assignment \
  -H "Content-Type: application/json" \
  -d '{"actor": "MyActor", "assignments": [{"name": "ANNA", "voice": "Woman1"}, {"name": "GUARD", "voice": "Man2", "alias_of": null}]}'
```

### Voice Management
```bash
# Get voices and config
curl http://127.0.0.1:4200/api/voices

# Parse voices from script
curl -X POST http://127.0.0.1:4200/api/parse_voices

# Save voice config
curl -X POST http://127.0.0.1:4200/api/save_voice_config \
  -H "Content-Type: application/json" \
  -d '{"NARRATOR": {"type": "custom", "voice": "Ryan", "character_style": "calm"}}'
```

### Chunk Management
```bash
# Get all chunks
curl http://127.0.0.1:4200/api/chunks

# Update a chunk
curl -X POST http://127.0.0.1:4200/api/chunks/5 \
  -H "Content-Type: application/json" \
  -d '{"text": "Updated dialogue", "instruct": "Excited, bright energy."}'

# Generate audio for single chunk
curl -X POST http://127.0.0.1:4200/api/chunks/5/generate

# Standard batch render (parallel individual calls)
curl -X POST http://127.0.0.1:4200/api/generate_batch \
  -H "Content-Type: application/json" \
  -d '{"indices": [0, 1, 2, 3, 4]}'

# Fast batch render (batched TTS calls, much faster)
curl -X POST http://127.0.0.1:4200/api/generate_batch_fast \
  -H "Content-Type: application/json" \
  -d '{"indices": [0, 1, 2, 3, 4]}'

# Merge all chunks into final audiobook
curl -X POST http://127.0.0.1:4200/api/merge
```

### Saved Scripts
```bash
# List saved scripts
curl http://127.0.0.1:4200/api/scripts

# Save current script
curl -X POST http://127.0.0.1:4200/api/scripts/save \
  -H "Content-Type: application/json" \
  -d '{"name": "my-novel"}'

# Load a saved script
curl -X POST http://127.0.0.1:4200/api/scripts/load \
  -H "Content-Type: application/json" \
  -d '{"name": "my-novel"}'
```

### Persona Generation
```bash
# Generate personas (LLM + VoiceDesign, assigns clone voices automatically)
curl -X POST http://127.0.0.1:4200/api/generate_personas

# Generate personas in advanced mode with custom batch size
curl -X POST http://127.0.0.1:4200/api/generate_personas \
  -H "Content-Type: application/json" \
  -d '{"advanced": true, "batch_size": 40}'

# Check persona generation status
curl http://127.0.0.1:4200/api/status/persona

# Cancel persona generation
curl -X POST http://127.0.0.1:4200/api/cancel_persona
```

### Voice Designer
```bash
# Preview a voice from text description
curl -X POST http://127.0.0.1:4200/api/voice_design/preview \
  -H "Content-Type: application/json" \
  -d '{"description": "A warm, deep male voice", "text": "Hello world."}'

# Save a designed voice
curl -X POST http://127.0.0.1:4200/api/voice_design/save \
  -H "Content-Type: application/json" \
  -d '{"name": "warm_narrator", "description": "A warm, deep male voice", "text": "Hello world."}'

# List saved designed voices
curl http://127.0.0.1:4200/api/voice_design/list

# Delete a designed voice
curl -X DELETE http://127.0.0.1:4200/api/voice_design/delete/voice_id_here
```

### LoRA Training
```bash
# Upload a training dataset (ZIP with WAV + metadata.jsonl)
curl -X POST http://127.0.0.1:4200/api/lora/upload_dataset \
  -F "file=@dataset.zip" -F "name=my_voice"

# Generate a dataset from Voice Designer description
curl -X POST http://127.0.0.1:4200/api/lora/generate_dataset \
  -H "Content-Type: application/json" \
  -d '{"name": "warm_voice", "description": "A warm male voice", "texts": ["Hello.", "Goodbye."]}'

# List uploaded datasets
curl http://127.0.0.1:4200/api/lora/datasets

# Delete a dataset
curl -X DELETE http://127.0.0.1:4200/api/lora/datasets/dataset_id_here

# Start LoRA training
curl -X POST http://127.0.0.1:4200/api/lora/train \
  -H "Content-Type: application/json" \
  -d '{"name": "narrator_warm", "dataset_id": "my_voice", "epochs": 25, "lr": "5e-6", "lora_r": 32, "lora_alpha": 64}'

# Check training status
curl http://127.0.0.1:4200/api/status/lora_training

# List trained adapters
curl http://127.0.0.1:4200/api/lora/models

# Test a trained adapter
curl -X POST http://127.0.0.1:4200/api/lora/test \
  -H "Content-Type: application/json" \
  -d '{"adapter_id": "narrator_warm_1234567890", "text": "Test line.", "instruct": "Calm narration."}'

# Delete an adapter
curl -X DELETE http://127.0.0.1:4200/api/lora/models/adapter_id_here
```

### Dataset Builder
```bash
# List all dataset builder projects
curl http://127.0.0.1:4200/api/dataset_builder/list

# Create a new project
curl -X POST http://127.0.0.1:4200/api/dataset_builder/create \
  -H "Content-Type: application/json" \
  -d '{"name": "my_voice_dataset"}'

# Update project metadata (description and global seed)
curl -X POST http://127.0.0.1:4200/api/dataset_builder/update_meta \
  -H "Content-Type: application/json" \
  -d '{"name": "my_voice_dataset", "description": "A warm male narrator", "global_seed": "42"}'

# Update sample rows
curl -X POST http://127.0.0.1:4200/api/dataset_builder/update_rows \
  -H "Content-Type: application/json" \
  -d '{"name": "my_voice_dataset", "rows": [{"text": "Hello world.", "emotion": "cheerful"}]}'

# Generate a single sample preview
curl -X POST http://127.0.0.1:4200/api/dataset_builder/generate_sample \
  -H "Content-Type: application/json" \
  -d '{"name": "my_voice_dataset", "description": "A warm male voice", "sample_index": 0, "samples": [{"text": "Hello.", "emotion": "cheerful"}]}'

# Batch generate all samples
curl -X POST http://127.0.0.1:4200/api/dataset_builder/generate_batch \
  -H "Content-Type: application/json" \
  -d '{"name": "my_voice_dataset", "description": "A warm male voice", "samples": [{"text": "Hello.", "emotion": "cheerful"}]}'

# Check batch generation status
curl http://127.0.0.1:4200/api/dataset_builder/status/my_voice_dataset

# Cancel a running batch generation
curl -X POST http://127.0.0.1:4200/api/dataset_builder/cancel \
  -H "Content-Type: application/json" \
  -d '{"name": "my_voice_dataset"}'

# Save project as a training dataset
curl -X POST http://127.0.0.1:4200/api/dataset_builder/save \
  -H "Content-Type: application/json" \
  -d '{"name": "my_voice_dataset", "ref_sample_index": 0}'

# Delete a project
curl -X DELETE http://127.0.0.1:4200/api/dataset_builder/my_voice_dataset
```

### Audio Download
```bash
# Download audiobook (after merging in editor)
curl http://127.0.0.1:4200/api/audiobook --output audiobook.mp3

# Export to Audacity (per-speaker tracks + LOF + labels)
curl -X POST http://127.0.0.1:4200/api/export_audacity

# Poll for completion
curl http://127.0.0.1:4200/api/status/audacity_export

# Download the zip
curl http://127.0.0.1:4200/api/export_audacity --output audacity_export.zip
```

</details>

<a id="llm-models"></a>
<details>
<summary><b>🤖 Recommended LLM models</b></summary>

For script generation, non-thinking models work best:
  - Qwen4-35B-A3B - Top-tier instruction following and clean JSON output
  - Gemma 4 (31B recommended, or E4B for low VRAM) - Top-tier instruction following and clean JSON output
  - Qwen 3.8 / 3.5 (27B / non-thinking instruct variants) - Excellent JSON schema compliance and reliable formatting
  - Llama 4 (Scout / Maverick) - Strong character distinction and fast structured output
  - Mistral Small 4 / Medium 3.5 - Fast, lightweight, and reliable JSON adherence
  - Qwen3-next (80B-A3B-instruct) - Excellent JSON output and instruct directions
  - Gemma 3 (27B recommended) - Strong JSON output and instruct directions
  - Qwen 2.5 (any size) - Reliable JSON output
  - Llama 3.1/3.2 - Good character distinction

**Thinking models** (DeepSeek-R1, GLM4-air, etc.) can interfere with JSON output. If you must use one, add `<think>` to the **Banned Tokens** field in Setup to disable thinking mode.

</details>

<a id="troubleshooting"></a>
<details>
<summary><b>🩹 Troubleshooting</b></summary>

### Script generation fails
- Check LLM server is running and accessible
- Verify model name matches what's loaded
- Try a different model - some struggle with JSON output

### Model download fails or is very slow
- TTS models (~3.5 GB each) are downloaded from Hugging Face on first use
- If downloads are slow or fail due to network restrictions (common in mainland China), set a Hugging Face mirror before launching:
  - Set the environment variable `HF_ENDPOINT=https://hf-mirror.com` before starting the app
  - Or in Pinokio, add it to start.js `env` field: `env: { HF_ENDPOINT: "https://hf-mirror.com" }`
- If you hit rate limits, create a free [Hugging Face account](https://huggingface.co/join) and set `HF_TOKEN` to your access token
- Downloads resume automatically if interrupted — just restart the app

### The server window closes without a message (Windows)

A native error (CUDA abort, access violation) kills Python before it can print anything. This fork writes the traceback to `data/logs/crash.log`: check the end of that file.

### TTS generation fails
- Check the Pinokio terminal for model loading errors
- Ensure sufficient VRAM (16+ GB recommended for bfloat16)
- For external mode, ensure the Gradio TTS server is running at the configured URL
- Check data/voice_config.json has valid settings for all speakers
- For clone voices, verify reference audio exists and transcript is accurate

### Slow batch generation
- Enable **Compile Codec** in Setup (adds warmup time but 3-4x faster after)
- Increase **Parallel Workers** (batch size) if VRAM allows
- Use **Batch (Fast)** render mode instead of Standard
- If you see MIOpen warnings on AMD, these are handled automatically

### Out of memory errors
- Reduce **Parallel Workers** (batch size)
- Close other GPU-intensive applications
- Try `device: cpu` as a fallback (much slower)

### Broken or tiny MP3 files (428 bytes)
Conda's bundled ffmpeg on Windows often lacks the MP3 encoder (libmp3lame). Scriptorium now detects this and automatically falls back to WAV, but if you want MP3 output:
- Install ffmpeg with MP3 support: `conda install -c conda-forge ffmpeg`
- Or remove conda's ffmpeg to use your system one: `conda remove ffmpeg`
- Verify with: `ffmpeg -encoders 2>/dev/null | grep mp3`

### Audio quality issues
- Use 5-15 second clear reference audio for cloning
- Avoid background noise in reference samples
- Try different seeds for custom voices

### Mojibake characters in output
- The system automatically fixes common encoding issues
- If problems persist, ensure your input text is UTF-8 encoded

</details>

<a id="environment-variables"></a>
<details>
<summary><b>⚙️ Environment variables</b></summary>

| Variable | Default | Effect |
|----------|---------|--------|
| `ALEXANDRIA_PORT` | `4200` | Port of the web UI |
| `ALEXANDRIA_HOST` | `127.0.0.1` | Address the server listens on. Keep it local: Scriptorium has no login (see [Keep the library local](#keep-the-library-local)) |
| `ALEXANDRIA_ALLOWED_HOSTS` | — | Extra host names the app may be opened by, comma-separated, without port (e.g. `mypc.local,audio.example.com`) |
| `ALEXANDRIA_ALLOWED_ORIGINS` | — | Extra origins whose pages may send commands to the server, comma-separated (e.g. `https://audio.example.com`). They cannot read the answers |
| `CORS_ORIGINS` | `http://127.0.0.1:4200,http://localhost:4200` | Origins whose pages may both send commands and read the answers, API keys included. Replaces the default list; the app's own page never needs it |
| `ANTHROPIC_API_KEY` | — | API key for Claude, used when the Setup field is empty |
| `MINIMAX_API_KEY` | — | API key for MiniMax, used when the Setup field is empty |
| `ALEXANDRIA_FAST_CP` | `1` | `0` turns off the faster code predictor and uses the stock qwen-tts loop |
| `ALEXANDRIA_CP_GRAPH` | `1` | `0` turns off CUDA graphs in the faster code predictor |
| `ALEXANDRIA_EOS_HOLD` | `3` | Frames for which the end-of-speech token is held back once the model wants it (prevents cut-off endings); `0` = off |

</details>

<a id="prompts"></a>
<details>
<summary><b>✒️ Prompt customization</b></summary>

LLM prompts are stored in plain-text files in `app/prompts/<language code>/`, split into sections by a `---SEPARATOR---` delimiter:

- **`default_prompts.txt`** — script generation (system prompt, user prompt)
- **`review_prompts.txt`** — script review (system prompt, user prompt)
- **`persona_prompts.txt`** — persona generation (system prompt, basic user prompt, advanced compilation prompt)

**How it works:**
- The book language (Setup > Book language) picks the folder: `app/prompts/it/` for Italian, `app/prompts/fr/` for French, and so on. A language can provide only some of the files: the missing ones are taken from `app/prompts/en/`, where `<<LANGUAGE>>` is replaced with the name of the book language.
- `app/prompt_library.py` reads the files on every request, so edits take effect without restarting the app.
- `config.json` stores only the prompts you have edited. A prompt identical to one of the shipped defaults counts as not edited and keeps following the book language.
- The "Reset to Defaults" button in the Web UI fetches the defaults for the selected book language via `/api/default_prompts`.

**To customize prompts:**
1. **For this installation:** edit the prompts in the Setup tab's Prompt Customization section and save.
2. **For everyone:** edit the files in `app/prompts/<language>/` — changes are picked up on the next request.

**Adding a book language:** create `app/prompts/<code>/default_prompts.txt` (copy `app/prompts/en/default_prompts.txt` and rewrite it for the dialogue conventions of the language), then add the language to `app/languages.py` (name, context labels and first-person pronouns).

</details>

<a id="languages"></a>
<details>
<summary><b>🌍 Interface languages</b> — translations and how to add one</summary>

The interface is written in English; translations live in `app/static/locales/<code>.js` and are applied by `app/static/i18n.js`, which translates the page text, tooltips and messages (including the ones built by scripts, through keys with `{placeholders}`). Messages coming from the server use the `msg()` helper in `app/utils.py`, so the web UI can translate them as well; the log windows stay in English.

To add an interface language: copy `app/static/locales/it.js` to `<code>.js`, translate the values (keep the keys and the `{placeholders}` as they are), add the `<script>` tag in `index.html` and the language to `LANGUAGES` in `i18n.js`.

</details>

<a id="project-structure"></a>
<details>
<summary><b>🗂️ Project structure</b></summary>

```
alexandria-audiobook/
├── app/
│   ├── app.py                 # FastAPI server: static files, request checks, start
│   ├── core.py                # Paths, jobs, locks and helpers shared by the endpoints
│   ├── routes_*.py            # Endpoints: setup, script, voices, casting, audio, library, training, dataset
│   ├── tts.py                 # TTS engine (local + external backends)
│   ├── train_lora.py          # LoRA training subprocess script
│   ├── generate_script.py     # LLM script annotation
│   ├── generate_personas.py   # LLM persona generation + VoiceDesign voice assignment
│   ├── review_script.py       # LLM script review (second pass)
│   ├── utils.py               # Shared utilities (atomic JSON writes, translatable messages)
│   ├── languages.py           # Book languages: names, prompt labels, word lists
│   ├── prompt_library.py      # Default prompts per book language (reads app/prompts/)
│   ├── epub_book.py           # EPUB text and chapters (nav, NCX, headings)
│   ├── pdf_book.py            # PDF text and chapters (bookmarks, headings)
│   ├── audio_chapters.py      # Chapter of every script line, M4B markers
│   ├── request_origin.py      # Refuses cross-site and DNS-rebinding requests
│   ├── minimax_api.py         # MiniMax voice clone / voice design client
│   ├── chatterbox_backend.py  # Chatterbox engine for clone voices (starts the worker)
│   ├── chatterbox_worker.py   # Runs in app/env_chatterbox, keeps the Chatterbox model loaded
│   ├── script_progress.py     # Resumable script generation state (script_progress.json)
│   ├── claude_backend.py      # Optional script generation through the Claude API
│   ├── voice_assign.py        # Automatic casting of voice actors onto characters
│   ├── speakers.py            # Character names always in capitals
│   ├── series.py              # Book series: shared cast of voices across several scripts
│   ├── fast_codepredictor.py  # Faster Qwen3-TTS code predictor loop
│   ├── project.py             # Chunk management & batch generation
│   ├── paths.py               # Where data/ and output/ are, names of the finished files
│   ├── old_layout.py          # Moves the files of older installs to data/ and output/
│   ├── script_name.py         # Name of the open script
│   ├── prompts/               # LLM prompts per book language (en, it, fr, es, de)
│   ├── builtin_lora.json      # Pre-trained LoRA voice presets (list used offline)
│   ├── tests/                 # Unit tests (python -m unittest discover -s app/tests)
│   ├── static/index.html      # Web UI (HTML only)
│   ├── static/css/, static/js/ # Style and scripts of the page, one script per tab; main.js is loaded last
│   ├── static/i18n.js         # Interface translation
│   ├── static/locales/        # Interface catalogs (it, fr, es, de)
│   └── requirements.txt       # Python dependencies
├── data/                      # Your files (gitignored): back up this folder
│   ├── config.json            # Settings
│   ├── uploads/, scripts/, series/ # Books, saved scripts, book series
│   ├── voicelines/            # Audio of the lines of the open book
│   ├── voice_actors/, designed_voices/, clone_voices/ # Voices
│   ├── lora_models/, lora_datasets/, dataset_builder/, builtin_lora/ # LoRA training and adapters
│   └── logs/                  # crash.log and the answers of the LLM
├── output/                    # Finished audiobooks: MP3, M4B, Audacity ZIP (gitignored)
├── install/                   # Installers, started by start_windows.bat or by hand
│   ├── windows_cuda.bat       # app/env for NVIDIA GPUs (CUDA 12.8)
│   ├── windows_rocm.bat       # app/env for AMD GPUs (ROCm 7.2.1)
│   ├── chatterbox.bat         # optional Chatterbox Multilingual environment (app/env_chatterbox)
│   ├── activate_env.bat       # last step: checks the new environment and swaps it in
│   ├── rocm_windows.txt       # ROCm and PyTorch for AMD on Windows (Pinokio)
│   ├── check_env.py           # the check: libraries load, the GPU computes
│   ├── requirements.txt       # app/requirements.txt + what qwen-tts needs
│   └── docker/                # Dockerfile and docker-compose.yml
├── pinokio/                   # Pinokio launcher (install, start, update, reset)
├── docs/                      # Voice guide, LoRA guide, security policy, README pictures
├── .github/workflows/ci.yml   # CI: syntax check, unit tests, requirements resolution
├── start_windows.bat          # Start here on Windows; the first time it installs everything
└── README.md
```

Older versions kept all of this in the project folder. At the first start your files are moved to `data/` and `output/` by themselves: nothing is copied, overwritten or deleted.

</details>

## 🙏 Acknowledgements

- [Finrandojin](https://github.com/Finrandojin) — author of [Alexandria](https://github.com/Finrandojin/alexandria-audiobook), the project this fork is built on
- [Ayush Naphade](https://github.com/aayushnaphade) — Persona generation, speaker alias resolution, and contextual script review ([PR #42](https://github.com/Finrandojin/alexandria-audiobook/pull/42)). Check out his project [Lily](https://lily.rayoneai.in/) — looking forward to seeing where it goes!
- [on22s](https://github.com/on22s) (Michii)
  - In Scriptorium: protection of the local API from cross-site and DNS-rebinding requests ([PR #1](https://github.com/Ris8TR/Scriptorium/pull/1)), and suggestions in the discussions, among them the move away from Python 3.10 and the update that builds the new environment beside the old one
  - In Alexandria: HTML escaping of the page content against XSS ([PR #39](https://github.com/Finrandojin/alexandria-audiobook/pull/39)), System Health Dashboard with real-time GPU/disk monitoring ([PR #45](https://github.com/Finrandojin/alexandria-audiobook/pull/45)), cross-platform subprocess runner ([PR #46](https://github.com/Finrandojin/alexandria-audiobook/pull/46)), Voice Training Dataset Preparer tab ([PR #47](https://github.com/Finrandojin/alexandria-audiobook/pull/47))

## ⚖️ License

MIT

### Third-Party Licenses

- [qwen_tts](https://github.com/Qwen/Qwen3-TTS) — Apache License 2.0, Copyright Alibaba Qwen Team

## ☕ Donations

If Scriptorium is useful to you, you can support its development on Ko-fi:

[![Support me on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20me-FF5E5B?logo=ko-fi&logoColor=white&style=for-the-badge)](https://ko-fi.com/ris8tr) &nbsp; [ko-fi.com/ris8tr](https://ko-fi.com/ris8tr)
