# Built from the repository's root: the exercise library is next to this folder.
#   docker build -f backend/Dockerfile .
FROM python:3.13-alpine
LABEL org.opencontainers.image.source=https://github.com/Johboh/workout-tracker-backend \
      org.opencontainers.image.description="Workout Tracker: the backend" \
      org.opencontainers.image.licenses=AGPL-3.0-only
RUN apk add --no-cache tzdata
WORKDIR /srv/backend
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY library/*.json /srv/library/
COPY backend/*.py backend/api.txt backend/body_shapes.json ./
COPY backend/ai ./ai
ENV DATA_DIR=/data PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD wget -qO /dev/null http://127.0.0.1:8000/health || exit 1
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
