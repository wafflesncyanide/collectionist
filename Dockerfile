FROM python:3.14-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY LICENSE CREDITS.md ./
COPY app app
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
RUN useradd --uid 1000 --no-create-home collections && mkdir -m 700 /data && chown collections /data
USER collections
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --start-period=10s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://localhost:8000/healthz', timeout=4)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
