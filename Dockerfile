FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS build
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CI=true
WORKDIR /build
RUN python -m venv /opt/venv
ARG TARGETARCH
# Hashes are from the checksum-bearing Safe Chain 1.5.27 release installer.
RUN python - <<'PY'
import hashlib
import os
import pathlib
import urllib.request

releases = {
    'amd64': ('x64', 'c2309aeb1e300469e2d580f71ad7d821b167c4234d00e1c96a2f3e34c0a4393d'),
    'arm64': ('arm64', '13c5cc6fc8c548f06091be10580d5db288ab370eb6216b293318419a0be421b2'),
}
architecture, expected = releases[os.environ['TARGETARCH']]
url = f'https://github.com/AikidoSec/safe-chain/releases/download/1.5.27/safe-chain-linuxstatic-{architecture}'
with urllib.request.urlopen(url, timeout=60) as response:
    binary = response.read()
if hashlib.sha256(binary).hexdigest() != expected:
    raise SystemExit('Safe Chain release checksum mismatch')
target = pathlib.Path('/opt/safe-chain/bin/safe-chain')
target.parent.mkdir(parents=True)
target.write_bytes(binary)
target.chmod(0o755)
PY
RUN /opt/safe-chain/bin/safe-chain setup-ci
ENV PATH="/opt/venv/bin:/opt/safe-chain/shims:/opt/safe-chain/bin:${PATH}"
COPY requirements.txt ./
RUN /opt/safe-chain/shims/pip install --no-cache-dir setuptools==84.2.1 -r requirements.txt
COPY pyproject.toml README.md LICENSE ./
COPY decisionrag/ ./decisionrag/
RUN /opt/safe-chain/shims/pip install --no-cache-dir --no-build-isolation --no-deps .
RUN /opt/venv/bin/python -m pip check

FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:${PATH}"
LABEL org.opencontainers.image.title="decision_RAG_IR" org.opencontainers.image.licenses="MIT"
RUN useradd --uid 10001 --create-home app
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY LICENSE README.md service-config.example.json service-config.scifact.example.json ./
COPY examples/ ./examples/
USER 10001:10001
EXPOSE 9000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9000/health/ready', timeout=2).close()"]
ENTRYPOINT ["python", "-m", "decisionrag.service"]
CMD ["--config", "/app/service-config.json", "--host", "0.0.0.0"]

FROM runtime AS test
COPY tests/ ./tests/
ENV DECISIONRAG_CONTAINER_TESTS=1
ENTRYPOINT ["python"]
CMD ["-m", "unittest", "discover", "-s", "tests", "-v"]

FROM runtime AS release
