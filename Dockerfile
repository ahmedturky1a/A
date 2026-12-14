# One image for the API, the Celery worker and beat.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HYPERFRAMES_NO_TELEMETRY=1 DO_NOT_TRACK=1 HYPERFRAMES_NO_UPDATE_CHECK=1 \
    CCS_ENV=production CCS_AUTO_CREATE_TABLES=false CCS_JOB_EXECUTOR=celery

# FFmpeg (with libass + fribidi for Arabic text), fonts with Arabic glyphs, flite for English draft voice,
# and the libraries headless Chrome needs for HyperFrames / Remotion.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg fonts-dejavu fonts-noto-core curl ca-certificates gnupg \
        libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 \
        libxfixes3 libxrandr2 libgbm1 libasound2 libpango-1.0-0 libcairo2 \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/ccs
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Motion-graphics renderers. `remotion browser ensure` downloads Chrome Headless Shell into the image;
# HyperFrames is pointed at the same browser through CCS_CHROME_PATH (found automatically).
COPY renderers renderers
RUN cd renderers/hyperframes && npm ci --omit=dev \
    && cd ../remotion && npm ci && npx remotion browser ensure

# Free offline voices: Piper (GPL-3.0) runs as its own program from its own environment; voices are MIT.
ENV CCS_PIPER_BIN=/opt/piper/bin/piper CCS_PIPER_VOICES_DIR=/opt/piper/voices
RUN python -m venv /opt/piper && /opt/piper/bin/pip install --no-cache-dir piper-tts==1.9.1 \
    && /opt/piper/bin/python -m piper.download_voices --download-dir /opt/piper/voices \
         ar_JO-kareem-medium en_US-lessac-medium

COPY creative-skills creative-skills
COPY backend backend
WORKDIR /srv/ccs/backend
RUN useradd -m ccs && mkdir -p data && chown -R ccs data
USER ccs
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
