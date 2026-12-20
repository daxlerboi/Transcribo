FROM node:22-bookworm-slim AS frontend-build
WORKDIR /app/video-transcriber-frontend
COPY video-transcriber-frontend/package.json ./
RUN npm install
COPY video-transcriber-frontend/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
ENV PYTHONPATH=/app/backend \
    DATA_DIR=/app/data \
    WHISPER_ENABLED=0 \
    ENVIRONMENT=production

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt
COPY backend/ ./backend/
COPY --from=frontend-build /app/video-transcriber-frontend/dist ./video-transcriber-frontend/dist

RUN mkdir -p /app/data
EXPOSE 8000
CMD ["uvicorn", "main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "600"]
