# Python 3.12, PyTorch 2.11 (the version of the Windows installer)
FROM pytorch/pytorch:2.11.0-cuda12.8-cudnn9-runtime

WORKDIR /alexandria

# Install system dependencies for audio processing
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg libsndfile1 && \
    rm -rf /var/lib/apt/lists/*

# Install Python dependencies (install/requirements.txt includes app/requirements.txt)
COPY install/requirements.txt /alexandria/install/requirements.txt
COPY app/requirements.txt /alexandria/app/requirements.txt
# The image uses the system Python: allow pip to install into it
ENV PIP_BREAK_SYSTEM_PACKAGES=1
# torchaudio built for the CUDA version of the image, or pip picks another build
RUN pip install --no-cache-dir --no-deps torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128 && \
    pip install --no-cache-dir -r install/requirements.txt && \
    pip install --no-cache-dir --no-deps qwen-tts==0.1.1 && \
    python -c "import qwen_tts"

# Copy application code
COPY app/ /alexandria/app/
COPY pinokio/icon.png /alexandria/pinokio/icon.png

# The user's files (data/) and the finished audiobooks (output/) are mounted by docker-compose.yml
# Bind to 0.0.0.0 inside the container
ENV ALEXANDRIA_HOST=0.0.0.0
EXPOSE 4200

CMD ["python", "app/app.py"]
