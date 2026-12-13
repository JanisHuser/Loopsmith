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

# Terraform creates and destroys the sandboxes (app/workspace/provision/). The docker provider it needs is put into a
# filesystem mirror here, so `terraform init` works offline. Keep TF_DOCKER_PROVIDER in step with
# PROVIDER_VERSION in app/workspace/provision/docker.py.
ARG TERRAFORM_VERSION=1.17.1
ARG TF_DOCKER_PROVIDER=4.7.0
ENV LOOPSMITH_TERRAFORM_MIRROR=/opt/terraform/mirror
RUN arch="$(dpkg --print-architecture)" \
    && curl -fsSL -o /tmp/terraform.zip \
       "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_${arch}.zip" \
    && python -c "import zipfile; zipfile.ZipFile('/tmp/terraform.zip').extract('terraform', '/usr/local/bin')" \
    && chmod +x /usr/local/bin/terraform && rm /tmp/terraform.zip \
    && mkdir -p /tmp/tf-mirror && cd /tmp/tf-mirror \
    && printf '{"terraform":{"required_providers":{"docker":{"source":"kreuzwerker/docker","version":"%s"}}}}' \
       "${TF_DOCKER_PROVIDER}" > main.tf.json \
    && CHECKPOINT_DISABLE=1 terraform providers mirror -platform="linux_${arch}" "${LOOPSMITH_TERRAFORM_MIRROR}" \
    && cd / && rm -rf /tmp/tf-mirror

WORKDIR /opt/loopsmith
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY model-host ./model-host
COPY sandbox ./sandbox

ENV LOOPSMITH_DATA=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8090 8091
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
