# Model host + llama.cpp (CUDA) in one container, for running models on a Linux/WSL2 Docker host with an NVIDIA GPU.
FROM ghcr.io/ggml-org/llama.cpp:server-cuda
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/*
COPY model_host.py /opt/model_host.py
ENV MODELS_DIR=/models LLAMA_SERVER=/app/llama-server
VOLUME /models
EXPOSE 8079 8080
ENTRYPOINT ["python3", "/opt/model_host.py"]
