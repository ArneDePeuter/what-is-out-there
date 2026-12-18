FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app
# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --extra web
COPY wiot ./wiot
COPY config ./config
COPY README.md ./
RUN uv sync --frozen --extra web

RUN useradd --create-home --uid 1000 wiot && mkdir -p /cache && chown wiot /cache
USER wiot
ENV PATH="/app/.venv/bin:$PATH" XDG_CACHE_HOME=/cache WIOT_CONFIG_DIR=/app/config HOST=0.0.0.0 PORT=8000
VOLUME /cache
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["wiot-web"]
