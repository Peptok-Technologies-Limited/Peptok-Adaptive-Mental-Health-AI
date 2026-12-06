ARG PYTHON_BASE_IMAGE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

FROM ${PYTHON_BASE_IMAGE} AS builder

ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

RUN python -m pip install --no-cache-dir setuptools==80.9.0 wheel==0.45.1
COPY deployment/requirements-runtime.txt deployment/requirements-runtime.lock ./
RUN python -m pip install --no-cache-dir --require-hashes \
    --index-url "${TORCH_INDEX_URL}" \
    --extra-index-url https://pypi.org/simple \
    -r requirements-runtime.txt

COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m pip install --no-cache-dir --no-build-isolation --no-deps .

FROM ${PYTHON_BASE_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PAMHA_REGISTRY_ROOT=/var/lib/pamha \
    PAMHA_TENANT_CREDENTIALS_FILE=/run/secrets/tenant-credentials.json \
    PAMHA_DEVICE=cpu \
    PAMHA_PRECISION=fp32 \
    PAMHA_METRICS_EXPORTER=cloudwatch_emf

COPY --from=builder /usr/local /usr/local

RUN groupadd --gid 10001 pamha \
    && useradd --uid 10001 --gid pamha --no-create-home --shell /usr/sbin/nologin pamha \
    && mkdir -p /var/lib/pamha \
    && chown 10001:10001 /var/lib/pamha

WORKDIR /app
USER 10001:10001
EXPOSE 8000

STOPSIGNAL SIGTERM
CMD ["gunicorn", "--bind=0.0.0.0:8000", "--workers=1", "--worker-class=sync", "--timeout=120", "--graceful-timeout=30", "--access-logfile=-", "--error-logfile=-", "pamha_core.inference.service:create_app()"]
