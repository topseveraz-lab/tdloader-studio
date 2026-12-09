# Base image with Python 3.11 (optimized for Hugging Face Spaces Free 16GB RAM / Render / Railway)
FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PORT=7860

# Install FFmpeg and base utilities
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Create Hugging Face Spaces non-root user (uid 1000)
RUN useradd -m -u 1000 user

WORKDIR /app

# Install Python dependencies first for better Docker layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install Playwright Chromium & system libraries into shared path accessible by uid 1000
RUN mkdir -p /ms-playwright \
    && playwright install-deps chromium \
    && playwright install chromium \
    && chmod -R 755 /ms-playwright

# Copy application source
COPY --chown=user:user app.py extractor_manager.py shortcut_builder.py ./
COPY --chown=user:user static ./static

RUN mkdir -p /app/downloads && chown -R user:user /app

USER user

EXPOSE 7860

CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-7860}"]
