"""A client that is signed in: it sends the access key, as the web process does to the engine."""
import os

from fastapi.testclient import TestClient


def client(app, **kw) -> TestClient:
    return TestClient(app, headers={"authorization": f"Bearer {os.environ['LOOPSMITH_KEY']}"}, **kw)
