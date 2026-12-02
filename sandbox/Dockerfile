# Per-project sandbox: every project's commands, builds and acceptance checks run in its own container from this image.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl ca-certificates build-essential nodejs npm jq ripgrep procps \
    && rm -rf /var/lib/apt/lists/*
# Virtual desktop the user can watch and use from the web UI: a VNC X server (TigerVNC), a small window manager, a
# browser and a terminal. Loopsmith reaches VNC through `docker exec socat`, so no port is published.
RUN apt-get update && apt-get install -y --no-install-recommends \
        tigervnc-standalone-server fluxbox xterm scrot socat chromium fonts-dejavu-core fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pytest
COPY desktop.sh /usr/local/bin/loopsmith-desktop
COPY browser.sh /usr/local/bin/browser
# fluxbox calls fbsetbg for the wallpaper; without a wallpaper tool that pops up a dialog. Paint a solid colour instead.
RUN printf '#!/bin/sh\nexec fbsetroot -solid "#2b3440"\n' >/usr/local/bin/fbsetbg \
    && chmod +x /usr/local/bin/loopsmith-desktop /usr/local/bin/browser /usr/local/bin/fbsetbg
ENV CI=1 TERM=dumb DISPLAY=:99
WORKDIR /workspace
CMD ["loopsmith-desktop"]
