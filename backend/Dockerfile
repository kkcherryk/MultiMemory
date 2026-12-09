# Two stages: the first installs, the second only runs. The final image has no compilers or pip
# caches, so it is smaller and has less in it that an attacker could use.

FROM python:3.12-slim AS build
WORKDIR /srv
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH
COPY pyproject.toml ./
COPY app ./app
RUN pip install .
# The embedding model (about 90 MB) goes into the image, so a new server does not download it
# while its first users wait. BAKE_MODEL=false builds faster for development.
ARG BAKE_MODEL=true
ENV FASTEMBED_CACHE_PATH=/srv/models
RUN mkdir -p /srv/models && if [ "$BAKE_MODEL" = "true" ]; then \
      python -c "from fastembed import TextEmbedding; from app.services.extraction.embeddings import MODEL_NAME; TextEmbedding(MODEL_NAME)"; \
    fi

FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/venv/bin:$PATH \
    FASTEMBED_CACHE_PATH=/srv/models
RUN useradd --create-home --uid 10001 appuser
COPY --from=build /venv /venv
COPY --from=build --chown=appuser /srv/models /srv/models
COPY app ./app
COPY alembic.ini start.sh ./
COPY alembic ./alembic
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=4 \
  CMD python -c "import os, urllib.request as u; u.urlopen(f'http://localhost:{os.environ.get(\"PORT\", \"8000\")}/health')"
# start.sh runs migrations first when RUN_MIGRATIONS=true. `python -m app.worker` runs the worker.
CMD ["sh", "start.sh"]
