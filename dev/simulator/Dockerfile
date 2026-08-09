FROM python:3.13-slim

# Pin uv via Astral's distroless image rather than pip-installing it.
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /bin/

WORKDIR /app

# Keep the venv outside /app: docker-compose bind-mounts the whole
# dev/simulator directory over /app at runtime for live editing, which
# would otherwise wipe out whatever `uv sync` just built here.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    PATH="/opt/venv/bin:$PATH"

# Dependencies first, so editing source code doesn't bust this layer's
# cache. uv.lock* copies the lock file if one's been committed (run `uv
# lock` locally to generate it) and is a no-op if not — either way `uv
# sync` below produces a working environment.
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-install-project --no-dev

COPY src ./src
COPY config.yaml ./
RUN uv sync --no-dev

CMD ["python", "-m", "ccc_simulator"]
