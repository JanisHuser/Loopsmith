"""Files the server serves besides the API."""
import os
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "static"
MODEL_HOST_DIR = Path(__file__).resolve().parents[2] / "model-host"
NOVNC_DIR = Path(os.environ.get("NOVNC_DIR", "/opt/novnc"))  # noVNC web client, installed by the Dockerfile
