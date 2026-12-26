# Python 3.12, PyTorch 2.11 (the version of the Windows installer)
FROM pytorch/pytorch:2.11.0-cuda12.8-cudnn9-runtime

WORKDIR /alexandria

# Install system dependencies for audio processing
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg libsndfile1 && \
    rm -rf /var/lib/apt/lists/*

# Install Python dependencies (requirements.txt includes app/requirements.txt and qwen-tts)
COPY requirements.txt /alexandria/requirements.txt
COPY app/requirements.txt /alexandria/app/requirements.txt
# The image uses the system Python: allow pip to install into it
ENV PIP_BREAK_SYSTEM_PACKAGES=1
# torchaudio built for the CUDA version of the image, or pip picks another build
RUN pip install --no-cache-dir --no-deps torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128 && \
    pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY app/ /alexandria/app/
COPY prompts/ /alexandria/prompts/
COPY builtin_lora/ /alexandria/builtin_lora/
COPY icon.png /alexandria/icon.png

# Create directories for runtime data
RUN mkdir -p /alexandria/scripts \
    /alexandria/designed_voices \
    /alexandria/clone_voices \
    /alexandria/lora_models \
    /alexandria/lora_datasets \
    /alexandria/dataset_builder \
    /alexandria/series \
    /alexandria/voice_actors \
    /alexandria/logs \
    /alexandria/app/uploads

# Bind to 0.0.0.0 inside the container
ENV ALEXANDRIA_HOST=0.0.0.0
EXPOSE 4200

CMD ["python", "app/app.py"]
