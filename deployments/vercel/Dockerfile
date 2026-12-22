# The whole demo pipeline in one Vercel Daemon. Build from the repository root.
FROM node:20-bookworm-slim AS node

FROM python:3.11-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY data-collector/requirements.txt data-collector/
COPY aggregator/requirements.txt aggregator/
COPY ai-service/requirements.txt ai-service/
RUN pip install --no-cache-dir -r data-collector/requirements.txt -r aggregator/requirements.txt -r ai-service/requirements.txt
COPY service-a/package.json service-a/
COPY service-b/package.json service-b/
RUN npm --prefix service-a install --omit=dev --no-audit && npm --prefix service-b install --omit=dev --no-audit
COPY service-a/index.js service-a/traffic.js service-a/
COPY service-b/index.js service-b/
COPY data-collector/collector.py data-collector/
COPY aggregator/aggregator.py aggregator/
COPY ai-service/detector.py ai-service/
COPY deployments/vercel/start.sh ./
USER nobody
CMD ["bash", "start.sh"]
