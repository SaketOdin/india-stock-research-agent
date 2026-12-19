# syntax=docker/dockerfile:1.7
# ---- build stage: compile wheels once, keep the runtime image small ----
FROM python:3.12-slim AS builder
WORKDIR /build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip wheel --wheel-dir /wheels ".[mcp]"

# ---- runtime stage ----
FROM python:3.12-slim AS runtime
LABEL org.opencontainers.image.source="https://github.com/SaketOdin/india-stock-research-agent" \
      org.opencontainers.image.description="India stock research agent - research only, not investment advice" \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN useradd --create-home --uid 10001 app
WORKDIR /srv
COPY --from=builder /wheels /wheels
RUN pip install /wheels/* && rm -rf /wheels
COPY app ./app
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/healthz').status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
