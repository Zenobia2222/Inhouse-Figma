# Stage 1: Build React + Vite Frontend
FROM node:24-slim AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Install Pinned Codex CLI (@openai/codex) on Node 24
FROM node:24-slim AS cli-runtime
ARG CODEX_CLI_VERSION=0.180.0
RUN npm i -g "@openai/codex@${CODEX_CLI_VERSION}" \
    && which codex && codex --version

# Stage 3: Production FastAPI + Bundled SPA + Codex CLI + Visual RSI Runtime
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FRONTEND_DIST_DIR=/app/frontend_dist \
    STORAGE_WORK_DIR=/data/work \
    STORAGE_NAS_DIR=/mnt/nas/req-platform \
    CC_HOME_ROOT=/data/cc_home \
    PLUGINS_DIR=/app/plugins \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# Install runtime libs for lxml / Pillow / OpenCV / ImageMagick / CJK fonts / curl / git
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    fonts-noto-cjk \
    git \
    imagemagick \
    libgl1 \
    libglib2.0-0 \
    libjpeg62-turbo \
    libxml2 \
    libxslt1.1 \
    zlib1g \
    && rm -rf /var/lib/apt/lists/*

# Copy Node 24 runtime & globally installed pinned @openai/codex CLI
COPY --from=cli-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=cli-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && CODEX_BIN=$(node -e "const p=require('/usr/local/lib/node_modules/@openai/codex/package.json'); const b=typeof p.bin==='string'?p.bin:p.bin.codex; console.log(b)") \
    && ln -sf "/usr/local/lib/node_modules/@openai/codex/${CODEX_BIN}" /usr/local/bin/codex

COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && playwright install --with-deps chromium

COPY backend/app /app/app
COPY plugins /app/plugins
COPY .claude/skills /app/.claude/skills
COPY --from=frontend-builder /build/frontend/dist /app/frontend_dist

RUN mkdir -p /data/work /mnt/nas/req-platform /data/cc_home \
    && codex --version

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

# Single-worker async FastAPI (preserves in-process RW locks, SSE bus & subprocess handles)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
