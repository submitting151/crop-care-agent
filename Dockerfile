FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
ENV VITE_SHARED_DEMO=1
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt && useradd --create-home --uid 10001 crop
COPY crop_agent/ crop_agent/
COPY preview.py ./
COPY --from=ui /ui/dist frontend/dist
ENV CROP_SHARED_DEMO=1 CROP_WEB_DATA_DIR=/tmp/crop-trial CROP_WEB_MAX_UPLOAD_MIB=6 CROP_WEB_IMAGE_FORMAT=jpeg
USER crop
CMD ["sh","-c","exec python -m uvicorn preview:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1"]
