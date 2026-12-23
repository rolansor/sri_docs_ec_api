# API y worker en la misma imagen (el comando decide cuál corre).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE AVISOS_DE_TERCEROS.md ./
COPY src ./src
RUN pip install --upgrade pip && pip install .

# Usuario sin privilegios; la base de datos SQLite vive en /data (volumen).
RUN useradd --create-home --uid 1000 app && mkdir -p /data && chown app:app /data
USER app
VOLUME ["/data"]

ENV SRI_DOCS_EC_DATABASE_URL=sqlite:////data/sri_docs_ec.sqlite3
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" || exit 1

CMD ["sri-docs-ec", "api", "--host", "0.0.0.0", "--port", "8000"]
