FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
# Add the knowledge graph with: docker build --build-arg EXTRAS=[cognee] .
ARG EXTRAS=""
WORKDIR /app
COPY pyproject.toml README.md ./
COPY relapse ./relapse
RUN pip install --no-cache-dir -e ".${EXTRAS}"
COPY results ./results
COPY --from=web /web/dist ./web/dist
RUN useradd --create-home relapse && mkdir /data && chown relapse /data
USER relapse
ENV RELAPSE_DATA=/data PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "-m", "relapse", "up", "--host", "0.0.0.0"]
