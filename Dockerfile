FROM python:3.12-slim

ARG AUTOBURN_UID=1000
ARG AUTOBURN_GID=1000

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    AUTOBURN_DATA=/data \
    AUTOBURN_CONFIG=/config \
    AUTOBURN_BUNDLED_PROMPTS=/opt/autoburn/config/prompts \
    AUTOBURN_EXAMPLE_CONFIG=/opt/autoburn/config/autoburn.example.toml \
    HOME=/home/autoburn

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/autoburn
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY pyproject.toml README.md ./
COPY autoburn ./autoburn
COPY config ./config
COPY deploy ./deploy
RUN pip install --no-cache-dir --no-deps . \
    && groupadd --gid "${AUTOBURN_GID}" autoburn \
    && useradd --uid "${AUTOBURN_UID}" --gid autoburn --create-home --shell /bin/bash autoburn \
    && mkdir -p /data /config \
    && chown -R autoburn:autoburn /data /config /home/autoburn

COPY deploy/docker-entrypoint.sh /usr/local/bin/autoburn-entrypoint
RUN chmod 0755 /usr/local/bin/autoburn-entrypoint

USER autoburn
EXPOSE 8765
VOLUME ["/data", "/config"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=5 \
  CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=3)"

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/autoburn-entrypoint"]
CMD ["supervisor"]
