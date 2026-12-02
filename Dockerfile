FROM python:3.12-slim

# Toolchain the agents can use to build and test projects. Extend as needed (e.g. golang, openjdk, rustc).
RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl ca-certificates build-essential nodejs npm jq ripgrep \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pytest pytest-cov==6.0.0 ruff==0.8.4 mypy==1.14.1  # used when SANDBOX=off

# noVNC: the browser client for the live sandbox desktop (served at /novnc, opened via /desktop/<project>)
ARG NOVNC_VERSION=1.5.0
RUN mkdir -p /opt/novnc && curl -fsSL "https://github.com/novnc/noVNC/archive/refs/tags/v${NOVNC_VERSION}.tar.gz" \
    | tar -xz --strip-components=1 -C /opt/novnc

WORKDIR /opt/loopsmith
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY model-host ./model-host
COPY sandbox ./sandbox

ENV LOOPSMITH_DATA=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8090
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
