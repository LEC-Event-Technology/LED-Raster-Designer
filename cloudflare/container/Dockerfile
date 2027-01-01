# The hosted LED Raster Designer: the app with many shows, the export
# browser, and the MCP server. Built by `wrangler deploy` from the repo root
# (cloudflare/wrangler.jsonc sets the build context).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
COPY cloudflare/container/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
# libatomic1: Playwright's own Node needs it on amd64, and the slim image
# does not have it.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 \
 && python -m playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

COPY src /app/src
COPY mcp_server /app/mcp_server

# The Worker starts the container with the rest of the settings (store and
# file gateways, file-link key, public URL): cloudflare/src/server.ts.
ENV LRD_MULTI_SHOW=1 \
    LRD_HOST=0.0.0.0 \
    LRD_PORT=8080 \
    LRD_MCP_PORT=8081 \
    LRD_JOB_WORKERS=1 \
    LRD_DATA_DIR=/var/lib/lrd \
    LRD_TIMEZONE=America/Chicago \
    LRD_CHROMIUM=

# Runtime logs/presets live under /var/lib/lrd; application code stays read-only.
RUN useradd --create-home lrd \
 && mkdir -p /var/lib/lrd \
 && chown -R lrd:lrd /var/lib/lrd \
 && chmod -R a-w /app/src /app/mcp_server
USER lrd

EXPOSE 8080 8081
WORKDIR /app/src
CMD ["python", "serve_hosted.py"]
