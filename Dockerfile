FROM python:3.13-slim-trixie AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock .python-version README.md ./
COPY src ./src

RUN uv sync --locked --no-dev --no-editable --no-cache

# Only the installed application and its runtime dependencies enter this stage.
FROM python:3.13-slim-trixie AS runtime

ENV FRONTIERS_DATA_DIR=/data

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY --from=build /app/.venv /app/.venv

RUN mkdir -p /data && chown 10001:10001 /data

USER 10001:10001

EXPOSE 8000

CMD ["python", "-m", "frontiers", "--host", "0.0.0.0", "--port", "8000"]
