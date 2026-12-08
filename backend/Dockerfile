# Production image of the FastAPI backend: the API plus the Temporal worker
# supervisor (one worker child per workspace), with the optional Brev CLI.
# Used by deploy/docker-compose.yml. Credentials come from Application Default
# Credentials (the VM's attached service account through the metadata server);
# no credential file is ever copied into the image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# temporalio is part of requirements.txt in this build, so WITH_TEMPORAL_WORKER is
# kept only for compose compatibility and changes nothing.
ARG WITH_TEMPORAL_WORKER=true
ARG WITH_BREV_CLI=false

# openssh-client for `ssh -G` (remote servers); curl + Brev CLI only when asked.
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client \
    && if [ "$WITH_BREV_CLI" = "true" ]; then \
         apt-get install -y --no-install-recommends curl ca-certificates \
         && curl -fsSL https://raw.githubusercontent.com/brevdev/brev-cli/main/bin/install-latest.sh -o /tmp/install-brev.sh \
         && INSTALL_DIR=/usr/local/bin bash /tmp/install-brev.sh \
         && rm -f /tmp/install-brev.sh; \
       fi \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/backend

COPY requirements.txt .
RUN pip install -r requirements.txt cryptography

COPY . .

RUN mkdir -p /srv/data /srv/backend/uploads /srv/generated_workflows /home/app/.brev /home/app/.ssh \
    && chmod 700 /home/app/.ssh \
    && useradd --uid 10001 --home-dir /home/app --no-create-home --shell /usr/sbin/nologin app \
    && chown -R app:app /srv /home/app

USER app

ENV HOME=/home/app \
    DATABASE_URL=sqlite:////srv/data/sql_app.db \
    GENERATED_WORKFLOWS_DIR=../generated_workflows \
    GOOGLE_CLOUD_LOCATION=us-central1

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# Exactly one uvicorn worker: background runs and the worker supervisor live in-process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
