FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY chaos_proxy ./chaos_proxy
COPY demo ./demo
RUN pip install --upgrade pip && pip install .

RUN useradd --create-home --uid 10001 proxy
USER proxy

EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health')"

CMD ["python", "-m", "chaos_proxy"]
