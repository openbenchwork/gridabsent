# Minimal offline gate image: Python 3.13 + pinned pyproj wheel (bundles PROJ 9.8.1) + gridabsent source.
# Base image pinned by multi-arch digest for reproducible "two fresh container builds" checks.
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN pip install --no-cache-dir pyproj==3.8.0

WORKDIR /app
COPY src/ /app/src/
ENV PYTHONPATH=/app/src

CMD ["python", "-c", "import pyproj; print(pyproj.__version__, pyproj.proj_version_str)"]
