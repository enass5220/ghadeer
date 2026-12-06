# FloodGuard backend: FastAPI + APScheduler + XGBoost model, in one container.
# Build from the repository root:  docker build -f backend/Dockerfile -t floodguard-api .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libgomp1 is the OpenMP runtime XGBoost needs.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY ml-pipeline/requirements.txt ml-pipeline/requirements.txt
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r ml-pipeline/requirements.txt -r backend/requirements.txt

COPY ml-pipeline ml-pipeline
RUN pip install --no-deps ./ml-pipeline
COPY database database
COPY backend backend

# Bake a bootstrap model (synthetic data) so predictions work from the first boot.
# Retrained models are stored in the database and restored at startup.
RUN cd ml-pipeline && python train_model.py --bootstrap-synthetic --no-db

RUN useradd --create-home --uid 10001 floodguard \
    && chown -R floodguard /srv/ml-pipeline/models \
    && chmod +x /srv/backend/docker-entrypoint.sh
USER floodguard

ENV MODEL_PATH=/srv/ml-pipeline/models/flood_xgb_latest.json \
    ML_PIPELINE_DIR=/srv/ml-pipeline \
    DATABASE_DIR=/srv/database \
    PORT=8000

WORKDIR /srv/backend
EXPOSE 8000
ENTRYPOINT ["/srv/backend/docker-entrypoint.sh"]
