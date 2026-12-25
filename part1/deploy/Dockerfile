# AXON part 1: production images. Build context is the repository root (axon2).
#   docker compose -f part1/deploy/docker-compose.yml build
# Targets: "app" (Django under gunicorn, also used by the workers) and "proxy" (nginx with the built UI assets).

FROM node:22-bookworm-slim AS ui
WORKDIR /src/part1
COPY part1/package.json part1/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
# Two pages: the CRM (index.html) and the website visitor's web chat (chat.html), see vite.config.ts.
COPY part1/tsconfig.json part1/vite.config.ts part1/index.html part1/chat.html ./
COPY part1/src/ src/
# The login page of a real server shows no stand accounts (src/build.ts).
ENV VITE_PRODUCTION=1
RUN npm run build

FROM python:3.12-slim-bookworm AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PYTHONPATH=/app:/app/part1:/app/part1/deploy \
    DJANGO_SETTINGS_MODULE=prod_settings
WORKDIR /app
COPY requirements.txt ./
# gunicorn is the only addition to the project's pinned requirements.
RUN pip install --no-cache-dir -r requirements.txt gunicorn==23.0.0
COPY manage.py ./
COPY axon/ axon/
COPY architecture/ architecture/
COPY tools/ tools/
COPY part1/*.py part1/pipeline.json part1/
COPY part1/deploy/ part1/deploy/
COPY --from=ui /src/part1/dist/ part1/dist/
RUN useradd --system --uid 10001 --home-dir /app axon
USER axon
EXPOSE 8000
ENTRYPOINT ["sh", "/app/part1/deploy/entrypoint.sh"]
CMD ["web"]

FROM nginx:1.28-alpine AS proxy
RUN rm -f /etc/nginx/conf.d/default.conf
COPY --from=ui /src/part1/dist/assets/ /usr/share/nginx/axon/assets/
