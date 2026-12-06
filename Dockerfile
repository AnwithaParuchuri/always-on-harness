FROM node:22-bookworm-slim AS node
FROM python:3.12-slim-bookworm AS sdk
COPY --from=ghcr.io/astral-sh/uv:0.6.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
FROM node AS js
WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev --ignore-scripts
FROM python:3.12-slim-bookworm AS base
WORKDIR /app
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=sdk /app/.venv .venv
COPY --from=js /app/node_modules node_modules
COPY harness harness
COPY .claude/skills .claude/skills
COPY workflows.toml architecture.html package.json ./
RUN useradd --create-home --uid 10001 harness && mkdir /data && chown harness:harness /data
USER harness
ENV HARNESS_DATA_DIR=/data HARNESS_CONTAINER=1
EXPOSE 8080
CMD ["node","harness/gateway/server.mjs"]
