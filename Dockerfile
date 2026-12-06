# Waypoint: React build (node) -> Python deps (uv) -> slim non-root runtime.
# Every base image is pinned by tag and multi-arch index digest.

# ---- 1. frontend: built once on the build host's arch, output is static files
FROM --platform=$BUILDPLATFORM node:22.23.5-alpine3.25@sha256:4e5e4d771c83a7427bf92fa7706b43a3bb0e0374ff2583319a4af2e46e05e694 AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- 2. uv binary only
FROM ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 AS uv

# ---- 3. Python dependencies into /app/.venv (same path as the runtime)
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src/ ./src/
RUN uv sync --locked --no-dev

# ---- 4. runtime: no node, npm, uv or build cache
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime
RUN groupadd --system --gid 10001 waypoint \
    && useradd --system --uid 10001 --gid waypoint --no-create-home \
       --home-dir /nonexistent --shell /usr/sbin/nologin waypoint
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY --from=build /app/src ./src
COPY prompts/ ./prompts/
COPY examples/campus_events_project.json ./examples/
COPY --from=web /web/dist ./web/dist
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PM_DATA_DIR=/tmp/waypoint
USER 10001:10001
EXPOSE 8080
CMD ["uvicorn", "pm_agent.api:app", "--host", "0.0.0.0", "--port", "8080"]
