FROM python:3.12-slim

WORKDIR /app

# Hand freed picture memory back to the system. Without this glibc keeps it
# in a pool per thread, and decoding ~20 megapixel wallpapers on many threads
# grew the app to several GB.
ENV MALLOC_MMAP_THRESHOLD_=131072 \
    MALLOC_TRIM_THRESHOLD_=131072

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY mediainfo ./mediainfo

# Match the default first-user uid/gid (1000) on most Linux hosts so files
# written to bind-mounted volumes (cache/, logs/) are owned by that user.
RUN groupadd -g 1000 app && useradd -u 1000 -g app -m app
USER app

EXPOSE 8090

# Liveness check: the process is alive and Flask is serving requests.
# Uses /health/live (always returns 200 OK as long as the app is running)
# rather than /health (readiness: reports per-source/output status), so
# external-source failures (Apple TV offline, Plex unreachable, etc.) do
# not trigger container restarts. This route is registered by outputs.web
# at the root of the shared HTTP server (see http: in config.example.yaml),
# so it requires outputs.web specifically to be enabled in config.yaml; if
# it's disabled this check will fail — disable it in that case with
# HEALTHCHECK NONE in a docker-compose.yml override.
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8090/health/live', timeout=5)"

CMD ["python", "-m", "mediainfo", "--config", "config.yaml"]
