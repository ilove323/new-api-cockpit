# syntax=docker/dockerfile:1
ARG PYTHON_IMAGE=python:3.12-slim
ARG NODE_IMAGE=node:22-slim
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS vsix-builder
WORKDIR /build/vsix
COPY vsix/package.json vsix/package-lock.json ./
RUN npm ci --ignore-scripts
COPY vsix/src/ ./src/
COPY vsix/scripts/ ./scripts/
COPY vsix/media/ ./media/
COPY vsix/tsconfig.json vsix/.vscodeignore vsix/README.md vsix/CHANGELOG.md vsix/LICENSE vsix/THIRD_PARTY_NOTICES.txt ./
RUN npm run package && node scripts/export-download.cjs /out

FROM ${PYTHON_IMAGE} AS wheel-builder
WORKDIR /build
COPY requirements.txt .
RUN pip wheel --no-cache-dir -r requirements.txt --wheel-dir=/wheels
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src/ ./src/
COPY --from=vsix-builder /out/ ./src/new_api_cockpit/bundled_clients/
RUN pip wheel --no-cache-dir --no-deps --wheel-dir=/wheels .

FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends antiword fonts-wqy-zenhei && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --no-create-home cockpit-chat \
 && useradd --uid 10002 --no-create-home cockpit-web \
 && useradd --uid 10003 --no-create-home cockpit-image
RUN --mount=type=bind,from=wheel-builder,source=/wheels,target=/wheels \
    pip install --no-index --no-cache-dir --find-links=/wheels new-api-cockpit
COPY deploy/full-stack/bootstrap-admin.py deploy/full-stack/postgres-init.sql deploy/full-stack/source-grants.sql sql/source_pat_function.sql /app/setup/
USER 10001:10001
EXPOSE 8091 8092 8093
ENTRYPOINT ["python", "-m", "new_api_cockpit.runtime"]
CMD ["serve"]
