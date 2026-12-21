# openscad-workbench viewer for a server.
#
# Shows the workspaces listed in /config/workspaces.toml: git repos it pulls every few
# minutes, and/or folders mounted into the container. No login for looking: keep it on your
# own network (or VPN). The page can't open apps here. With WB_EDIT_PASSWORD set (in
# token.env below), the page can also add git repos; those are kept in /data.
#
#   podman run -d -p 8765:8765 \
#     -v ./workspaces.toml:/config/workspaces.toml:ro,Z \
#     -v wb-data:/data:Z \
#     --env-file token.env \
#     ghcr.io/ghostlyinfluence/openscad-workbench:latest
FROM docker.io/library/python:3.13-slim-trixie

LABEL org.opencontainers.image.source="https://github.com/ghostlyinfluence/openscad-workbench" \
      org.opencontainers.image.description="openscad-workbench 3D viewer for OpenSCAD models (server image)" \
      org.opencontainers.image.licenses="MIT"

# OpenSCAD development snapshot from the project's nightly package repository
# (https://openscad.org/downloads.html#snapshots); the Debian release (2021.01) is too old.
# downloadcontent.opensuse.org is openSUSE's origin server: download.opensuse.org redirects to
# mirrors that can lag behind the package list. apt still checks the repo's signature.
ARG OPENSCAD_REPO=https://downloadcontent.opensuse.org/repositories/home:/t-paul/Debian_13
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg git fonts-liberation2 \
 && curl -fsSL "$OPENSCAD_REPO/Release.key" | gpg --dearmor -o /usr/share/keyrings/openscad-nightly.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/openscad-nightly.gpg] $OPENSCAD_REPO/ /" > /etc/apt/sources.list.d/openscad-nightly.list \
 && for try in 1 2 3 4 5; do \
      apt-get update && apt-get install -y --no-install-recommends openscad-nightly && break; \
      [ "$try" = 5 ] && exit 1; echo "retrying (package mirror busy?)"; sleep 30; \
    done \
 && apt-get purge -y gnupg && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*

COPY . /src
RUN pip install --no-cache-dir /src && rm -rf /src

RUN useradd --create-home --uid 1000 wb && mkdir -p /data /config && chown wb:wb /data
USER wb
ENV OPENSCAD=/usr/bin/openscad-nightly \
    WB_CACHE_DIR=/data \
    WB_CONFIG_DIR=/config \
    WB_ADDED_FILE=/data/added-workspaces.toml \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=10s --start-period=120s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=8)"
CMD ["wb", "view", "--host", "0.0.0.0", "--port", "8765", "--no-open", "--read-only", \
     "--config", "/config/workspaces.toml"]
