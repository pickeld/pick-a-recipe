# Push relay image. Build from this directory: docker build -t pick-a-recipe-push-relay push-relay
# Through mirror.gcr.io, as in the app's Dockerfile: no Docker Hub pull limit.
FROM mirror.gcr.io/library/python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin relay

WORKDIR /app

COPY requirements.lock ./
RUN pip install --require-hashes --no-deps --only-binary=:all: -r requirements.lock

COPY relay.py security.py limits.py providers.py wsgi.py gunicorn_logging.py ./

USER relay
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"]

# One worker: the limits live in process memory. The access log stays off
# because request paths are the sealed endpoint IDs, and the error log goes
# through a logger that redacts them from gunicorn's own diagnostics.
CMD ["gunicorn", "-w", "1", "--threads", "8", "--bind", "0.0.0.0:8080", \
     "--worker-tmp-dir", "/dev/shm", "--no-control-socket", "--access-logfile", "/dev/null", \
     "--logger-class", "gunicorn_logging.RedactingLogger", "wsgi:app"]
