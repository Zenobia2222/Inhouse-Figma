# Stage 1: Build React + Vite Frontend
FROM node:24-slim AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Install Official DeepSeek Harness (@deepseek-ai/dsh) & Claude Code (@anthropic-ai/claude-code) on Node 24
FROM node:24-slim AS cli-runtime
RUN npm i -g @deepseek-ai/dsh@0.2.2-rc.5 \
    && npm i -g --allow-scripts=@anthropic-ai/claude-code @anthropic-ai/claude-code \
    && which dsh && dsh --version \
    && which claude && claude --version

# Stage 3: Production FastAPI + Bundled SPA + Isolated Real CC & DSH CLI Runtime
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FRONTEND_DIST_DIR=/app/frontend_dist \
    STORAGE_WORK_DIR=/data/work \
    STORAGE_NAS_DIR=/mnt/nas/ai_prototype \
    DSH_HOME=/data/dsh_home \
    CC_HOME_ROOT=/data/cc_home \
    PLUGINS_DIR=/app/plugins

WORKDIR /app

# Install minimal runtime libs for lxml / Pillow / curl / git / ca-certificates
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    git \
    libxml2 \
    libxslt1.1 \
    libjpeg62-turbo \
    zlib1g \
    && rm -rf /var/lib/apt/lists/*

# Copy Node 24 runtime & globally installed @deepseek-ai/dsh + @anthropic-ai/claude-code CLIs
COPY --from=cli-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=cli-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && DSH_BIN=$(node -e "const p=require('/usr/local/lib/node_modules/@deepseek-ai/dsh/package.json'); console.log(typeof p.bin==='string'?p.bin:p.bin.dsh)") \
    && ln -sf "/usr/local/lib/node_modules/@deepseek-ai/dsh/${DSH_BIN}" /usr/local/bin/dsh \
    && CC_BIN=$(node -e "const p=require('/usr/local/lib/node_modules/@anthropic-ai/claude-code/package.json'); console.log(typeof p.bin==='string'?p.bin:p.bin.claude)") \
    && ln -sf "/usr/local/lib/node_modules/@anthropic-ai/claude-code/${CC_BIN}" /usr/local/bin/claude

COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY backend/app /app/app
COPY plugins /app/plugins
COPY --from=frontend-builder /build/frontend/dist /app/frontend_dist

RUN mkdir -p /data/work /mnt/nas/ai_prototype /data/dsh_home /data/cc_home \
    && dsh --version \
    && claude --version

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

# Single-worker async FastAPI per SFS (preserves in-process SSE bus + asyncio subprocess manager)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
