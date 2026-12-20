FROM python:3.13-slim

WORKDIR /app
ENV PYTHONPATH=/app/backend \
    DATA_DIR=/app/data \
    WHISPER_ENABLED=0

RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY video-transcriber-frontend/package.json video-transcriber-frontend/package-lock.json* ./video-transcriber-frontend/
RUN cd video-transcriber-frontend && npm install
COPY video-transcriber-frontend/ ./video-transcriber-frontend/
RUN cd video-transcriber-frontend && npm run build

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt
COPY backend/ ./backend/

RUN mkdir -p /app/data
EXPOSE 8000
CMD ["uvicorn", "main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "600"]
