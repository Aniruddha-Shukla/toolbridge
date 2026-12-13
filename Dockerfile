# The ToolBridge gateway as a container image, for Render (render.yaml) or any Docker host.
# Build:  docker build -t toolbridge .
# It holds code and config only. No secrets: every password, and the users file with the
# API key hashes, come from the environment at runtime (ADR 0017).

# --- stage 1: install the locked dependencies into /app/.venv -----------------------------
FROM python:3.12.15-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.1 /uv /bin/uv
WORKDIR /app
# Use the image's Python; compile .pyc files now so the first request is not slower.
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# --- stage 2: the runtime image, without uv or build files --------------------------------
FROM python:3.12.15-slim
RUN useradd --create-home --uid 10001 toolbridge
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY gateway/ gateway/
COPY connectors/ connectors/
COPY tools/ tools/
# The JSON Schema the gateway checks tools/registry.json against at startup.
COPY generator/registry_schema.json generator/registry_schema.json
COPY config/policies.yaml config/policies.yaml
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
# Not root: the gateway needs no privileges inside the container.
USER toolbridge
# Render sends traffic to $PORT (default 10000). exec: uvicorn gets the stop signal.
EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn gateway.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
