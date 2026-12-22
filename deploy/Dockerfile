# NTP Parts Assistant - production image. Build knowledge/ first (see README).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    HF_HOME=/app/.hfcache \
    TRANSFORMERS_OFFLINE=0

WORKDIR /app

# CPU-only torch from the official CPU index (keeps the image small, no CUDA)
COPY deploy/requirements.txt .
RUN pip install --no-cache-dir torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r requirements.txt

# the brain: code + prebuilt knowledge base (no BigCommerce access needed at runtime)
COPY studio/ ./studio/
COPY knowledge/ ./knowledge/
COPY web/ ./web/

# bake the embedding model into the image so first request is instant + offline-safe
RUN python -c "from transformers import AutoModel,AutoTokenizer; \
AutoTokenizer.from_pretrained('BAAI/bge-small-en-v1.5'); \
AutoModel.from_pretrained('BAAI/bge-small-en-v1.5')"

EXPOSE 8090
ENV PORT=8090 NTP_BIND=0.0.0.0
CMD ["python","-m","studio.server"]
