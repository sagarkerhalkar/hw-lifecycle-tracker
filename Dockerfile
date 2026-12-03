# Runs on any OS with Docker (Linux, Windows, macOS) and on ARM (Raspberry Pi 4/5, AWS Graviton).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HWTRACK_DATA_DIR=/data PORT=5000
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements-optional.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-optional.txt
COPY . .
RUN useradd -m hwtrack && mkdir -p /data && chown hwtrack /data
USER hwtrack
VOLUME ["/data"]
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/login')" || exit 1
CMD ["python", "run.py"]
