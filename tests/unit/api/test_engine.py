import pytest
from fastapi.testclient import TestClient

from app.core import drain
from app.main import app


@pytest.fixture(autouse=True)
def fresh():
    drain.end()
    yield
    drain.end()


def test_a_restart_is_announced_and_taken_back_over_the_api():
    c = TestClient(app)
    assert c.get("/engine/drain").json() == {"draining": False, "since": None, "active": [], "waiting": []}
    on = c.post("/engine/drain", json={"on": True}).json()
    assert on["draining"] and on["since"] and c.get("/engine/drain").json()["draining"]
    with drain.run("p1", "analyst", hold=False):
        assert [r["role"] for r in c.get("/engine/drain").json()["active"]] == ["analyst"]
    assert c.post("/engine/drain", json={"on": False}).json()["draining"] is False
