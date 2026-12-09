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
# Ansible applies the DevOps agent's per-project playbooks (ansible/base.yml + dev.yml or prod.yml, app/agents/devops.py).
# python3-apt lets ansible's apt module work (it re-runs itself under the system python that has the apt bindings).
RUN apt-get update && apt-get install -y --no-install-recommends python3-apt \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir ansible-core==2.18.1
# Static analysis + coverage for the quality gate (see app/workspace/quality.py). Versions pinned for reproducible gates.
RUN pip install --no-cache-dir ruff==0.8.4 mypy==1.14.1 pytest-cov==6.0.0 \
    && npm install -g --no-fund --no-audit eslint@9.17.0 prettier@3.4.2 typescript@5.7.2 c8@10.1.3 jscpd@4.0.5 \
    && npm cache clean --force
ARG GITLEAKS_VERSION=8.21.2
RUN arch="$(dpkg --print-architecture | sed 's/amd64/x64/')" \
    && curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_${arch}.tar.gz" \
       | tar -xz -C /usr/local/bin gitleaks
COPY desktop.sh /usr/local/bin/loopsmith-desktop
COPY browser.sh /usr/local/bin/browser
# fluxbox calls fbsetbg for the wallpaper; without a wallpaper tool that pops up a dialog. Paint a solid colour instead.
RUN printf '#!/bin/sh\nexec fbsetroot -solid "#2b3440"\n' >/usr/local/bin/fbsetbg \
    && chmod +x /usr/local/bin/loopsmith-desktop /usr/local/bin/browser /usr/local/bin/fbsetbg
ENV CI=1 TERM=dumb DISPLAY=:99
WORKDIR /workspace
CMD ["loopsmith-desktop"]
