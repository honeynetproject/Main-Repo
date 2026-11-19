# AI Core image WITH the trained DistilBERT runtime (audit F-05, D-182).
#   AI_CORE_DOCKERFILE=ai_core/Dockerfile.ml docker compose --profile application build ai-core
#
# Same pinned base and code as ai_core/Dockerfile, plus the CPU runtime pinned in ai_core/requirements-classifier.txt
# (the versions the Phase 8 parity evidence was produced with). Offline at runtime: transformers never downloads
# anything (HF_HUB_OFFLINE, TRANSFORMERS_OFFLINE, local_files_only in the loader), its cache lives in the tmpfs /tmp
# (the root filesystem stays read-only), and the checkpoint is verified against MODEL_SHA256 before loading.
# Measured peak RSS of the model process: 954 MiB (Phase 8) -> compose limits the container to 1.5 GiB.
FROM python:3.14-slim-bookworm@sha256:3fe1a0b6c2d6b2ebb572906cdabeca75aeb558c0c17db5ffefbcf8094871c32b

LABEL org.opencontainers.image.title="autonomous-deception ai-core (ml)" \
      org.opencontainers.image.description="AI Core with the DistilBERT classifier runtime (CPU)"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    COWRIE_LOG_DIR=/data/cowrie/logs \
    DATABASE_DIR=/app/db \
    STATE_DIR=/app/state \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HOME=/tmp/hf \
    TORCH_HOME=/tmp/torch \
    OMP_NUM_THREADS=2

WORKDIR /app
COPY ai_core/requirements-classifier.txt /app/ai_core/requirements-classifier.txt
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.14.0 \
 && pip install --no-cache-dir transformers==5.16.1 tokenizers==0.23.2 safetensors==0.8.0 numpy==2.5.2
COPY ai_core/ /app/ai_core/
COPY deploy/policy/ /app/deploy/policy/

USER 1000:1000
CMD ["python", "-m", "ai_core.service"]
